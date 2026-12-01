# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Who may see whose numbers.

Operations Director, Outreach Manager and System Manager see everyone. A Team Lead without one of
those roles sees only the staff whose Staff Profile names them as team lead, everyone in the Team
whose pair they are in (as its lead or its IT partner, the two being equals), and themselves. This
is enforced on the server: the Operations API and the list permission queries both use
allowed_users().
"""

import frappe

OPERATIONS_DIRECTOR = "Operations Director"
TEAM_LEAD = "Team Lead"
DAILY_REPORTER = "Daily Reporter"
OPERATIONS_ROLES = (OPERATIONS_DIRECTOR, TEAM_LEAD, DAILY_REPORTER)
SEE_ALL_ROLES = (OPERATIONS_DIRECTOR, "Outreach Manager", "System Manager")
DASHBOARD_ROLES = (*SEE_ALL_ROLES, TEAM_LEAD)
REVIEW_ROLES = (OPERATIONS_DIRECTOR, "Outreach Manager", "System Manager")
STAFF_PROFILE = "Staff Profile"


def sees_everyone(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	return not set(SEE_ALL_ROLES).isdisjoint(frappe.get_roles(user))


def is_team_lead_only(user: str | None = None) -> bool:
	user = user or frappe.session.user
	return not sees_everyone(user) and TEAM_LEAD in frappe.get_roles(user)


def allowed_users(user: str | None = None) -> list[str] | None:
	"""None when `user` sees everyone, else the users whose numbers they may see."""
	user = user or frappe.session.user
	if sees_everyone(user):
		return None
	if TEAM_LEAD not in frappe.get_roles(user):
		return []
	team = set(frappe.get_all(STAFF_PROFILE, filters={"team_lead": user}, pluck="user"))
	# and everyone in a Team whose pair they are in
	from vertex_outreach.vertex_outreach.doctype.team.team import members

	for t in paired_teams(user):
		team.update(members(t, include_left=True))
	return sorted(team | {user})


def paired_teams(user: str) -> list[str]:
	"""The teams `user` is the lead or the IT partner of."""
	return sorted(
		set(frappe.get_all("Team", filters={"team_lead": user}, pluck="name"))
		| set(frappe.get_all("Team", filters={"it_partner": user}, pluck="name"))
	)


def allowed_teams(user: str | None = None) -> list[str] | None:
	"""None when `user` sees every team, else the teams of the staff they lead."""
	users = allowed_users(user)
	if users is None:
		return None
	teams = set(frappe.get_all(STAFF_PROFILE, filters={"user": ["in", users or [""]]}, pluck="team"))
	teams.update(paired_teams(user or frappe.session.user))
	return sorted(t for t in teams if t)


def _condition(user: str | None, table: str, field: str) -> str:
	if not is_team_lead_only(user):
		return ""
	users = allowed_users(user) or [""]
	return f"`tab{table}`.`{field}` in ({', '.join(frappe.db.escape(u) for u in users)})"


def meeting_log_conditions(user: str | None = None, doctype: str | None = None) -> str:
	return _condition(user, "Meeting Log", "staff")


def is_reporter_only(user: str | None = None) -> bool:
	"""Neither sees everyone nor leads a team: sees only their own wins."""
	user = user or frappe.session.user
	return not sees_everyone(user) and TEAM_LEAD not in frappe.get_roles(user)


def partner_win_conditions(user: str | None = None, doctype: str | None = None) -> str:
	user = user or frappe.session.user
	if is_reporter_only(user):
		return f"`tabPartner Win`.`credited_to` = {frappe.db.escape(user)}"
	return _condition(user, "Partner Win", "credited_to")


def import_row_conditions(user: str | None = None, doctype: str | None = None) -> str:
	return _condition(user, "Report Import Row", "staff")


def _is_unsaved_without(doc, field) -> bool:
	"""A record being created whose person its controller fills in (with the current user)."""
	is_new = getattr(doc, "is_new", None)
	return bool(is_new and is_new() and not doc.get(field))


def _has_permission(doc, user, field) -> bool | None:
	if not is_team_lead_only(user):
		return None  # the role permissions decide
	return _is_unsaved_without(doc, field) or doc.get(field) in (allowed_users(user) or [])


def meeting_log_permission(doc, ptype=None, user=None) -> bool | None:
	return _has_permission(doc, user, "staff")


def partner_win_permission(doc, ptype=None, user=None) -> bool | None:
	user = user or frappe.session.user
	if is_reporter_only(user):
		return _is_unsaved_without(doc, "credited_to") or doc.get("credited_to") == user
	return _has_permission(doc, user, "credited_to")


def import_row_permission(doc, ptype=None, user=None) -> bool | None:
	return _has_permission(doc, user, "staff")
