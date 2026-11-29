# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document

from vertex_outreach.operations.metrics import clear_cache


class Team(Document):
	def validate(self):
		self.team_name = (self.team_name or "").strip()

	def on_update(self):
		clear_cache()
		from vertex_outreach.vertex_outreach.doctype.staff_profile.staff_profile import grant_lead_roles

		# the lead records the team's work on My Work: Team Lead and Daily Reporter
		grant_lead_roles(self.team_lead)


def members(team: str, include_left: bool = False) -> list[str]:
	"""The users whose Staff Profile is in `team` (Left staff only when asked)."""
	filters = {"team": team}
	if not include_left:
		filters["status"] = ["!=", "Left"]
	return frappe.get_all("Staff Profile", filters=filters, pluck="user", order_by="full_name")
