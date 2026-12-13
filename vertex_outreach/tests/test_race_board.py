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

	def test_bar_colour_is_against_the_pace_line(self):
		G, A, R = standings.GREEN, standings.AMBER, standings.RED
		self.assertEqual([standings.pace_zone(a, 10) for a in (10, 12, 8.5, 8.4, 0)], [G, G, A, R, R])
		self.assertIsNone(standings.pace_zone(3, 0), "no goal, no colour")
		for period in ("Day", "Week", "Month"):
			for r in self.build(viewer=self.dina, period=period)["rows"]:
				c = r["race"]["meetings_held"]
				if c["target"] is not None:
					self.assertIn(c["pace_zone"], (G, A, R), period)
					self.assertEqual(c["record_metric"], "meetings_held")

	def test_the_line_under_each_bar(self):
		self.assertEqual(standings.lane_text(9, 16, "Day", expected=12), "9 of 16 today · 3 behind pace")
		self.assertEqual(standings.lane_text(30, 80, "Week", expected=29.5), "30 of 80 this week · on pace")
		self.assertEqual(standings.lane_text(14, 40, "Month", expected=11), "14 of 40 this month · 3 ahead of pace")
		self.assertEqual(standings.lane_text(4, None, "Day"), "4 today, no goal")

	def test_ties_share_a_place_and_my_work_says_where_you_are(self):
		def row(team, label, pos, held, mine=False):
			return {"team": team, "label": label, "position": pos, "position_label": standings.ordinal(pos),
				"mine": mine, "metrics": {"meetings_held": {"actual": held}}}
		rows = [row("T1", "Cornelius's team", 1, 12), row("T2", "Ours", 2, 9, True), row("T3", "Jude's team", 3, 4)]
		self.assertEqual(standings.place_line(rows, rows[1]), "You're 2nd, 3 meetings behind Cornelius's team")
		self.assertEqual(standings.place_line(rows, rows[0]), "You're 1st, 3 meetings ahead of Ours")
		tied = [row("T1", "Cornelius's team", 1, 9), row("T2", "Ours", 1, 9, True)]
		self.assertEqual(standings.place_line(tied, tied[1]), "You're 1st, level with Cornelius's team")
		card = standings.compact(standings.build(WEDNESDAY, "Week", self.tess))
		self.assertTrue(card["me_line"].startswith("You're "))
		entries = [standings.Entry("a", 1.0), standings.Entry("b", 1.0), standings.Entry("c", 0.5)]
		ranked = standings.rank(entries, standings.Rules())
		self.assertEqual([e.position for e in ranked], [1, 1, 3], "ties share a place")

	def test_a_bar_opens_its_records_and_the_pace_line_is_dashed(self):
		js = open(frappe.get_app_path("vertex_outreach", "public", "js", "standings.js")).read()
		self.assertIn("data-records", js)
		self.assertIn("opts.open_records(", js)
		self.assertIn("c.pace_zone", js)
		ops = open(frappe.get_app_path("vertex_outreach", "vertex_outreach", "page", "ops_dashboard",
			"ops_dashboard.js")).read()
		self.assertIn("open_records: (metric, team) => show_records(", ops)
		css = open(frappe.get_app_path("vertex_outreach", "public", "css", "vertex_ui.bundle.css")).read()
		self.assertIn("border-left: 2px dashed", css)
		self.assertIn('"transform .6s ease"', js)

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
