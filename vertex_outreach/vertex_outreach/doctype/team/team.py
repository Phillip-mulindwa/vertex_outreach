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


def members(team: str, include_left: bool = False) -> list[str]:
	"""The users whose Staff Profile is in `team` (Left staff only when asked)."""
	filters = {"team": team}
	if not include_left:
		filters["status"] = ["!=", "Left"]
	return frappe.get_all("Staff Profile", filters=filters, pluck="user", order_by="full_name")
