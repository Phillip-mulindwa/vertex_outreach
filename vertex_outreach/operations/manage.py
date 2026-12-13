# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The managers' Vertex pages behind the rail: Reports (every uploaded daily report in plain
words, and the rows that need a look), Partner wins (filters and the duplicate review) and Teams
(each team's lead, members, goals and today's report, and staff without a team). Managers never
need a raw Frappe list or form for these; every action opens in place.

Only the Operations Director, Outreach Managers and System Managers use these. Numbers come from
metrics.py and goals from goals.resolve()."""

import frappe
from frappe import _
from frappe.utils import cint, getdate

from vertex_outreach.meetings import only_for
from vertex_outreach.operations import goals, metrics, wins
from vertex_outreach.operations.dashboard import london_clock
from vertex_outreach.operations.distribute import PENDING_REVIEW
from vertex_outreach.operations.scope import REVIEW_ROLES, SEE_ALL_ROLES
from vertex_outreach.operations.setup import full_names_of, team_leads

MANAGER_ROLES = SEE_ALL_ROLES
# the Reports page: the managers see every team's; a team user reads their own team's only
REPORT_PAGE_ROLES = (*SEE_ALL_ROLES, "Team Lead", "Daily Reporter")


def _own_team_only(team: str | None) -> tuple[str | None, bool]:
	"""(the team to show, is a manager). A team user always gets their own team."""
	from vertex_outreach.operations.scope import sees_everyone
	from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

	if sees_everyone():
		return team, True
	own = team_of_user(frappe.session.user)
	if not own:
		frappe.throw(_("You are not in a team yet. Ask Operations to add you to one."), frappe.PermissionError)
	return own, False
PAGE_LENGTH = 25


def _page(start, page_length) -> tuple[int, int]:
	return max(cint(start), 0), min(max(cint(page_length) or PAGE_LENGTH, 1), 100)


def _team_label(team: str | None, leads: dict) -> str:
	if not team:
		return _("No team")
	return leads.get(team, {}).get("label", team)


# Reports
# -------

REPORT_STATUS = {
	"Queued": "Being read",
	"Processing": "Being read",
	"Done": "Done",
	"Done with errors": "Some rows need fixing",
	"Failed": "Could not be read",
	"Skipped": "Already uploaded",
}


@frappe.whitelist()
def get_reports(start: int = 0, page_length: int = PAGE_LENGTH, team: str | None = None,
	status: str | None = None) -> dict:
	"""Uploaded daily reports, newest first, with who sent them and a plain status."""
	only_for(REPORT_PAGE_ROLES)
	team, manager = _own_team_only(team)
	start, page_length = _page(start, page_length)
	filters = {}
	if status == "problems":
		filters["status"] = ["in", ["Done with errors", "Failed"]]
	if team:
		filters["team"] = team  # the team it was sent for, whoever is in the team now
	total = frappe.db.count("Report Import", filters)
	rows = frappe.get_all(
		"Report Import",
		filters=filters,
		fields=["name", "file", "uploaded_by", "status", "creation", "rows_total", "imported", "updated", "errors",
			"warnings", "date_from", "date_to", "team"],
		order_by="creation desc",
		start=start,
		page_length=page_length,
	)
	leads = team_leads()
	names = full_names_of({r.uploaded_by for r in rows})
	teams = metrics.user_teams()
	from vertex_outreach.operations.daily_report import correction_requests, sla_only_meetings

	return {
		# a team user reads only (their past days open from My Work, with Request a correction)
		"can_manage": manager,
		# team leads' requests to correct a report (Correct report opens it in place)
		"requests": correction_requests([team] if team else None) if manager else [],
		# a meeting logged on the day of an SLA or portal, for a company met before: likely added
		# only for the SLA, to move to SLAs signed and portals given with Correct report
		"sla_only": sla_only_meetings([team] if team else None) if manager else [],
		"total": total,
		"start": start,
		"page_length": page_length,
		"teams": [{"value": t, "label": _team_label(t, leads)} for t in goals.active_teams()],
		"reports": [
			{
				"id": r.name,
				"file": (r.file or "").split("/")[-1],
				"by": names.get(r.uploaded_by) or r.uploaded_by,
				"team": _team_label(r.team or teams.get(r.uploaded_by), leads),
				"at": str(r.creation),
				"at_time": london_clock(r.creation),  # UK time
				"status": _(REPORT_STATUS.get(r.status, r.status or "")),
				"ok": r.status == "Done",
				"rows": cint(r.rows_total),
				"counted": cint(r.imported) + cint(r.updated),
				"errors": cint(r.errors),
				"warnings": cint(r.warnings),
				"dates": [str(r.date_from) if r.date_from else None, str(r.date_to) if r.date_to else None],
				# a one-day report of a team can be corrected in place
				"correct": {"team": r.team or teams.get(r.uploaded_by), "date": str(r.date_from)}
				if manager and r.date_from and r.date_from == r.date_to and (r.team or teams.get(r.uploaded_by)) else None,
			}
			for r in rows
		],
	}


@frappe.whitelist()
def report_rows(report: str | None = None, day: str | None = None) -> dict:
	"""The rows that need a look, in plain words: one report's errors and warnings, or every row
	with a warning on `day`. A team user: only their own team's reports."""
	only_for(REPORT_PAGE_ROLES)
	own, manager = _own_team_only(None)
	if not manager and (not report or frappe.db.get_value("Report Import", report, "team") != own):
		frappe.throw(_("You can only see your own team's reports."), frappe.PermissionError)
	from vertex_outreach.operations.quick import plain_reason

	if report:
		filters = {"report_import": report, "status": ["in", ["Error", "Warning"]]}
	elif day:
		filters = {"row_date": getdate(day), "status": "Warning"}
	else:
		frappe.throw(_("Pick a report or a day."))
	rows = frappe.get_all(
		"Report Import Row",
		filters=filters,
		fields=["row_number", "status", "messages", "company", "staff", "row_date", "report_import", "partner"],
		order_by="report_import, row_number",
		limit=500,
	)
	names = full_names_of({r.staff for r in rows})
	return {
		"rows": [
			{
				"row": r.row_number,
				"company": r.company or "",
				"partner": r.partner or None,
				"staff": names.get(r.staff) or r.staff or "",
				"date": str(r.row_date) if r.row_date else None,
				"needs_fixing": r.status == "Error",
				"reason": plain_reason((r.messages or "").split("\n")[0]) if r.status == "Error"
				else (r.messages or "").split("\n")[0],
			}
			for r in rows
		]
	}


# Partner wins
# ------------

WIN_STATUS_FILTERS = {
	"counted": {"review_status": ["not in", ["Pending review", "Rejected", "Superseded", "Cancelled"]],
		"duplicate_of": ["is", "not set"], "removed_from_source": 0},
	"review": {"review_status": PENDING_REVIEW, "removed_from_source": 0},
	"not_counted": {"review_status": ["in", ["Rejected", "Superseded", "Cancelled"]]},
	"cancelled": {"review_status": "Cancelled"},
}
PLAIN_WIN_STATUS = {
	wins.COUNTED: "Counted",
	wins.UNDER_REVIEW: "Waiting for review",
	wins.REJECTED_LABEL: "Not counted",
	wins.REPLACED: "Replaced by another claim",
	wins.REMOVED: "Taken out of the report",
	wins.CANCELLED_LABEL: "Cancelled",
}


@frappe.whitelist()
def get_wins(win_type: str | None = None, team: str | None = None, status: str | None = None,
	from_date: str | None = None, to_date: str | None = None, search: str | None = None, start: int = 0,
	page_length: int = PAGE_LENGTH, win: str | None = None) -> dict:
	"""SLAs signed and portal access given, newest first, with filters (`win`: just that one, from
	an "Ask Operations to correct it" request). Counted wins can be cancelled here."""
	only_for(MANAGER_ROLES)
	start, page_length = _page(start, page_length)
	filters: dict = dict(WIN_STATUS_FILTERS.get(status or "", {}))
	if win:
		filters = {"name": win}
	if win_type in wins.WIN_TYPES:
		filters["win_type"] = win_type
	if team:
		filters["team"] = team  # the team it was counted for, whoever is in the team now
	if from_date and to_date:
		filters["win_date"] = ["between", [getdate(from_date), getdate(to_date)]]
	or_filters = None
	if search := (search or "").strip():
		or_filters = {"company": ["like", f"%{search}%"], "company_vertex_id": ["like", f"%{search}%"],
			"vertex_id": ["like", f"%{search}%"]}
	total = len(frappe.get_all("Partner Win", filters=filters, or_filters=or_filters, pluck="name"))
	rows = frappe.get_all(
		"Partner Win",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "company", "win_type", "win_date", "credited_to", "review_status", "removed_from_source",
			"duplicate_of", "source", "claim_reason", "team", "cancelled_by", "cancelled_on", "cancel_reason", "partner",
			"vertex_id", "company_vertex_id", "is_imported"],
		order_by="win_date desc, creation desc",
		start=start,
		page_length=page_length,
	)
	leads = team_leads()
	names = full_names_of({r.credited_to for r in rows} | {r.cancelled_by for r in rows if r.cancelled_by})
	from vertex_outreach.central.ids import company_ids

	cids = company_ids([r.partner for r in rows if r.partner])
	teams = metrics.user_teams()
	can_cancel = not set(REVIEW_ROLES).isdisjoint(frappe.get_roles()) or frappe.session.user == "Administrator"
	return {
		"total": total,
		"can_cancel": can_cancel,
		"start": start,
		"page_length": page_length,
		"pending": frappe.db.count("Partner Win", WIN_STATUS_FILTERS["review"]),
		"teams": [{"value": t, "label": _team_label(t, leads)} for t in goals.active_teams()],
		"wins": [
			{
				"id": r.name,
				"vertex_id": r.vertex_id or r.name,
				"company_vertex_id": cids.get(r.partner) or r.company_vertex_id or "",
				"company": r.company or "",
				"partner": r.partner or None,
				"what": _("SLA signed") if r.win_type == wins.SLA_SIGNED else _("Portal given"),
				"date": str(r.win_date) if r.win_date else None,
				"by": names.get(r.credited_to) or r.credited_to or (_("Not recorded") if r.is_imported else ""),
				"team": _team_label(r.team or teams.get(r.credited_to), leads),
				"status": _(PLAIN_WIN_STATUS.get(wins.win_status(r), "")),
				"counted": wins.win_status(r) == wins.COUNTED and not r.duplicate_of,
				"cancelled": {
					"by": names.get(r.cancelled_by) or r.cancelled_by,
					"on": str(r.cancelled_on),
					"at": london_clock(r.cancelled_on),
					"reason": r.cancel_reason or "",
				} if r.review_status == "Cancelled" else None,
				"review": r.review_status == PENDING_REVIEW and not r.removed_from_source,
				"how": _("From the partner data export") if r.is_imported else _("Entered by hand") if r.source in
					wins.HAND else _("Daily report"),
			}
			for r in rows
		],
	}


@frappe.whitelist()
def pending_claims() -> dict:
	"""The duplicate review: each claim waiting for a decision beside the win it would replace."""
	only_for(REVIEW_ROLES)
	claims = frappe.get_all(
		"Partner Win",
		filters=WIN_STATUS_FILTERS["review"],
		fields=["name", "company", "win_type", "win_date", "credited_to", "duplicate_of", "claim_reason", "partner"],
		order_by="creation",
		limit=200,
	)
	originals = {
		w.name: w
		for w in frappe.get_all("Partner Win", filters={"name": ["in", [c.duplicate_of for c in claims if c.duplicate_of]
			or [""]]}, fields=["name", "credited_to", "win_date"])
	}
	leads = team_leads()
	teams = metrics.user_teams()
	names = full_names_of({c.credited_to for c in claims} | {o.credited_to for o in originals.values()})

	def person(user):
		return {"name": names.get(user) or user, "team": _team_label(teams.get(user), leads)}

	return {
		"claims": [
			{
				"id": c.name,
				"company": c.company or "",
				"partner": c.partner or None,
				"what": _("SLA signed") if c.win_type == wins.SLA_SIGNED else _("Portal given"),
				"date": str(c.win_date) if c.win_date else None,
				"claimed_by": person(c.credited_to),
				"reason": c.claim_reason or "",
				"counted_for": person(originals[c.duplicate_of].credited_to) if c.duplicate_of in originals else None,
				"counted_on": str(originals[c.duplicate_of].win_date) if c.duplicate_of in originals else None,
			}
			for c in claims
		]
	}


# Teams
# -----


@frappe.whitelist()
def get_teams(date: str | None = None) -> dict:
	"""Each active team with its lead, members, effective goals and today's report, and the staff
	without a team."""
	only_for(MANAGER_ROLES)
	day = getdate(date) if date else goals.london_today()
	with metrics.shared_reads():
		eff = goals.resolve(day)
		actuals = goals.Actuals(day)
		reports = metrics.team_reports(day, "Day")
		leads = team_leads()
		profiles = frappe.get_all("Staff Profile", filters={"status": ["!=", "Left"]},
			fields=["user", "full_name", "team", "status"], order_by="full_name")
		out = []
		for t in goals.active_teams():
			members = [p for p in profiles if p.team == t]
			mine = reports["teams"].get(t)
			out.append(
				{
					"team": t,
					"label": _team_label(t, leads),
					"lead": leads.get(t, {}).get("lead"),
					"lead_name": leads.get(t, {}).get("lead_name"),
					"lead_line": leads.get(t, {}).get("lead_line", ""),
					"it_partner": leads.get(t, {}).get("it_partner"),
					"it_partner_name": leads.get(t, {}).get("it_partner_name"),
					"display_name": frappe.db.get_value("Team", t, "display_name") or "",
					"members": [{"user": p.user, "name": p.full_name or p.user, "status": _(p.status)} for p in members],
					"goals": [
						{k: v for k, v in goals.progress(g, day, actuals).items() if k in (
							"name", "metric_label", "period", "actual", "target_value", "status", "inherited_from")}
						for g in eff.team_goals(t)
					],
					"report": None if not mine else {"in": bool(mine["in"]), "day": str(reports["dates"][0])},
				}
			)
	return {
		"date": str(day),
		"report_day": str(reports["dates"][0]),
		"weekend_note": None if metrics.is_working_day(day) else _("It's the weekend, so these are {0}'s reports").format(
			_(reports["dates"][0].strftime("%A"))),
		"teams": out,
		"no_team": [{"user": p.user, "name": p.full_name or p.user} for p in profiles if not p.team],
		# who can be a team's IT partner: anyone with a Staff Profile
		"people": [{"user": p.user, "name": p.full_name or p.user} for p in profiles],
	}


@frappe.whitelist(methods=["POST"])
def assign_team(user: str, team: str | None = None) -> dict:
	"""Put a staff member in a team (or take them out of one)."""
	only_for(MANAGER_ROLES)
	if team and not frappe.db.exists("Team", {"name": team, "active": 1}):
		frappe.throw(_("Pick an active team."))
	doc = frappe.get_doc("Staff Profile", user)
	doc.team = team or None
	doc.save(ignore_permissions=True)
	leads = team_leads()
	return {"message": _("{0} is now in {1}").format(doc.full_name or user, _team_label(team, leads)) if team
		else _("{0} is no longer in a team").format(doc.full_name or user)}


@frappe.whitelist(methods=["POST"])
def set_team_lead(team: str, user: str | None = None) -> dict:
	"""Make one of the team's members its lead."""
	only_for(MANAGER_ROLES)
	if user and user not in goals.members(team):
		frappe.throw(_("Pick someone in the team."))
	doc = frappe.get_doc("Team", team)
	doc.team_lead = user or None
	doc.save(ignore_permissions=True)
	label = _team_label(team, team_leads())
	return {"message": _("{0} is now the lead of {1}").format(full_names_of([user]).get(user, user), label) if user
		else _("{0} has no lead now").format(label)}


@frappe.whitelist(methods=["POST"])
def set_it_partner(team: str, user: str | None = None) -> dict:
	"""Set the team's IT partner (the team is then named after them). The lead and the IT partner
	are equals: both get Team Lead and Daily Reporter for the team (Check Leads only if they have it)."""
	only_for(MANAGER_ROLES)
	doc = frappe.get_doc("Team", team)
	doc.it_partner = user or None
	doc.save(ignore_permissions=True)
	label = _team_label(team, team_leads())
	return {"message": _("{0} is now the IT partner of {1}").format(full_names_of([user]).get(user, user), label)
		if user else _("{0} has no IT partner now").format(label)}


@frappe.whitelist(methods=["POST"])
def set_team_name(team: str, name: str | None = None) -> dict:
	"""Show the team by this name everywhere (blank: named after its IT partner, else its lead)."""
	only_for(MANAGER_ROLES)
	doc = frappe.get_doc("Team", team)
	doc.display_name = (name or "").strip()[:140] or None
	doc.save(ignore_permissions=True)
	return {"message": _("The team is now shown as {0}").format(_team_label(team, team_leads()))}
