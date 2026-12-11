# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Make sure the Custom DocPerm rows the team pages need exist (central/docperms.py): Outreach Contact and
Needs Checking read/write for Team Lead and Daily Reporter, Company Event read/create, Report Draft full.
Only adds rows or switches rights on; never removes anything. Safe to run twice."""

from vertex_outreach.central.docperms import ensure


def execute():
	changed = ensure()
	print("Team permissions: " + ("; ".join(changed) if changed else "nothing to add"))
