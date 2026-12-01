# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class ReportImportRow(Document):
	def before_save(self):
		from vertex_outreach.vertex_outreach.doctype.team.team import stamp_team

		# the team it is recorded for stays with it (Team: stamp_team)
		stamp_team(self, "staff", my_work_team(self.report_import))


def my_work_team(report_import: str | None) -> str | None:
	"""A row of a report sent from My Work is for that report's team (a file uploaded by Operations
	can hold several teams' rows: each row is then its staff member's team)."""
	from vertex_outreach.vertex_outreach.doctype.report_import.report_import import fingerprint_team

	if not report_import:
		return None
	return fingerprint_team(frappe.db.get_value("Report Import", report_import, "source_fingerprint"))


def on_doctype_update():
	frappe.db.add_index("Report Import Row", ["staff", "row_date"])
