# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Store the team standings defaults in Outreach Settings where they were never set, so the form
shows the values in use. Runs again harmlessly and never overwrites a chosen value."""

import frappe

DEFAULTS = {
	"standings_score_cap": 150,
	"standings_red_places": 1,
	"standings_on_pace": 100,
	"standings_amber_when_on_pace": 1,
}


def execute():
	from vertex_outreach.operations.standings import stored_settings

	stored = stored_settings()
	missing = {k: v for k, v in DEFAULTS.items() if k not in stored}
	if missing:
		frappe.db.set_single_value("Outreach Settings", missing)
