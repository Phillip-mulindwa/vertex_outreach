# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import escape_html

from vertex_outreach.operations.metrics import clear_cache
from vertex_outreach.operations.normalize import key
from vertex_outreach.operations.setup import teams


class StaffProfile(Document):
	def on_update(self):
		# who is listed, their team and On leave all change the dashboard
		clear_cache()

	def validate(self):
		if not self.full_name:
			self.full_name = frappe.db.get_value("User", self.user, "full_name")
		if self.team and self.team not in teams() and self.team != self.get_db_value("team"):
			frappe.throw(
				_("{0} is not one of the teams. They are set in Outreach Settings.").format(
					escape_html(self.team)
				),
				title=_("Not a team"),
			)
		self._check_aliases()

	def _check_aliases(self):
		"""An alias may name only one person, or sheets couldn't be matched."""
		seen = set()
		for row in self.aliases:
			row.alias = (row.alias or "").strip()
			k = key(row.alias)
			if not k or k in seen:
				continue
			seen.add(k)
			for other in frappe.get_all(
				"Staff Alias",
				filters={"parenttype": self.doctype, "parent": ["!=", self.name or ""]},
				fields=["parent", "alias"],
			):
				if key(other.alias) == k:
					frappe.throw(
						_("The alias {0} is already used by {1}.").format(
							escape_html(row.alias), other.parent
						),
						title=_("Alias in use"),
					)
