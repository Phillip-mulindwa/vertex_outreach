# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Past reports: My Work's list of the last 14 working days, a sent day read only with the companies it
updated, a missed day sent late that counts for its own day, the correction flow, and the Ops Dashboard's
report calendar."""

import json
from datetime import datetime

import frappe

from vertex_outreach.operations import daily_report as DR
from vertex_outreach.operations import metrics
from vertex_outreach.tests.test_corrections import LONDON, CorrectionTestCase, at
from vertex_outreach.tests.test_daily_report import FRIDAY

WEDNESDAY = "2026-11-25"


class TestPastReports(CorrectionTestCase):
	def day(self, past, date):
		return next(d for d in past["days"] if d["date"] == date)

	def held(self, day):
		metrics.clear_cache()
		return metrics.per_team(day, day).get("Team 1", {}).get("meetings_held", 0)

	def test_yesterday_s_sent_report_opens_read_only_with_the_companies_it_updated(self):
		self.sent_friday()
		self.clock(at(30, 14))  # Monday after the cutoff
		d = self.report(date=FRIDAY)
		self.assertFalse(d["editable"])
		self.assertTrue(d["can_ask"])
		self.assertIsNone(d["sent"]["late_on"])
		self.assertEqual({r["company"] for r in d["rows"] if r["lead"]}, {"Kite School", "Elm Academy"})
		past = self.as_user(self.tess, DR.past_reports)
		friday = self.day(past, FRIDAY)
		self.assertEqual((friday["state"], friday["by"]), (DR.ON_TIME, "Tess Lead"))
		self.assertNotIn("2026-11-28", [x["date"] for x in past["days"]], "weekends are never listed")

	def test_a_missed_day_is_sent_late_and_counts_for_its_own_day(self):
		self.booked(self.amina, "hello@kite-cr.example", "Kite School", day=WEDNESDAY)
		self.clock(at(30, 15))
		wednesday = self.day(self.as_user(self.tess, DR.past_reports), WEDNESDAY)
		self.assertEqual(wednesday["state"], DR.MISSING)
		self.assertTrue(wednesday["can_send"])
		rows = self.report(date=WEDNESDAY)["rows"]
		self.as_user(self.tess, DR.save_draft, json.dumps(rows), date=WEDNESDAY)
		self.assertIsNotNone(DR.read_draft("Team 1", WEDNESDAY))
		before_monday = self.held("2026-11-30")
		self.send(rows, date=WEDNESDAY)
		report = DR.sent_report("Team 1", WEDNESDAY)
		frappe.db.set_value("Report Import", report.name, "creation", "2026-11-30 15:00:00", update_modified=False)
		self.assertEqual(self.held(WEDNESDAY), 1, "counts for the day it was about")
		self.assertEqual(self.held("2026-11-30"), before_monday, "not for the day it was sent")
		self.assertIsNone(DR.read_draft("Team 1", WEDNESDAY), "its draft is cleared when sent")
		self.assertEqual(self.report(date=WEDNESDAY)["sent"]["late_on"], "2026-11-30")
		wednesday = self.day(self.as_user(self.tess, DR.past_reports), WEDNESDAY)
		self.assertEqual((wednesday["state"], wednesday["late_on"]), (DR.LATE, "2026-11-30"))

	def test_only_seven_days_back_can_still_be_sent(self):
		self.clock(datetime(2026, 11, 30, 15, tzinfo=LONDON))
		old = self.day(self.as_user(self.tess, DR.past_reports), "2026-11-20")
		self.assertEqual(old["state"], DR.MISSING)
		self.assertFalse(old["can_send"])

	def test_a_correction_shows_as_asked_and_its_approval_updates_the_numbers(self):
		rows = self.sent_friday()
		self.clock(at(30, 14))
		self.as_user(self.tess, DR.request_correction, FRIDAY, "Elm was a no-show")
		self.assertTrue(self.day(self.as_user(self.tess, DR.past_reports), FRIDAY).get("asked"))
		held = self.held(FRIDAY)
		rows = self.report(self.dina, date=FRIDAY, team="Team 1")["rows"]
		self.row(rows, "Elm Academy")["outcome"] = "No-show"
		self.send(rows, self.dina, date=FRIDAY, team="Team 1", reason="Tess asked: Elm didn't show")
		self.assertEqual(self.held(FRIDAY), held - 1)
		self.assertFalse(self.day(self.as_user(self.tess, DR.past_reports), FRIDAY).get("asked"))

	def test_the_ops_dashboard_calendar_shows_on_time_late_and_missing(self):
		self.sent_friday()
		self.clock(at(30, 14))
		cal = self.as_user(self.dina, DR.report_calendar)
		team1 = next(t for t in cal["teams"] if t["team"] == "Team 1")
		by_day = dict(zip(cal["days"], team1["days"]))
		self.assertEqual(by_day[FRIDAY]["state"], DR.ON_TIME)
		self.assertEqual(by_day[WEDNESDAY]["state"], DR.MISSING)
		self.assertEqual(cal["days"], sorted(cal["days"]), "oldest first, left to right")
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, DR.report_calendar)
