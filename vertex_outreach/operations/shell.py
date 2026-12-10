# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""What the left rail of the Vertex pages shows: who is signed in and, while one is running, the
challenge card (a goal with an end date that the user can see)."""

import frappe
from frappe import _
from frappe.utils import getdate

from vertex_outreach.operations import goals

ROLE_LABELS = (
	("Operations Director", "Operations director"),
	("Outreach Manager", "Outreach manager"),
	("System Manager", "System manager"),
	("Team Lead", "Team lead"),
	("Daily Reporter", "Daily reporter"),
	("Outreach User", "Lead checker"),
)


def initials(name: str) -> str:
	parts = [p for p in (name or "").replace(".", " ").split() if p]
	if not parts:
		return "?"
	return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else parts[0][1:2])).upper()


def role_label(user: str) -> str:
	roles = set(frappe.get_roles(user))
	return next((_(label) for role, label in ROLE_LABELS if role in roles), "")


def challenge(day, user: str) -> dict | None:
	"""The running goal with an end date that ends soonest, among the goals `user` may read."""
	g = goals.running_challenge(day, user)
	if not g:
		return None
	start, end = getdate(g.start_date), getdate(g.end_date)
	days = (end - start).days + 1
	return {
		"goal": g.name,
		"title": g.title,
		"days": days,
		"day": (day - start).days + 1,
		"label": _("{0}-day challenge").format(days),
	}


@frappe.whitelist()
def get_shell() -> dict:
	user = frappe.session.user
	full_name = frappe.db.get_value("User", user, "full_name") or user
	return {
		"user": {
			"full_name": full_name,
			"first_name": full_name.split()[0] if full_name else user,
			"initials": initials(full_name),
			"role": role_label(user),
		},
		"challenge": challenge(goals.london_today(), user),
		# "Needs your answer" waiting for the person's team: a count beside My Work
		"answers": _answers(user),
	}


def _answers(user: str) -> int:
	from vertex_outreach.central import actions

	try:
		return actions.answer_count(user)
	except Exception:  # the rail never fails over a count
		frappe.log_error(title="vertex_outreach answer count")
		return 0
