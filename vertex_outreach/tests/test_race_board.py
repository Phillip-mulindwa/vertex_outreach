# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The race board (live, 13 Dec): ranked by place with 1st–4th badges, green/amber/red per period, the counts
per tab from the records, a daily goal × the working days for the week and month, and the quiet-time fallback
to This week; My Work's compact race shows the own team's bar only."""

from datetime import date
from unittest.mock import patch

import frappe

from vertex_outreach.operations import goals, metrics, standings
from vertex_outreach.tests.test_standings import WEDNESDAY, TestStandings

SATURDAY = date(2026, 11, 28)


class TestRaceBoard(TestStandings):
	# only the race board tests here
	for _name in [n for n in dir(TestStandings) if n.startswith("test_")]:
		locals()[_name] = None
	del _name

	def test_ranks_and_colours_for_each_period(self):
		for period in ("Day", "Week", "Month"):
			data = self.build(viewer=self.dina, period=period)
			ranked = [r for r in data["rows"] if r["position"]]
			self.assertEqual([r["position"] for r in ranked], sorted(r["position"] for r in ranked), period)
			self.assertEqual(ranked[0]["position_label"], "1st", period)
			self.assertIn(ranked[-1]["zone"], (standings.AMBER, standings.RED), period)
			self.assertEqual(ranked[0]["zone"], standings.GREEN, period)
			lanes = sorted((r["race"]["meetings_held"] for r in data["rows"] if r["race"]["meetings_held"]["position"]),
				key=lambda c: c["position"])
			self.assertTrue(all(c["zone"] in (standings.GREEN, standings.AMBER, standings.RED) for c in lanes))
			self.assertEqual(lanes[0]["position_label"], "1st")

	def test_a_daily_goal_times_the_working_days(self):
		frappe.db.delete(goals.GOAL, {"metric": "meetings_held"})
		self.goal(team="Team 1", metric="meetings_held", period="Day", target_value=3)
		week = self.lane(self.build(viewer=self.dina), "Team 1", "meetings_held")
		self.assertEqual(week["target"], 15)  # 3 a day × 5
		month = self.lane(self.build(viewer=self.dina, period="Month"), "Team 1", "meetings_held")
		self.assertEqual(month["target"], 3 * goals.working_days(*metrics.period_range(WEDNESDAY, "Month")))
		saturday = self.lane(self.build(viewer=self.dina, day=SATURDAY), "Team 1", "meetings_held")
		self.assertEqual(saturday["target"], 15, "a Saturday never makes the week's goal 0")

	def test_a_quiet_day_falls_back_to_this_week(self):
		data = standings.with_quiet_fallback(WEDNESDAY, "Day", self.dina)
		self.assertNotIn("fallback", data, "there is activity")
		self.per_user.clear()
		data = standings.with_quiet_fallback(WEDNESDAY, "Day", self.dina)
		self.assertEqual(data["period"], "Week")
		self.assertEqual(data["fallback"]["from"], "Day")

	def test_my_work_compact_race_shows_only_the_own_teams_bar(self):
		card = standings.compact(standings.build(WEDNESDAY, "Week", self.tess))
		mine = [r for r in card["rows"] if r["mine"]]
		others = [r for r in card["rows"] if not r["mine"]]
		self.assertEqual(len(mine), 1)
		self.assertIsNotNone(mine[0]["percent"])
		self.assertTrue(all("percent" not in r for r in others))
		self.assertIsNotNone(card["pace"])

	def test_the_board_draws_badges_and_moves(self):
		js = open(frappe.get_app_path("vertex_outreach", "public", "js", "standings.js")).read()
		self.assertIn("function badge(position", js)
		self.assertIn("prefers-reduced-motion", js)
		self.assertIn("slide($lanes, before)", js)
		self.assertIn("data.fallback", js)

	def lane(self, data, team, metric):
		return self.row(data, team)["race"][metric]


class TestRaceCountsFromRecords(TestStandings):
	"""The tabs count the records themselves (no mocked totals): New and Second meetings held by a team."""

	for _name in [n for n in dir(TestStandings) if n.startswith("test_")]:
		locals()[_name] = None
	del _name

	def test_new_and_second_tabs_count_the_meetings(self):
		patch.stopall()
		for i, kind in enumerate(("New", "New", "Second")):
			frappe.get_doc({"doctype": "Meeting Log", "meeting_date": WEDNESDAY, "status": "Done",
				"meeting_type": kind, "staff": self.amina, "company": f"Race Co {i}",
				"email": f"r{i}@race-vo.example"}).insert(ignore_permissions=True)
		data = standings.build(WEDNESDAY, "Week", self.dina)
		race = self.row(data, "Team 1")["race"]
		self.assertEqual((race["new"]["actual"], race["second"]["actual"]), (2, 1))
		self.assertEqual(race["meetings_held"]["actual"], 3)
