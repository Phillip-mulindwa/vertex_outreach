# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The role permissions the team pages need (P8), defined once.

The doctype JSON carries them for fresh installs. Live also has Custom DocPerm rows for these doctypes
(added by hand on 10-11 Dec), and a doctype with Custom DocPerm rows ignores its JSON permissions, so
ensure() adds any of these rows that are missing there and switches on any right that is off. It never
removes a row or switches a right off."""

import frappe

RIGHTS = {"r": "read", "w": "write", "c": "create", "d": "delete"}
REQUIRED = {
	"Outreach Contact": {"Team Lead": "rw", "Daily Reporter": "rw", "Operations Director": "rw"},
	"Needs Checking": {"Team Lead": "rw", "Daily Reporter": "rw"},
	"Company Event": {"Team Lead": "rc", "Daily Reporter": "rc", "Operations Director": "rc", "Outreach Manager": "rc",
		"System Manager": "rc"},
	"Report Draft": {"Team Lead": "rwcd", "Daily Reporter": "rwcd"},
}


def ensure(dry_run: bool = False) -> list[str]:
	"""Add what is missing to the Custom DocPerm rows of doctypes that have them; [what changed]."""
	changed = []
	for doctype, roles in REQUIRED.items():
		if not frappe.db.exists("Custom DocPerm", {"parent": doctype}):
			continue  # no custom rows: the doctype JSON's permissions apply
		for role, rights in roles.items():
			if not frappe.db.exists("Role", role):
				continue
			wanted = {RIGHTS[r]: 1 for r in rights}
			row = frappe.db.get_value("Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0},
				["name", *RIGHTS.values()], as_dict=True)
			if not row:
				changed.append(f"{doctype}: added {role} ({rights})")
				if not dry_run:
					frappe.get_doc({"doctype": "Custom DocPerm", "parent": doctype, "parenttype": "DocType",
						"parentfield": "permissions", "role": role, "permlevel": 0, **wanted}).insert(ignore_permissions=True)
				continue
			missing = {k: 1 for k in wanted if not row.get(k)}
			if missing:
				changed.append(f"{doctype}: {role} gets {', '.join(missing)}")
				if not dry_run:
					frappe.db.set_value("Custom DocPerm", row.name, missing)
	if changed and not dry_run:
		frappe.clear_cache()
	return changed
