# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class ReportImportRow(Document):
	pass


def on_doctype_update():
	frappe.db.add_index("Report Import Row", ["staff", "row_date"])
