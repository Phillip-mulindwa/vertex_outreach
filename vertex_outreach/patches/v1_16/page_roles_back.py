# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Give the pages back to every role that should open them: a Custom Role made for one role (VA Manager on
check-leads and vertex-company) replaced the pages' own roles (central/page_access.py). Only adds; safe to repeat."""

from vertex_outreach.central.page_access import ensure_page_roles


def execute():
	changed = ensure_page_roles()
	print("Page access: " + ("; ".join(changed) if changed else "nothing to add"))
