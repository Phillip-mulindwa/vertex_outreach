# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""A team's report for a day that needed correcting: a team lead's request ("Ask Operations to
correct it", shown under Needs attention until it is done) and the correction itself (who changed
what, and why). Made only through vertex_outreach.operations.daily_report."""

from frappe.model.document import Document


class ReportCorrection(Document):
	pass
