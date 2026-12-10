# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Delete Report Drafts left behind for a team and date whose report is Done (sent with no
problems): the page used to save them again after sending. Drafts never sent are kept and listed.
Safe to run twice: the second run deletes nothing."""

from vertex_outreach.operations.daily_report import clear_sent_drafts


def execute():
	result = clear_sent_drafts()
	print(f"Report drafts deleted (already sent): {len(result['deleted'])} {result['deleted']}")
	print(f"Report drafts kept (never sent): {len(result['kept'])} {result['kept']}")
