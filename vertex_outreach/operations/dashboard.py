# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Operations page's API. Every number comes from metrics.py; who may see whom from scope.py."""

import frappe
from frappe import _
import math
from datetime import timedelta

from frappe.utils import getdate, today
from frappe.utils.xlsxutils import make_xlsx

from vertex_outreach.meetings import only_for
from vertex_outreach.operations import metrics
from vertex_outreach.operations.scope import DASHBOARD_ROLES, allowed_teams, allowed_users

PERIODS = ("Day", "Week", "Month")
ACTIVE = "Active"
NO_TEAM = ""
# the team filter's value for staff whose Staff Profile has no team yet
NO_TEAM_FILTER = "__no_team__"


def _staff(team: str | None, scope: list[str] | None) -> list[dict]:
	"""Staff Profiles in scope (and team), not Left."""
	filters = {"status": ["!=", "Left"]}
	if team == NO_TEAM_FILTER:
		filters["team"] = ["is", "not set"]
	elif team:
		filters["team"] = team
	if scope is not None:
		filters["user"] = ["in", scope or [""]]
	return frappe.get_all(
		"Staff Profile", filters=filters, fields=["user", "full_name", "team", "status"], order_by="full_name"
	)


def _users_for(team: str | None, scope: list[str] | None) -> list[str] | None:
	"""The users whose numbers this request covers: None for everyone."""
	if not team:
		return scope
	if team == NO_TEAM_FILTER:
		in_team = frappe.get_all("Staff Profile", filters={"team": ["is", "not set"]}, pluck="user")
	else:
		from vertex_outreach.vertex_outreach.doctype.team.team import members

		in_team = members(team, include_left=True)  # the pair too
	return sorted(set(in_team) & set(scope)) if scope is not None else in_team


def _clean_period(period: str | None) -> str:
	return period if period in PERIODS else "Day"


def check_team(team: str | None):
	"""A team lead may ask only for their own team: anything else is refused (403), never answered
	with another team's figures or people."""
	allowed = allowed_teams()
	if team and allowed is not None and team not in allowed:
		raise frappe.PermissionError(_("You can only see your own team's numbers."))


@frappe.whitelist()
def get_dashboard(date: str | None = None, team: str | None = None, period: str | None = "Day") -> dict:
	"""Rows per staff member with every metric, a totals row, and the Needs attention panel."""
	only_for(DASHBOARD_ROLES)
	day = getdate(date or today())
	period = _clean_period(period)
	team = team or None
	check_team(team)
	scope = allowed_users()
	key = metrics.cache_key("dashboard", day, team, period, scope)
	data = metrics.cached(key, lambda: _build(day, team, period, scope))
	return {**data, "numbers_check": numbers_check_summary(), "recently_taken": recently_taken_count(),
		"reports_vs_system": rvs_count(), **day_switch(day)}


MORNING_UNTIL = 12  # o'clock, site time: until then the dashboard opens on yesterday's reports


def day_switch(day) -> dict:
	"""‹ Yesterday · Today ›: today, and yesterday as the last working day before it; and on mornings (looking at
	today) Operations get "Yesterday's reports": each team sent or missing, each opening the report."""
	from frappe.utils import now_datetime

	from vertex_outreach.central.owner import is_manager
	from vertex_outreach.operations.goals import london_today

	today_ = london_today()
	yesterday = metrics.last_working_day(today_ - timedelta(days=1))
	out = {"today": str(today_), "yesterday": str(yesterday), "yesterday_reports": None}
	if is_manager() and getdate(day) == today_ and now_datetime().hour < MORNING_UNTIL:
		out["yesterday_reports"] = yesterday_reports(yesterday)
	return out


def yesterday_reports(day) -> dict:
	from vertex_outreach.operations.daily_report import report_states
	from vertex_outreach.operations.setup import display_team

	teams = frappe.get_all("Team", filters={"active": 1}, pluck="name", order_by="name")
	states = report_states(teams, [day])
	rows = [{"team": t, "label": display_team(t), **states[t][str(day)]} for t in teams]
	return {"day": str(day), "teams": rows, "missing": sum(1 for r in rows if r["state"] == "missing")}


def rvs_count() -> int | None:
	"""Reports vs system differences in the last 7 days (G4), for Operations only."""
	from vertex_outreach.central.owner import is_manager

	return metrics.reports_vs_system()["differences"] if is_manager() else None


@frappe.whitelist()
def get_reports_vs_system(days: int = metrics.RVS_DAYS) -> dict:
	"""Per team and day, what each report said against the records, with the companies behind each difference."""
	from frappe.utils import cint

	from vertex_outreach.central.owner import only_managers

	only_managers()
	return metrics.reports_vs_system(min(max(cint(days) or metrics.RVS_DAYS, 1), 31))


def recently_taken_count() -> int | None:
	"""Companies teams took in the last 14 days and still hold (B5), for Operations only."""
	from frappe.utils import add_days, now_datetime

	from vertex_outreach.central.owner import is_manager

	if not is_manager():
		return None
	return frappe.db.count("Company Owner Change", {"basis": "Taken", "undone_on": ["is", "not set"],
		"changed_on": [">=", add_days(now_datetime(), -14)]})


def numbers_check_summary() -> dict | None:
	"""The last numbers check (central/numbers.py), for Operations only: outside the cached payload, so
	it is always the latest."""
	from vertex_outreach.central import numbers
	from vertex_outreach.central.owner import is_manager

	if not is_manager():
		return None
	last = numbers.last()
	return {"can_run": True, "at": last["at"] if last else None, "differences": last["differences"] if last else None,
		"rows": last["rows"] if last else [], "by_kind": last["by_kind"] if last else {}}


def _build(day, team, period, scope) -> dict:
	with metrics.shared_reads():
		return _build_payload(day, team, period, scope)


def _build_payload(day, team, period, scope) -> dict:
	from_date, to_date = metrics.period_range(day, period)
	users = _users_for(team, scope)
	by_user = metrics.per_user(from_date, to_date, users)
	staff = _staff(team, scope)
	teams = metrics.user_teams()
	rows = []
	# every Active and On leave staff member in scope, even with no records at all
	for s in staff:
		rows.append(
			{
				"user": s.user,
				"name": s.full_name or s.user,
				"team": s.team or NO_TEAM,
				"status": s.status,
				**by_user.get(s.user, metrics.empty()),
			}
		)
	# activity from someone without a Staff Profile (or one marked Left) still shows
	listed = {s.user for s in staff}
	extra = [u for u in by_user if u not in listed]
	full_names = dict(
		frappe.get_all(
			"User", filters={"name": ["in", extra or [""]]}, fields=["name", "full_name"], as_list=True
		)
	)
	for user in extra:
		rows.append(
			{
				"user": user,
				"name": full_names.get(user) or user,
				"team": teams.get(user, NO_TEAM),
				"status": None,
				**by_user[user],
			}
		)
	# Reports are counted per team (the lead reports for everyone), over working days only
	reports = metrics.team_reports(day, period, users)
	short = {t for t, x in reports["teams"].items() if x["in"] < x["expected"]}
	for r in rows:
		# Missing: Active, in a team, and the team's report is missing. On leave is never missing;
		# staff without a team show under "staff without a team" instead.
		r["missing"] = r["status"] == ACTIVE and r["team"] in short
	rows.sort(key=lambda r: (not r["missing"], -r["meetings_held"], r["name"].lower()))
	report_times = first_report_times(reports["dates"][0], users) if period == "Day" else {}
	for r in rows:
		r["report_at"] = report_times.get(r["user"])
	panels = goal_panels(day, period, team, scope, rows)
	leads = team_leads()
	for r in rows:
		r["team_label"] = leads.get(r["team"], {}).get("label", r["team"]) if r["team"] else ""
	from vertex_outreach.central.health import followup_by_team

	checks = checks_by_team()
	groups = whatsapp_by_team()
	follow = followup_by_team()
	from vertex_outreach.operations.setup import team_badges

	badges = team_badges(leads)
	for card in panels["team_cards"]:
		card.update(checks.get(card["team"], {"checks_open": 0, "checks_cleared_today": 0}))
		# follow-up health (H1): Due today, Overdue, Waiting on partner, Cold, and steps done today
		card["followup"] = follow.get(card["team"], dict.fromkeys(("due_today", "overdue", "waiting", "cold",
			"steps_today"), 0))
		card.update(groups.get(card["team"], {"whatsapp_groups": 0, "met_companies": 0}))
		mine = reports["teams"].get(card["team"], {"in": 0, "expected": 0})
		card["reports_in"] = mine["in"]
		card["reports_expected"] = mine["expected"]
		card["missing"] = mine["expected"] - mine["in"]
		card["lead_name"] = leads.get(card["team"], {}).get("lead_name")
		card["lead_line"] = leads.get(card["team"], {}).get("lead_line", "")
		card["badge"] = badges.get(card["team"])
		card["label"] = leads.get(card["team"], {}).get("label", card["team"])
		# "Sent by Gilbert at 17:05": the team's report counts once, whoever of the pair sent it
		first = mine.get("sent", {}).get(str(reports["dates"][0])) if reports["dates"] and period == "Day" else None
		card.update(sent_by(first))
	# Today's targets per team (the Day view): the same checklist as on My Work
	if period == "Day":
		from vertex_outreach.operations import targets

		checklists = targets.for_teams(day, [c["team"] for c in panels["team_cards"]])
		for card in panels["team_cards"]:
			card["targets"] = checklists.get(card["team"])
	day_reports = reports if period == "Day" else metrics.team_reports(day, "Day", users)
	sla = panels["sla_card"]
	sla_left = max((sla["target"] or 0) - sla["actual"], 0)
	prev_from, prev_to = metrics.period_range(from_date - timedelta(days=1), period)
	no_portal = signed_without_portal(team, scope)
	return {
		"date": str(day),
		"period": period,
		"from_date": str(from_date),
		"to_date": str(to_date),
		"team": team,
		"teams": team_options(),
		# each team as shown: "<lead first name>'s team", or its stored name without a lead
		"team_labels": {t: x["label"] for t, x in leads.items()},
		"no_team_filter": NO_TEAM_FILTER,
		"columns": [{"metric": m, "label": _(metrics.METRIC_LABELS[m])} for m in metrics.METRICS],
		"rows": rows,
		"totals": metrics.total(rows),
		"reports": {
			"in": reports["in"],
			"expected": reports["expected"],
			"unit": "teams" if period == "Day" else "team days",
			"day": str(reports["dates"][0]) if period == "Day" else None,
			"note": weekend_note(day) if period == "Day" else None,
		},
		"attention": {**needs_attention(day, team, scope, day_reports, leads),
			"goals_below_concern": panels["below_concern"]},
		"team_cards": panels["team_cards"],
		"sla_card": panels["sla_card"],
		# for the comparisons under the headline figures
		"previous": {
			"from_date": str(prev_from),
			"to_date": str(prev_to),
			"totals": metrics.total(metrics.per_user(prev_from, prev_to, users).values()),
		},
		"week": meetings_by_day(day, users),
		"series": daily_series(day, period, users),
		"sla_needed_per_day": math.ceil(sla_left / remaining_working_days(day, period)) if sla_left else 0,
		"signed_no_portal": no_portal,
		"journey": metrics.journey_lines(metrics.total(rows), no_portal),
	}


MET_ONWARDS = ("Met", "Following up", "SLA sent", "SLA signed", "Portal active")


def whatsapp_by_team() -> dict[str, dict]:
	"""{team: {"whatsapp_groups", "met_companies"}}: "WhatsApp groups: X of Y met companies" (C5), from the
	stored stage and flag recompute keeps (one grouped, indexed query)."""
	out = {}
	for team, met, groups in frappe.db.sql("""select owner_team, count(*), sum(ifnull(whatsapp_group, 0))
		from `tabOutreach Contact` where owner_type = 'Team' and ifnull(owner_team, '') != ''
		and lifecycle_stage in %(stages)s and ifnull(company_group, '') in ('', name)
		group by owner_team""", {"stages": MET_ONWARDS}):
		out[team] = {"whatsapp_groups": int(groups or 0), "met_companies": int(met or 0)}
	return out


def checks_by_team() -> dict[str, dict]:
	"""{team: {"checks_open", "checks_cleared_today"}}: the team's open Needs Checking items, and
	how many the team answered today (closed by a person, not automatically), so Operations see
	who is clearing theirs. Two grouped queries."""
	from frappe.utils import add_days, getdate, nowdate

	out: dict[str, dict] = {}

	def slot(team):
		return out.setdefault(team, {"checks_open": 0, "checks_cleared_today": 0})

	# the same items My Work lists (central/actions.open_rows): none on a company hidden as "Not a company"
	for team, n in frappe.db.sql("""select nc.owner_team, count(*) from `tabNeeds Checking` nc
		left join `tabOutreach Contact` c on c.name = nc.lead
		where nc.status = 'Open' and ifnull(nc.owner_team, '') != '' and ifnull(c.not_a_company, 0) = 0
		group by nc.owner_team"""):
		slot(team)["checks_open"] = n
	start = getdate(nowdate())
	for team, n in frappe.db.sql("""select owner_team, count(*) from `tabNeeds Checking`
		where status in ('Resolved', 'Not a problem') and ifnull(owner_team, '') != ''
		and resolved_on >= %s and resolved_on < %s and ifnull(action_taken, '') != 'Closed automatically'
		group by owner_team""", (start, add_days(start, 1))):
		slot(team)["checks_cleared_today"] = n
	return out


def weekend_note(day) -> str | None:
	"""On a Saturday or Sunday the day's report status is the last working day's."""
	if metrics.is_working_day(day):
		return None
	return _("It's the weekend, so these are {0}'s reports").format(
		_(metrics.last_working_day(day).strftime("%A")))


def team_leads() -> dict[str, dict]:
	from vertex_outreach.operations.setup import team_leads as leads

	return leads()


def remaining_working_days(day, period: str) -> int:
	from vertex_outreach.operations import goals as G  # goals imports this module

	return G.remaining_working_days(day, period)


def daily_series(day, period: str, users: list[str] | None) -> list[dict]:
	"""Per day figures for the sparklines: the days of the week or month, or the last 7 days for a
	day."""
	if period == "Day":
		start, end = day - timedelta(days=6), day
	else:
		start, end = metrics.period_range(day, period)
	keys = ("meetings_held", "new", "no_shows")
	days = {start + timedelta(days=i): dict.fromkeys(keys, 0) for i in range((end - start).days + 1)}
	for (_user, d), m in metrics.per_user_date(start, end, users).items():
		if d in days:
			for k in keys:
				days[d][k] += m[k]
	return [{"date": str(d), **v} for d, v in sorted(days.items())]


def first_report_times(day, users: list[str] | None) -> dict[str, str]:
	"""{user: 'HH:MM'} when their first counted report row for `day` was uploaded."""
	where, values = metrics._where(metrics.REPORT, day, day, users)
	rows = frappe.db.sql(
		f"""select `staff`, min(`creation`) as at from `tabReport Import Row` where {where}
		group by `staff`""",  # noqa: S608 - fixed column names only
		values,
		as_dict=True,
	)
	return {r.staff: london_clock(r.at) for r in rows if r.at}


def sent_by(first: dict | None) -> dict:
	"""{"sent_by", "sent_at", "sent_text"} for a team's first report of the day: "Sent by
	Gilbert at 17:05" (UK time)."""
	if not first:
		return {"sent_by": None, "sent_at": None, "sent_text": ""}
	name = frappe.db.get_value("User", first["by"], "full_name") or first["by"]
	first_name = name.split("@")[0].split()[0]
	at = london_clock(first["at"])
	return {"sent_by": first_name, "sent_at": at, "sent_text": _("Sent by {0} at {1}").format(first_name, at)}


def london_clock(value) -> str:
	"""'HH:MM' in UK time for a stored (system time zone) datetime."""
	from zoneinfo import ZoneInfo

	from frappe.utils import get_datetime, get_system_timezone

	value = get_datetime(value).replace(tzinfo=ZoneInfo(get_system_timezone()))
	return value.astimezone(ZoneInfo("Europe/London")).strftime("%H:%M")


def meetings_by_day(day, users: list[str] | None) -> list[dict]:
	"""Held meetings by type for each day of the week (Monday to Sunday) around `day`."""
	start, end = metrics.period_range(day, "Week")
	days = {start + timedelta(days=i): {"new": 0, "second": 0, "follow_up": 0} for i in range(7)}
	for (_user, d), m in metrics.per_user_date(start, end, users).items():
		for k in ("new", "second", "follow_up"):
			days[d][k] += m[k]
	return [{"date": str(d), **v} for d, v in sorted(days.items())]


def signed_without_portal(team: str | None, scope: list[str] | None) -> int:
	"""Signed companies with no portal access yet, owned by the teams in view: the companies whose stage
	(vertex_outreach/lifecycle.py, kept by central/recompute.py) is "SLA signed". One indexed count; the
	numbers check (central/numbers.py) keeps it equal to the portfolio's "Signed, portal pending"."""
	teams = [team] if team else (None if scope is None else (allowed_teams() or [""]))
	condition = "`owner_type` in ('Team', 'Operations')" if teams is None else \
		"`owner_type` = 'Team' and `owner_team` in %(teams)s"
	return frappe.db.sql(
		f"""select count(*) from `tabOutreach Contact` where `lifecycle_stage` = 'SLA signed'
		and ifnull(`company_group`, '') = '' and ifnull(`not_a_company`, 0) = 0 and {condition}""",  # noqa: S608
		{"teams": tuple(teams or [""])},
	)[0][0]


# Goals on the dashboard
# ----------------------


def default_sla_target(period: str) -> int | None:
	"""Outreach Settings' default SLA target per team, when it is set for this period."""
	settings = frappe.get_cached_doc("Outreach Settings")
	target = settings.get("default_sla_target")
	if target and (settings.get("default_sla_period") or "Week") == period:
		return int(target)
	return None


def goal_panels(day, period: str, team: str | None, scope: list[str] | None, rows: list[dict]) -> dict:
	"""Team cards (meetings and SLAs against each team's effective goals), the SLA figure for the
	hero, one goal pill per person in `rows` (set on the rows), and goals below their concern level.
	Goals come from goals.resolve(). The settings default SLA target is used only for a team with no
	effective SLA goal for the period shown.

	The hero's SLA target is the Whole company goal when someone who sees everyone looks at all
	teams; otherwise the sum of the teams' goals ("Sum of team goals")."""
	from vertex_outreach.operations import goals as G

	actuals = G.Actuals(day)
	eff = G.resolve(day)
	visible_teams = [] if team == NO_TEAM_FILTER else [t for t in team_options() if not team or t == team]
	visible_users = {r["user"] for r in rows}

	by_person: dict[str, list[str]] = {}
	person_progress = []
	for user in visible_users:
		if scope is not None and user not in scope:
			continue
		for g in eff.person_goals(user):
			p = G.progress(g, day, actuals)
			person_progress.append(p)
			by_person.setdefault(user, []).append(p["status"])
	for r in rows:
		r["goal_status"] = G.worst(by_person.get(r["user"], []))

	from_date, to_date = metrics.period_range(day, period)
	per_team = metrics.per_team(from_date, to_date, teams=list(visible_teams))
	cards = []
	team_progress = []
	for t in visible_teams:
		team_goals = [G.progress(g, day, actuals) for g in eff.team_goals(t)]
		team_progress += team_goals
		sla_goals = [x for x in team_goals if x["metric"] == "slas_signed" and x["period"] == period]
		actual = per_team.get(t, metrics.empty())
		if sla_goals:
			target, source = sum(x["target_value"] for x in sla_goals), "goal"
		else:
			target = default_sla_target(period)
			source = "setting" if target else None
		cards.append(
			{
				"team": t,
				# the team's numbers by the team each record was recorded for
				"totals": actual,
				"meetings_held": actual["meetings_held"],
				"slas_signed": actual["slas_signed"],
				"sla_target": target,
				"sla_target_source": source,
				"sla_status": G.worst(x["status"] for x in sla_goals),
				"goals": [x for x in team_goals if x["period"] == period],
			}
		)
	targets = [c["sla_target"] for c in cards if c["sla_target"]]
	sla_card = {
		"actual": sum(per_team.get(t, metrics.empty())["slas_signed"] for t in visible_teams),
		"target": sum(targets) if targets else None,
		"source": "teams" if targets else None,
		"label": _("Sum of team goals") if targets else None,
		"from_goals": sum(1 for c in cards if c["sla_target_source"] == "goal"),
		"from_setting": sum(1 for c in cards if c["sla_target_source"] == "setting"),
	}
	company_progress = []
	if scope is None and not team:
		company_progress = [G.progress(g, day, actuals) for g in eff.company.values()]
		company_sla = next((x for x in company_progress if x["metric"] == "slas_signed" and x["period"] == period), None)
		if company_sla:
			sla_card.update(actual=company_sla["actual"], target=company_sla["target_value"], source="company",
				label=_("Company goal"), goal=company_sla["name"])
	below = [
		{"name": x["name"], "title": x["title"], "who": x["who"], "actual": x["actual"],
			"target_value": x["target_value"], "concern_value": x["concern_value"]}
		for x in [*company_progress, *team_progress, *person_progress]
		if x["status"] == G.BELOW_CONCERN
	]
	return {"team_cards": cards, "sla_card": sla_card, "below_concern": below}


def team_options() -> list[str]:
	from vertex_outreach.operations.setup import teams

	allowed = allowed_teams()
	return [t for t in teams() if allowed is None or t in allowed]


@frappe.whitelist()
def get_records(metric: str, date: str | None = None, period: str | None = "Day", user: str | None = None,
	team: str | None = None) -> dict:
	"""The records behind one cell: one user's (or, for the totals row, everyone's in view)."""
	only_for(DASHBOARD_ROLES)
	if metric not in metrics.METRICS:
		frappe.throw(_("Unknown metric {0}").format(metric))
	check_team(team)
	from_date, to_date = metrics.period_range(getdate(date or today()), _clean_period(period))
	scope = allowed_users()
	if user:
		if scope is not None and user not in scope:
			raise frappe.PermissionError(_("You can only see your own team's numbers."))
		users = [user]
	else:
		users = _users_for(team or None, scope)
	teams = None
	if team and team != NO_TEAM_FILTER and not user:
		# a team's number: the records recorded for that team, whoever is in it now
		users, teams = None, [team]
	rows = metrics.records(metric, from_date, to_date, users, teams)
	names = dict(frappe.get_all("User", filters={"name": ["in", list({r.user for r in rows}) or [""]]},
		fields=["name", "full_name"], as_list=True))
	for r in rows:
		r["staff"] = names.get(r.user) or r.user
		r["day"] = str(r.day) if r.day else None
	return {"metric": metric, "label": _(metrics.METRIC_LABELS[metric]), "records": rows}


def needs_attention(day, team, scope, reports: dict | None = None, leads: dict | None = None) -> dict:
	"""Teams with no report for the day (the last working day on a weekend), rows with warnings
	that day, open duplicate claims, staff without a team, and requests to correct a report."""
	users = _users_for(team, scope)
	reports = reports or metrics.team_reports(day, "Day", users)
	leads = leads or team_leads()
	report_day = reports["dates"][0]
	row_filters = {"row_date": report_day, "status": "Warning"}
	win_filters = {"review_status": "Pending review", "removed_from_source": 0}
	if users is not None:
		row_filters["staff"] = ["in", users or [""]]
		win_filters["credited_to"] = ["in", users or [""]]
	return {
		"no_report": [
			{"team": t, "name": leads.get(t, {}).get("label", t)}
			for t, x in reports["teams"].items()
			if x["in"] < x["expected"]
		],
		"report_day": str(report_day),
		# Staff Profiles still waiting for a team
		"no_team": [{"user": s.user, "name": s.full_name or s.user} for s in _staff(team, scope) if not s.team],
		"warning_rows": frappe.db.count("Report Import Row", row_filters),
		"duplicate_claims": frappe.db.count("Partner Win", win_filters),
		# team leads' "Ask Operations to correct it" requests, still open
		"correction_requests": correction_requests_for(team, scope),
		# the company database: ownership checks, companies back in the pool, meetings with no outcome
		"central": central_flags(scope),
	}


def central_flags(scope: list[str] | None) -> dict:
	from vertex_outreach.central import lists
	from vertex_outreach.operations.scope import allowed_teams

	if scope is None:
		return lists.dashboard_flags()
	return {"needs_attention": len(lists.needing_attention(allowed_teams() or []))}


def correction_requests_for(team: str | None, scope: list[str] | None) -> list[dict]:
	from vertex_outreach.operations.daily_report import correction_requests

	if team == NO_TEAM_FILTER:
		return []
	if team:
		return correction_requests([team])
	allowed = allowed_teams()
	return correction_requests(None if allowed is None else allowed)


@frappe.whitelist()
def export_xlsx(date: str | None = None, team: str | None = None, period: str | None = "Day"):
	"""The table as an XLSX download."""
	data = get_dashboard(date=date, team=team, period=period)
	labels = [c["label"] for c in data["columns"]]
	sheet = [[_("Name"), _("Team"), *labels]]
	for r in data["rows"]:
		sheet.append([r["name"], r["team_label"] or _("No team"), *[r[c["metric"]] for c in data["columns"]]])
	sheet.append([_("Total"), "", *[data["totals"][c["metric"]] for c in data["columns"]]])
	title = f"Operations {data['from_date']}"
	if data["to_date"] != data["from_date"]:
		title += f" to {data['to_date']}"
	xlsx = make_xlsx(sheet, "Operations")
	frappe.response["filename"] = f"{title}.xlsx"
	frappe.response["filecontent"] = xlsx.getvalue()
	frappe.response["type"] = "binary"


# Number cards on the Operations workspace
# ----------------------------------------
# Today's numbers, from metrics.py and scoped like the dashboard. Someone without a dashboard role
# (a Daily Reporter) sees only their own.


def _card_users() -> list[str] | None:
	scope = allowed_users()
	return [frappe.session.user] if scope == [] else scope


def _card(metric: str) -> dict:
	day = getdate(today())
	users = _card_users()
	value = metrics.total(metrics.per_user(day, day, users).values())[metric]
	return {"value": value, "fieldtype": "Int"}


@frappe.whitelist()
def card_reports_in_today(filters=None) -> str:
	"""'X of Y': teams in scope with a report for today (the last working day on a weekend), of
	the teams expected to report. Someone who sees only some people sees their whole teams."""
	users = _card_users()
	if users is not None:
		teams = metrics.user_teams()
		mine = {teams.get(u) for u in users} - {"", None}
		users = [u for u, t in teams.items() if t in mine]
	reports = metrics.team_reports(getdate(today()), "Day", users)
	return _("{0} of {1}").format(reports["in"], reports["expected"])


@frappe.whitelist()
def card_slas_today(filters=None) -> dict:
	return _card("slas_signed")


@frappe.whitelist()
def card_portal_today(filters=None) -> dict:
	return _card("portal_given")


@frappe.whitelist()
def card_open_duplicate_claims(filters=None) -> dict:
	users = _card_users()
	win_filters = {"review_status": "Pending review", "removed_from_source": 0}
	if users is not None:
		win_filters["credited_to"] = ["in", users or [""]]
	return {"value": frappe.db.count("Partner Win", win_filters), "fieldtype": "Int"}
