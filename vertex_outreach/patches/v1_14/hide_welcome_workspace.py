# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Show Frappe's Welcome Workspace only to System Managers, so nobody else lands on it. Safe to
run twice: the second run changes nothing (after_migrate keeps it so after Frappe re-syncs it)."""

from vertex_outreach.access import FALLBACK_WORKSPACE, hide_welcome_workspace


def execute():
	changed = hide_welcome_workspace()
	print(f"{FALLBACK_WORKSPACE}: {', '.join(changed) if changed else 'already System Manager only'}")
