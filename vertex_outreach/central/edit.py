# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Edit company (E1): one pre-filled dialog for the owning team and Operations, saved by one whitelisted
method. Name, country, contacts (add / remove), status, SLA status / ref / date, portal, MCL No. and a note.

Statuses never move back here (P2): a team is refused with a plain message; Operations can correct one
backwards only with a reason, and that is written down. Every change is one Company Event "Edited"
(old -> new for each field), and the company is worked out again, which closes the items the edit answers."""

from __future__ import annotations

import frappe
from frappe import _

from vertex_outreach import company_groups
from vertex_outreach.central.constants import CONTACT, STATUS_PATH

FIELDS = ("organization", "country", "company_status", "sla_status", "sla_ref", "sla_first_sent", "portal_status",
	"mcl_no")
LABELS = {
	"organization": "Name",
	"country": "Country",
	"company_status": "Status",
	"sla_status": "SLA",
	"sla_ref": "SLA ref",
	"sla_first_sent": "SLA sent on",
	"portal_status": "Portal",
	"mcl_no": "MCL No.",
}
# how far along each value is; a lower one is a move back (values not listed are side values)
SLA_ORDER = ("", "Not started", "Sent", "Signed")
PORTAL_ORDER = ("", "Not invited", "Invitation sent", "Account activated")


def _options(field: str) -> list[str]:
	return [o for o in (frappe.get_meta(CONTACT).get_field(field).options or "").split("\n")]


def _back(field: str, old, new) -> bool:
	"""True when `new` is a move back from `old` for a status field."""
	order = {"company_status": STATUS_PATH, "sla_status": SLA_ORDER, "portal_status": PORTAL_ORDER}.get(field)
	if not order or old == new:
		return False
	old, new = old or "", new or ""
	if field == "sla_status" and old == "Signed":
		return True  # a signed SLA never becomes anything else here
	if field == "portal_status" and old == "Account activated":
		return True
	if old in order and new in order:
		return order.index(new) < order.index(old)
	return False


def _contacts(main: str) -> list[str]:
	"""The company's emails and numbers (main fields first, then its contact points), one per line."""
	head = frappe.db.get_value(CONTACT, main, ["email", "whatsapp"], as_dict=True)
	out = [v for v in (head.email, head.whatsapp) if v]
	for p in frappe.get_all("Company Contact Point", filters={"parenttype": CONTACT, "parent": main,
		"contact_type": ["in", ["Email", "Phone"]]}, fields=["value", "normalized"], order_by="idx asc"):
		v = (p.normalized or p.value or "").strip()
		if v and v not in out:
			out.append(v)
	return out


@frappe.whitelist()
def get_edit(lead: str) -> dict:
	from vertex_outreach.central.journey import _check_can_work
	from vertex_outreach.central.owner import is_manager

	main = company_groups.main_of(lead) or lead
	_check_can_work(main)
	head = frappe.db.get_value(CONTACT, main, list(FIELDS), as_dict=True)
	return {"id": main, "values": {k: (str(v) if v is not None else "") for k, v in head.items()},
		"contacts": "\n".join(_contacts(main)), "manager": is_manager(),
		"options": {f: _options(f) for f in ("company_status", "sla_status", "portal_status")}}


def _clean_contact(text: str, region: str | None):
	from vertex_outreach.identifiers import normalize_email, normalize_phone

	text = (text or "").strip()
	if "@" in text:
		email = normalize_email(text)
		if not email:
			frappe.throw(_("\"{0}\" doesn't look like an email.").format(text))
		return "Email", email
	phone = normalize_phone(text, region)
	if not phone.e164:
		frappe.throw(_("\"{0}\" doesn't look like a phone number. Type it with its country code, like +256 772 123456.")
			.format(text))
	return "Phone", phone.e164


@frappe.whitelist(methods=["POST"])
def save_edit(lead: str, values: str | dict, contacts: str | None = None, note: str | None = None,
	reason: str | None = None) -> dict:
	"""Save the dialog. Returns {"message", "changed": [labels]}."""
	from vertex_outreach.central.journey import _check_can_work
	from vertex_outreach.central.owner import is_manager, log_event
	from vertex_outreach.central.recompute import recompute_company

	main = company_groups.main_of(lead) or lead
	_check_can_work(main)
	values = frappe.parse_json(values) if isinstance(values, str) else (values or {})
	doc = frappe.get_doc(CONTACT, main)
	reason = (reason or "").strip()
	changes, backwards = [], []
	for field in FIELDS:
		if field not in values:
			continue
		new = values.get(field)
		new = (new.strip() if isinstance(new, str) else new) or None
		old = doc.get(field)
		if str(old or "") == str(new or ""):
			continue
		if field == "organization" and not new:
			frappe.throw(_("The company needs a name."))
		if field in ("company_status", "sla_status", "portal_status") and new and new not in _options(field):
			frappe.throw(_("Pick one of the listed values for {0}.").format(_(LABELS[field])))
		if field == "country" and new and not frappe.db.exists("Country", new):
			frappe.throw(_("Pick a country from the list."))
		if _back(field, old, new):
			backwards.append(field)
		changes.append((field, old, new))
	if backwards:
		names = ", ".join(_(LABELS[f]) for f in backwards)
		if not is_manager():
			frappe.throw(_("{0} can't move back. If it is really wrong, ask Operations to correct it.").format(names),
				title=_("Can't move back"))
		if not reason:
			frappe.throw(_("Say why {0} moves back. It is written on the company's history.").format(names),
				title=_("Reason needed"))

	# contacts: what was listed and is gone is removed, what is new is added (never another company's)
	added, removed = [], []
	if contacts is not None:
		region = None
		if doc.country:
			region = frappe.db.get_value("Country", doc.country, "code")
			region = region.upper() if region else None
		wanted = []
		for line in (contacts or "").replace(",", "\n").splitlines():
			if line.strip():
				kind, value = _clean_contact(line, region)
				if (kind, value) not in wanted:
					wanted.append((kind, value))
		have = _contacts(main)
		keep = {v for _k, v in wanted}
		for value in have:
			if value not in keep:
				removed.append(value)
		for kind, value in wanted:
			if value in have:
				continue
			from vertex_outreach.matcher import match

			found = match(email=value if kind == "Email" else None, phone=value if kind == "Phone" else None)
			from vertex_outreach.matcher import DOMAIN

			# the same email or number elsewhere is another company's (a shared domain is only a hint)
			if found.get("main") and found["main"] != main and found.get("certain") and found.get("by") != DOMAIN:
				frappe.throw(_("{0} is already on another company. Merge the two instead (ask Operations).").format(value))
			added.append((kind, value))
		for value in removed:
			if doc.email == value:
				doc.email = None
			elif doc.whatsapp == value:
				doc.whatsapp = None
			doc.contact_points = [p for p in doc.contact_points if (p.normalized or p.value) != value]
		for kind, value in added:
			if kind == "Email" and not doc.email:
				doc.email = value
			elif kind == "Phone" and not doc.whatsapp:
				doc.whatsapp = value
			else:
				doc.append("contact_points", {"contact_type": kind, "value": value, "normalized": value,
					"source": "Edited"})
	if not changes and not added and not removed and not (note or "").strip():
		return {"message": _("Nothing changed."), "changed": []}
	for field, _old, new in changes:
		doc.set(field, new)
	doc.flags.ignore_permissions = True
	doc.save()

	lines = [_("{0}: {1} → {2}").format(_(LABELS[f]), old or "—", new or "—") for f, old, new in changes]
	lines += [_("Contact added: {0}").format(v) for _k, v in added]
	lines += [_("Contact removed: {0}").format(v) for v in removed]
	if lines:
		log_event(main, "Edited", "\n".join(lines), reason if backwards else (note or "").strip())
	if backwards:
		log_event(main, "Corrected backwards", ", ".join(_(LABELS[f]) for f in backwards), reason)
	if (note or "").strip():
		log_event(main, "Note", (note or "").strip())
	recompute_company(main)
	changed = [_(LABELS[f]) for f, _o, _n in changes] + ([_("Contacts")] if added or removed else [])
	return {"message": _("Saved: {0}.").format(", ".join(changed)) if changed else _("Note added."),
		"changed": changed}
