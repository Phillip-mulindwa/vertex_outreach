# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Page access. In Frappe, a Custom Role record for a page (made by "Role Permission for Page and Report")
replaces the page's own roles: giving one person's role a page there took it away from everyone else (on live,
VA Manager on check-leads and vertex-company locked the team leads out). ensure_page_roles() puts the page's own
roles back into any such Custom Role. It only adds roles, never removes one; safe to run any number of times."""

import frappe

OWN_MODULE = "Vertex Outreach"
# vertex_inventory's pages a team lead opens (their roles are inventory's; only read here)
INVENTORY_PAGES = ("devices", "inventory-overview", "team-kit", "my-items")


def pages() -> list[str]:
	ours = frappe.get_all("Page", filters={"module": OWN_MODULE}, pluck="name")
	return ours + [p for p in INVENTORY_PAGES if frappe.db.exists("Page", p)]


def ensure_page_roles(dry_run: bool = False) -> list[str]:
	changed = []
	for page in pages():
		own = set(frappe.get_all("Has Role", filters={"parenttype": "Page", "parent": page}, pluck="role"))
		for custom in frappe.get_all("Custom Role", filters={"page": page}, pluck="name"):
			have = set(frappe.get_all("Has Role", filters={"parenttype": "Custom Role", "parent": custom}, pluck="role"))
			missing = sorted(own - have)
			if not missing:
				continue
			changed.append(f"{page}: added {', '.join(missing)}")
			if dry_run:
				continue
			doc = frappe.get_doc("Custom Role", custom)
			for role in missing:
				doc.append("roles", {"role": role}).db_insert()
	if changed and not dry_run:
		frappe.clear_cache()
	return changed

