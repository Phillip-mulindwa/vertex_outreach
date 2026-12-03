# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Rules every company, meeting and win record keeps, called from their controllers."""

import re

import frappe
from frappe import _
from frappe.utils import cint

from vertex_outreach.central.constants import CONTACT, MEETING_LOG
from vertex_outreach.central.ids import stamp_company, stamp_meeting
from vertex_outreach.central.owner import OWNER_FIELDS

LAST_DIGITS = 9


# Outreach Contact
# ----------------


def guard_owner(doc):
	"""The owner changes only through the Change owner action, the pool and the first-held rule
	(they set flags.vo_owner_change), or the importer."""
	if doc.is_new() or doc.flags.vo_owner_change or doc.flags.vo_import:
		return
	if any(doc.has_value_changed(f) for f in OWNER_FIELDS):
		frappe.throw(_("Change the owner with the Change owner action on the company page."),
			frappe.PermissionError, title=_("Owner is protected"))
	if doc.has_value_changed("vertex_id") and doc.get_db_value("vertex_id"):
		frappe.throw(_("A Vertex ID never changes."), title=_("Permanent ID"))


def digits(text: str | None) -> str:
	return re.sub(r"\D", "", text or "")


def normalize_point(contact_type: str, value: str, country: str | None = None) -> str | None:
	"""The form a contact point is matched in: a normalized email, a phone in E.164 (else its
	digits), nothing for a person."""
	from vertex_outreach.contacts import country_region
	from vertex_outreach.identifiers import normalize_email, normalize_phone

	value = (value or "").strip()
	if not value:
		return None
	if contact_type == "Email":
		return normalize_email(value)
	if contact_type == "Phone":
		phone = normalize_phone(value, country_region(country) if country else None)
		if phone.e164:
			return phone.e164
		d = digits(value)
		return d if len(d) >= 7 else None
	return None


def normalize_contact_points(doc):
	seen = set()
	for row in doc.get("contact_points") or []:
		row.value = (row.value or "").strip()
		row.normalized = normalize_point(row.contact_type, row.value, doc.country)
		key = (row.contact_type, row.normalized or row.value.lower())
		if key in seen:
			row.is_primary = 0
		seen.add(key)


def find_by_points(values, kind: str, fields=None) -> dict[str, frappe._dict]:
	"""{value: Outreach Contact row} for values held as a contact point of a company. `kind` is
	"Email" or "Phone"."""
	from vertex_outreach.contacts import LEAD_FIELDS, chunks

	out = {}
	wanted = sorted({v for v in values if v and v.strip()})
	cols = ", ".join("c.*" if f == "*" else f"c.`{f.split(' as ')[0].strip('`')}`" for f in (fields or LEAD_FIELDS))
	for chunk in chunks(wanted):
		for row in frappe.db.sql(
			f"""select {cols}, cp.`normalized` as `_point` from `tabCompany Contact Point` cp
			join `tab{CONTACT}` c on c.`name` = cp.`parent`
			where cp.`parenttype` = %(parenttype)s and cp.`contact_type` = %(kind)s and cp.`normalized` in %(values)s
			order by c.`creation`""",  # noqa: S608 - fixed column names only
			{"parenttype": CONTACT, "kind": kind, "values": chunk},
			as_dict=True,
		):
			point = row.pop("_point")
			if point in wanted and point not in out:
				out[point] = row
	return out


def do_not_contact(emails) -> dict[str, frappe._dict]:
	"""{email: Do Not Contact row} for addresses on the do-not-contact list."""
	from vertex_outreach.central.constants import DNC
	from vertex_outreach.contacts import chunks

	out = {}
	wanted = sorted({e for e in emails if e})
	for chunk in chunks(wanted):
		for r in frappe.get_all(DNC, filters={"email": ["in", chunk]}, fields=["name", "email", "organization",
			"reason", "vertex_id"]):
			out[r.email] = r
	return out


# Meeting Log
# -----------


def stamp_new_meeting(doc):
	"""Every new meeting: its permanent ID; a live one also who booked it and its number."""
	stamp_meeting(doc)
	if doc.is_imported:
		return
	if not doc.booked_by and frappe.session.user not in ("Guest",):
		doc.booked_by = frappe.session.user
	if not doc.meeting_number and doc.lead:
		from vertex_outreach import company_groups

		group = company_groups.members(doc.lead)
		earlier = frappe.db.count(MEETING_LOG, {"lead": ["in", group or [""]], "removed_from_source": 0,
			"meeting_date": ["<=", doc.meeting_date]}) if doc.meeting_date else 0
		doc.meeting_number = earlier + 1


def stamp_meeting_va(doc):
	"""A live meeting is held by its team's VA pair."""
	if doc.is_imported or doc.held_by_va or not doc.team:
		return
	doc.held_by_va = frappe.db.get_value("Team", doc.team, "va_team") or None


def validate_imported_meeting(doc):
	if not doc.lead or not frappe.db.exists(CONTACT, doc.lead):
		frappe.throw(_("An imported meeting needs its company."))
	if not doc.flags.vo_import and not doc.flags.vo_outcome_confirmation:
		# only the importer and Operations' outcome confirmation change imported meetings
		changed = [f for f in ("lead", "meeting_date", "team", "vertex_id", "is_imported") if doc.has_value_changed(f)]
		if changed and not doc.is_new():
			frappe.throw(_("Imported meetings keep what the export says. Confirm outcomes from the Operations lists."))
	doc.company = (doc.company or "").strip() or None


def validate_imported_win(doc):
	if not doc.partner or not frappe.db.exists(CONTACT, doc.partner):
		frappe.throw(_("An imported win needs its company."))
	if not doc.flags.vo_import and not doc.is_new() and doc.has_value_changed("win_date"):
		frappe.throw(_("Imported wins keep what the export says."))


def is_imported(doc) -> bool:
	return bool(cint(doc.get("is_imported")))


__all__ = ["stamp_company", "find_by_points", "do_not_contact"]
