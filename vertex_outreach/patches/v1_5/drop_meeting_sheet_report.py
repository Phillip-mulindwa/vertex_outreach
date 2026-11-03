# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe


def execute():
	"""The Meeting Log report is now "Meeting Log Report": "Meeting Sheet" is the spreadsheet page."""
	if frappe.db.exists("Report", "Meeting Sheet"):
		frappe.delete_doc("Report", "Meeting Sheet", ignore_permissions=True, force=True)
