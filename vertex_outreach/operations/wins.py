# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""SLA signed and portal access given, entered by hand ("Record SLA signed" / "Record portal given").

A manual win is a Partner Win with source Manual, credited to whoever records it. It shares
everything with wins from daily report imports: the company is matched by the same email and
WhatsApp rules (distribute.resolve_partner), and the same organisation-wide rule credits a company
once per win type (distribute.credited_win), whichever came first. A later claim goes to the
duplicate review list only when its author gives a reason.

The rules live in validate_manual, called by the Partner Win controller, so the dialogs, the form
and the API all obey them:
- the date is not in the future; staff may backdate up to 7 days, managers any amount
- portal access needs a counted SLA for the company; a manager may override, with a reason that
  is kept with who allowed it
- staff may change or delete their own manual wins on the day they entered them; managers anytime
"""

from datetime import date, timedelta
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import escape_html, get_system_timezone, getdate

from vertex_outreach.contacts import CONTACT, LEAD_FIELDS, find_leads, find_partner_records, full_names
from vertex_outreach.identifiers import normalize_email
from vertex_outreach.meetings import DONE, MEETING_LOG, clean_email, clean_number, error_text, only_for
from vertex_outreach.operations.distribute import (
	PARTNER_WIN,
	PENDING_REVIEW,
	PORTAL_ACTIVE,
	PORTAL_GIVEN,
	REJECTED,
	SLA_SIGNED,
	STAGE_SLA,
	SUPERSEDED,
	advance_stage,
	credited_win,
	resolve_partner,
)
from vertex_outreach.operations import goals
from vertex_outreach.operations.scope import DAILY_REPORTER, REVIEW_ROLES, TEAM_LEAD

MANUAL, IMPORT = "Manual", "Import"
WIN_TYPES = (SLA_SIGNED, PORTAL_GIVEN)
WIN_ROLES = (DAILY_REPORTER, TEAM_LEAD, *REVIEW_ROLES)
MAX_BACKDATE_DAYS = 7
LEAD_SOURCE = "Manual win"
SAVEPOINT = "record_win"
RECENT_DAYS = 14
MIN_SEARCH = 3
MAX_MATCHES = 10
EDITABLE = ("win_date", "evidence", "note")
LOCKED = ("partner", "company", "win_type", "credited_to", "duplicate_of", "review_status", "source")
LONDON = ZoneInfo("Europe/London")

COUNTED, UNDER_REVIEW, REJECTED_LABEL, REPLACED, REMOVED = (
	"Counted",
	"Duplicate under review",
	"Rejected",
	"Replaced by another claim",
	"Removed from report",
)


class AlreadyCreditedError(frappe.ValidationError):
	pass


class NoSlaError(frappe.ValidationError):
	pass


def is_win_admin(user: str | None = None) -> bool:
	user = user or frappe.session.user
	return user == "Administrator" or not set(REVIEW_ROLES).isdisjoint(frappe.get_roles(user))


def london_date(value) -> date:
	"""The UK date of a stored (system time zone) datetime."""
	value = frappe.utils.get_datetime(value)
	return value.replace(tzinfo=ZoneInfo(get_system_timezone())).astimezone(LONDON).date()


def win_status(win) -> str:
	if win.get("removed_from_source"):
		return REMOVED
	if win.get("review_status") == PENDING_REVIEW:
		return UNDER_REVIEW
	if win.get("review_status") == REJECTED:
		return REJECTED_LABEL
	if win.get("review_status") == SUPERSEDED:
		return REPLACED
	return COUNTED


def credit_text(win) -> str:
	"""'Already credited to Amina Okello on 24/11/2026'."""
	name = full_names([win.credited_to]).get(win.credited_to, win.credited_to)
	return _("Already credited to {0} on {1}").format(name, getdate(win.win_date).strftime("%d/%m/%Y"))


# The rules (Partner Win controller)
# ----------------------------------


def check_date(win_date, admin: bool):
	win_date = getdate(win_date)
	today = goals.london_today()
	if win_date > today:
		frappe.throw(_("The date can't be in the future."), title=_("Date in the future"))
	if not admin and win_date < today - timedelta(days=MAX_BACKDATE_DAYS):
		frappe.throw(
			_("You can record a win up to {0} days back. Ask a manager to record an older one.").format(
				MAX_BACKDATE_DAYS
			),
			title=_("Too far back"),
		)


def check_can_change(doc, before=None):
	"""Staff: only their own manual wins, only on the day they entered them."""
	if is_win_admin():
		return
	win = before or doc
	if win.source != MANUAL:
		raise frappe.PermissionError(_("Wins from daily reports change only through a new upload."))
	if win.credited_to != frappe.session.user:
		raise frappe.PermissionError(_("You can change only your own wins."))
	if london_date(win.creation) != goals.london_today():
		raise frappe.PermissionError(
			_("A win can be changed only on the day it was entered. Ask a manager to change it.")
		)


def guard_import_wins(doc):
	"""Non-manual wins come from imports (which save without permission checks) or managers."""
	if doc.source == MANUAL or doc.flags.ignore_permissions or is_win_admin():
		return
	raise frappe.PermissionError(_("Record wins with Record SLA signed or Record portal given."))


def validate_manual(doc):
	user = frappe.session.user
	admin = is_win_admin(user)
	before = None if doc.is_new() else doc.get_doc_before_save()
	if doc.is_new():
		doc.credited_to = doc.credited_to or user
		if not admin and doc.credited_to != user:
			raise frappe.PermissionError(_("You can record wins only for yourself."))
	else:
		check_can_change(doc, before)
		if not admin and (changed := [f for f in LOCKED if doc.has_value_changed(f)]):
			raise frappe.PermissionError(
				_("You can change only the date, evidence and note of a win ({0} changed).").format(", ".join(changed))
			)
	if doc.is_new() or doc.has_value_changed("win_date"):
		check_date(doc.win_date, admin)

	if (doc.is_new() or doc.has_value_changed("partner") or doc.has_value_changed("win_type")) and not doc.duplicate_of:
		original = credited_win(doc.partner, doc.win_type, exclude=None if doc.is_new() else doc.name)
		if original:
			if not (doc.claim_reason or "").strip():
				frappe.throw(
					_("{0} for {1}: {2}.").format(_(doc.win_type), escape_html(doc.company or doc.partner),
						credit_text(original)),
					AlreadyCreditedError,
					title=_("Already credited"),
				)
			doc.duplicate_of = original.name
			doc.review_status = PENDING_REVIEW

	if doc.is_new() and doc.win_type == PORTAL_GIVEN and not doc.duplicate_of:
		check_portal(doc, admin)


def check_portal(doc, admin: bool):
	"""Portal access needs a counted SLA first, unless a manager overrides with a reason."""
	if credited_win(doc.partner, SLA_SIGNED):
		doc.portal_override_reason = None
		return
	reason = (doc.portal_override_reason or "").strip()
	if not reason:
		frappe.throw(
			_("{0} has no counted SLA yet. Record the SLA first; portal access comes after it.").format(
				escape_html(doc.company or doc.partner)
			),
			NoSlaError,
			title=_("No SLA yet"),
		)
	if not admin:
		raise frappe.PermissionError(_("Only a manager can give portal access without an SLA."))
	doc.portal_override_reason = reason
	doc.portal_override_by = frappe.session.user


# Finding the company
# -------------------


def _credits(lead: str) -> dict:
	out = {}
	for win_type in WIN_TYPES:
		win = credited_win(lead, win_type)
		out[win_type] = (
			{"name": win.name, "credited_to": win.credited_to, "win_date": str(win.win_date), "text": credit_text(win)}
			if win
			else None
		)
	return out


def _match(lead=None, partner=None) -> dict:
	row = lead or partner
	return {
		"lead": lead.name if lead else None,
		"signed_partner": partner.name if partner and not lead else None,
		"organization": row.get("organization") or "",
		"email": row.get("email") or "",
		"whatsapp": row.get("whatsapp") or "",
		"credits": _credits(lead.name) if lead else {SLA_SIGNED: None, PORTAL_GIVEN: None},
	}


@frappe.whitelist()
def search_company(query: str | None = None) -> dict:
	"""Companies by exact email or WhatsApp (normalised, as everywhere else), or by name, across
	Outreach Leads and Signed Partners; each with who already has the SLA and the portal."""
	only_for(WIN_ROLES)
	query = (query or "").strip()
	if len(query) < MIN_SEARCH:
		return {"matches": [], "message": _("Type at least {0} characters.").format(MIN_SEARCH)}
	leads, partners = [], []
	digits = sum(c.isdigit() for c in query)
	if "@" in query:
		email = normalize_email(query)
		if not email:
			return {"matches": [], "message": _("{0} is not a valid email address.").format(escape_html(query))}
		leads = list(find_leads([email], [], fields=LEAD_FIELDS)[0].values())
		partners = list(find_partner_records([email], [])[0].values())
	elif digits >= 7 and digits >= len(query.replace(" ", "")) - 3:
		try:
			_stored, whatsapp = clean_number(query)
		except frappe.ValidationError as e:
			frappe.clear_messages()
			return {"matches": [], "message": error_text(e)}
		if not whatsapp:
			return {"matches": [], "message": _("Type the number with its country code, like +256...")}
		leads = list(find_leads([], [whatsapp], fields=LEAD_FIELDS)[1].values())
		partners = list(find_partner_records([], [whatsapp])[1].values())
	else:
		from vertex_outreach.contacts import search_companies

		# Check Leads' name search (same ranking); its matches carry identifiers, not lead names
		found = search_companies(query, limit=MAX_MATCHES).get("matches", [])
		by_email, by_whatsapp = find_leads([m["email"] for m in found], [m["whatsapp"] for m in found],
			fields=LEAD_FIELDS)
		leads = []
		for m in found:
			lead = by_email.get(m["email"]) or by_whatsapp.get(m["whatsapp"])
			if lead and lead not in leads:
				leads.append(lead)
		partners = frappe.get_all(
			"Signed Partner",
			filters={"organization": ["like", f"%{query}%"]},
			fields=["name", "organization", "email", "whatsapp"],
			limit=MAX_MATCHES,
		)
	matches = [_match(lead=lead) for lead in leads]
	seen = {lead.name for lead in leads}
	for partner in partners:
		# a signed partner who is also a lead is that lead
		by_email, by_whatsapp = find_leads([partner.email], [partner.whatsapp], fields=LEAD_FIELDS)
		lead = by_email.get(partner.email) or by_whatsapp.get(partner.whatsapp)
		if lead:
			if lead.name not in seen:
				matches.append(_match(lead=lead))
				seen.add(lead.name)
			continue
		matches.append(_match(partner=partner))
	return {"matches": matches[:MAX_MATCHES], "message": None if matches else _("No company found.")}


def resolve_company(values, win_date) -> tuple[str, str]:
	"""(Outreach Lead, company) for a picked lead, a picked Signed Partner, or a new company. A
	new company is matched by email or WhatsApp first, so it is never added twice."""
	if values.get("lead"):
		org = frappe.db.get_value(CONTACT, values["lead"], "organization")
		if org is None and not frappe.db.exists(CONTACT, values["lead"]):
			frappe.throw(_("That company is no longer in the system. Search again."))
		return values["lead"], org or values.get("company") or values["lead"]
	if values.get("signed_partner"):
		partner = frappe.db.get_value(
			"Signed Partner", values["signed_partner"], ["organization", "email", "whatsapp"], as_dict=True
		)
		if not partner:
			frappe.throw(_("That signed partner is no longer in the system. Search again."))
		email, whatsapp, company = partner.email, partner.whatsapp, partner.organization
	else:
		company = (values.get("company") or "").strip()
		email = clean_email(values.get("email"))
		_stored, whatsapp = clean_number(values.get("whatsapp"), values.get("country"))
		if not email and not whatsapp:
			frappe.throw(
				_("A new company needs its email or WhatsApp number (with the country code), so it is never added twice."),
				title=_("Email or WhatsApp needed"),
			)
	row = frappe._dict(email=email, whatsapp=whatsapp, company=company, staff=frappe.session.user,
		date=getdate(win_date), warnings=[])
	return resolve_partner(row, source=LEAD_SOURCE)


# The dialogs' API
# ----------------


@frappe.whitelist(methods=["POST"])
def record_win(win_type: str, values) -> dict:
	"""Save a manual win credited to the current user. Without saving anything, returns
	{"already": ...} when the company is already credited (send again with claim_reason to put
	the claim up for review), {"needs_sla": ...} for portal access without a counted SLA (a
	manager may send again with portal_override_reason), or {"error"}."""
	only_for(WIN_ROLES)
	if win_type not in WIN_TYPES:
		frappe.throw(_("Unknown win type {0}").format(escape_html(win_type)))
	values = frappe._dict(frappe.parse_json(values))
	claim_reason = (values.claim_reason or "").strip()
	override = (values.portal_override_reason or "").strip()
	frappe.clear_messages()
	frappe.db.savepoint(SAVEPOINT)
	try:
		win_date = getdate(values.win_date or goals.london_today())
		check_date(win_date, is_win_admin())
		lead, company = resolve_company(values, win_date)
		original = credited_win(lead, win_type)
		if original and not claim_reason:
			frappe.db.rollback(save_point=SAVEPOINT)
			return {
				"already": {
					"name": original.name,
					"credited_to": original.credited_to,
					"win_date": str(original.win_date),
					"text": credit_text(original),
					"mine": original.credited_to == frappe.session.user,
				},
				"lead": lead,
				"company": company,
			}
		if win_type == PORTAL_GIVEN and not original and not override and not credited_win(lead, SLA_SIGNED):
			frappe.db.rollback(save_point=SAVEPOINT)
			return {
				"needs_sla": True,
				"can_override": is_win_admin(),
				"message": _("{0} has no counted SLA yet. Record the SLA first; portal access comes after it.").format(
					company
				),
				"lead": lead,
				"company": company,
			}
		doc = frappe.get_doc(
			{
				"doctype": PARTNER_WIN,
				"source": MANUAL,
				"partner": lead,
				"company": company,
				"win_type": win_type,
				"win_date": win_date,
				"credited_to": frappe.session.user,
				"evidence": values.evidence or None,
				"note": (values.note or "").strip() or None,
				"claim_reason": claim_reason or None,
				"portal_override_reason": override or None,
			}
		)
		doc.insert()
	except frappe.ValidationError as e:
		frappe.db.rollback(save_point=SAVEPOINT)
		error = error_text(e)
		frappe.clear_messages()
		return {"error": error}
	status = win_status(doc)
	if status == COUNTED:
		advance_stage(lead, STAGE_SLA if win_type == SLA_SIGNED else PORTAL_ACTIVE)
	return {"name": doc.name, "status": status, "company": company, "lead": lead}


@frappe.whitelist(methods=["POST"])
def update_manual_win(name: str, values) -> dict:
	"""Change a manual win's date, evidence or note (kept in its version history)."""
	values = frappe.parse_json(values)
	doc = frappe.get_doc(PARTNER_WIN, name)
	doc.update({f: values[f] for f in EDITABLE if f in values})
	doc.save(ignore_version=False)
	return {"name": doc.name, "status": win_status(doc)}


@frappe.whitelist(methods=["POST"])
def delete_manual_win(name: str) -> dict:
	frappe.delete_doc(PARTNER_WIN, name)
	return {"deleted": name}


# My recent entries
# -----------------


def can_change(win) -> bool:
	if is_win_admin():
		return win.source == MANUAL
	return (
		win.source == MANUAL
		and win.credited_to == frappe.session.user
		and london_date(win.creation) == goals.london_today()
	)


def recent_entries(user: str, days: int = RECENT_DAYS) -> list[dict]:
	"""`user`'s meetings and wins of the last `days` days (today included), newest first."""
	since = goals.london_today() - timedelta(days=days - 1)
	entries = []
	for m in frappe.get_all(
		MEETING_LOG,
		filters={"staff": user, "meeting_date": [">=", since]},
		fields=["name", "company", "meeting_date", "status", "meeting_type", "removed_from_source", "creation"],
	):
		if m.removed_from_source:
			status = REMOVED
		elif m.status == DONE:
			status = COUNTED
		else:
			status = _("Not held ({0})").format(_(m.status or ""))
		entries.append(
			{
				"kind": _("Meeting"),
				"doctype": MEETING_LOG,
				"name": m.name,
				"company": m.company,
				"date": str(m.meeting_date),
				"detail": _(m.meeting_type or ""),
				"status": status,
				"creation": str(m.creation),
			}
		)
	for w in frappe.get_all(
		PARTNER_WIN,
		filters={"credited_to": user, "win_date": [">=", since]},
		fields=["name", "company", "win_date", "win_type", "review_status", "removed_from_source", "source",
			"credited_to", "creation", "evidence", "note"],
	):
		entries.append(
			{
				"kind": _(w.win_type),
				"doctype": PARTNER_WIN,
				"name": w.name,
				"company": w.company,
				"date": str(w.win_date),
				"detail": _("Entered by hand") if w.source == MANUAL else _("Daily report"),
				"status": win_status(w),
				"can_change": can_change(w),
				"note": w.note,
				"evidence": w.evidence,
				"creation": str(w.creation),
			}
		)
	entries.sort(key=lambda e: (e["date"], e["creation"]), reverse=True)
	return entries
