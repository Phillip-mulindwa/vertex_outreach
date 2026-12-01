# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Today's targets: each team's daily checklist (My Work) and the same per team on the dashboard.

- meetings held, new, second, SLAs signed and portal given against the team's goal for the day
  (from the active goals through goals.resolve; a goal set for another period is scaled to the
  day by working days, as in the race)
- follow-up emails (Email and draft SLA sent) against the meetings held that day
- "All partner WhatsApp chats answered?" from the day's report: Yes, No (with how many are still
  open) or not answered yet

An item is met when its actual reaches the target; without a target (no goal, no meeting held)
it is neither met nor missed. Every actual comes from metrics.py."""

import frappe
from frappe import _

from vertex_outreach.operations import goals, metrics

CHECK_METRICS = ("meetings_held", "new", "second", "slas_signed", "portal_given")
LABELS = {"meetings_held": "Meetings", "new": "New", "second": "Second", "slas_signed": "SLAs",
	"portal_given": "Portal"}
FOLLOW_UP, WHATSAPP = "follow_up_emails_sent", "whatsapp_cleared"


def _n(value):
	value = round(float(value), 1)
	return int(value) if value == int(value) else value


def checklist(day, team: str, by_user: dict, eff) -> dict:
	"""{"items": [...], "met", "of"} for one team on `day`."""
	from vertex_outreach.operations import standings

	members = goals.members(team)

	def total(key):
		return sum(by_user.get(u, {}).get(key, 0) for u in members)

	team_goals = standings.effective(eff, team, "team", "Day", CHECK_METRICS)
	items = []
	for metric in CHECK_METRICS:
		actual = total(metrics.GOAL_METRICS[metric])
		goal = team_goals.get(metric)
		target = _n(standings.scaled_target(goal, day, "Day")) if goal else None
		items.append({
			"key": metric,
			"label": _(LABELS[metric]),
			"actual": actual,
			"target": target or None,
			"met": actual >= target if target else None,
			"text": _("{0} of {1}").format(actual, target) if target else _("{0}, no goal").format(actual),
		})
	held, sent = total("meetings_held"), total(FOLLOW_UP)
	items.append({
		"key": FOLLOW_UP,
		"label": _("Follow-up emails"),
		"actual": sent,
		"target": held or None,
		"met": sent >= held if held else None,
		"text": _("{0} of {1} held meetings").format(sent, held) if held else _("No meetings held yet"),
	})
	cleared, still_open = total(WHATSAPP), total("whatsapp_open")
	if cleared:
		answer, text = "Yes", _("Yes, all answered")
	elif still_open:
		answer, text = "No", _("No, {0} still open").format(still_open)
	else:
		answer, text = None, _("Not answered yet")
	items.append({
		"key": WHATSAPP,
		"label": _("WhatsApp chats cleared"),
		"actual": answer,
		"open": still_open,
		"target": "Yes",
		"met": True if cleared else (False if answer == "No" else None),
		"text": text,
	})
	return {"items": items, "met": sum(1 for i in items if i["met"]), "of": len(items)}


def for_teams(day, teams: list[str], users: list[str] | None = None, by_user: dict | None = None) -> dict[str, dict]:
	"""{team: checklist} for `day` (by_user: the day's metrics.per_user, when already read)."""
	if not teams:
		return {}
	if by_user is None:
		by_user = metrics.per_user(day, day, users)
	eff = goals.resolve(day)
	return {t: checklist(day, t, by_user, eff) for t in teams}


def my_team_targets(user: str, day) -> dict | None:
	"""My Work: the user's team's checklist for `day` (None without a team)."""
	from vertex_outreach.operations.quick import my_team
	from vertex_outreach.operations.setup import display_team

	team = my_team(user)
	if not team:
		return None
	data = for_teams(day, [team], goals.members(team))[team]
	return {"team": team, "label": display_team(team), "date": str(day), **data}
