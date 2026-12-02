# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Correcting past reports: a team lead's cutoff (12:00 UK on the next working day), "Ask
Operations to correct it" under Needs attention, and managers' corrections with a reason and the
history of what changed."""

from datetime import datetime
from unittest.mock import patch

import frappe

from vertex_outreach.operations import daily_report as DR
from vertex_outreach.operations import dashboard, metrics, wins
from vertex_outreach.tests.test_daily_report import FRIDAY, MEETING, ReportTestCase

LONDON = wins.LONDON


def at(day, hour, minute=0):
	return datetime(2026, 11, day, hour, minute, tzinfo=LONDON)


class CorrectionTestCase(ReportTestCase):
	def setUp(self):
		super().setUp()
		self.set_today("2026-11-30")  # Monday
		self.now = None
		self.clock(at(27, 16))

	def clock(self, when):
		if self.now:
			self.now.stop()
		self.now = patch("vertex_outreach.operations.daily_report.london_now", return_value=when)
		self.now.start()
		self.addCleanup(lambda: self.now and self.now.stop())

	def sent_friday(self):
		"""Tess sent Friday's report on Friday: Kite held, Elm held."""
		self.booked(self.amina, "hello@kite-cr.example", "Kite School")
		self.booked(self.brian, "info@elm-cr.example", "Elm Academy")
		rows = self.report(date=FRIDAY)["rows"]
		self.send(rows, date=FRIDAY)
		report = DR.sent_report("Team 1", FRIDAY)
		frappe.db.set_value("Report Import", report.name, "creation", "2026-11-27 16:00:00", update_modified=False)
		return rows


class TestLeadCutoff(CorrectionTestCase):
	def test_the_deadline_is_noon_on_the_next_working_day(self):
		self.assertEqual(DR.lead_deadline("2026-11-27"), at(30, 12))  # Friday -> Monday
		self.assertEqual(DR.lead_deadline("2026-11-25"), at(26, 12))  # Wednesday -> Thursday

	def test_a_lead_can_change_it_until_noon(self):
		rows = self.sent_friday()
		self.clock(at(30, 11, 59))
		d = self.report(date=FRIDAY)
		self.assertTrue(d["editable"])
		self.assertFalse(d["correction"] or d["can_ask"])
		self.assertEqual(d["deadline"], "You can change it until 12:00 on Monday 30/11/2026.")
		self.row(rows, "Elm Academy")["outcome"] = "No-show"
		self.assertTrue(self.send(rows, date=FRIDAY)["ok"])
		self.assertEqual(frappe.db.get_value(MEETING, {"company": "Elm Academy"}, "status"), "No-show")

	def test_after_noon_it_is_read_only_for_the_lead(self):
		rows = self.sent_friday()
		self.clock(at(30, 12, 1))
		d = self.report(date=FRIDAY)
		self.assertFalse(d["editable"])
		self.assertTrue(d["can_ask"])
		self.assertIsNone(d["deadline"])
		with self.assertRaises(frappe.PermissionError):
			self.send(rows, date=FRIDAY)
		frappe.clear_messages()

	def test_a_report_sent_late_can_be_fixed_the_day_it_was_sent(self):
		self.booked(self.amina, "hello@kite-cr.example", "Kite School", day="2026-11-25")
		rows = self.report(date="2026-11-25")["rows"]
		self.clock(at(30, 15))  # Wednesday's report, sent on Monday afternoon
		self.send(rows, date="2026-11-25")
		report = DR.sent_report("Team 1", "2026-11-25")
		frappe.db.set_value("Report Import", report.name, "creation", "2026-11-30 15:00:00", update_modified=False)
		self.assertTrue(self.report(date="2026-11-25")["editable"])
		self.clock(datetime(2026, 12, 1, 9, 0, tzinfo=LONDON))
		self.assertFalse(self.report(date="2026-11-25")["editable"])


class TestRequests(CorrectionTestCase):
	def test_ask_operations_puts_the_request_under_needs_attention(self):
		self.sent_friday()
		self.clock(at(30, 14))
		r = self.as_user(self.tess, DR.request_correction, FRIDAY, "Elm Academy was a no-show")
		self.assertIn("Sent to Operations", r["message"])
		self.assertEqual(self.report(date=FRIDAY)["asked"][0]["request"], "Elm Academy was a no-show")
		attention = self.as_user(self.dina, dashboard.get_dashboard, date="2026-11-30")["attention"]
		request = attention["correction_requests"][0]
		self.assertEqual((request["team"], request["date"], request["request"]), ("Team 1", FRIDAY,
			"Elm Academy was a no-show"))
		self.assertEqual(request["label"], "Tess's team")
		# asking again adds to the same request
		self.as_user(self.tess, DR.request_correction, FRIDAY, "and Kite signed")
		self.assertEqual(frappe.db.count(DR.CORRECTION, {"team": "Team 1", "status": DR.REQUESTED}), 1)

	def test_a_request_needs_details_and_only_for_the_own_team(self):
		with self.assertRaises(frappe.ValidationError):
			self.as_user(self.tess, DR.request_correction, FRIDAY, "  ")
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, DR.request_correction, FRIDAY, "wrong", team="Team 2")
		frappe.clear_messages()


class TestManagerCorrection(CorrectionTestCase):
	def test_a_manager_corrects_with_a_reason_and_it_is_in_the_history(self):
		rows = self.sent_friday()
		self.clock(at(30, 14))
		self.as_user(self.tess, DR.request_correction, FRIDAY, "Elm was a no-show")
		held_before = metrics.per_team(FRIDAY, FRIDAY)["Team 1"]["meetings_held"]

		d = self.report(self.dina, date=FRIDAY, team="Team 1")
		self.assertTrue(d["editable"] and d["correction"])
		rows = d["rows"]
		self.row(rows, "Elm Academy")["outcome"] = "No-show"
		rows = [r for r in rows if r["company"] != "Kite School"] + [self.row(rows, "Kite School")]
		signed = [self.win_row(self.lead_of("hello@kite-cr.example"), self.dina, sla=True)]
		with self.assertRaises(frappe.ValidationError):
			self.send(rows, self.dina, date=FRIDAY, team="Team 1", win_rows=signed)
		frappe.clear_messages()
		result = self.send(rows, self.dina, date=FRIDAY, team="Team 1", reason="Tess asked: Elm didn't show",
			win_rows=signed)
		self.assertEqual(result["message"], "Report corrected for 27/11/2026")

		doc = frappe.get_doc(DR.CORRECTION, {"team": "Team 1", "report_date": FRIDAY})
		self.assertEqual((doc.status, doc.corrected_by, doc.reason), (DR.CORRECTED, self.dina,
			"Tess asked: Elm didn't show"))
		self.assertIn("Elm Academy: What happened changed from Held to No-show", doc.changes)
		self.assertIn("Added Kite School to SLAs signed and portals given", doc.changes)
		self.assertEqual(frappe.db.count(DR.CORRECTION), 1)  # the request was closed by it
		elm = frappe.db.get_value(MEETING, {"company": "Elm Academy"}, "name")
		self.assertTrue(frappe.db.exists("Version", {"ref_doctype": MEETING, "docname": elm}))
		# the numbers follow at once
		self.assertEqual(metrics.per_team(FRIDAY, FRIDAY)["Team 1"]["meetings_held"], held_before - 1)
		attention = self.as_user(self.dina, dashboard.get_dashboard, date="2026-11-30")["attention"]
		self.assertEqual(attention["correction_requests"], [])

	def test_a_manager_adds_and_removes_companies_on_any_day(self):
		self.booked(self.amina, "hello@kite-cr.example", "Kite School", day="2026-11-10")
		with self.assertRaises(frappe.ValidationError):  # a lead: 7 days back at most
			self.report(date="2026-11-10")
		frappe.clear_messages()
		d = self.report(self.dina, date="2026-11-10", team="Team 1")
		self.assertIsNone(d["earliest"])
		self.send(d["rows"], self.dina, date="2026-11-10", team="Team 1", reason="Missing report")
		lead = self.lead(company="Birch School", email="hi@birch-cr.example")
		match = self.as_user(self.dina, DR.match_lines, text="hi@birch-cr.example", date="2026-11-10", team="Team 1")
		rows = [match["lines"][0]["row"]]  # Kite taken out, Birch added
		self.send(rows, self.dina, date="2026-11-10", team="Team 1", reason="Wrong company")
		changes = frappe.get_all(DR.CORRECTION, filters={"team": "Team 1", "report_date": "2026-11-10"}, pluck="changes",
			order_by="creation desc")
		self.assertIn("Added Birch School", changes[0])
		self.assertIn("Removed Kite School", changes[0])
		self.assertEqual(frappe.db.get_value(MEETING, {"company": "Kite School"}, "removed_from_source"), 1)
		self.assertTrue(frappe.db.exists(MEETING, {"lead": lead, "meeting_date": "2026-11-10"}))

	def test_reports_page_lists_requests_and_one_day_reports_can_be_corrected(self):
		from vertex_outreach.operations import manage

		self.sent_friday()
		self.as_user(self.tess, DR.request_correction, FRIDAY, "Elm was a no-show")
		data = self.as_user(self.dina, manage.get_reports)
		self.assertEqual(data["requests"][0]["date"], FRIDAY)
		self.assertEqual(data["reports"][0]["correct"], {"team": "Team 1", "date": FRIDAY})
