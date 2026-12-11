# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""vertex_outreach tests run on tests.localhost only.

A test that committed once wiped the tables of vertex.localhost, the manual-testing site. Frappe runs
before_tests hooks before any test module is imported. With `--module` or `--doctype` it runs every
app's hooks, so this only refuses runs that target vertex_outreach: vertex_inventory's own tests are
left alone.
"""

import sys

import frappe

TEST_SITE = "tests.localhost"
APP = "vertex_outreach"
TARGET_FLAGS = ("--app", "--module", "--doctype", "--module-def", "--doctype-list-path")


def targets(argv: list[str]) -> list[str]:
	"""The values given to run-tests' target options."""
	found = []
	for i, arg in enumerate(argv):
		name, eq, value = arg.partition("=")
		if name in TARGET_FLAGS:
			if eq:
				found.append(value)
			elif i + 1 < len(argv):
				found.append(argv[i + 1])
	return found


def targets_this_app(argv: list[str], modules=None, module_of=None) -> bool:
	"""True when the run includes this app's tests (no target at all means every app)."""
	values = targets(argv)
	if not values:
		return True
	modules = our_modules() if modules is None else modules
	module_of = module_of or (lambda doctype: frappe.db.get_value("DocType", doctype, "module"))
	for value in values:
		if value.startswith(APP) or value in modules or module_of(value) in modules:
			return True
	return False


def our_modules() -> list[str]:
	return frappe.get_all("Module Def", filters={"app_name": APP}, pluck="name")


def only_on_test_site():
	if frappe.local.site == TEST_SITE or not targets_this_app(sys.argv):
		return
	raise SystemExit(
		f"vertex_outreach tests run on {TEST_SITE} only, not {frappe.local.site}. "
		f"Use: bench --site {TEST_SITE} run-tests --app {APP}"
	)
