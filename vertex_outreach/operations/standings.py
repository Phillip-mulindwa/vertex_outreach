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

Staff see the team standings and only their own position in their team. Individual positions of
everyone (the people block) are only returned to managers who see everyone."""

from dataclasses import dataclass, field
from datetime import date

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from vertex_outreach.operations import goals, metrics
from vertex_outreach.operations.scope import sees_everyone

STANDING_METRICS = ("meetings_held", "slas_signed", "portal_given")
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


def goals_by(scope_field: str, day: date, period: str, filters: dict) -> dict[tuple[str, str], dict]:
	"""{(team or user, metric): goal} for the standing metrics, active in `period` around `day`."""
	start, end = metrics.period_range(day, period)
	rows = frappe.get_all(
		goals.GOAL,
		filters={"active": 1, "metric": ["in", STANDING_METRICS], **filters},
		fields=list(goals.GOAL_FIELDS),
		order_by="start_date desc, creation desc",
	)
	grouped: dict[tuple[str, str], list] = {}
	for g in rows:
		if goals.applies(g, start, end) and cint(g.target_value) > 0:
			grouped.setdefault((g.get(scope_field), g.metric), []).append(g)
	return {k: pick_goal(v, period) for k, v in grouped.items()}


# Building the standings
# ----------------------


def active_teams() -> list[str]:
	return frappe.get_all("Team", filters={"active": 1}, pluck="name", order_by="name")


def build(day: date, period: str, viewer: str, rules: Rules | None = None) -> dict:
	rules = rules or Rules.from_settings()
	from_date, to_date = metrics.period_range(day, period)
	share = goals.expected_share(day, period)
	by_user = metrics.per_user(from_date, to_date)
	teams = active_teams()
	team_members = {t: goals.members(t) for t in teams}
	team_goals = goals_by("team", day, period, {"scope": goals.TEAM, "team": ["in", teams or [""]]})

	def total(users, metric):
		return sum(by_user.get(u, {}).get(metrics.GOAL_METRICS[metric], 0) for u in users)

	cells: dict[str, dict[str, dict]] = {t: {} for t in teams}
	per_metric: dict[str, list[Entry]] = {}
	for metric in STANDING_METRICS:
		entries = []
		for t in teams:
			actual = total(team_members[t], metric)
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
	my_team = frappe.db.get_value("Staff Profile", viewer, "team")
	rows = [
		{
			"team": e.key,
			"position": e.position,
			"position_label": ordinal(e.position),
			"score": None if e.score is None else round(100 * e.score),
			# how far along the whole period's goal: the score times the share of it due by now
			"progress": None if e.score is None else round(100 * e.score * share),
			"zone": e.zone,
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
	out = {
		"date": str(day),
		"period": period,
		"from_date": str(from_date),
		"to_date": str(to_date),
		"metrics": [{"metric": m, "label": _(metrics.GOAL_METRIC_LABELS[m])} for m in STANDING_METRICS],
		"rows": rows,
		"pace": round(100 * share),  # where a team on pace is by today, as a share of the goal
		"my_team": my_team,
		"me": None,
	}
	if my_team in team_members:
		people = rank_people(day, period, my_team, team_members[my_team], cells[my_team], by_user, share, rules)
		mine = next((p for p in people if p.key == viewer), None)
		if mine and mine.position:
			out["me"] = {
				"position": mine.position,
				"position_label": ordinal(mine.position),
				"of": sum(1 for p in people if p.position),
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
				for p in rank_people(day, period, t, team_members[t], cells[t], by_user, share, rules)
			]
			for t in teams
		}
	return out


def rank_people(day, period, team, users, team_cells, by_user, share, rules) -> list[Entry]:
	"""Members of one team ranked by their average score against their own goals; someone with no
	personal goals is scored on their share of the team: what they did against an equal share of
	the team's pro-rated goal (or, with no team goals either, an equal share of the team total)."""
	if not users:
		return []
	personal = goals_by("user", day, period, {"scope": goals.PERSON, "user": ["in", users]})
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
	return rank(entries, rules)


@frappe.whitelist()
def get_standings(period: str | None = None, date: str | None = None) -> dict:
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.my_work import MY_WORK_ROLES

	only_for(MY_WORK_ROLES)
	period = period if period in goals.PERIODS else DEFAULT_PERIOD
	day = getdate(date) if date else goals.london_today()
	return build(day, period, frappe.session.user)
