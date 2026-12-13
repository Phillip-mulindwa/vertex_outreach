# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Ops Dashboard's day (live, 13 Dec): ‹ Yesterday · Today › with yesterday the last working day, and on
mornings a strip of yesterday's reports for Operations, each team sent or missing and opening its report."""

from datetime import datetime
from unittest.mock import patch

import frappe

from vertex_outreach.operations import dashboard
from vertex_outreach.tests.test_goals import GoalsTestCase

MONDAY = "2026-11-30"


class TestDaySwitch(GoalsTestCase):
	def switch(self, user, hour, day=MONDAY):
		with patch("frappe.utils.now_datetime", return_value=datetime(2026, 11, 30, hour, 0)):
			return self.as_user(user, dashboard.day_switch, frappe.utils.getdate(day))

	def test_yesterday_is_the_last_working_day(self):
		self.set_today(MONDAY)
		out = self.switch(self.dina, 15)
		self.assertEqual((out["today"], out["yesterday"]), (MONDAY, "2026-11-27"))  # Friday
		self.assertIsNone(out["yesterday_reports"], "afternoons: no strip")

	def test_mornings_show_yesterdays_reports_to_operations(self):
		self.set_today(MONDAY)
		out = self.switch(self.dina, 9)["yesterday_reports"]
		self.assertEqual(out["day"], "2026-11-27")
		teams = {t["team"]: t for t in out["teams"]}
		self.assertIn("Team 1", teams)
		self.assertTrue(all(t["state"] in ("on_time", "late", "missing") for t in out["teams"]))
		self.assertEqual(out["missing"], sum(1 for t in out["teams"] if t["state"] == "missing"))
		self.assertIsNone(self.switch(self.tess, 9)["yesterday_reports"], "Operations only")
		self.assertIsNone(self.switch(self.dina, 9, day="2026-11-27")["yesterday_reports"], "only when on today")

	def test_the_page_has_the_switch_and_the_strip(self):
		js = open(frappe.get_app_path("vertex_outreach", "vertex_outreach", "page", "ops_dashboard",
			"ops_dashboard.js")).read()
		for text in ('data-day-go="yesterday"', 'data-day-go="today"', 'data-day-go="-1"', "render_yesterday(",
			'class="vx-yday"', "vx-cal-day-open"):
			self.assertIn(text, js)
