# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Teams were a list of names in Outreach Settings, picked in a Select on the Staff Profile and the
Import Template. They are now Team records, and those fields link to them.

Creates a Team for every name in the old Outreach Settings list and every name staff or templates
already use (so no link breaks), with the team lead most of its members name. The fields keep
their values: the column is the same, only its type changed. Runs again harmlessly."""

from collections import Counter

import frappe

TEAM = "Team"


def legacy_names() -> list[str]:
	"""Every team name in use, in the order Outreach Settings listed them, then the rest."""
	names = frappe.get_all(
		"Meeting Log Option",
		filters={"parenttype": "Outreach Settings", "parentfield": "teams"},
		pluck="value",
		order_by="idx",
	)
	names += frappe.get_all("Staff Profile", filters={"team": ["is", "set"]}, pluck="team", distinct=True)
	names += frappe.get_all(
		"Import Template", filters={"default_team": ["is", "set"]}, pluck="default_team", distinct=True
	)
	return list(dict.fromkeys(n.strip() for n in names if n and n.strip()))


def usual_lead(team: str) -> str | None:
	leads = Counter(
		frappe.get_all(
			"Staff Profile", filters={"team": team, "team_lead": ["is", "set"]}, pluck="team_lead"
		)
	)
	return leads.most_common(1)[0][0] if leads else None


def execute():
	frappe.reload_doc("vertex_outreach", "doctype", "team")
	for name in legacy_names():
		if frappe.db.exists(TEAM, name):
			continue
		frappe.get_doc(
			{"doctype": TEAM, "team_name": name, "team_lead": usual_lead(name), "active": 1}
		).insert(ignore_permissions=True)
	# names with stray spaces now match their Team exactly
	for doctype, field in (("Staff Profile", "team"), ("Import Template", "default_team")):
		for name, value in frappe.get_all(doctype, filters={field: ["is", "set"]}, fields=["name", field],
			as_list=True):
			if value != value.strip():
				frappe.db.set_value(doctype, name, field, value.strip(), update_modified=False)
