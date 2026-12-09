# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Operations lists, and the follow-up work teams see on My Work.

- Operations follow-ups: companies Operations own whose status needs following up, oldest
  activity first, with their Needs-checking items. The 7-day pool rule never applies to them.
- Ownership check: companies Operations own that a VA team also booked a meeting with, and any
  company where a team logged a held meeting while another owner had it. Operations mark each team
  meeting Held or Not held; when a confirmed team meeting is the company's first held meeting,
  they can move the company to that team. Nothing moves by itself.
- Confirm outcomes: set outcomes in bulk for imported meetings with no recorded outcome, then
  apply the first-held rule (Operations companies stay with Operations unless a team meeting is
  now the first held one).
- Needs checking: imported data problems and follow-ups, per owner team, High first, resolved
  with a reason or marked Not a problem.
- Needs your attention: live meetings with no outcome by 10:00 UK on the next working day.
"""

from datetime import datetime, time, timedelta

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, getdate, now_datetime

from vertex_outreach import company_groups
from vertex_outreach.central.constants import (
	ATTENTION_HOUR,
	BASIS_ASSIGNED,
	BASIS_MANAGER,
	BASIS_MET,
	BASIS_OPERATIONS,
	BASIS_UNASSIGNED,
	CANCELLED,
	CHECK,
	CHECK_NOT_A_PROBLEM,
	CHECK_OPEN,
	CHECK_RESOLVED,
	CONTACT,
	HELD,
	MEETING_LOG,
	NEEDS_FOLLOW_UP,
	NO_OUTCOME,
	NOT_HELD,
	NOT_RECORDED,
	OPERATIONS,
	OPS_FOLLOW_UP_EXPORT,
	OUTCOME_LABELS,
	OWNER_TEAM,
	SEVERITY_ORDER,
	UNASSIGNED,
)
from vertex_outreach.central.owner import (
	first_held,
	is_manager,
	log_event,
	meeting_evidence,
	only_managers,
	owner_label,
	set_owner,
	uk,
)

MEETING_FIELDS = ["name", "vertex_id", "lead", "company", "meeting_date", "meeting_time_uk", "slot_text", "time_slot",
	"team", "operations_meeting", "status", "original_outcome", "is_imported", "held_by_va", "outcome_basis",
	"meeting_number", "outcome_confirmed_by", "outcome_confirmed_on"]


def _labels():
	from vertex_outreach.operations.setup import team_labels

	return team_labels()


def _meeting_row(m, labels) -> dict:
	return {
		"name": m.name,
		"vertex_id": m.vertex_id or m.name,
		"date": str(m.meeting_date) if m.meeting_date else None,
		"time": str(m.meeting_time_uk)[:5] if m.meeting_time_uk else (m.slot_text or m.time_slot or ""),
		"team": m.team or "",
		"team_label": _("Operations") if m.operations_meeting else labels.get(m.team, m.team or ""),
		"status": m.status,
		"status_label": _(OUTCOME_LABELS.get(m.status, m.status or "")),
		"original": m.original_outcome or "",
		"held_by": m.held_by_va or "",
		"number": m.meeting_number,
		"confirmed": bool(m.outcome_confirmed_by),
	}


# Needs checking
# --------------


def checks_for(leads=None, teams=None, open_only: bool = True, limit: int = 500) -> list[dict]:
	filters = {}
	if open_only:
		filters["status"] = CHECK_OPEN
	if leads is not None:
		filters["lead"] = ["in", leads or [""]]
	if teams is not None:
		filters["owner_team"] = ["in", teams or [""]]
	rows = frappe.get_all(CHECK, filters=filters,
		fields=["name", "vertex_id", "lead", "company", "company_vertex_id", "kind", "category", "severity",
			"problem", "evidence", "recommended_resolution", "owner_type", "owner_team", "for_whom", "status",
			"resolved_by", "resolved_on", "resolution_reason", "source", "is_imported", "creation"],
		limit=limit, order_by="creation asc")
	rows.sort(key=lambda r: (SEVERITY_ORDER.get(r.severity, 9), r.vertex_id or r.name))
	return rows


def can_resolve(check, user: str | None = None) -> bool:
	if is_manager(user):
		return True
	from vertex_outreach.operations.scope import allowed_teams

	teams = allowed_teams(user) or []
	return bool(check.owner_team and check.owner_team in teams)


@frappe.whitelist(methods=["POST"])
def resolve_check(name: str, outcome: str, reason: str | None = None) -> dict:
	"""Resolve (a reason is required) or Not a problem."""
	if outcome not in (CHECK_RESOLVED, CHECK_NOT_A_PROBLEM):
		frappe.throw(_("Choose Resolved or Not a problem."))
	doc = frappe.get_doc(CHECK, name)
	if not can_resolve(doc):
		raise frappe.PermissionError(_("This item belongs to another team."))
	reason = (reason or "").strip()
	if outcome == CHECK_RESOLVED and not reason:
		frappe.throw(_("Say how it was resolved."), title=_("Reason needed"))
	if doc.status != CHECK_OPEN:
		return {"message": _("Already {0}.").format(_(doc.status).lower())}
	doc.status = outcome
	doc.resolved_by = frappe.session.user
	doc.resolved_on = now_datetime()
	doc.resolution_reason = reason or _("Not a problem")
	doc.save(ignore_permissions=True)
	if doc.lead:
		log_event(doc.lead, "Check resolved" if outcome == CHECK_RESOLVED else "Check marked not a problem",
			f"{doc.vertex_id or doc.name}: {doc.problem}", doc.resolution_reason)
	return {"message": _("Saved.")}


# Operations follow-ups
# ---------------------


@frappe.whitelist()
def get_ops_follow_ups() -> dict:
	only_managers()
	rows = frappe.db.sql(
		f"""select `name`, `vertex_id`, `organization`, `country`, `company_status`, `export_status`, `sla_status`,
			`portal_status`, `last_activity_date`, `owner_evidence`
		from `tab{CONTACT}`
		where `owner_type` = %(ops)s and ifnull(`company_group`, '') = ''
			and (`company_status` = %(fu)s or `export_status` in %(export)s)
		order by `last_activity_date` is null desc, `last_activity_date` asc, `vertex_id` asc""",  # noqa: S608
		{"ops": OPERATIONS, "fu": NEEDS_FOLLOW_UP, "export": OPS_FOLLOW_UP_EXPORT},
		as_dict=True,
	)
	checks: dict[str, list] = {}
	for c in checks_for([r.name for r in rows]):
		checks.setdefault(c.lead, []).append(c)
	for r in rows:
		r["checks"] = checks.get(r.name, [])
	from vertex_outreach.central import actions

	# duplicates, ownership, policy and data conflicts of every team: Operations' only
	return {"rows": rows, "check_groups": actions.grouped(actions.operations_items())}


# Ownership check
# ---------------


def ownership_candidates() -> list[str]:
	"""Companies flagged for the check, and Operations companies a team booked a meeting with whose
	team meetings are not all decided."""
	flagged = frappe.get_all(CONTACT, filters={"ownership_check": 1}, pluck="name")
	return list(dict.fromkeys(flagged))


def team_meetings(main: str) -> list:
	group = company_groups.members(main)
	return frappe.get_all(MEETING_LOG, filters={"lead": ["in", group or [""]], "removed_from_source": 0},
		fields=MEETING_FIELDS, order_by="meeting_date asc, meeting_time_uk asc, creation asc")


def move_offer(main: str, meetings: list, labels: dict) -> dict | None:
	"""Offer "Move to <team> (first held meeting)" when the first held meeting is a confirmed team
	meeting and that team doesn't own the company already."""
	first = first_held(main)
	if not first or first.operations_meeting or not first.team:
		return None
	owner = frappe.db.get_value(CONTACT, main, ["owner_type", "owner_team"], as_dict=True)
	if owner.owner_type == OWNER_TEAM and owner.owner_team == first.team:
		return None
	confirmed = next((m for m in meetings if m.name == first.name), None)
	if confirmed and confirmed.is_imported and not confirmed.outcome_confirmed_by:
		return None  # an imported Held needs Operations to confirm it first
	return {"team": first.team, "team_label": labels.get(first.team, first.team), "meeting": first.vertex_id or first.name,
		"date": str(first.meeting_date)}


@frappe.whitelist()
def get_ownership_check() -> dict:
	only_managers()
	labels = _labels()
	names = ownership_candidates()
	info = {r.name: r for r in frappe.get_all(CONTACT, filters={"name": ["in", names or [""]]},
		fields=["name", "vertex_id", "organization", "country", "owner_type", "owner_team", "owner_basis",
			"owner_evidence", "ownership_check_reason"])}
	out = []
	for name in names:
		c = info.get(name)
		if not c:
			continue
		meetings = team_meetings(name)
		out.append({
			"name": name,
			"vertex_id": c.vertex_id,
			"company": c.organization,
			"country": c.country,
			"owner": owner_label(c, labels),
			"reason": c.ownership_check_reason or "",
			"meetings": [_meeting_row(m, labels) for m in meetings if not m.operations_meeting],
			"ops_meetings": [_meeting_row(m, labels) for m in meetings if m.operations_meeting],
			"offer": move_offer(name, meetings, labels),
		})
	out.sort(key=lambda x: x["vertex_id"] or "")
	return {"rows": out}


def _confirm(meeting: str, status: str, note: str):
	doc = frappe.get_doc(MEETING_LOG, meeting)
	before = doc.status
	doc.status = status
	doc.outcome_confirmed_by = frappe.session.user
	doc.outcome_confirmed_on = now_datetime()
	doc.flags.vo_outcome_confirmation = True
	doc.flags.ignore_mandatory = bool(doc.is_imported)  # the export has no time slot from the list
	doc.save(ignore_permissions=True)
	log_event(doc.lead, "Meeting outcome confirmed", _("{0} ({1}): {2} → {3}").format(
		doc.vertex_id or doc.name, uk(doc.meeting_date), _(OUTCOME_LABELS.get(before, before or "")),
		_(OUTCOME_LABELS.get(status, status))), note, meeting=doc.name, meeting_vertex_id=doc.vertex_id)
	return doc


@frappe.whitelist(methods=["POST"])
def decide_meeting(meeting: str, held: int | str) -> dict:
	"""Held / Not held on the Ownership check list. Not held keeps a recorded not-held outcome
	(No-show, Rescheduled, Cancelled), else records Cancelled."""
	only_managers()
	doc = frappe.get_doc(MEETING_LOG, meeting)
	status = HELD if cint(held) else (doc.status if doc.status in NOT_HELD else CANCELLED)
	_confirm(meeting, status, _("Ownership check: confirmed {0}").format(_("held") if cint(held) else _("not held")))
	main = company_groups.main_of(doc.lead)
	_close_check_if_decided(main)
	return {"message": _("Saved."), "offer": move_offer(main, team_meetings(main), _labels())}


def _close_check_if_decided(main: str):
	"""When every team meeting is decided and there is nothing to move, the company stays with its
	owner and leaves the list."""
	meetings = [m for m in team_meetings(main) if not m.operations_meeting]
	undecided = [m for m in meetings if m.status in NO_OUTCOME or (m.is_imported and not m.outcome_confirmed_by)]
	if undecided or move_offer(main, meetings, _labels()):
		return
	frappe.db.set_value(CONTACT, main, {"ownership_check": 0}, update_modified=False)
	log_event(main, "Ownership check closed", _("Every team meeting is decided; the owner stays."))


@frappe.whitelist(methods=["POST"])
def move_to_first_held(id: str, reason: str | None = None) -> dict:  # noqa: A002
	"""Move the company to the team of its confirmed first held meeting."""
	only_managers()
	main = company_groups.main_of(id)
	labels = _labels()
	offer = move_offer(main, team_meetings(main), labels)
	if not offer:
		frappe.throw(_("There is no confirmed first held team meeting to move the company for."))
	first = first_held(main)
	set_owner(main, OWNER_TEAM, offer["team"], BASIS_MET, meeting_evidence(first), event="Owner changed",
		reason=(reason or "").strip() or _("Move to {0} (first held meeting)").format(offer["team_label"]),
		extra={"ownership_check": 0, "pool_assigned_on": None})
	return {"message": _("Moved to {0}.").format(offer["team_label"])}


@frappe.whitelist(methods=["POST"])
def keep_owner(id: str, reason: str | None = None) -> dict:  # noqa: A002
	"""Take the company off the Ownership check list, owner unchanged."""
	only_managers()
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Say why the owner stays."), title=_("Reason needed"))
	main = company_groups.main_of(id)
	frappe.db.set_value(CONTACT, main, {"ownership_check": 0}, update_modified=False)
	log_event(main, "Ownership check closed", _("The owner stays."), reason)
	return {"message": _("Saved.")}


# Bulk outcome confirmation
# -------------------------


@frappe.whitelist()
def get_unrecorded(team: str | None = None, from_date=None, to_date=None, operations: int | str | None = None) -> dict:
	"""Imported meetings with no recorded outcome. team: a Team, or "Operations"."""
	only_managers()
	filters = {"is_imported": 1, "status": NOT_RECORDED, "removed_from_source": 0}
	if team == OPERATIONS or cint(operations):
		filters["operations_meeting"] = 1
	elif team:
		filters["team"] = team
	if from_date and to_date:
		filters["meeting_date"] = ["between", [getdate(from_date), getdate(to_date)]]
	elif from_date:
		filters["meeting_date"] = [">=", getdate(from_date)]
	elif to_date:
		filters["meeting_date"] = ["<=", getdate(to_date)]
	rows = frappe.get_all(MEETING_LOG, filters=filters, fields=MEETING_FIELDS,
		order_by="meeting_date asc, meeting_time_uk asc", limit=2000)
	labels = _labels()
	ids = {r.name: r for r in frappe.get_all(CONTACT, filters={"name": ["in", [m.lead for m in rows] or [""]]},
		fields=["name", "vertex_id", "organization", "owner_type", "owner_team"])}
	out = []
	for m in rows:
		c = ids.get(m.lead) or frappe._dict()
		out.append({**_meeting_row(m, labels), "lead": m.lead, "company": c.organization or m.company,
			"company_vertex_id": c.vertex_id, "owner": owner_label(c, labels) if c else ""})
	from vertex_outreach.operations.setup import teams

	return {"rows": out, "teams": [{"team": t, "label": labels.get(t, t)} for t in teams()],
		"outcomes": [{"value": k, "label": _(v)} for k, v in OUTCOME_LABELS.items() if k != NOT_RECORDED]}


def recalc_owner(main: str) -> str | None:
	"""The first-held rule after outcomes are confirmed. Returns what happened, or None."""
	labels = _labels()
	c = frappe.db.get_value(CONTACT, main, ["owner_type", "owner_team", "owner_basis"], as_dict=True)
	first = first_held(main)
	if not first or not c:
		return None
	if first.operations_meeting or not first.team:
		if c.owner_type == UNASSIGNED:
			set_owner(main, OPERATIONS, None, BASIS_OPERATIONS, meeting_evidence(first), event="Owner set",
				reason=_("Operations held the first meeting"))
			return "operations"
		return None
	if c.owner_type == OWNER_TEAM and c.owner_team == first.team:
		if c.owner_basis == BASIS_ASSIGNED:
			set_owner(main, OWNER_TEAM, first.team, BASIS_MET, meeting_evidence(first), event="Owner basis changed",
				reason=_("The assigned team held the first meeting"), extra={"pool_assigned_on": None})
			return "met"
		return None
	if c.owner_basis == BASIS_MANAGER:
		flag_reason = _("{0} held the first meeting ({1}), but a manager set the owner.").format(
			labels.get(first.team, first.team), first.vertex_id or first.name)
		from vertex_outreach.central.owner import flag_ownership

		flag_ownership(main, flag_reason)
		return "flagged"
	set_owner(main, OWNER_TEAM, first.team, BASIS_MET, meeting_evidence(first), event="Owner changed",
		reason=_("First-held rule after outcomes were confirmed"), extra={"pool_assigned_on": None,
			"ownership_check": 0})
	return "moved"


@frappe.whitelist(methods=["POST"])
def confirm_outcomes(meetings=None, outcome: str | None = None) -> dict:
	"""Set `outcome` on the ticked imported meetings, logged, then apply the first-held rule."""
	only_managers()
	meetings = frappe.parse_json(meetings) if isinstance(meetings, str) else (meetings or [])
	if outcome not in OUTCOME_LABELS or outcome == NOT_RECORDED:
		frappe.throw(_("Choose the outcome."))
	if not meetings:
		frappe.throw(_("Tick the meetings."))
	rows = frappe.get_all(MEETING_LOG, filters={"name": ["in", meetings], "is_imported": 1}, fields=["name", "lead"])
	mains = set()
	for r in rows:
		_confirm(r.name, outcome, _("Bulk outcome confirmation"))
		mains.add(company_groups.main_of(r.lead))
	result = {"moved": 0, "met": 0, "operations": 0, "flagged": 0}
	for main in mains:
		what = recalc_owner(main)
		if what:
			result[what] += 1
		if frappe.db.get_value(CONTACT, main, "ownership_check"):
			_close_check_if_decided(main)
	return {"updated": len(rows), **result,
		"message": _("{0} meetings updated. {1} companies moved by the first-held rule.").format(
			len(rows), result["moved"])}


# Live meetings with no outcome
# -----------------------------


def next_working_day(day):
	from vertex_outreach.operations.metrics import is_working_day

	day = getdate(day) + timedelta(days=1)
	while not is_working_day(day):
		day += timedelta(days=1)
	return day


def attention_deadline(meeting_date) -> datetime:
	"""10:00 UK on the working day after the meeting (an aware datetime)."""
	from vertex_outreach.operations.goals import LONDON

	return datetime.combine(next_working_day(meeting_date), time(ATTENTION_HOUR), tzinfo=LONDON)


def needing_attention(teams: list[str] | None = None, now: datetime | None = None) -> list[dict]:
	"""Live meetings (not imported) with no outcome after 10:00 UK on the next working day."""
	from vertex_outreach.operations.goals import LONDON

	now = (now or datetime.now(LONDON)).astimezone(LONDON)
	filters = {"is_imported": 0, "removed_from_source": 0, "status": ["in", list(NO_OUTCOME)],
		"meeting_date": ["<", now.date()]}
	if teams is not None:
		filters["team"] = ["in", teams or [""]]
	rows = frappe.get_all(MEETING_LOG, filters=filters, fields=MEETING_FIELDS, order_by="meeting_date asc",
		limit=500)
	labels = _labels()
	out = []
	for m in rows:
		if now >= attention_deadline(m.meeting_date):
			out.append({**_meeting_row(m, labels), "lead": m.lead, "company": m.company})
	return out


# Contact recorded by a team (stops the 7-day return)
# ----------------------------------------------------


@frappe.whitelist(methods=["POST"])
def record_contact(id: str, note: str | None = None, channel: str | None = None) -> dict:  # noqa: A002
	from vertex_outreach.operations.company import check_can_open

	note = (note or "").strip()
	if not note:
		frappe.throw(_("Write what happened."), title=_("Note needed"))
	check_can_open(id)
	from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

	log_event(id, "Contact recorded", note, channel=(channel or "").strip() or None,
		team=team_of_user(frappe.session.user))
	return {"message": _("Contact recorded.")}


def dashboard_flags() -> dict:
	"""Counts for the Operations Dashboard."""
	from vertex_outreach.central.pool import returned_count

	return {
		"pool": frappe.db.count(CONTACT, {"owner_type": UNASSIGNED, "is_imported": 1}) + frappe.db.count(
			CONTACT, {"owner_type": UNASSIGNED, "is_imported": 0, "returned_to_pool_on": ["is", "set"]}),
		"returned_to_pool": returned_count(),
		"ownership_check": frappe.db.count(CONTACT, {"ownership_check": 1}),
		"needs_attention": len(needing_attention()),
		"unrecorded": frappe.db.count(MEETING_LOG, {"is_imported": 1, "status": NOT_RECORDED}),
		"checks_open": frappe.db.count(CHECK, {"status": CHECK_OPEN}),
	}


__all__ = ["BASIS_UNASSIGNED", "get_datetime"]
