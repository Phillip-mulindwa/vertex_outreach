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
from vertex_outreach.identifiers import main_company_word, normalize_email, organization_key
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
	CANCELLED,
	MEETING_HELD,
	advance_stage,
	credited_win,
	dedupe_key,
	lock_partner,
	resolve_partner,
)
from vertex_outreach.operations import goals, metrics
from vertex_outreach.operations.scope import DAILY_REPORTER, REVIEW_ROLES, TEAM_LEAD

MANUAL, IMPORT, QUICK, BULK = "Manual", "Import", "Quick", "Bulk"
# sent with the day's report from My Work (operations.daily_report); like Import, it changes only
# by sending the report again
DAILY_REPORT = "Daily report"
# entered by hand on My Work: the single form (Manual), the companies list (Quick) or a pasted
# list (Bulk). They follow the same rules; Import wins come from daily reports.
HAND = (MANUAL, QUICK, BULK)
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
CANCELLED_LABEL = "Cancelled"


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
	if win.get("review_status") == CANCELLED:
		return CANCELLED_LABEL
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
	if win.source not in HAND:
		raise frappe.PermissionError(_("Wins from daily reports change only through a new upload."))
	if win.credited_to != frappe.session.user:
		raise frappe.PermissionError(_("You can change only your own wins."))
	if london_date(win.creation) != goals.london_today():
		raise frappe.PermissionError(
			_("A win can be changed only on the day it was entered. Ask a manager to change it.")
		)


def guard_import_wins(doc):
	"""Non-manual wins come from imports (which save without permission checks) or managers."""
	if doc.source in HAND or doc.flags.ignore_permissions or is_win_admin():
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


def claim_dedupe_key(doc):
	"""Every win, last in validate: set dedupe_key while it counts. Before a win starts counting,
	lock its partner and read the counted win again (a locking read sees what another request
	committed meanwhile); if there is one, a win entered by hand without a claim reason is
	refused ("Already recorded"), any other becomes a duplicate for review."""
	key = dedupe_key(doc)
	stored = None if doc.is_new() else doc.get_db_value("dedupe_key")
	if key and stored and not (doc.has_value_changed("partner") or doc.has_value_changed("win_type")):
		# counted already: it keeps its key, also after its record was linked to another company
		# (linking never changes what counts; company page, company_groups.link)
		key = stored
	if key and (doc.is_new() or stored != key):
		lock_partner(doc.partner)
		original = credited_win(doc.partner, doc.win_type, exclude=doc.name, for_update=True)
		if original:
			if doc.source in HAND and not (doc.claim_reason or "").strip():
				frappe.throw(_("Already recorded: {0}.").format(credit_text(original)), AlreadyCreditedError,
					title=_("Already recorded"))
			doc.duplicate_of = original.name
			doc.review_status = PENDING_REVIEW
			key = None
	doc.dedupe_key = key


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
		# picked, it needs an email or WhatsApp added before a win is saved
		"no_contact": not (row.get("email") or row.get("whatsapp")),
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
		from vertex_outreach.contacts import company_rows

		# Check Leads' name search and ranking, every lead including those without contact details
		found = company_rows(query, limit=MAX_MATCHES)
		names = [r.name for r in found.get("rows", [])]
		by_name = {r.name: r for r in frappe.get_all(CONTACT, filters={"name": ["in", names or [""]]},
			fields=LEAD_FIELDS)}
		leads = [by_name[n] for n in names if n in by_name]
		words = (organization_key(query) or "").split()
		partners = [
			p for p in partners_like(organization_key(query))
			if all(w in (organization_key(p.organization) or "") for w in words)
		]
	matches = merge_matches(leads, partners)
	return {"matches": matches, "message": None if matches else _("No company found.")}


def partners_like(key: str | None) -> list[dict]:
	"""Signed Partners whose name contains the main word of `key` (they have no stored key)."""
	if not key:
		return []
	return frappe.get_all(
		"Signed Partner",
		filters={"organization": ["like", f"%{main_company_word(key)}%"]},
		fields=["name", "organization", "email", "whatsapp"],
		limit=200,
	)


def merge_matches(leads, partners) -> list[dict]:
	"""Leads, then Signed Partners that aren't one of the leads (a signed partner with a lead's
	email or WhatsApp is that lead)."""
	matches = [_match(lead=lead) for lead in leads]
	seen = {lead.name for lead in leads}
	for partner in partners:
		lead = None
		if partner.email or partner.whatsapp:
			by_email, by_whatsapp = find_leads([partner.email], [partner.whatsapp], fields=LEAD_FIELDS)
			lead = by_email.get(partner.email) or by_whatsapp.get(partner.whatsapp)
		if lead:
			if lead.name not in seen:
				matches.append(_match(lead=lead))
				seen.add(lead.name)
			continue
		matches.append(_match(partner=partner))
	return matches[:MAX_MATCHES]


def similar_companies(company: str | None) -> list[dict]:
	"""Companies whose name is the same as `company` once case, punctuation, extra spaces and
	words like Ltd, Limited, Co and Company are ignored."""
	key = organization_key(company)
	if not key:
		return []
	leads = frappe.get_all(CONTACT, filters={"organization_key": key}, fields=LEAD_FIELDS, limit=MAX_MATCHES,
		order_by="creation")
	partners = [p for p in partners_like(key) if organization_key(p.organization) == key]
	return merge_matches(leads, partners)


@frappe.whitelist()
def check_new_company(company: str | None = None) -> dict:
	"""Add new company: the existing companies with the same name, shown first ("Is it one of
	these?")."""
	only_for(WIN_ROLES)
	return {"company": (company or "").strip(), "similar": similar_companies(company)}


def similar_to_new(values) -> list[dict]:
	"""For a new company not already known by its email or WhatsApp: companies with the same
	name. Empty once the user said it is none of them (not_similar_to the same name)."""
	if values.get("lead") or values.get("signed_partner"):
		return []
	company = (values.get("company") or "").strip()
	confirmed = values.get("not_similar_to")
	if not company or (confirmed and organization_key(confirmed) == organization_key(company)):
		return []
	email = clean_email(values.get("email"))
	_stored, whatsapp = clean_number(values.get("whatsapp"), values.get("country"))
	by_email, by_whatsapp = find_leads([email], [whatsapp])
	if by_email.get(email) or by_whatsapp.get(whatsapp):
		return []  # it is that company: no new one is added
	partners_email, partners_whatsapp = find_partner_records([email], [whatsapp])
	if partners_email.get(email) or partners_whatsapp.get(whatsapp):
		return []
	return similar_companies(company)


def add_contact_details(doctype: str, name: str, company: str, values) -> tuple[str | None, str | None]:
	"""A picked company without an email or WhatsApp gets the ones typed in the dialog, unless
	they already belong to another company."""
	email = clean_email(values.get("email"))
	_stored, whatsapp = clean_number(values.get("whatsapp"), values.get("country"))
	if not email and not whatsapp:
		frappe.throw(
			_("{0} has no email or WhatsApp number yet. Add one before saving.").format(escape_html(company)),
			title=_("Contact details needed"),
		)
	by_email, by_whatsapp = find_leads([email], [whatsapp])
	other = by_email.get(email) or by_whatsapp.get(whatsapp)
	if other and not (doctype == CONTACT and other.name == name):
		frappe.throw(
			_("{0} already belongs to {1}. Pick that company instead.").format(
				escape_html(email if by_email.get(email) else whatsapp),
				escape_html(other.organization or other.name),
			),
			title=_("Contact details in use"),
		)
	doc = frappe.get_doc(doctype, name)
	if email:
		doc.email = email
	if whatsapp:
		doc.whatsapp = whatsapp
	doc.save(ignore_permissions=True)
	return email, whatsapp


def resolve_company(values, win_date) -> tuple[str, str]:
	"""(Outreach Lead, company) for a picked lead, a picked Signed Partner, or a new company. A
	new company is matched by email or WhatsApp first, so it is never added twice."""
	if values.get("lead"):
		lead = frappe.db.get_value(CONTACT, values["lead"], ["name", "organization", "email", "whatsapp"],
			as_dict=True)
		if not lead:
			frappe.throw(_("That company is no longer in the system. Search again."))
		company = lead.organization or values.get("company") or lead.name
		if not (lead.email or lead.whatsapp):
			add_contact_details(CONTACT, lead.name, company, values)
		return lead.name, company
	if values.get("signed_partner"):
		partner = frappe.db.get_value(
			"Signed Partner", values["signed_partner"], ["name", "organization", "email", "whatsapp"], as_dict=True
		)
		if not partner:
			frappe.throw(_("That signed partner is no longer in the system. Search again."))
		email, whatsapp, company = partner.email, partner.whatsapp, partner.organization
		if not (email or whatsapp):
			email, whatsapp = add_contact_details("Signed Partner", partner.name, company, values)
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
	manager may send again with portal_override_reason), {"similar": [...]} for a new company named
	like existing ones (send again with not_similar_to set to that name once the user says it is
	none of them), or {"error"}. A picked company without contact details needs email or whatsapp
	in `values`; they are saved on that company."""
	only_for(WIN_ROLES)
	return save_win(win_type, values, source=MANUAL)


def save_win(win_type: str, values, source: str = MANUAL) -> dict:
	"""record_win for every hand-entry path (the single form, My Work's companies list and pasted
	list): the same checks and answers, saved with `source`."""
	if win_type not in WIN_TYPES:
		frappe.throw(_("Unknown win type {0}").format(escape_html(win_type)))
	if source not in HAND:
		frappe.throw(_("Unknown source {0}").format(escape_html(source)))
	values = frappe._dict(frappe.parse_json(values) if isinstance(values, str) else values)
	claim_reason = (values.claim_reason or "").strip()
	override = (values.portal_override_reason or "").strip()
	frappe.clear_messages()
	lead = company = None
	frappe.db.savepoint(SAVEPOINT)
	try:
		win_date = getdate(values.win_date or goals.london_today())
		check_date(win_date, is_win_admin())
		if similar := similar_to_new(values):
			frappe.db.rollback(save_point=SAVEPOINT)
			return {"similar": similar, "company": (values.company or "").strip()}
		lead, company = resolve_company(values, win_date)
		original = credited_win(lead, win_type)
		if original and not claim_reason:
			frappe.db.rollback(save_point=SAVEPOINT)
			return already_answer(original, lead, company)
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
				"source": source,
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
	except AlreadyCreditedError as e:
		# saved by another request a moment ago (a double click, two tabs): nothing is added
		frappe.db.rollback(save_point=SAVEPOINT)
		frappe.clear_messages()
		original = lead and credited_win(lead, win_type, for_update=True)
		if original and not claim_reason:
			return already_answer(original, lead, company)
		return {"error": error_text(e)}
	except frappe.ValidationError as e:
		frappe.db.rollback(save_point=SAVEPOINT)
		error = error_text(e)
		frappe.clear_messages()
		return {"error": error}
	status = win_status(doc)
	if status == COUNTED:
		advance_stage(lead, STAGE_SLA if win_type == SLA_SIGNED else PORTAL_ACTIVE)
	return {"name": doc.name, "status": status, "company": company, "lead": lead}


def already_answer(original, lead: str, company: str) -> dict:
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
	if win.get("review_status") == CANCELLED:  # kept as cancelled: never undone or deleted here
		return False
	if is_win_admin():
		return win.source in HAND
	return (
		win.source in HAND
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
				"detail": _("Entered by hand") if w.source in HAND else _("Daily report"),
				"status": win_status(w),
				"can_change": can_change(w),
				"note": w.note,
				"evidence": w.evidence,
				"creation": str(w.creation),
			}
		)
	entries.sort(key=lambda e: (e["date"], e["creation"]), reverse=True)
	return entries


# Cancelling a win (Partner wins page)
# ------------------------------------
# Operations Director, Outreach Manager and System Manager can cancel any counted SLA or portal
# win, whatever its date or how it was entered, with a reason. It stops counting at once and stays
# on the record as Cancelled, with who, when and why; it is never deleted, and sending the report
# or the file again never brings it back.


def counted_portal_after(win) -> list:
	"""The counted portal win for the same partner, when `win` is its counted SLA."""
	if win.win_type != SLA_SIGNED or not win.partner:
		return []
	portal = credited_win(win.partner, PORTAL_GIVEN)
	return [portal] if portal else []


def _check_cancellable(win):
	if win_status(win) != COUNTED or win.duplicate_of:
		frappe.throw(_("Only a counted win can be cancelled ({0} is {1}).").format(
			win.company or win.name, _(win_status(win)).lower()), title=_("Not counted"))


@frappe.whitelist()
def cancel_info(name: str) -> dict:
	"""What cancelling this win would do: a counted portal win after an SLA is offered too."""
	only_for(REVIEW_ROLES)
	win = frappe.get_doc(PARTNER_WIN, name)
	_check_cancellable(win)
	names = full_names([p.credited_to for p in counted_portal_after(win)])
	return {
		"name": win.name,
		"company": win.company or "",
		"what": _(win.win_type),
		"portal": [
			{"id": p.name, "date": str(p.win_date), "by": names.get(p.credited_to, p.credited_to)}
			for p in counted_portal_after(win)
		],
	}


def _cancel(win, reason: str) -> None:
	win.update({
		"review_status": CANCELLED,
		"cancelled_by": frappe.session.user,
		"cancelled_on": frappe.utils.now_datetime(),
		"cancel_reason": reason,
	})
	win.flags.ignore_permissions = True
	win.save(ignore_permissions=True, ignore_version=False)  # kept in the history (a Version)


def _step_back_stage(partner: str | None):
	"""The partner's stage follows what still counts: no SLA, back to Meeting held; no portal,
	back to SLA signed."""
	if not partner:
		return
	stage = frappe.db.get_value(CONTACT, partner, "partner_stage")
	if stage == PORTAL_ACTIVE and not credited_win(partner, PORTAL_GIVEN):
		stage = STAGE_SLA
		frappe.db.set_value(CONTACT, partner, "partner_stage", stage, update_modified=False)
	if stage == STAGE_SLA and not credited_win(partner, SLA_SIGNED):
		frappe.db.set_value(CONTACT, partner, "partner_stage", MEETING_HELD, update_modified=False)


@frappe.whitelist(methods=["POST"])
def cancel_win(name: str, reason: str | None = None, also_portal: int | str = 0) -> dict:
	"""Cancel a counted win (managers only) with a required reason. also_portal: cancel the
	counted portal win that came after this SLA too (it is otherwise left counting)."""
	only_for(REVIEW_ROLES)
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Say why this win is cancelled."), title=_("Reason needed"))
	win = frappe.get_doc(PARTNER_WIN, name)
	_check_cancellable(win)
	portal = counted_portal_after(win) if frappe.utils.cint(also_portal) else []
	_cancel(win, reason)
	for p in portal:
		_cancel(frappe.get_doc(PARTNER_WIN, p.name), reason)
	_step_back_stage(win.partner)
	close_win_requests([win.name, *[p.name for p in portal]], reason)
	metrics.clear_cache()
	frappe.publish_realtime("vo_operations_refresh", {"partner_win": win.name})
	what = f"{win.company or win.name}, {_(win.win_type)}"
	return {
		"names": [win.name, *[p.name for p in portal]],
		"message": _("Cancelled: {0} and its portal win. They no longer count.").format(what) if portal
		else _("Cancelled: {0}. It no longer counts.").format(what),
	}


def close_win_requests(names: list[str], reason: str):
	"""Open "Ask Operations to correct it" requests about these wins are answered."""
	for req in frappe.get_all("Report Correction", filters={"partner_win": ["in", names], "status": "Requested"},
		pluck="name"):
		frappe.db.set_value("Report Correction", req, {"status": "Corrected", "corrected_by": frappe.session.user,
			"corrected_on": frappe.utils.now_datetime(), "reason": reason})


@frappe.whitelist(methods=["POST"])
def ask_to_correct_win(name: str, details: str | None = None) -> dict:
	"""From Recently added: a win past its undo window goes to Operations' Needs attention."""
	from vertex_outreach.operations.quick import my_team, roles

	only_for(roles())
	details = (details or "").strip()
	if not details:
		frappe.throw(_("Say what's wrong with it."), title=_("What's wrong?"))
	win = frappe.get_doc(PARTNER_WIN, name)
	user = frappe.session.user
	team = win.team or my_team(user)
	if win.credited_to != user and team != my_team(user):
		raise frappe.PermissionError(_("You can ask about your own team's wins only."))
	open_ = frappe.db.get_value("Report Correction", {"partner_win": name, "status": "Requested"}, "name")
	if open_:
		doc = frappe.get_doc("Report Correction", open_)
		doc.request = f"{doc.request}\n{details}"
		doc.save(ignore_permissions=True, ignore_version=False)
	else:
		doc = frappe.get_doc({"doctype": "Report Correction", "team": team, "report_date": win.win_date,
			"status": "Requested", "requested_by": user, "request": details, "partner_win": name}).insert(
			ignore_permissions=True)
	metrics.clear_cache()
	return {"name": doc.name, "message": _("Sent to Operations. They'll look at it and correct it.")}
