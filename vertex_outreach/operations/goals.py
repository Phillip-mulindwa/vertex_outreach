# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Goals: who may set them, how far along they are, and the Goals page's API.

A Vertex Goal is a target for one team, one person, every team (one goal that applies to each
active team separately) or the whole company (one target for all teams combined), on one metric
from metrics.GOAL_METRICS, per Day, Week (Monday to Sunday) or Month (calendar month).

resolve() is the one place that decides which goals apply: each team's effective goal per metric
and period (its own Team goal first, then the Every team goal, so a team created later inherits it),
the company goal, and each person's goals. Progress, My Work, the team standings, the dashboard and
its needs-attention panel all read goals through it. Every actual comes from metrics.py, so a
goal always agrees with the dashboard. "Today" is UK time (Europe/London).

Progress for a period:
- expected by today = target x working days elapsed (today included) / working days in the period
- status: Met (actual >= target), On pace (>= expected), Below concern (under the concern level,
  pro rata like expected), Slightly behind (>= 80% of expected), else Behind
"""

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import frappe

from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user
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
TEAM, PERSON, EVERY_TEAM, COMPANY = "Team", "Person", "Every team", "Whole company"
SCOPES = (TEAM, PERSON, EVERY_TEAM, COMPANY)
UNIVERSAL = (EVERY_TEAM, COMPANY)
# only these set goals for every team or the whole company
UNIVERSAL_ROLES = (OPERATIONS_DIRECTOR, "Outreach Manager")
PERIODS = ("Day", "Week", "Month")
LONDON = ZoneInfo("Europe/London")
# set team goals and anyone's goals
GOAL_ADMIN_ROLES = (OPERATIONS_DIRECTOR, "Outreach Manager", "System Manager")
# the Goals page: the managers set goals; team users read their own team's (and the company's) only
GOALS_PAGE_ROLES = (*GOAL_ADMIN_ROLES, "Team Lead", "Daily Reporter")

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


def current_goals(day: date | None = None, filters: dict | None = None, start: date | None = None,
	end: date | None = None) -> list[dict]:
	"""The goals as set (not resolved per team), newest first: running in their own period around
	`day`, or at some point between `start` and `end` when given."""
	day = getdate(day or london_today())
	rows = frappe.get_all(
		GOAL,
		filters={"active": 1, "start_date": ["<=", end or day + timedelta(days=31)], **(filters or {})},
		fields=list(GOAL_FIELDS),
		order_by="start_date desc, creation desc",
	)
	if start:
		return [g for g in rows if applies(g, start, end)]
	return [g for g in rows if applies(g, *metrics.period_range(day, g.period))]


def active_teams() -> list[str]:
	return metrics.shared(("active_teams",), lambda: frappe.get_all("Team", filters={"active": 1}, pluck="name",
		order_by="name"))


def members(team: str) -> list[str]:
	from vertex_outreach.vertex_outreach.doctype.team.team import members as team_members

	return list(metrics.shared(("members", team), lambda: team_members(team)))


def company_members() -> list[str]:
	"""Everyone in an active team: the company total is the sum of the team totals."""
	return sorted({u for t in active_teams() for u in members(t)})


def goal_users(goal) -> list[str]:
	if goal.scope in (TEAM, EVERY_TEAM):
		return members(goal.team) if goal.get("team") else []
	if goal.scope == COMPANY:
		return company_members()
	return [goal.user]


# Effective goals
# ---------------


@dataclass
class Effective:
	"""Which goals apply. Keys are (metric, period); each value is one goal row. A team's goal
	inherited from an Every team goal is a copy with `team` set and `inherited_from` its name."""

	teams: dict = field(default_factory=dict)  # {team: {(metric, period): goal}}
	company: dict = field(default_factory=dict)  # {(metric, period): goal}
	people: dict = field(default_factory=dict)  # {user: {(metric, period): goal}}
	# {Every team goal: {"applies_to": [teams], "overridden_by": {team: its own goal}}}
	every_team: dict = field(default_factory=dict)

	def team_goals(self, team: str) -> list[dict]:
		return list(self.teams.get(team, {}).values())

	def person_goals(self, user: str) -> list[dict]:
		return list(self.people.get(user, {}).values())


def resolve(day: date | None = None, start: date | None = None, end: date | None = None) -> Effective:
	"""The effective goals: running in their own period around `day`, or between `start` and `end`.

	- each active team, per (metric, period): its own Team goal, else the Every team goal. A Team
	  goal for the same metric and period overrides the Every team goal for that team only, and a
	  team created later inherits it.
	- the Whole company goal per (metric, period), counted from all teams combined
	- each person's own goals
	When two goals of the same kind cover the same key, the newest (latest start) applies."""
	rows = current_goals(day, start=start, end=end)
	teams = active_teams()
	eff = Effective(teams={t: {} for t in teams})
	every = []
	for g in rows:  # newest first: the first per key wins
		key = (g.metric, g.period)
		if g.scope == TEAM and g.team in eff.teams:
			eff.teams[g.team].setdefault(key, g)
		elif g.scope == PERSON:
			eff.people.setdefault(g.user, {}).setdefault(key, g)
		elif g.scope == COMPANY:
			eff.company.setdefault(key, g)
		elif g.scope == EVERY_TEAM:
			every.append(g)
	for g in every:
		key = (g.metric, g.period)
		entry = eff.every_team.setdefault(g.name, {"applies_to": [], "overridden_by": {}})
		for t in teams:
			own = eff.teams[t].get(key)
			if own is None:
				eff.teams[t][key] = frappe._dict(g, team=t, inherited_from=g.name,
					title=f"{display_title(g)} ({team_label(t)})")
				entry["applies_to"].append(t)
			elif own.scope == TEAM:
				entry["overridden_by"][t] = own.name
	return eff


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

	def per_team(self, period: str) -> dict[str, dict]:
		key = ("team", period)
		if key not in self._by_period:
			self._by_period[key] = metrics.per_team(*metrics.period_range(self.day, period))
		return self._by_period[key]

	def team_total(self, period: str, metric: str, teams: list[str]) -> int:
		"""Summed over the records recorded for `teams` (whoever is in them now)."""
		key = metrics.GOAL_METRICS[metric]
		by_team = self.per_team(period)
		return sum(metrics.team_total(by_team, t, key) for t in teams)


def progress(goal, day: date | None = None, actuals: Actuals | None = None, contributor: str | None = None) -> dict:
	"""Everything shown for a goal in the period around `day`."""
	day = getdate(day or london_today())
	actuals = actuals or Actuals(day)
	start, end = metrics.period_range(day, goal.period)
	target = cint(goal.target_value)
	users = goal_users(goal)
	if goal.scope in (TEAM, EVERY_TEAM) and goal.get("team"):
		actual = actuals.team_total(goal.period, goal.metric, [goal.team])
	elif goal.scope == COMPANY:
		actual = actuals.team_total(goal.period, goal.metric, active_teams())
	else:
		actual = actuals.total(goal.period, goal.metric, users)
	share = expected_share(day, goal.period)
	expected = target * share
	concern = cint(goal.concern_value) or None
	concern_now = concern * share if concern else None
	left = max(target - actual, 0)
	out = {
		**{f: goal.get(f) for f in GOAL_FIELDS},
		"metric_label": _(metrics.GOAL_METRIC_LABELS.get(goal.metric, goal.metric)),
		"title": display_title(goal),
		"who": who(goal),
		"inherited_from": goal.get("inherited_from"),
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


def team_label(team: str | None) -> str:
	from vertex_outreach.operations.setup import display_team

	return display_team(team)


def who(goal, stored: bool = False) -> str:
	"""Who the goal is for, as shown: a team by its lead ("Tess's team"). `stored`: the team's
	stored name, for the saved title (which must not change when a team gets a new lead)."""
	if goal.scope == TEAM or (goal.scope == EVERY_TEAM and goal.get("team")):
		return goal.team if stored else team_label(goal.team)
	if goal.scope in UNIVERSAL:
		return _(goal.scope)
	return full_name(goal.user)


def auto_title(goal, stored: bool = True) -> str:
	label = metrics.GOAL_METRIC_LABELS.get(goal.metric, goal.metric or "")
	return _("{0} · {1} · {2} per {3}").format(who(goal, stored=stored) or "?", _(label), cint(goal.target_value),
		_((goal.period or "").lower()))


def display_title(goal) -> str:
	"""The title as shown: an automatic title names the team by its lead; a typed one is kept."""
	if goal.get("inherited_from") or not goal.title or goal.title == auto_title(goal):
		return goal.title if goal.get("inherited_from") else auto_title(goal, stored=False)
	return goal.title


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
	if goal.scope in UNIVERSAL:
		if user == "Administrator" or not set(UNIVERSAL_ROLES).isdisjoint(frappe.get_roles(user)):
			return None
		return _("Only the Operations Director or an Outreach Manager can set goals for every team or the whole company.")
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
	"""Managers see every goal; a Team Lead their team's; anyone else their own and their team's.
	Every team and Whole company goals apply to everyone, so everyone sees them."""
	user = user or frappe.session.user
	if sees_everyone(user):
		return ""
	universal = "`tabVertex Goal`.`scope` in ('Every team', 'Whole company')"
	users = allowed_users(user) or [user]
	teams = allowed_teams(user) or []
	if not teams:
		own = team_of_user(user)
		teams = [own] if own else []
	esc = frappe.db.escape
	person = f"(`tabVertex Goal`.`scope` = 'Person' and `tabVertex Goal`.`user` in ({', '.join(esc(u) for u in users)}))"
	if not teams:
		return f"({person} or {universal})"
	team = f"(`tabVertex Goal`.`scope` = 'Team' and `tabVertex Goal`.`team` in ({', '.join(esc(t) for t in teams)}))"
	return f"({person} or {team} or {universal})"


def goal_permission(doc, ptype=None, user=None) -> bool | None:
	user = user or frappe.session.user
	if sees_everyone(user):
		return None
	# reading only: the controller (check_can_edit) explains what a Team Lead may change
	if doc.scope in UNIVERSAL:
		return True
	users = allowed_users(user) or [user]
	if doc.scope == PERSON:
		return not doc.user or doc.user in users
	teams = allowed_teams(user) or []
	own = team_of_user(user)
	return doc.team in {*teams, own} - {None}


# Notifications
# -------------


def notify(doc, changed: bool):
	"""A desk notification to the people the goal is for (the team's members and its lead, or
	the person; every team lead for an Every team or Whole company goal), never to whoever saved
	it."""
	if doc.scope in UNIVERSAL:
		users = frappe.get_all("Team", filters={"active": 1, "team_lead": ["is", "set"]}, pluck="team_lead")
	elif doc.scope == TEAM:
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
			audience(doc))
	else:
		subject = _("New goal: {0} {1} per {2} ({3})").format(doc.target_value, label, per, audience(doc))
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


def audience(doc) -> str:
	if doc.scope == TEAM:
		return team_label(doc.team)
	if doc.scope == EVERY_TEAM:
		return _("for each team")
	if doc.scope == COMPANY:
		return _("for the whole company")
	return _("your goal")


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
	key = metrics.cache_key("goals", day, period, frappe.session.user)

	def compute():
		with metrics.shared_reads():
			return _goals_page(day, period)

	return metrics.cached(key, compute)


def _goals_page(day: date, period: str | None) -> dict:
	filters = {"period": period} if period in PERIODS else {}
	goals = [g for g in current_goals(day) if not filters or g.period == filters["period"]]
	eff = resolve(day)
	actuals = Actuals(day)
	teams = metrics.user_teams()
	universal = {COMPANY: {"team": "", "kind": COMPANY, "goals": []}, EVERY_TEAM: {"team": "", "kind": EVERY_TEAM, "goals": []}}
	groups: dict[str, dict] = {}
	for team in active_teams():
		groups[team] = {"team": team, "kind": TEAM, "goals": []}
	for g in goals:
		if g.scope == EVERY_TEAM:
			# no progress of its own: each team's progress is under the team
			row = {**{f: g.get(f) for f in GOAL_FIELDS}, "metric_label": _(metrics.GOAL_METRIC_LABELS.get(g.metric, g.metric)),
				"who": who(g), **eff.every_team.get(g.name, {"applies_to": [], "overridden_by": {}})}
			universal[EVERY_TEAM]["goals"].append(row)
			continue
		if g.scope == COMPANY:
			universal[COMPANY]["goals"].append(progress(g, day, actuals))
			continue
		team = g.team if g.scope == TEAM else teams.get(g.user, "")
		groups.setdefault(team, {"team": team, "kind": TEAM, "goals": []})["goals"].append(progress(g, day, actuals))
	# what each team inherits from an Every team goal, under the team
	for team, by_key in eff.teams.items():
		for g in by_key.values():
			if g.get("inherited_from") and (not filters or g.period == filters["period"]) and team in groups:
				groups[team]["goals"].append(progress(g, day, actuals))
	from vertex_outreach.operations.setup import team_leads

	leads = team_leads()
	ordered = sorted(groups.values(), key=lambda x: (not x["team"], x["team"]))
	for group in ordered:
		group["label"] = leads.get(group["team"], {}).get("label", group["team"])
		group["goals"].sort(key=lambda x: (x["scope"] == PERSON, x["who"].lower(), x["metric"]))
	# Whole company and Every team goals first, then each team
	ordered = [u for u in universal.values() if u["goals"]] + ordered
	can_edit = sees_everyone()
	if not can_edit:
		from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

		own = team_of_user(frappe.session.user)
		ordered = [g for g in ordered if g["kind"] != TEAM or (own and g["team"] == own)]
	return {
		# team users read only: no Add goal or Copy last period
		"can_edit": can_edit,
		"date": str(day),
		"period": period or "",
		"groups": ordered,
		"metrics": [{"value": k, "label": _(v)} for k, v in metrics.GOAL_METRIC_LABELS.items()],
		"active_teams": len(active_teams()),
		"team_labels": {t: x["label"] for t, x in leads.items()},
		"can_set_universal": frappe.session.user == "Administrator"
		or not set(UNIVERSAL_ROLES).isdisjoint(frappe.get_roles()),
	}


def running_challenge(day: date, user: str) -> dict | None:
	"""The running goal with an end date that ends soonest, among the goals `user` may read (the
	rail's challenge card). None for someone who may read no goals (the VA Manager)."""
	if not frappe.has_permission(GOAL, "read", user=user):
		return None
	rows = frappe.get_list(
		GOAL,
		filters=[["active", "=", 1], ["end_date", "is", "set"], ["start_date", "<=", day], ["end_date", ">=", day]],
		fields=["name", "title", "start_date", "end_date"],
		order_by="end_date asc, start_date desc",
		limit=1,
		user=user,
	)
	return rows[0] if rows else None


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
