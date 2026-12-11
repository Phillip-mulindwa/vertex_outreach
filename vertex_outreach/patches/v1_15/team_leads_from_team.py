# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Each Staff Profile shows its Team's lead (P9: the Team record is the one place a lead is set). Prints
every profile it changes, from -> to. Safe to run twice: the second run changes nothing."""

import frappe


def execute():
	leads = dict(frappe.get_all("Team", fields=["name", "team_lead"], as_list=True))
	changed = 0
	for name, user, team, lead in frappe.get_all("Staff Profile", fields=["name", "user", "team", "team_lead"],
		as_list=True):
		wanted = leads.get(team) if team else None
		wanted = wanted if wanted and wanted != user else None
		if (lead or None) != wanted:
			print(f"Staff Profile {name}: team lead {lead or '-'} -> {wanted or '-'} (from Team {team or '-'})")
			frappe.db.set_value("Staff Profile", name, "team_lead", wanted, update_modified=False)
			changed += 1
	print(f"Staff Profiles following their Team's lead: {changed} changed")
