# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Signed and portal-active companies no longer carry earlier journey steps as overdue (lifecycle.is_optional):
work them out again, which also closes their follow-up items the records now answer (central/recheck.py).
Only those companies; safe to repeat (a second run finds the same companies already right)."""

import frappe


def candidates() -> list[str]:
	return frappe.db.sql_list("""select `name` from `tabOutreach Contact` c
		where `lifecycle_stage` in ('SLA signed', 'Portal active') and ifnull(`company_group`, '') in ('', `name`)
		and (ifnull(`todo_group`, '') != '' or exists (select 1 from `tabNeeds Checking` n
			where n.`lead` = c.`name` and n.`status` = 'Open' and n.`kind` in ('Follow-up', 'SLA unclear')))""")


def execute():
	from vertex_outreach.central.recompute import recompute_many

	leads = candidates()
	open_before = frappe.db.count("Needs Checking", {"status": "Open"})
	for start in range(0, len(leads), 200):
		recompute_many(leads[start:start + 200])
	open_after = frappe.db.count("Needs Checking", {"status": "Open"})
	print(f"Finished companies: {len(leads)} worked out again; {open_before - open_after} answered items closed")
