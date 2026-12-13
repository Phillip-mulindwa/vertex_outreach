# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Team standings: teams ranked against their own goals for meetings held, SLAs signed and portal
access given, for a day, week or month.

- Score (per team, per metric) = actual / the goal target pro-rated to the working days elapsed,
  capped (150% by default) so one huge day can't lock first place. Only teams with an active Team
  goal for a metric are ranked for it; the rest show "—".
- A goal set for another period is scaled by working days (a weekly goal of 10 is 2 a day, or
  about 42 for a month of 21 working days), so every period can be ranked.
- Overall = the average of a team's metric scores (only metrics it has goals for).
- Positions: equal scores share a position unless the raw total separates them (1st, 1st, 3rd).
- Zones: the last place in each ranking is red, the others green; a last-placed team that is on
  pace (score >= 100% by default) is amber, so a team meeting its goal never shows as failing.
  The cap, the number of red places, the on-pace level and that exception are Outreach Settings.

The race (the dashboard's hero) has a tab per metric: meetings, new, second, SLAs and portal. For
the chosen metric each lane shows the period's progress against that period's target ("10 of 16
today", "Week so far: 30 of 80 (16 a day)"), and the headline the same metric for the whole company
(the Whole company goal, else the sum of the teams' goals).

Staff see the team standings and only their own position in their team. Individual positions of
everyone (the people block) are only returned to managers who see everyone."""

import math

from dataclasses import dataclass, field
from datetime import date

import frappe

from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user
from frappe import _
from frappe.utils import cint, flt, getdate

from vertex_outreach.operations import goals, metrics
from vertex_outreach.operations.scope import sees_everyone

STANDING_METRICS = ("meetings_held", "slas_signed", "portal_given")
# the race's tabs, in order
RACE_METRICS = ("meetings_held", "new", "second", "slas_signed", "portal_given")
RACE_LABELS = {"meetings_held": "Meetings", "new": "New", "second": "Second", "slas_signed": "SLAs",
	"portal_given": "Portal"}
DEFAULT_PERIOD = "Week"
GREEN, AMBER, RED = "green", "amber", "red"


@dataclass
class Rules:
	cap: float = 1.5  # the most a single score can count for
	red_places: int = 1  # how many of the bottom places are red
	on_pace: float = 1.0  # score at or above this is on pace
	amber_when_on_pace: bool = True  # a red-placed team on pace is amber instead

	@classmethod
	def from_settings(cls) -> "Rules":
		"""Outreach Settings, with the defaults above for anything never saved (a loaded Single
		would read an unsaved Check as 0, so the stored values are read directly)."""
		stored = stored_settings()

		def setting(fieldname, default):
			value = stored.get(fieldname)
			return default if value is None or value == "" else value

		return cls(
			cap=(flt(setting("standings_score_cap", 150)) / 100) or 1.5,
			red_places=max(cint(setting("standings_red_places", 1)), 0),
			on_pace=(flt(setting("standings_on_pace", 100)) / 100) or 1.0,
			amber_when_on_pace=bool(cint(setting("standings_amber_when_on_pace", 1))),
		)


def stored_settings() -> dict[str, str]:
	"""{fieldname: value} of the standings settings saved in Outreach Settings."""
	return dict(
		frappe.db.sql(
			"""select `field`, `value` from `tabSingles`
			where `doctype` = 'Outreach Settings' and `field` like 'standings%%'"""
		)
	)


@dataclass
class Entry:
	"""One team (or person) in one ranking."""

	key: str
	score: float | None  # None: not ranked (no goal)
	raw: float = 0
	position: int | None = None
	zone: str | None = None
	extra: dict = field(default_factory=dict)


# The ranking rules (pure, no database)
# -------------------------------------


def score(actual: float, expected: float, cap: float) -> float | None:
	"""actual / pro-rated goal, capped; None when nothing is expected (no goal)."""
	if expected <= 0:
		return None
	return min(actual / expected, cap)


def rank(entries: list[Entry], rules: Rules) -> list[Entry]:
	"""Positions and zones for the entries that have a score; the others keep None. Sorted best
	first, unranked last."""
	ranked = sorted(
		(e for e in entries if e.score is not None),
		key=lambda e: (-round(e.score, 9), -e.raw, e.key),
	)
	previous, position = None, 0
	for i, e in enumerate(ranked, start=1):
		this = (round(e.score, 9), e.raw)
		if this != previous:
			position = i
		e.position, previous = position, this
	if ranked:
		# the bottom `red_places` distinct positions, never all of them: when everyone ties,
		# nobody is last
		distinct = sorted({e.position for e in ranked})
		red_from = distinct[-min(rules.red_places, len(distinct) - 1)] if rules.red_places and len(distinct) > 1 else None
		for e in ranked:
			if red_from is not None and e.position >= red_from:
				on_pace = e.score >= rules.on_pace - goals.EPSILON
				e.zone = AMBER if (rules.amber_when_on_pace and on_pace) else RED
			else:
				e.zone = GREEN
	return ranked + [e for e in entries if e.score is None]


def average(scores: list[float | None]) -> float | None:
	values = [s for s in scores if s is not None]
	return sum(values) / len(values) if values else None


def ordinal(n: int | None) -> str:
	if not n:
		return "—"
	suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
	return f"{n}{suffix}"


# Goals for the period
# --------------------


def scaled_target(goal, day: date, period: str) -> float:
	"""The goal's target for `period` around `day`: as set when its period matches, otherwise
	scaled by working days."""
	target = flt(goal.target_value)
	if goal.period == period:
		return target
	wanted_days = goals.working_days(*metrics.period_range(day, period))
	if goal.period == "Day":
		# a daily goal × the working days of the week or month (never 0 because `day` is a Saturday)
		return target * wanted_days
	own = goals.working_days(*metrics.period_range(day, goal.period))
	wanted = goals.working_days(*metrics.period_range(day, period))
	if not own:
		return 0
	return target * wanted / own


def pick_goal(candidates: list, period: str):
	"""One goal per metric: the one set for this period, else any other (the latest)."""
	if not candidates:
		return None
	same = [g for g in candidates if g.period == period]
	return (same or candidates)[0]


def effective(eff, owner: str, kind: str, period: str, wanted=STANDING_METRICS) -> dict[str, dict]:
	"""{metric: goal} for one team or person, one goal per metric in `wanted` (the one set for
	this period, else one scaled from another period)."""
	by_key = (eff.teams if kind == "team" else eff.people).get(owner, {})
	out = {}
	for metric in wanted:
		goal = pick_goal([g for (m, _p), g in by_key.items() if m == metric], period)
		if goal and cint(goal.target_value) > 0:
			out[metric] = goal
	return out


# Building the standings
# ----------------------


def build(day: date, period: str, viewer: str, rules: Rules | None = None) -> dict:
	rules = rules or Rules.from_settings()
	from_date, to_date = metrics.period_range(day, period)
	share = goals.expected_share(day, period)
	by_user = metrics.per_user(from_date, to_date)
	teams = goals.active_teams()
	team_members = {t: goals.members(t) for t in teams}
	# a team's numbers: the records recorded for it (moving people never moves them)
	by_team = metrics.per_team(from_date, to_date, teams=teams)
	eff = goals.resolve(day, from_date, to_date)
	team_goals = {(t, m): g for t in teams for m, g in effective(eff, t, "team", period).items()}

	def total(team, metric):
		return metrics.team_total(by_team, team, metrics.GOAL_METRICS[metric])

	cells: dict[str, dict[str, dict]] = {t: {} for t in teams}
	per_metric: dict[str, list[Entry]] = {}
	for metric in STANDING_METRICS:
		entries = []
		for t in teams:
			actual = total(t, metric)
			goal = team_goals.get((t, metric))
			target = scaled_target(goal, day, period) if goal else 0
			expected = target * share
			cell = {
				"actual": actual,
				"target": round(target, 1) if goal else None,
				"expected": round(expected, 1) if goal else None,
				"score": score(actual, expected, rules.cap) if goal else None,
				"goal": goal.name if goal else None,
			}
			cells[t][metric] = cell
			entries.append(Entry(t, cell["score"], raw=actual))
		for e in rank(entries, rules):
			cells[e.key][metric].update(position=e.position, zone=e.zone)
		per_metric[metric] = entries

	overall = [
		Entry(
			t,
			average([cells[t][m]["score"] for m in STANDING_METRICS]),
			raw=sum(cells[t][m]["actual"] for m in STANDING_METRICS if cells[t][m]["score"] is not None),
		)
		for t in teams
	]
	ranked = rank(overall, rules)
	my_team = team_of_user(viewer)
	from vertex_outreach.operations.setup import team_labels

	labels = team_labels()
	rows = [
		{
			"team": e.key,
			"label": labels.get(e.key, e.key),
			"position": e.position,
			"position_label": ordinal(e.position),
			"score": None if e.score is None else round(100 * e.score),
			# how far along the whole period's goal: the score times the share of it due by now
			"progress": None if e.score is None else round(100 * e.score * share),
			"zone": e.zone,
			# the bar's colour against the pace line (the score is actual / where the team should be by now)
			"pace_zone": None if e.score is None else pace_zone(e.score, 1),
			"mine": e.key == my_team,
			"metrics": {
				m: {
					**cells[e.key][m],
					"score": None if cells[e.key][m]["score"] is None else round(100 * cells[e.key][m]["score"]),
					"position_label": ordinal(cells[e.key][m]["position"]),
				}
				for m in STANDING_METRICS
			},
		}
		for e in ranked
	]
	race_cells, headline = race(day, period, teams, by_team, eff, share, rules)
	for r in rows:
		r["race"] = race_cells[r["team"]]
		# "33 held of 43 booked" on the ranking card
		r["meetings_booked"] = by_team.get(r["team"], metrics.empty())["meetings_booked"]
	out = {
		"date": str(day),
		"period": period,
		"from_date": str(from_date),
		"to_date": str(to_date),
		"metrics": [{"metric": m, "label": _(metrics.GOAL_METRIC_LABELS[m])} for m in STANDING_METRICS],
		"race_metrics": [{"metric": m, "label": _(RACE_LABELS[m])} for m in RACE_METRICS],
		"headline": headline,
		"rows": rows,
		"pace": round(100 * share),  # where a team on pace is by today, as a share of the goal
		"my_team": my_team,
		"me": None,
	}
	if my_team in team_members:
		people = rank_people(day, period, my_team, team_members[my_team], cells[my_team], by_user, share, rules, eff)
		mine = next((p for p in people if p.key == viewer), None)
		if mine and mine.position and mine.score:
			out["me"] = {
				"position": mine.position,
				"position_label": ordinal(mine.position),
				"of": len(people),  # the team, placed or not
				"team": my_team,
				"basis": mine.extra["basis"],
			}
	if sees_everyone(viewer):
		out["people"] = {
			t: [
				{
					"user": p.key,
					"name": goals.full_name(p.key),
					"position": p.position,
					"position_label": ordinal(p.position),
					"score": None if p.score is None else round(100 * p.score),
					"basis": p.extra["basis"],
				}
				for p in rank_people(day, period, t, team_members[t], cells[t], by_user, share, rules, eff)
			]
			for t in teams
		}
	return out


# The race: one metric at a time
# ------------------------------


def _n(value):
	value = flt(value, 1)
	return int(value) if value == int(value) else value


AMBER_BAND = 0.15  # within 15% below pace is amber; further below is red


def pace_zone(actual, expected) -> str | None:
	"""The bar's colour against the pace line: green at or ahead of it, amber within 15% below, red further
	below. None without a goal."""
	if not expected or expected <= 0:
		return None
	ratio = flt(actual) / expected
	if ratio >= 1 - goals.EPSILON:
		return GREEN
	return AMBER if ratio >= 1 - AMBER_BAND - goals.EPSILON else RED


def pace_words(actual, expected) -> str:
	"""'3 behind pace', '2 ahead of pace' or 'on pace' (whole records: 2.4 expected and 1 done is 2 behind)."""
	gap = flt(expected) - flt(actual)
	if gap > goals.EPSILON:
		return _("{0} behind pace").format(math.ceil(gap - goals.EPSILON))
	if -gap >= 1:
		return _("{0} ahead of pace").format(math.floor(-gap + goals.EPSILON))
	return _("on pace")


PERIOD_WORDS = {"Day": "today", "Week": "this week", "Month": "this month"}


def lane_text(actual, target, period: str, per_day=None, expected=None) -> str:
	"""The line under each bar: '9 of 16 today · 3 behind pace'; '30 of 80 this week · on pace'."""
	when = _(PERIOD_WORDS.get(period, "so far"))
	if target is None:
		return _("{0} {1}, no goal").format(_n(actual), when)
	text = _("{0} of {1} {2}").format(_n(actual), _n(target), when)
	return f"{text} · {pace_words(actual, expected)}" if expected is not None else text


def race(day, period: str, teams, by_team, eff, share: float, rules: Rules) -> tuple[dict, dict]:
	"""({team: {metric: lane}}, {metric: headline}) for the race's tabs. A lane is the team's
	actual against its goal for the period (a goal of another period scaled by working days), its
	place on that metric and the text shown; the headline is the whole company's actual against
	the Whole company goal, else the sum of the teams' goals."""
	from_date, to_date = metrics.period_range(day, period)
	days = goals.working_days(from_date, to_date) or 1
	left_days = goals.remaining_working_days(day, period) or 1
	cells: dict[str, dict] = {t: {} for t in teams}
	headline = {}
	team_goals = {t: effective(eff, t, "team", period, RACE_METRICS) for t in teams}
	for metric in RACE_METRICS:
		key = metrics.GOAL_METRICS[metric]
		entries = []
		for t in teams:
			actual = metrics.team_total(by_team, t, key)
			goal = team_goals[t].get(metric)
			target = scaled_target(goal, day, period) if goal else None
			expected = (target or 0) * share
			cell = {
				"actual": actual,
				"target": _n(target) if target else None,
				"per_day": _n(target / days) if target else None,
				"progress": min(100, round(100 * actual / target)) if target else None,
				"text": lane_text(actual, target or None, period, target / days if target else None,
					expected if target else None),
				"pace_zone": pace_zone(actual, expected) if target else None,
				"record_metric": key,
			}
			cells[t][metric] = cell
			entries.append(Entry(t, score(actual, expected, rules.cap) if target else None, raw=actual))
		for e in rank(entries, rules):
			cells[e.key][metric].update(position=e.position, position_label=ordinal(e.position), zone=e.zone)

		actual = sum(cells[t][metric]["actual"] for t in teams)
		company = pick_goal([g for (m, _p), g in eff.company.items() if m == metric], period)
		if company and cint(company.target_value) > 0:
			target, label = scaled_target(company, day, period), _("Company goal")
		else:
			targets = [cells[t][metric]["target"] for t in teams if cells[t][metric]["target"]]
			target, label = (sum(targets), _("Sum of team goals")) if targets else (None, None)
		headline[metric] = {
			"actual": actual,
			"target": _n(target) if target else None,
			"label": label,
			"text": lane_text(actual, target or None, period, target / days if target else None,
				target * share if target else None),
			"needed_per_day": math.ceil(max(target - actual, 0) / left_days) if target else None,
		}
	return cells, headline


def rank_people(day, period, team, users, team_cells, by_user, share, rules, eff) -> list[Entry]:
	"""Members of one team ranked by their average score against their own goals; someone with no
	personal goals is scored on their share of the team: what they did against an equal share of
	the team's pro-rated goal (or, with no team goals either, an equal share of the team total)."""
	if not users:
		return []
	personal = {(u, m): g for u in users for m, g in effective(eff, u, "person", period).items()}
	size = len(users)

	def did(user, metric):
		return by_user.get(user, {}).get(metrics.GOAL_METRICS[metric], 0)

	entries = []
	for u in users:
		raw = sum(did(u, m) for m in STANDING_METRICS)
		own = {m: personal[(u, m)] for m in STANDING_METRICS if (u, m) in personal}
		if own:
			s = average(
				[score(did(u, m), scaled_target(g, day, period) * share, rules.cap) for m, g in own.items()]
			)
			basis = "personal goals"
		elif any(team_cells[m]["score"] is not None for m in STANDING_METRICS):
			s = average(
				[
					score(did(u, m), team_cells[m]["expected"] / size, rules.cap)
					for m in STANDING_METRICS
					if team_cells[m]["score"] is not None
				]
			)
			basis = "share of team goal"
		else:
			team_total = sum(team_cells[m]["actual"] for m in STANDING_METRICS)
			s = min(raw * size / team_total, rules.cap) if team_total else 0
			basis = "share of team total"
		entries.append(Entry(u, 0 if s is None else s, raw=raw, extra={"basis": basis}))
	ranked = rank(entries, rules)
	for e in ranked:
		# nothing done (a zero score, or a team with no activity at all): no position, shown as "—"
		if not e.score:
			e.position, e.zone = None, None
	return ranked


@frappe.whitelist()
def get_standings(period: str | None = None, date: str | None = None) -> dict:
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.my_work import MY_WORK_ROLES

	only_for(MY_WORK_ROLES)
	period = period if period in goals.PERIODS else DEFAULT_PERIOD
	day = getdate(date) if date else goals.london_today()
	viewer = frappe.session.user
	key = metrics.cache_key("standings", day, period, viewer)

	def compute():
		with metrics.shared_reads():
			return for_viewer(with_quiet_fallback(day, period, viewer), viewer)

	return metrics.cached(key, compute)


def is_quiet(data: dict) -> bool:
	"""Nothing recorded by any team in the period yet (a weekend, or early morning)."""
	return not any(flt(cell.get("actual")) for r in data["rows"] for cell in (r.get("race") or {}).values())


def with_quiet_fallback(day, period: str, viewer: str) -> dict:
	"""Today's race with nothing in it yet shows This week instead, and says so (live, 13 Dec)."""
	data = build(day, period, viewer)
	if period == "Day" and is_quiet(data):
		week = build(day, "Week", viewer)
		week["fallback"] = {"from": "Day", "text": _("Nothing recorded yet today, so this is the week so far.")}
		return week
	return data


def for_viewer(data: dict, viewer: str) -> dict:
	"""Someone who doesn't see everyone gets every team's place but only their own team's figures
	(and never anyone's people)."""
	if sees_everyone(viewer):
		return data
	data.pop("people", None)
	data.pop("headline", None)  # the company's totals
	data["rows"] = [
		r if r["mine"] else {k: r[k] for k in ("team", "label", "position", "position_label", "zone", "mine")}
		for r in data["rows"]
	]
	return data


# My Work's Team standings card (team leads)
# ------------------------------------------

CARD_LABELS = {"meetings_held": "Meetings", "slas_signed": "SLAs", "portal_given": "Portal"}


def _number(value):
	value = flt(value, 1)
	return int(value) if value == int(value) else value


def compact(data: dict) -> dict:
	"""The week's standings for the card: every team's place and name only; the viewer's own team
	also has its progress ("SLAs 9 of 12"). Never another team's figures, percentages or people,
	whoever is asking."""

	def place(team_row, cell=None):
		source = cell if cell is not None else team_row
		return {
			"team": team_row["team"],
			"label": team_row["label"],
			"position": source.get("position"),
			"position_label": source.get("position_label") or "—",
			"zone": source.get("zone"),
			"mine": team_row["mine"],
		}

	rows = data["rows"]
	own = next((r for r in rows if r["mine"]), None)
	progress = []
	if own:
		for m in STANDING_METRICS:
			cell = own["metrics"][m]
			if cell.get("target") is not None:
				progress.append({"metric": m, "label": _(CARD_LABELS[m]), "actual": _number(cell["actual"]),
					"target": _number(cell["target"])})
	out_rows = []
	for r in rows:
		item = place(r)
		if r["mine"]:
			item["progress"] = progress
			# the compact race: only the viewer's own team has a bar (how far along the week's goals)
			item["percent"] = None if r.get("progress") is None else max(0, min(100, r["progress"]))
			item["pace_zone"] = r.get("pace_zone")
		out_rows.append(item)
	per_metric = []
	for m in STANDING_METRICS:
		ranked = sorted(rows, key=lambda r: (r["metrics"][m].get("position") is None, r["metrics"][m].get("position") or 0,
			r["label"]))
		per_metric.append({
			"metric": m,
			"label": _(CARD_LABELS[m]),
			"rows": [place(r, r["metrics"][m]) for r in ranked],
		})
	return {
		"show": any(r["position"] for r in rows),
		"empty": _("Standings start once goals are set"),
		"period": data["period"],
		"from_date": data["from_date"],
		"to_date": data["to_date"],
		"rows": out_rows,
		"metrics": per_metric,
		"pace": data.get("pace"),
		"me_line": place_line(rows, own),
	}


def place_line(rows: list[dict], own: dict | None) -> str:
	"""My Work: "You're 2nd, 3 meetings behind Cornelius's team" (the team just above, by meetings held), or
	"You're 1st, 2 meetings ahead of Jude's team"."""
	if not own or not own.get("position"):
		return ""
	held = lambda r: flt(((r.get("metrics") or {}).get("meetings_held") or {}).get("actual"))  # noqa: E731
	placed = sorted((r for r in rows if r.get("position") and r is not own), key=lambda r: r["position"])
	above = [r for r in placed if r["position"] <= own["position"]]
	me = _("You're {0}").format(own["position_label"])
	level = [r for r in placed if r["position"] == own["position"]]
	if level:  # ties share a place
		return _("{0}, level with {1}").format(me, level[0]["label"])
	if above and own["position"] > 1:
		other = above[-1]
		gap = held(other) - held(own)
		if gap > 0:
			return _("{0}, {1} behind {2}").format(me, _("{0} meetings").format(_n(gap)) if gap != 1 else
				_("1 meeting"), other["label"])
		return _("{0}, just behind {1}").format(me, other["label"])
	below = [r for r in placed if r["position"] > own["position"]]
	if below:
		gap = held(own) - held(below[0])
		if gap > 0:
			return _("{0}, {1} ahead of {2}").format(me, _("{0} meetings").format(_n(gap)) if gap != 1 else
				_("1 meeting"), below[0]["label"])
	return me


@frappe.whitelist()
def my_work_standings(date: str | None = None) -> dict:
	"""This week's team standings for My Work (team leads): positions and names, and only the
	lead's own team's progress."""
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.scope import TEAM_LEAD

	only_for((TEAM_LEAD,))
	day = getdate(date) if date else goals.london_today()
	viewer = frappe.session.user
	key = metrics.cache_key("standings-card", day, viewer)

	def compute():
		with metrics.shared_reads():
			return compact(build(day, DEFAULT_PERIOD, viewer))

	return metrics.cached(key, compute)


# A team's side panel (selecting a team in the standings)
# --------------------------------------------------------

RECENT_ENTRIES = 12


@frappe.whitelist()
def team_panel(team: str, period: str | None = None, date: str | None = None) -> dict:
	"""One team's figures for the period, its effective goals and its latest entries. Managers
	see any team, a team lead only their own."""
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.scope import DASHBOARD_ROLES, allowed_teams
	from vertex_outreach.operations.setup import team_leads

	only_for(DASHBOARD_ROLES)
	allowed = allowed_teams()
	if not frappe.db.exists("Team", team) or (allowed is not None and team not in allowed):
		raise frappe.PermissionError(_("You can only see your own team."))
	period = period if period in goals.PERIODS else DEFAULT_PERIOD
	day = getdate(date) if date else goals.london_today()
	with metrics.shared_reads():
		return _team_panel(team, period, day, team_leads)


def _team_panel(team: str, period: str, day, team_leads) -> dict:
	from_date, to_date = metrics.period_range(day, period)
	users = goals.members(team)
	by_user = metrics.per_user(from_date, to_date, users or [""])
	actuals = goals.Actuals(day)
	team_goals = [goals.progress(g, day, actuals) for g in goals.resolve(day).team_goals(team)]
	reports = metrics.team_reports(day, period, users).get("teams", {}).get(team)
	names = dict(frappe.get_all("Staff Profile", filters={"user": ["in", users or [""]]}, fields=["user", "full_name"],
		as_list=True))
	lead = team_leads().get(team, {})
	# positions in the team, for managers only; "—" for someone with nothing done yet
	ranks = {}
	if sees_everyone():
		ranks = {p["user"]: p["position_label"] for p in build(day, period, frappe.session.user)["people"].get(team, [])}
	return {
		"team": team,
		"label": lead.get("label", team),
		"lead_name": lead.get("lead_name"),
		"lead_line": lead.get("lead_line", ""),
		"it_partner_name": lead.get("it_partner_name"),
		"period": period,
		"from_date": str(from_date),
		"to_date": str(to_date),
		# by the team each record was recorded for (whoever is in the team now)
		"totals": metrics.per_team(from_date, to_date, teams=[team]).get(team, metrics.empty()),
		"reports": reports and {"in": reports["in"], "expected": reports["expected"],
			"missing_dates": [str(d) for d in reports["missing_dates"]]},
		"goals": sorted(team_goals, key=lambda g: (g["period"] != period, g["metric"])),
		"people": sorted(
			(
				{"user": u, "name": names.get(u) or u, "position_label": ranks.get(u) if ranks else None,
					**{m: by_user.get(u, metrics.empty())[m] for m in ("meetings_held", "slas_signed", "portal_given")}}
				for u in users
			),
			key=lambda p: (-p["meetings_held"], p["name"].lower()),
		),
		"recent": recent_entries(users),
	}


def recent_entries(users: list[str], limit: int = RECENT_ENTRIES) -> list[dict]:
	"""The team's latest meetings, wins and uploaded reports, newest first, in plain words."""
	if not users:
		return []
	from vertex_outreach.operations.setup import full_names_of

	entries = []
	for m in frappe.get_all("Meeting Log", filters={"staff": ["in", users], "removed_from_source": 0, "is_imported": 0},
		fields=["company", "meeting_type", "status", "meeting_date", "staff", "creation"],
		order_by="creation desc", limit=limit):
		what = _("{0} meeting").format(_(m.meeting_type)) if m.meeting_type else _("Meeting")
		entries.append({"at": m.creation, "date": str(m.meeting_date or ""), "who": m.staff,
			"text": ", ".join(filter(None, [m.company, what, _(m.status) if m.status else None]))})
	for w in frappe.get_all("Partner Win", filters={"credited_to": ["in", users], "removed_from_source": 0, "is_imported": 0},
		fields=["company", "win_type", "win_date", "credited_to", "creation", "review_status"],
		order_by="creation desc", limit=limit):
		label = _("SLA signed") if w.win_type == "SLA signed" else _("Portal given")
		note = _("waiting for review") if w.review_status == "Pending review" else None
		entries.append({"at": w.creation, "date": str(w.win_date or ""), "who": w.credited_to,
			"text": ", ".join(filter(None, [w.company, label, note]))})
	for r in frappe.get_all("Report Import", filters={"uploaded_by": ["in", users]},
		fields=["status", "creation", "uploaded_by"], order_by="creation desc", limit=limit):
		entries.append({"at": r.creation, "date": str(r.creation.date()), "who": r.uploaded_by,
			"text": _("Daily report uploaded ({0})").format(_(r.status or "").lower())})
	entries.sort(key=lambda e: e["at"], reverse=True)
	entries = entries[:limit]
	names = full_names_of({e["who"] for e in entries})
	for e in entries:
		e["who"] = names.get(e["who"]) or e["who"]
		e["at"] = str(e["at"])
	return entries
