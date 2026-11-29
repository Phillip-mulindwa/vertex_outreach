# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Existing team leads get Daily Reporter (and Team Lead when they lead a team without it), so My
Work shows them all three actions. Adds roles only; runs again harmlessly."""

import frappe

from vertex_outreach.vertex_outreach.doctype.staff_profile.staff_profile import TEAM_LEAD, grant_lead_roles


def execute():
	leads = set(frappe.get_all("Has Role", filters={"parenttype": "User", "role": TEAM_LEAD}, pluck="parent"))
	leads |= set(frappe.get_all("Team", filters={"team_lead": ["is", "set"], "active": 1}, pluck="team_lead"))
	leads |= set(frappe.get_all("Staff Profile", filters={"team_lead": ["is", "set"]}, pluck="team_lead"))
	enabled = frappe.get_all("User", filters={"name": ["in", sorted(leads) or [""]], "enabled": 1}, pluck="name")
	for user in enabled:
		grant_lead_roles(user)
