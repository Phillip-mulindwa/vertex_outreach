# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Follow-up pool (Operations only).

The pool is every company nobody owns (owner Unassigned), including those returned to it. Their
status is Needs follow-up. Operations assign ticked companies to a team, or share them out evenly
(round-robin over the active teams, skipping excluded countries, previewed before saving). Every
assignment is logged with owner_basis Assigned.

When the team records no contact and no meeting within 7 days of the assignment, the company goes
back to the pool with a timeline note, and the dashboard flags it. Companies owned by Operations
are never in the pool and are never shared out.
"""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime

from vertex_outreach.central.constants import (
	BASIS_ASSIGNED,
	BASIS_UNASSIGNED,
	CONTACT,
	EVENT,
	MEETING_LOG,
	NEEDS_FOLLOW_UP,
	OPERATIONS,
	OWNER_TEAM,
	POOL_FIRST_EXPORT,
	POOL_RETURN_DAYS,
	UNASSIGNED,
)
from vertex_outreach.central.owner import log_event, only_managers, set_owner, uk

POOL_FIELDS = ["name", "vertex_id", "organization", "email", "country", "company_status", "export_status",
	"sla_status", "portal_status", "last_activity_date", "pool_reason", "returned_to_pool_on", "excluded_country",
	"owner_evidence"]
MAX_ROWS = 2000


def pool_rows(limit: int = MAX_ROWS) -> list[dict]:
	rows = frappe.db.sql(
		f"""select {", ".join(f"`{f}`" for f in POOL_FIELDS)} from `tab{CONTACT}`
		where `owner_type` = %(unassigned)s and ifnull(`company_group`, '') = ''
			and ifnull(`vertex_id`, '') != ''
			and (`is_imported` = 1 or ifnull(`returned_to_pool_on`, '') != '' or ifnull(`pool_reason`, '') != '')
		limit %(limit)s""",  # noqa: S608 - fixed column names only
		{"unassigned": UNASSIGNED, "limit": limit},
		as_dict=True,
	)
	first = {s: i for i, s in enumerate(POOL_FIRST_EXPORT)}

	def key(r):
		lead = 0 if r.portal_status == "Account activated" or r.export_status in first else 1
		return (lead, first.get(r.export_status, len(first)), -(getdate(r.last_activity_date).toordinal()
			if r.last_activity_date else 0), r.vertex_id or "")

	rows.sort(key=key)
	for r in rows:
		r["why"] = r.pool_reason or (_("Returned to the pool on {0}").format(uk(r.returned_to_pool_on))
			if r.returned_to_pool_on else _("Not assigned to a team yet"))
	return rows


@frappe.whitelist()
def get_pool() -> dict:
	only_managers()
	from vertex_outreach.operations.setup import team_labels, teams

	labels = team_labels()
	rows = pool_rows()
	return {
		"rows": rows,
		"teams": [{"team": t, "label": labels.get(t, t)} for t in teams()],
		"returned": sum(1 for r in rows if r.returned_to_pool_on),
	}


def _check_poolable(names: list[str]) -> list[str]:
	"""The names that are in the pool now (never an Operations company)."""
	found = frappe.get_all(CONTACT, filters={"name": ["in", names or [""]]},
		fields=["name", "owner_type"])
	return [r.name for r in found if r.owner_type == UNASSIGNED]


def assign(names: list[str], team: str, how: str) -> int:
	from vertex_outreach.operations.setup import team_labels

	who = frappe.utils.get_fullname(frappe.session.user)
	today = getdate(now_datetime())
	label = team_labels().get(team, team)
	done = 0
	for name in _check_poolable(names):
		evidence = _("assigned from the follow-up pool by {0} on {1} ({2})").format(who, uk(today), how)
		if set_owner(name, OWNER_TEAM, team, BASIS_ASSIGNED, evidence, event="Assigned from the pool",
			reason=_("{0} to {1}").format(how, label),
			extra={"pool_assigned_on": today, "pool_assigned_by": frappe.session.user, "returned_to_pool_on": None}):
			done += 1
	return done


@frappe.whitelist(methods=["POST"])
def assign_to_team(names=None, team: str | None = None) -> dict:
	"""Assign the ticked pool companies to `team`."""
	only_managers()
	names = frappe.parse_json(names) if isinstance(names, str) else (names or [])
	if not team or not frappe.db.exists("Team", team):
		frappe.throw(_("Choose the team."))
	if not names:
		frappe.throw(_("Tick the companies to assign."))
	done = assign(names, team, _("assigned by hand"))
	return {"assigned": done, "message": _("{0} companies assigned.").format(done)}


def share_plan(names: list[str] | None = None) -> list[dict]:
	"""Round-robin over the active teams. Excluded countries are skipped (left in the pool)."""
	from vertex_outreach.operations.setup import team_labels, teams

	active = teams()
	if not active:
		frappe.throw(_("There are no active teams."))
	labels = team_labels()
	rows = pool_rows()
	if names:
		wanted = set(names)
		rows = [r for r in rows if r.name in wanted]
	plan, i = [], 0
	for r in rows:
		if cint(r.excluded_country):
			plan.append({"name": r.name, "vertex_id": r.vertex_id, "company": r.organization, "team": None,
				"team_label": "", "skipped": _("Excluded country: stays in the pool")})
			continue
		team = active[i % len(active)]
		i += 1
		plan.append({"name": r.name, "vertex_id": r.vertex_id, "company": r.organization, "team": team,
			"team_label": labels.get(team, team), "skipped": ""})
	return plan


@frappe.whitelist(methods=["POST"])
def share_out(names=None, confirm: int | str = 0) -> dict:
	"""Share out evenly. Without confirm, the preview only; with it, the assignments are saved
	exactly as previewed."""
	only_managers()
	names = frappe.parse_json(names) if isinstance(names, str) else (names or None)
	plan = share_plan(names)
	counts: dict[str, int] = {}
	for p in plan:
		if p["team"]:
			counts[p["team_label"]] = counts.get(p["team_label"], 0) + 1
	if not cint(confirm):
		return {"preview": plan, "counts": counts, "skipped": sum(1 for p in plan if p["skipped"])}
	done = 0
	by_team: dict[str, list[str]] = {}
	for p in plan:
		if p["team"]:
			by_team.setdefault(p["team"], []).append(p["name"])
	for team, members in by_team.items():
		done += assign(members, team, _("shared out evenly"))
	return {"assigned": done, "counts": counts, "message": _("{0} companies shared out.").format(done)}


# The 7-day return
# ----------------


def had_contact(name: str, team: str, since) -> bool:
	"""A meeting, or a contact recorded by the team, on or after `since`."""
	from vertex_outreach import company_groups
	from vertex_outreach.vertex_outreach.doctype.team.team import members

	group = company_groups.members(name)
	if frappe.db.exists(MEETING_LOG, {"lead": ["in", group], "team": team, "creation": [">=", since]}):
		return True
	people = members(team, include_left=True)
	if frappe.db.exists(EVENT, {"lead": ["in", group], "is_imported": 0, "creation": [">=", since],
		"event_type": ["in", ["Contact recorded", "Note"]], "entered_by": ["in", people or [""]]}):
		return True
	return bool(frappe.db.exists("Comment", {"reference_doctype": CONTACT, "reference_name": ["in", group],
		"comment_type": "Comment", "creation": [">=", since], "owner": ["in", people or [""]]}))


def return_stale(today=None) -> list[str]:
	"""Send back to the pool the companies assigned from it 7+ days ago with no contact. Never an
	Operations company (they are never assigned from the pool)."""
	today = getdate(today or now_datetime())
	cutoff = today - timedelta(days=POOL_RETURN_DAYS)
	# only assignments from the pool (Frappe reads an empty date as the earliest one in "<=")
	rows = frappe.get_all(CONTACT, filters=[["owner_type", "=", OWNER_TEAM], ["owner_basis", "=", BASIS_ASSIGNED],
		["pool_assigned_on", "is", "set"], ["pool_assigned_on", "<=", cutoff]],
		fields=["name", "owner_team", "pool_assigned_on"])
	from vertex_outreach.operations.setup import team_labels

	labels = team_labels()
	back = []
	for r in rows:
		if had_contact(r.name, r.owner_team, r.pool_assigned_on):
			continue
		reason = _("{0} recorded no contact or meeting within {1} days of the assignment on {2}").format(
			labels.get(r.owner_team, r.owner_team), POOL_RETURN_DAYS, uk(r.pool_assigned_on))
		set_owner(r.name, UNASSIGNED, None, BASIS_UNASSIGNED, _("returned to the pool on {0}").format(uk(today)),
			event="Returned to the pool", reason=reason,
			extra={"pool_assigned_on": None, "pool_assigned_by": None, "returned_to_pool_on": today,
				"pool_reason": reason, "company_status": NEEDS_FOLLOW_UP})
		back.append(r.name)
	return back


def daily():
	"""Scheduler: the 7-day return."""
	return_stale()
	frappe.db.commit()


def assigned_to_teams(teams: list[str] | None) -> list[dict]:
	"""For My Work: companies assigned to these teams from the pool, oldest assignment first."""
	filters = {"owner_type": OWNER_TEAM, "owner_basis": BASIS_ASSIGNED, "pool_assigned_on": ["is", "set"]}
	if teams is not None:
		filters["owner_team"] = ["in", teams or [""]]
	rows = frappe.get_all(CONTACT, filters=filters,
		fields=["name", "vertex_id", "organization", "country", "owner_team", "pool_assigned_on", "company_status"],
		order_by="pool_assigned_on asc", limit=200)
	today = getdate(now_datetime())
	for r in rows:
		r["days_left"] = max(POOL_RETURN_DAYS - (today - getdate(r.pool_assigned_on)).days, 0)
	return rows


def returned_count() -> int:
	return frappe.db.count(CONTACT, {"owner_type": UNASSIGNED, "returned_to_pool_on": ["is", "set"]})


__all__ = ["OPERATIONS", "assign_to_team", "daily", "get_pool", "log_event", "share_out"]
