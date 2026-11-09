# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

from vertex_outreach.contacts import update_organization_keys


def execute():
	"""Fill the company search key of every existing lead. Idempotent."""
	update_organization_keys()
