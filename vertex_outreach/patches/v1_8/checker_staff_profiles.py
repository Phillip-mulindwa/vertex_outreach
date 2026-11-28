# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Checkers (enabled users with Outreach User and no manager role) also send daily reports from the
same login. Give each one without a Staff Profile a profile with no team (teams are assigned by
hand); saving it gives them Daily Reporter. Never creates users. Runs again harmlessly."""

import frappe

from vertex_outreach.access import OUTREACH_USER, is_checker
from vertex_outreach.vertex_outreach.doctype.staff_profile.staff_profile import grant_daily_reporter


def checkers() -> list[str]:
	users = frappe.get_all(
		"Has Role", filters={"parenttype": "User", "role": OUTREACH_USER}, pluck="parent", distinct=True
	)
	enabled = frappe.get_all("User", filters={"name": ["in", users or [""]], "enabled": 1}, pluck="name")
	return sorted(u for u in enabled if u not in ("Administrator", "Guest") and is_checker(u))


def execute():
	frappe.reload_doc("vertex_outreach", "doctype", "staff_profile")
	for user in checkers():
		if frappe.db.exists("Staff Profile", user):
			grant_daily_reporter(user)
			continue
		frappe.get_doc({"doctype": "Staff Profile", "user": user, "status": "Active"}).insert(
			ignore_permissions=True
		)
