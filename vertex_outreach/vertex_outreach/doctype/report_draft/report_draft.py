# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""A team's report for a day while it is being written in Send today's report: saved every few
seconds and on each change, restored when the report is opened again, and removed once it is
sent. One per team and date (its name). Made only through vertex_outreach.operations.daily_report."""

from frappe.model.document import Document


class ReportDraft(Document):
	pass
