# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Every record keeps the team it was recorded for (Team: stamp_team). Records from before get
the team of a report sent from My Work, else the team their person works for now. Only records
without a team are touched, so it is safe to run again."""

import frappe

from vertex_outreach.operations.metrics import user_teams
from vertex_outreach.vertex_outreach.doctype.report_import.report_import import fingerprint_team

TABLES = (("Meeting Log", "staff"), ("Partner Win", "credited_to"), ("Report Import Row", "staff"))


def execute():
	for doctype in ("Team", "Meeting Log", "Partner Win", "Report Import Row", "Report Import"):
		frappe.reload_doc("vertex_outreach", "doctype", frappe.scrub(doctype))
	teams = set(frappe.get_all("Team", pluck="name"))

	# a report sent from My Work is its team's; its rows too
	for name, fingerprint, uploaded_by in frappe.db.sql(
		"select `name`, `source_fingerprint`, `uploaded_by` from `tabReport Import` where ifnull(`team`, '') = ''"
	):
		team = fingerprint_team(fingerprint)
		if team in teams:
			frappe.db.set_value("Report Import", name, "team", team, update_modified=False)
			frappe.db.sql(
				"update `tabReport Import Row` set `team` = %s where `report_import` = %s and ifnull(`team`, '') = ''",
				(team, name),
			)

	# the rest: the team the person works for now
	by_team: dict[str, list[str]] = {}
	for user, team in user_teams().items():
		if team in teams:
			by_team.setdefault(team, []).append(user)
	for doctype, field in TABLES:
		for team, users in by_team.items():
			frappe.db.sql(
				f"update `tab{doctype}` set `team` = %s where ifnull(`team`, '') = '' and `{field}` in %s",  # noqa: S608
				(team, tuple(users)),
			)
	for team, users in by_team.items():
		frappe.db.sql(
			"""update `tabReport Import` set `team` = %s where ifnull(`team`, '') = ''
			and coalesce(`reported_for`, `uploaded_by`) in %s""",
			(team, tuple(users)),
		)
