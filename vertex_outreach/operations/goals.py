# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Goals: who may set them, how far along they are, and the Goals page's API.

A Vertex Goal is a target for a team or one person, on one metric from metrics.GOAL_METRICS, per
Day, Week (Monday to Sunday) or Month (calendar month). Every actual comes from metrics.py, so a
goal always agrees with the dashboard. "Today" is UK time (Europe/London).

Progress for a period:
- expected by today = target x working days elapsed (today included) / working days in the period
- status: Met (actual >= target), On pace (>= expected), Below concern (under the concern level,
  pro rata like expected), Slightly behind (>= 80% of expected), else Behind
"""

import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import cint, getdate

from vertex_outreach.meetings import only_for
from vertex_outreach.operations import metrics
from vertex_outreach.operations.scope import (
	OPERATIONS_DIRECTOR,
	TEAM_LEAD,
	allowed_teams,
	allowed_users,
	sees_everyone,
)

GOAL = "Vertex Goal"
TEAM, PERSON = "Team", "Person"
PERIODS = ("Day", "Week", "Month")
LONDON = ZoneInfo("Europe/London")
# set team goals and anyone's goals
GOAL_ADMIN_ROLES = (OPERATIONS_DIRECTOR, "Outreach Manager", "System Manager")
GOALS_PAGE_ROLES = GOAL_ADMIN_ROLES

MET, ON_PACE, SLIGHTLY_BEHIND, BEHIND, BELOW_CONCERN = (
	"Met",
	"On pace",
	"Slightly behind",
	"Behind",
	"Below concern",
)
# worst first, for one pill per person
STATUS_ORDER = (BELOW_CONCERN, BEHIND, SLIGHTLY_BEHIND, ON_PACE, MET)
SLIGHTLY_BEHIND_SHARE = 0.8
# expected values are fractions; exactly on a threshold counts as reaching it
EPSILON = 1e-9
GOAL_FIELDS = (
	"name",
	"title",
	"scope",
	"team",
	"user",
	"metric",
	"period",
	"target_value",
	"concern_value",
	"start_date",
	"end_date",
	"active",
	"notes",
)


def london_today(now: datetime | None = None) -> date:
	"""Today in the UK (`now`, an aware datetime, for tests)."""
	return (now or datetime.now(LONDON)).astimezone(LONDON).date()


# Periods and working days
# ------------------------


def working_days(start: date, end: date) -> int:
	"""Monday to Friday from `start` to `end`, both included."""
	if end < start:
		return 0
	days = (end - start).days + 1
	weeks, extra = divmod(days, 7)
	count = weeks * 5
	for i in range(extra):
		if (start + timedelta(days=weeks * 7 + i)).weekday() < 5:
			count += 1
	return count


def expected_share(day: date, period: str) -> float:
	"""The share of the period's working days elapsed by the end of `day`. A period with no
	working days (a Saturday's Day) is all due."""
	start, end = metrics.period_range(day, period)
	total = working_days(start, end)
	if not total:
		return 1.0
	return working_days(start, min(day, end)) / total


def remaining_working_days(day: date, period: str) -> int:
	"""Working days left in the period, today included; at least 1."""
	_start, end = metrics.period_range(day, period)
	return max(working_days(day, end), 1)


def status_for(actual: float, target: float, expected: float, concern_now: float | None) -> str:
	if actual >= target:
		return MET
	if actual >= expected - EPSILON:
		return ON_PACE
	if concern_now is not None and actual < concern_now - EPSILON:
		return BELOW_CONCERN
	if actual >= SLIGHTLY_BEHIND_SHARE * expected - EPSILON:
		return SLIGHTLY_BEHIND
	return BEHIND


def worst(statuses) -> str | None:
	statuses = [s for s in statuses if s]
	return min(statuses, key=STATUS_ORDER.index) if statuses else None


# Which goals apply
# -----------------


def applies(goal, start: date, end: date) -> bool:
	"""Active and running at some point between `start` and `end`."""
	return bool(
		cint(goal.active)
		and getdate(goal.start_date) <= end
		and (not goal.end_date or getdate(goal.end_date) >= start)
	)


def current_goals(day: date | None = None, filters: dict | None = None) -> list[dict]:
	"""Active goals running in their own period around `day`."""
	day = getdate(day or london_today())
	rows = frappe.get_all(
		GOAL,
		filters={"active": 1, "start_date": ["<=", day + timedelta(days=31)], **(filters or {})},
		fields=list(GOAL_FIELDS),
		order_by="scope desc, team, user, metric",
	)
	return [g for g in rows if applies(g, *metrics.period_range(day, g.period))]


def members(team: str) -> list[str]:
	from vertex_outreach.vertex_outreach.doctype.team.team import members as team_members

	return team_members(team)


def goal_users(goal) -> list[str]:
	return members(goal.team) if goal.scope == TEAM else [goal.user]


# Progress
# --------


class Actuals:
	"""metrics.per_user for each period type around one day, fetched once and shared by every
	goal (three grouped queries per period type)."""

	def __init__(self, day: date):
		self.day = day
		self._by_period: dict[str, dict] = {}

	def per_user(self, period: str) -> dict[str, dict]:
		if period not in self._by_period:
			self._by_period[period] = metrics.per_user(*metrics.period_range(self.day, period))
		return self._by_period[period]

	def total(self, period: str, metric: str, users: list[str]) -> int:
		key = metrics.GOAL_METRICS[metric]
		by_user = self.per_user(period)
		return sum(by_user.get(u, {}).get(key, 0) for u in users)


def progress(goal, day: date | None = None, actuals: Actuals | None = None, contributor: str | None = None) -> dict:
	"""Everything shown for a goal in the period around `day`."""
	day = getdate(day or london_today())
	actuals = actuals or Actuals(day)
	start, end = metrics.period_range(day, goal.period)
	target = cint(goal.target_value)
	users = goal_users(goal)
	actual = actuals.total(goal.period, goal.metric, users)
	share = expected_share(day, goal.period)
	expected = target * share
	concern = cint(goal.concern_value) or None
	concern_now = concern * share if concern else None
	left = max(target - actual, 0)
	out = {
		**{f: goal.get(f) for f in GOAL_FIELDS},
		"metric_label": _(metrics.GOAL_METRIC_LABELS.get(goal.metric, goal.metric)),
		"who": goal.team if goal.scope == TEAM else full_name(goal.user),
		"from_date": str(start),
		"to_date": str(end),
		"actual": actual,
		"percent": round(100 * actual / target) if target else 0,
		"expected": round(expected, 1),
		"status": status_for(actual, target, expected, concern_now),
		"left": left,
		"needed_per_day": math.ceil(left / remaining_working_days(day, goal.period)) if left else 0,
	}
	if contributor:
		out["contributed"] = actuals.total(goal.period, goal.metric, [contributor])
	return out


def full_name(user: str | None) -> str:
	if not user:
		return ""
	return frappe.db.get_value("User", user, "full_name") or user


def auto_title(goal) -> str:
	who = goal.team if goal.scope == TEAM else full_name(goal.user)
	label = metrics.GOAL_METRIC_LABELS.get(goal.metric, goal.metric or "")
	return _("{0} · {1} · {2} per {3}").format(who or "?", _(label), cint(goal.target_value),
		_((goal.period or "").lower()))


# Who may set goals
# -----------------


def is_goal_admin(user: str | None = None) -> bool:
	user = user or frappe.session.user
	return user == "Administrator" or not set(GOAL_ADMIN_ROLES).isdisjoint(frappe.get_roles(user))


def led_staff(user: str | None = None) -> list[str]:
	"""The people a Team Lead may set goals for: the staff they lead, not themselves."""
	user = user or frappe.session.user
	if TEAM_LEAD not in frappe.get_roles(user):
		return []
	return [u for u in allowed_users(user) or [] if u != user]


def edit_problem(goal, user: str | None = None) -> str | None:
	"""Why `user` may not create, change or delete `goal` as it is, or None."""
	user = user or frappe.session.user
	if is_goal_admin(user):
		return None
	if TEAM_LEAD not in frappe.get_roles(user):
		return _("Only the Operations Director, an Outreach Manager or a Team Lead can set goals.")
	if goal.scope != PERSON:
		return _("Only the Operations Director or an Outreach Manager can set team goals.")
	if goal.user not in led_staff(user):
		return _("You can set goals only for people in your own team.")
	return None


def check_can_edit(doc):
	"""The goal as saved before and as it will be: a Team Lead can't take over another team's
	goal by changing its person."""
	before = None if doc.is_new() else doc.get_doc_before_save()
	for goal in (before, doc):
		if goal is not None and (problem := edit_problem(goal)):
			raise frappe.PermissionError(problem)


def goal_query_conditions(user: str | None = None, doctype: str | None = None) -> str:
	"""Managers see every goal; a Team Lead their team's; anyone else their own and their team's."""
	user = user or frappe.session.user
	if sees_everyone(user):
		return ""
	users = allowed_users(user) or [user]
	teams = allowed_teams(user) or []
	if not teams:
		own = frappe.db.get_value("Staff Profile", user, "team")
		teams = [own] if own else []
	esc = frappe.db.escape
	person = f"(`tabVertex Goal`.`scope` = 'Person' and `tabVertex Goal`.`user` in ({', '.join(esc(u) for u in users)}))"
	if not teams:
		return person
	team = f"(`tabVertex Goal`.`scope` = 'Team' and `tabVertex Goal`.`team` in ({', '.join(esc(t) for t in teams)}))"
	return f"({person} or {team})"


def goal_permission(doc, ptype=None, user=None) -> bool | None:
	user = user or frappe.session.user
	if sees_everyone(user):
		return None
	# reading only: the controller (check_can_edit) explains what a Team Lead may change
	users = allowed_users(user) or [user]
	if doc.scope == PERSON:
		return not doc.user or doc.user in users
	teams = allowed_teams(user) or []
	own = frappe.db.get_value("Staff Profile", user, "team")
	return doc.team in {*teams, own} - {None}


# Notifications
# -------------


def notify(doc, changed: bool):
	"""A desk notification to the people the goal is for (the team's members and its lead, or
	the person), never to whoever saved it."""
	if doc.scope == TEAM:
		users = members(doc.team)
		lead = frappe.db.get_value("Team", doc.team, "team_lead")
		users = [*users, lead] if lead else users
	else:
		users = [doc.user]
	users = sorted({u for u in users if u and u != frappe.session.user})
	if not users:
		return
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	label = _(metrics.GOAL_METRIC_LABELS.get(doc.metric, doc.metric))
	per = _((doc.period or "").lower())
	if changed:
		subject = _("Goal changed: {0} is now {1} per {2} ({3})").format(label, doc.target_value, per,
			doc.team if doc.scope == TEAM else _("your goal"))
	else:
		subject = _("New goal: {0} {1} per {2} ({3})").format(doc.target_value, label, per,
			doc.team if doc.scope == TEAM else _("your goal"))
	enqueue_create_notification(
		users,
		{
			"type": "Alert",
			"document_type": GOAL,
			"document_name": doc.name,
			"subject": frappe.utils.escape_html(subject),
			"from_user": frappe.session.user,
		},
	)


# Copy last period's goals
# ------------------------

SAME_GOAL = ("scope", "team", "user", "metric", "period")


@frappe.whitelist(methods=["POST"])
def copy_last_period(period: str | None = None, date: str | None = None) -> dict:
	"""Copy the goals that ran last period but have ended into the current period (the same
	length: this Day, Week or Month). Ongoing goals carry on by themselves, and a goal already
	running this period is never copied twice. A Team Lead copies only goals they may set."""
	only_for((*GOAL_ADMIN_ROLES, TEAM_LEAD))
	day = getdate(date or london_today())
	periods = [period] if period in PERIODS else list(PERIODS)
	created, skipped = [], 0
	for p in periods:
		start, end = metrics.period_range(day, p)
		prev_start, prev_end = metrics.period_range(start - timedelta(days=1), p)
		goals = frappe.get_all(
			GOAL,
			filters={"active": 1, "period": p, "start_date": ["<=", prev_end]},
			fields=list(GOAL_FIELDS),
			order_by="creation",
		)
		running = {tuple(g.get(f) for f in SAME_GOAL) for g in goals if applies(g, start, end)}
		running.update(
			tuple(g.get(f) for f in SAME_GOAL)
			for g in frappe.get_all(GOAL, filters={"active": 1, "period": p, "start_date": [">=", start]},
				fields=list(GOAL_FIELDS))
			if applies(g, start, end)
		)
		for g in goals:
			same = tuple(g.get(f) for f in SAME_GOAL)
			if not applies(g, prev_start, prev_end) or same in running:
				continue
			if edit_problem(g):
				skipped += 1
				continue
			copy = frappe.get_doc(
				{
					"doctype": GOAL,
					**{f: g.get(f) for f in GOAL_FIELDS if f not in ("name", "title", "start_date", "end_date")},
					"title": None if g.title == auto_title(g) else g.title,
					"start_date": start,
					"end_date": end,
					"notes": g.notes,
				}
			)
			copy.insert()
			running.add(same)
			created.append(copy.name)
	return {"created": created, "skipped": skipped}


# The Goals page
# --------------


@frappe.whitelist()
def get_goals(date: str | None = None, period: str | None = None) -> dict:
	"""Current goals grouped by team (person goals under their team) with progress."""
	only_for(GOALS_PAGE_ROLES)
	day = getdate(date or london_today())
	filters = {"period": period} if period in PERIODS else {}
	goals = current_goals(day, filters)
	actuals = Actuals(day)
	teams = metrics.user_teams()
	groups: dict[str, dict] = {}
	for team in frappe.get_all("Team", filters={"active": 1}, pluck="name", order_by="name"):
		groups[team] = {"team": team, "goals": []}
	for g in goals:
		team = g.team if g.scope == TEAM else teams.get(g.user, "")
		groups.setdefault(team, {"team": team, "goals": []})["goals"].append(progress(g, day, actuals))
	ordered = sorted(groups.values(), key=lambda x: (not x["team"], x["team"]))
	for group in ordered:
		group["goals"].sort(key=lambda x: (x["scope"] != TEAM, x["who"].lower(), x["metric"]))
	return {
		"date": str(day),
		"period": period or "",
		"groups": ordered,
		"metrics": [{"value": k, "label": _(v)} for k, v in metrics.GOAL_METRIC_LABELS.items()],
	}


@frappe.whitelist(methods=["POST"])
def save_goal(values) -> dict:
	"""The Goals page's quick add and edit: saved through the document, so its rules apply."""
	values = frappe.parse_json(values)
	fields = [f for f in GOAL_FIELDS if f != "name" and f in values]
	if values.get("name"):
		doc = frappe.get_doc(GOAL, values["name"])
		doc.update({f: values[f] for f in fields})
		doc.save(ignore_version=False)
	else:
		doc = frappe.get_doc({"doctype": GOAL, **{f: values[f] for f in fields}})
		doc.insert()
	return {"name": doc.name, "title": doc.title}
