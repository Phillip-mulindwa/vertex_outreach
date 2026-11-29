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
	team_filter = ["is", "not set"] if team == NO_TEAM_FILTER else team
	in_team = frappe.get_all("Staff Profile", filters={"team": team_filter}, pluck="user")
	return sorted(set(in_team) & set(scope)) if scope is not None else in_team


def _clean_period(period: str | None) -> str:
	return period if period in PERIODS else "Day"


@frappe.whitelist()
def get_dashboard(date: str | None = None, team: str | None = None, period: str | None = "Day") -> dict:
	"""Rows per staff member with every metric, a totals row, and the Needs attention panel."""
	only_for(DASHBOARD_ROLES)
	day = getdate(date or today())
	period = _clean_period(period)
	team = team or None
	scope = allowed_users()
	key = metrics.cache_key("dashboard", day, team, period, scope)
	return metrics.cached(key, lambda: _build(day, team, period, scope))


def _build(day, team, period, scope) -> dict:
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
	for r in rows:
		# Missing: Active and no report in the period. On leave is shown but never missing.
		r["missing"] = r["status"] == ACTIVE and not r["report_in"]
	rows.sort(key=lambda r: (not r["missing"], -r["meetings_held"], r["name"].lower()))
	expected = [r for r in rows if r["status"] == ACTIVE]
	report_times = first_report_times(day, users) if period == "Day" else {}
	for r in rows:
		r["report_at"] = report_times.get(r["user"])
	panels = goal_panels(day, period, team, scope, rows)
	for card in panels["team_cards"]:
		members = [r for r in expected if r["team"] == card["team"]]
		card["reports_in"] = sum(1 for r in members if r["report_in"])
		card["reports_expected"] = len(members)
		card["missing"] = sum(1 for r in members if r["missing"])
		lead = frappe.db.get_value("Team", card["team"], "team_lead")
		card["lead_name"] = (frappe.db.get_value("User", lead, "full_name") or lead) if lead else None
	sla = panels["sla_card"]
	sla_left = max((sla["target"] or 0) - sla["actual"], 0)
	prev_from, prev_to = metrics.period_range(from_date - timedelta(days=1), period)
	return {
		"date": str(day),
		"period": period,
		"from_date": str(from_date),
		"to_date": str(to_date),
		"team": team,
		"teams": team_options(),
		"no_team_filter": NO_TEAM_FILTER,
		"columns": [{"metric": m, "label": _(metrics.METRIC_LABELS[m])} for m in metrics.METRICS],
		"rows": rows,
		"totals": metrics.total(rows),
		"reports": {"in": sum(1 for r in expected if r["report_in"]), "expected": len(expected)},
		"attention": {**needs_attention(day, team, scope), "goals_below_concern": panels["below_concern"]},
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
		"signed_no_portal": signed_without_portal(users),
	}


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
	return {r.staff: r.at.strftime("%H:%M") for r in rows if r.at}


def meetings_by_day(day, users: list[str] | None) -> list[dict]:
	"""Held meetings by type for each day of the week (Monday to Sunday) around `day`."""
	start, end = metrics.period_range(day, "Week")
	days = {start + timedelta(days=i): {"new": 0, "second": 0, "follow_up": 0} for i in range(7)}
	for (_user, d), m in metrics.per_user_date(start, end, users).items():
		for k in ("new", "second", "follow_up"):
			days[d][k] += m[k]
	return [{"date": str(d), **v} for d, v in sorted(days.items())]


def signed_without_portal(users: list[str] | None) -> int:
	"""Partners with a counted SLA (credited to someone in view) and no counted portal access."""
	where, values = metrics._where(metrics.WIN, "2000-01-01", "2999-12-31", users)
	return frappe.db.sql(
		f"""select count(distinct `partner`) from `tabPartner Win`
		where {where} and `win_type` = 'SLA signed' and `partner` not in (
			select `partner` from `tabPartner Win` where {metrics.BASE[metrics.WIN]}
			and `win_type` = 'Portal access given' and `partner` is not null)""",  # noqa: S608
		values,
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
	per_team = metrics.per_team(from_date, to_date, _users_for(team, scope))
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
	from_date, to_date = metrics.period_range(getdate(date or today()), _clean_period(period))
	scope = allowed_users()
	if user:
		if scope is not None and user not in scope:
			raise frappe.PermissionError(_("You can only see your own team's numbers."))
		users = [user]
	else:
		users = _users_for(team or None, scope)
	rows = metrics.records(metric, from_date, to_date, users)
	names = dict(frappe.get_all("User", filters={"name": ["in", list({r.user for r in rows}) or [""]]},
		fields=["name", "full_name"], as_list=True))
	for r in rows:
		r["staff"] = names.get(r.user) or r.user
		r["day"] = str(r.day) if r.day else None
	return {"metric": metric, "label": _(metrics.METRIC_LABELS[metric]), "records": rows}


def needs_attention(day, team, scope) -> dict:
	"""Active staff with no report for the day, rows with warnings that day, open duplicate claims."""
	users = _users_for(team, scope)
	active = [s for s in _staff(team, scope) if s.status == "Active"]
	reported = set(
		frappe.get_all(
			"Report Import Row",
			filters={"row_date": day, "status": ["in", ["Imported", "Updated", "Warning", "Duplicate"]],
				"staff": ["in", [s.user for s in active] or [""]]},
			pluck="staff",
			distinct=True,
		)
	)
	row_filters = {"row_date": day, "status": "Warning"}
	win_filters = {"review_status": "Pending review", "removed_from_source": 0}
	if users is not None:
		row_filters["staff"] = ["in", users or [""]]
		win_filters["credited_to"] = ["in", users or [""]]
	return {
		"no_report": [
			{"user": s.user, "name": s.full_name or s.user} for s in active if s.user not in reported
		],
		# Staff Profiles still waiting for a team
		"no_team": [{"user": s.user, "name": s.full_name or s.user} for s in _staff(team, scope) if not s.team],
		"warning_rows": frappe.db.count("Report Import Row", row_filters),
		"duplicate_claims": frappe.db.count("Partner Win", win_filters),
	}


@frappe.whitelist()
def export_xlsx(date: str | None = None, team: str | None = None, period: str | None = "Day"):
	"""The table as an XLSX download."""
	data = get_dashboard(date=date, team=team, period=period)
	labels = [c["label"] for c in data["columns"]]
	sheet = [[_("Name"), _("Team"), *labels]]
	for r in data["rows"]:
		sheet.append([r["name"], r["team"] or _("No team"), *[r[c["metric"]] for c in data["columns"]]])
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
	"""'X of Y': Active staff in scope with a report for today, of all Active staff in scope."""
	day = getdate(today())
	users = _card_users()
	filters = {"status": ACTIVE}
	if users is not None:
		filters["user"] = ["in", users or [""]]
	active = frappe.get_all("Staff Profile", filters=filters, pluck="user")
	reported = metrics.per_user(day, day, active or [""])
	count = sum(1 for u in active if reported.get(u, {}).get("report_in"))
	return _("{0} of {1}").format(count, len(active))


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
