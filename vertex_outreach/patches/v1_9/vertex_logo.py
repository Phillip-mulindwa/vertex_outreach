# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Use the Vertex mark as the browser favicon and the desk's App Logo, but only where none is set:
a logo or favicon someone chose is never replaced. Runs again harmlessly."""

import frappe

MARK = "/assets/vertex_outreach/images/vertex-mark.png"
TARGETS = (
	("Navbar Settings", "app_logo"),  # the desk's App Logo
	("Website Settings", "favicon"),
)


def execute():
	for doctype, fieldname in TARGETS:
		if not frappe.db.get_single_value(doctype, fieldname):
			frappe.db.set_single_value(doctype, fieldname, MARK)
	frappe.clear_cache()
