# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from vertex_outreach.operations import importer

ALLOWED_EXTENSIONS = ("xlsx", "xlsm", "csv")


class ReportImport(Document):
	def before_save(self):
		from vertex_outreach.vertex_outreach.doctype.team.team import stamp_team

		# the team it is recorded for stays with it (Team: stamp_team)
		stamp_team(self, "reported_for" if self.reported_for else "uploaded_by", fingerprint_team(self.source_fingerprint))

	def before_insert(self):
		self.uploaded_by = frappe.session.user
		self.status = importer.QUEUED

	def validate(self):
		if self.file:
			extension = self.file.rsplit(".", 1)[-1].lower() if "." in self.file else ""
			if extension not in ALLOWED_EXTENSIONS:
				frappe.throw(_("Upload an XLSX or CSV file."), title=_("Wrong file type"))
		if not self.is_new() and self.has_value_changed("file"):
			frappe.throw(_("Upload a new file as a new Report Import."), title=_("File can't change"))

	def after_insert(self):
		# a report sent from My Work is saved in the same request (operations.daily_report)
		if not self.flags.sent_from_my_work:
			importer.enqueue(self.name)


def fingerprint_team(fingerprint: str | None) -> str | None:
	"""The team of a report sent from My Work ("my-work|<team>|<date>")."""
	parts = (fingerprint or "").split("|")
	return parts[1] if len(parts) == 3 and parts[0] == "my-work" else None
