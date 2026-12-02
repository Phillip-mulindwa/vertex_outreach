# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Turning one checked daily-report row into records, idempotently by its row key:

- a Meeting Log (inserted, or updated when the key was imported before)
- a Partner Win per SLA signed / portal access given, credited once per partner and win type
  across the whole organisation; later claims are kept as duplicates for review
- a ToDo for the next action, updated rather than added again
- the partner's stage, which only ever moves forward
"""

from datetime import datetime

import frappe
from frappe import _
from frappe.utils import escape_html, getdate

from vertex_outreach import company_groups
from vertex_outreach.contacts import CONTACT, CONTACTED, country_name, find_partner_records
from vertex_outreach.identifiers import normalize_phone
from vertex_outreach.meetings import (
	DONE,
	MEETING_LOG,
	OUTCOME_ALIASES,
	SIGNED_OUTCOME,
	SLOT_RE,
	_key,
	match_lead,
	parse_time_slot,
	time_slots,
)
from vertex_outreach.operations import normalize as N

PARTNER_WIN = "Partner Win"
SLA_SIGNED, PORTAL_GIVEN = "SLA signed", "Portal access given"
PENDING_REVIEW, APPROVED, REJECTED, SUPERSEDED = "Pending review", "Approved", "Rejected", "Superseded"
# cancelled by Operations on the Partner wins page: kept, never counted
CANCELLED = "Cancelled"
NOT_COUNTED = (REJECTED, SUPERSEDED, CANCELLED)
LEAD_SOURCE = "Daily report"

PROSPECT, MEETING_HELD, STAGE_SLA, PORTAL_ACTIVE = "Prospect", "Meeting held", "SLA signed", "Portal active"
STAGES = ("", PROSPECT, MEETING_HELD, STAGE_SLA, PORTAL_ACTIVE)

# Daily report status -> Meeting Log status (the Meeting Log has always called a held meeting Done)
MEETING_LOG_STATUS = {
	N.HELD: DONE,
	N.NO_SHOW: "No-show",
	N.RESCHEDULED: "Rescheduled",
	N.CANCELLED: "Cancelled",
}


def distribute(row, report_import) -> dict:
	"""Create or update the records for `row`. Returns their names and whether they existed."""
	lead, company = resolve_partner(row)
	history_warnings(row, lead, company)
	meeting, updated = upsert_meeting_log(row, lead, company)
	result = {"partner": lead, "company": company, "meeting_log": meeting.name, "updated": updated}
	result["sla_win"] = upsert_win(row, lead, company, SLA_SIGNED, row.sla_signed)
	result["portal_win"] = upsert_win(row, lead, company, PORTAL_GIVEN, row.portal_given)
	result["todo"] = upsert_todo(row, lead, company, report_import)

	stage = PROSPECT
	if row.status == N.HELD:
		stage = MEETING_HELD
	if row.sla_signed:
		stage = STAGE_SLA
	if row.portal_given:
		stage = PORTAL_ACTIVE
	advance_stage(lead, stage)
	return result


# The partner
# -----------


def resolve_partner(row, source: str = LEAD_SOURCE) -> tuple[str, str]:
	"""(Outreach Lead name, company). Matched only by normalised email or WhatsApp (an Outreach
	Lead, else a Signed Partner); a company name alone never matches. Unmatched -> a new prospect
	lead and a warning."""
	lead = match_lead(row.email, row.whatsapp)  # throws when email and WhatsApp are on two leads
	if lead:
		# the lead's own name: sheets spell the same company many ways
		return lead.name, lead.organization or row.company or _("(no company name)")

	by_email, by_whatsapp = find_partner_records([row.email], [row.whatsapp])
	partner = by_email.get(row.email) or by_whatsapp.get(row.whatsapp)
	company = row.company or (partner and partner.organization)
	if not company:
		frappe.throw(_("Company is empty and the partner is not in the system yet"))
	region = normalize_phone(row.whatsapp).region if row.whatsapp else None
	doc = frappe.get_doc(
		{
			"doctype": CONTACT,
			"status": CONTACTED,
			"partner_stage": PROSPECT,
			"organization": company,
			"email": row.email,
			"whatsapp": row.whatsapp,
			"whatsapp_country": country_name(region),
			"uploaded_by": row.staff,
			"source": source,
			"last_contacted_on": datetime.combine(row.date, datetime.min.time()),
		}
	)
	doc.insert(ignore_permissions=True)
	row.warnings.append(
		_("New company: {0} was not in the system, so it was added as a prospect").format(company)
	)
	return doc.name, company


def advance_stage(lead: str, stage: str):
	current = frappe.db.get_value(CONTACT, lead, "partner_stage") or ""
	if STAGES.index(stage) > STAGES.index(current if current in STAGES else ""):
		frappe.db.set_value(CONTACT, lead, "partner_stage", stage, update_modified=False)


# History
# -------


def earlier_held_meeting(lead: str, before, row_key: str | None):
	"""The latest held meeting with `lead` before `before`, other than this row's own."""
	meetings = frappe.get_all(
		MEETING_LOG,
		filters={"lead": lead, "status": DONE, "removed_from_source": 0, "meeting_date": ["<", before]},
		fields=["name", "meeting_date", "import_row_key"],
		order_by="meeting_date desc",
		limit=5,
	)
	return next((m for m in meetings if not row_key or m.import_row_key != row_key), None)


def history_warnings(row, lead: str, company: str):
	"""New after a held meeting, or Second with none before it: imported, but flagged."""
	earlier = earlier_held_meeting(lead, row.date, row.row_key)
	if row.meeting_type == N.NEW and earlier:
		row.warnings.append(
			_("Looks like a Second or Follow-up meeting: {0} already had a held meeting on {1}").format(
				company, getdate(earlier.meeting_date).strftime("%d/%m/%Y")
			)
		)
	elif row.meeting_type == N.SECOND and not earlier:
		row.warnings.append(_("Marked Second, but there is no earlier held meeting with {0}").format(company))


# Meeting Log
# -----------


def slot_for(row) -> str | None:
	"""The Outreach Settings time slot the row's time falls in, or None."""
	if not row.time:
		return None
	slots = time_slots()
	minute = row.time.hour * 60 + row.time.minute
	for slot in slots:
		if m := SLOT_RE.match(parse_time_slot(slot)):
			h1, m1, h2, m2 = map(int, m.groups())
			if h1 * 60 + m1 <= minute < h2 * 60 + m2:
				return slot
	row.warnings.append(
		_("Time {0} is outside the time slots in Outreach Settings").format(row.time.strftime("%H:%M"))
	)
	return None


def upsert_meeting_log(row, lead: str, company: str):
	name = frappe.db.get_value(MEETING_LOG, {"import_row_key": row.row_key}, "name")
	doc = frappe.get_doc(MEETING_LOG, name) if name else frappe.new_doc(MEETING_LOG)
	outcome = OUTCOME_ALIASES.get(_key(row.outcome))
	if row.sla_signed:
		outcome = SIGNED_OUTCOME
	slot = slot_for(row)
	doc.update(
		{
			"meeting_date": row.date,
			"email": row.email,
			"number": row.whatsapp,
			"company": company,
			"contacted_by": row.staff_name,
			"staff": row.staff,
			"status": MEETING_LOG_STATUS[row.status],
			"meeting_type": row.meeting_type,
			"outcome": outcome or doc.outcome or "Undecided",
			"notes": row.outcome,
			"import_row_key": row.row_key,
			"removed_from_source": 0,
		}
	)
	if slot or not name:
		doc.time_slot = slot
	# a report row without a time has no slot; the rest of the form is still checked
	doc.flags.ignore_mandatory = not doc.time_slot
	doc.save(ignore_permissions=True)
	return doc, bool(name)


# Partner Wins
# ------------


def credited_win(lead: str, win_type: str, exclude: str | None = None, for_update: bool = False):
	"""The win that counts for this partner and win type, if any, across every record linked as
	the same company (company_groups). for_update reads the latest committed rows (a locking
	read), not the transaction's snapshot: a win another request saved a moment ago is seen."""
	filters = {
		"partner": ["in", company_groups.members(lead) or [lead]],
		"win_type": win_type,
		"duplicate_of": ["is", "not set"],
		"removed_from_source": 0,
		"review_status": ["not in", list(NOT_COUNTED)],
	}
	if exclude:
		filters["name"] = ["!=", exclude]
	return frappe.db.get_value(
		PARTNER_WIN,
		filters,
		["name", "credited_to", "win_date", "team"],
		as_dict=True,
		order_by="win_date asc, creation asc",
		for_update=for_update,
	)


# One counted win per partner and win type, also under concurrent requests
# ------------------------------------------------------------------------
# A counted win carries dedupe_key (partner + win type), which has a unique index; duplicates,
# rejected, replaced and removed wins carry none. Before a win starts counting, the partner's row
# is locked and the counted win read again with a locking read, so a second identical request
# waits for the first and then becomes a duplicate (or, entered by hand, "Already recorded").
# The unique index stops anything that still slips through.


def dedupe_key(win) -> str | None:
	"""company|win type while the win counts, else None. The company is the partner's group's
	main record (the partner itself when it isn't linked), so one company counts once even when
	it is on several records."""
	counted = (
		not win.get("removed_from_source")
		and not win.get("duplicate_of")
		and win.get("review_status") not in NOT_COUNTED
	)
	if counted and win.get("partner") and win.get("win_type"):
		return f"{company_groups.main_of(win.get('partner'))}|{win.get('win_type')}"
	return None


def lock_partner(lead: str):
	"""Hold the company's main record until the transaction ends: wins for the company (on any of
	its linked records) are saved one at a time."""
	main = company_groups.main_of(lead) or lead
	frappe.db.sql(f"select `name` from `tab{CONTACT}` where `name` = %s for update", main)  # noqa: S608


def remove_win(name: str):
	"""Taken out of its report: it stops counting and frees the partner and win type."""
	frappe.db.set_value(PARTNER_WIN, name, {"removed_from_source": 1, "dedupe_key": None})


def upsert_win(row, lead: str, company: str, win_type: str, claimed: bool, source: str | None = None) -> str | None:
	name = frappe.db.get_value(PARTNER_WIN, {"import_row_key": row.row_key, "win_type": win_type}, "name")
	if not claimed:
		if name:  # ticked on an earlier upload, not any more
			remove_win(name)
		return None
	if name:
		doc = frappe.get_doc(PARTNER_WIN, name)
		doc.update(
			{"win_date": row.date, "credited_to": row.staff, "company": company, "removed_from_source": 0}
		)
		doc.save(ignore_permissions=True)
		if doc.duplicate_of:
			_duplicate_warning(row, win_type, company, doc.duplicate_of)
		return doc.name

	doc = frappe.get_doc(
		{
			"doctype": PARTNER_WIN,
			"partner": lead,
			"company": company,
			"win_type": win_type,
			"win_date": row.date,
			"credited_to": row.staff,
			"import_row_key": row.row_key,
			**({"source": source} if source else {}),
		}
	)
	original = credited_win(lead, win_type)
	if original:
		doc.duplicate_of = original.name
		doc.review_status = PENDING_REVIEW
		_duplicate_warning(row, win_type, company, original.name)
	doc.insert(ignore_permissions=True)
	return doc.name


def _duplicate_warning(row, win_type, company, original_name):
	original = frappe.db.get_value(PARTNER_WIN, original_name, ["credited_to", "win_date"], as_dict=True)
	row.warnings.append(
		_(
			"{0} for {1} is already credited to {2} on {3}; this claim is kept as a duplicate for review"
		).format(
			_(win_type), company, original.credited_to, getdate(original.win_date).strftime("%d/%m/%Y")
		)
	)


# ToDo
# ----


def previous_todo(row_key: str) -> str | None:
	return frappe.db.get_value(
		"Report Import Row",
		{"row_key": row_key, "todo": ["is", "set"]},
		"todo",
		order_by="creation desc",
	)


def upsert_todo(row, lead: str, company: str, report_import) -> str | None:
	name = previous_todo(row.row_key)
	if name and not frappe.db.exists("ToDo", name):
		name = None
	if not row.next_action and not row.next_action_date:
		if name and frappe.db.get_value("ToDo", name, "status") == "Open":
			frappe.db.set_value("ToDo", name, "status", "Cancelled")
		return None
	description = escape_html(row.next_action or _("Follow up with {0}").format(company))
	values = {
		"description": f"{description} ({escape_html(company)})",
		"date": row.next_action_date,
		"allocated_to": row.staff,
		"reference_type": CONTACT,
		"reference_name": lead,
		"assigned_by": report_import.uploaded_by or report_import.owner,
	}
	if name:
		doc = frappe.get_doc("ToDo", name)
		if doc.status == "Cancelled":
			values["status"] = "Open"
		doc.update(values)
		doc.save(ignore_permissions=True)
		return doc.name
	doc = frappe.get_doc({"doctype": "ToDo", "status": "Open", **values})
	doc.insert(ignore_permissions=True)
	return doc.name
