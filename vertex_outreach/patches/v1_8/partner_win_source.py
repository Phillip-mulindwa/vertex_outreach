# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Every Partner Win before manual entry came from a daily report import."""

import frappe


def execute():
	frappe.db.sql("update `tabPartner Win` set `source` = 'Import' where ifnull(`source`, '') = ''")
