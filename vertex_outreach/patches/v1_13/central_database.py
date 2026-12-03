# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The central company database: seed each team's VA pair and export code (only where blank),
start the CMP-/MTG- series after the export's numbers, and give live meetings their MTG ID and
who booked them. Idempotent."""

import frappe

from vertex_outreach.central.constants import COMPANY_SERIES, MEETING_SERIES, TEAM_SEED
from vertex_outreach.central.ids import next_ids, raise_series

# the partner data export (v2) numbers companies up to CMP-01433 and meetings up to MTG-01456;
# the importer raises the series again if a later export goes further
EXPORT_LAST_COMPANY = 1433
EXPORT_LAST_MEETING = 1456


def execute():
	for team, values in TEAM_SEED.items():
		if not frappe.db.exists("Team", team):
			continue
		row = frappe.db.get_value("Team", team, list(values), as_dict=True)
		taken = frappe.db.get_value("Team", {"export_team_id": values["export_team_id"], "name": ["!=", team]})
		updates = {k: v for k, v in values.items() if not row.get(k) and not (k == "export_team_id" and taken)}
		if updates:
			frappe.db.set_value("Team", team, updates, update_modified=False)

	raise_series(COMPANY_SERIES, EXPORT_LAST_COMPANY)
	raise_series(MEETING_SERIES, EXPORT_LAST_MEETING)

	for name, staff, team in frappe.get_all("Meeting Log", filters={"vertex_id": ["is", "not set"]},
		fields=["name", "staff", "team"], order_by="meeting_date asc, creation asc", as_list=True):
		values = {"vertex_id": next_ids(MEETING_SERIES)[0]}
		if staff:
			values["booked_by"] = staff
		if team and (va := frappe.db.get_value("Team", team, "va_team")):
			values["held_by_va"] = va
		frappe.db.set_value("Meeting Log", name, values, update_modified=False)
