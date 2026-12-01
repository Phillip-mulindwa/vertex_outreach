# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The My Work page: the current user's goals, their team's goals with what they contributed, and
their entries of the last 14 days. Everything is the current user's own; nothing here takes a user
argument."""

import frappe

from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user
from frappe import _

from vertex_outreach.meetings import MEETING_ROLES, only_for
from vertex_outreach.operations import goals, wins
from vertex_outreach.operations.scope import DAILY_REPORTER, TEAM_LEAD

MY_WORK_ROLES = (DAILY_REPORTER, TEAM_LEAD, *goals.GOAL_ADMIN_ROLES)


@frappe.whitelist()
def get_my_work() -> dict:
	only_for(MY_WORK_ROLES)
	user = frappe.session.user
	day = goals.london_today()
	actuals = goals.Actuals(day)
	eff = goals.resolve(day)
	mine = [goals.progress(g, day, actuals) for g in eff.person_goals(user)]
	team = team_of_user(user)
	# the team's effective goals: its own, or inherited from an Every team goal
	team_goals = [goals.progress(g, day, actuals, contributor=user) for g in eff.team_goals(team)] if team else []
	roles = set(frappe.get_roles(user))
	return {
		"date": str(day),
		"team": team,
		"my_goals": mine,
		"team_goals": team_goals,
		"recent": wins.recent_entries(user),
		"recent_days": wins.RECENT_DAYS,
		"can": {
			"record_wins": user == "Administrator" or bool(roles & set(wins.WIN_ROLES)),
			"log_meeting": user == "Administrator" or bool(roles & set(MEETING_ROLES)),
			"upload_report": frappe.has_permission("Report Import", "create"),
		},
		"labels": {"no_team": _("You are not in a team yet.")},
	}
