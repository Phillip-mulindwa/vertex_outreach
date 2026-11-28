# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The dashboard Page was called "operations", the same route as the Operations workspace, so
/app/operations opened the workspace and the page could never be reached. It is now
"ops-dashboard"; delete the old Page record so the clashing name can't come back."""

import frappe

OLD_PAGE = "operations"


def execute():
	if frappe.db.exists("Page", OLD_PAGE):
		frappe.delete_doc("Page", OLD_PAGE, force=True, ignore_permissions=True)
