# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Team standings: scores against pro-rated goals, the cap, ties, the overall average, the
red / amber / green zones, what staff may see, and switching period."""

import json
import unittest
from datetime import date
from unittest.mock import patch

import frappe

from vertex_outreach.operations import goals, metrics, standings
from vertex_outreach.operations.standings import AMBER, GREEN, RED, Entry, Rules, rank, score
from vertex_outreach.tests.test_operations import OperationsTestCase

WEDNESDAY = date(2026, 11, 25)  # Monday to Wednesday done: 3 of 5 working days, 60% of a week


def positions(entries):
	return {e.key: (e.position, e.zone) for e in entries}


class TestRules(unittest.TestCase):
	def test_score_is_actual_over_pro_rated_goal_capped(self):
		self.assertEqual(score(3, 6, 1.5), 0.5)
		self.assertEqual(score(6, 6, 1.5), 1.0)
		self.assertEqual(score(30, 6, 1.5), 1.5)  # one huge day can't run away with it
		self.assertEqual(score(30, 6, 2.0), 2.0)
		self.assertIsNone(score(3, 0, 1.5))  # no goal: not ranked

	def test_ties_share_a_position_unless_the_raw_total_separates_them(self):
		entries = [Entry("A", 1.0, raw=5), Entry("B", 1.0, raw=5), Entry("C", 0.5, raw=9), Entry("D", 0.2)]
		self.assertEqual([(e.key, e.position) for e in rank(entries, Rules())],
			[("A", 1), ("B", 1), ("C", 3), ("D", 4)])
		entries = [Entry("A", 0.9, raw=5), Entry("B", 0.9, raw=6)]
		self.assertEqual(positions(rank(entries, Rules())), {"B": (1, GREEN), "A": (2, RED)})

	def test_last_place_is_red_and_the_others_green(self):
		entries = [Entry("A", 1.2), Entry("B", 0.9), Entry("C", 0.4), Entry("None", None)]
		self.assertEqual(positions(rank(entries, Rules())),
			{"A": (1, GREEN), "B": (2, GREEN), "C": (3, RED), "None": (None, None)})

	def test_a_last_team_on_pace_is_amber_not_red(self):
		entries = [Entry("A", 1.4), Entry("B", 1.0)]
		self.assertEqual(positions(rank(entries, Rules())), {"A": (1, GREEN), "B": (2, AMBER)})
		self.assertEqual(positions(rank([Entry("A", 1.4), Entry("B", 0.99)], Rules()))["B"], (2, RED))
		# the exception and the on-pace level are settings
		self.assertEqual(positions(rank(entries, Rules(amber_when_on_pace=False)))["B"], (2, RED))
		self.assertEqual(positions(rank([Entry("A", 1.4), Entry("B", 0.9)], Rules(on_pace=0.9)))["B"], (2, AMBER))

	def test_red_places_setting(self):
		entries = [Entry(k, s) for k, s in (("A", 1.3), ("B", 0.9), ("C", 0.6), ("D", 0.3))]
		zones = {k: z for k, (_p, z) in positions(rank(entries, Rules(red_places=2))).items()}
		self.assertEqual(zones, {"A": GREEN, "B": GREEN, "C": RED, "D": RED})
		zones = {k: z for k, (_p, z) in positions(rank(entries, Rules(red_places=0))).items()}
		self.assertEqual(set(zones.values()), {GREEN})
		# never everyone: with 10 red places, first place is still green
		zones = {k: z for k, (_p, z) in positions(rank(entries, Rules(red_places=10))).items()}
		self.assertEqual(zones["A"], GREEN)

	def test_nobody_is_last_when_everyone_ties_or_only_one_team_is_ranked(self):
		self.assertEqual(positions(rank([Entry("A", 0.5), Entry("B", 0.5)], Rules())),
			{"A": (1, GREEN), "B": (1, GREEN)})
		self.assertEqual(positions(rank([Entry("A", 0.1), Entry("B", None)], Rules())),
			{"A": (1, GREEN), "B": (None, None)})

	def test_average_and_ordinals(self):
		self.assertEqual(standings.average([1.5, None, 0.5]), 1.0)
		self.assertIsNone(standings.average([None, None]))
		self.assertEqual([standings.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 103, None)],
			["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "103rd", "—"])


class TestStandings(OperationsTestCase):
	"""Team 1 is Amina, Brian and Tess (lead); Team 2 is Chloe. The numbers come from a fixed
	per_user so every figure is easy to follow."""

	DONE = {
		"amina": {"meetings_held": 8, "slas_signed": 1},
		"brian": {"meetings_held": 4, "slas_signed": 2},
		"chloe": {"meetings_held": 3, "slas_signed": 4, "portal_given": 1},
	}

	def setUp(self):
		super().setUp()
		self.dina = self.users["dina.director"]
		self.tess = self.users["tess.lead"]
		# Team 1's pair is Tess alone (a pair member is in the team)
		frappe.db.set_value("Team", "Team 1", {"team_lead": self.tess, "it_partner": None})
		people = {"amina": self.amina, "brian": self.brian, "chloe": self.chloe}
		self.per_user = {people[k]: {**metrics.empty(), **v} for k, v in self.DONE.items()}
		self.calls = []

		def per_user(start, end, users=None):
			self.calls.append((start, end))
			return self.per_user

		p = patch.object(metrics, "per_user", side_effect=per_user)
		p.start()
		self.addCleanup(p.stop)

		# a team's numbers are its records (the team they were recorded for): here, its people's
		def per_team(start, end, users=None, teams=None):
			out = {}
			for user, done in self.per_user.items():
				team = frappe.db.get_value("Staff Profile", user, "team")
				bucket = out.setdefault(team, metrics.empty())
				for m, v in done.items():
					bucket[m] += v
			return out

		t = patch.object(metrics, "per_team", side_effect=per_team)
		t.start()
		self.addCleanup(t.stop)
		# as on a site where nobody has saved the standings settings yet
		frappe.db.sql("delete from `tabSingles` where `doctype` = 'Outreach Settings' and `field` like 'standings%%'")
		frappe.clear_document_cache("Outreach Settings", "Outreach Settings")
		self.goal(team="Team 1", metric="meetings_held", target_value=10)  # 6 expected by Wednesday
		self.goal(team="Team 2", metric="meetings_held", target_value=10)
		self.goal(team="Team 1", metric="slas_signed", target_value=5)  # 3 expected; Team 2 has none

	def goal(self, **values):
		return frappe.get_doc({"doctype": goals.GOAL, "scope": "Team", "period": "Week",
			"start_date": "2026-11-23", **values}).insert()

	def build(self, viewer=None, period="Week", day=WEDNESDAY):
		return standings.build(day, period, viewer or self.amina)

	def row(self, data, team):
		return next(r for r in data["rows"] if r["team"] == team)

	def test_scores_pro_rated_capped_and_teams_without_a_goal_left_out(self):
		data = self.build()
		one, two = self.row(data, "Team 1"), self.row(data, "Team 2")
		meetings = one["metrics"]["meetings_held"]
		self.assertEqual((meetings["actual"], meetings["target"], meetings["expected"]), (12, 10, 6))
		self.assertEqual(meetings["score"], 150)  # 12 / 6 = 200%, capped at 150%
		self.assertEqual(two["metrics"]["meetings_held"]["score"], 50)  # 3 / 6
		self.assertEqual(one["metrics"]["slas_signed"]["score"], 100)  # 3 / 3
		# Team 2 has no SLA goal: its 4 SLAs show, but it is not ranked for SLAs
		slas = two["metrics"]["slas_signed"]
		self.assertEqual((slas["actual"], slas["target"], slas["position"], slas["position_label"]), (4, None, None, "—"))
		self.assertEqual(one["metrics"]["slas_signed"]["position"], 1)
		# nobody has a portal goal
		self.assertTrue(all(r["metrics"]["portal_given"]["position"] is None for r in data["rows"]))

	def test_overall_is_the_average_of_the_metrics_with_goals(self):
		data = self.build()
		one, two = self.row(data, "Team 1"), self.row(data, "Team 2")
		self.assertEqual((one["score"], one["position_label"], one["zone"]), (125, "1st", GREEN))  # (150 + 100) / 2
		self.assertEqual((two["score"], two["position_label"], two["zone"]), (50, "2nd", RED))
		# the race lanes: how far along the period's goals (score x 60% of the week gone)
		self.assertEqual((data["pace"], one["progress"], two["progress"]), (60, 75, 30))
		self.assertEqual(self.row(data, "Team 1")["metrics"]["meetings_held"]["zone"], GREEN)
		self.assertEqual(self.row(data, "Team 2")["metrics"]["meetings_held"]["zone"], RED)
		# teams with no goals at all are listed after the ranked ones, unranked
		ranked = [r["team"] for r in data["rows"] if r["position"]]
		self.assertEqual(ranked, ["Team 1", "Team 2"])
		self.assertTrue(all(r["position"] is None for r in data["rows"][2:]))

	def test_a_last_team_meeting_its_goal_is_amber_and_settings_change_the_zones(self):
		self.per_user[self.chloe]["meetings_held"] = 7  # 7 / 6: on pace, still last overall
		data = self.build()
		self.assertEqual(self.row(data, "Team 2")["zone"], AMBER)
		frappe.db.set_single_value("Outreach Settings", "standings_amber_when_on_pace", 0)
		frappe.clear_document_cache("Outreach Settings", "Outreach Settings")
		self.assertEqual(self.row(self.build(), "Team 2")["zone"], RED)
		frappe.db.set_single_value("Outreach Settings", {"standings_red_places": 0, "standings_score_cap": 300})
		frappe.clear_document_cache("Outreach Settings", "Outreach Settings")
		data = self.build()
		self.assertEqual(self.row(data, "Team 2")["zone"], GREEN)
		self.assertEqual(self.row(data, "Team 1")["metrics"]["meetings_held"]["score"], 200)

	def test_settings_default_when_not_set(self):
		self.assertEqual(Rules.from_settings(), Rules(cap=1.5, red_places=1, on_pace=1.0, amber_when_on_pace=True))

	def test_staff_see_team_standings_and_only_their_own_position(self):
		# Amina has no personal goals: 8 meetings against a third of 6, 1 SLA against a third of 3
		frappe.set_user(self.amina)
		data = standings.get_standings(period="Week", date=str(WEDNESDAY))
		frappe.set_user("Administrator")
		self.assertEqual(data["my_team"], "Team 1")
		self.assertTrue(self.row(data, "Team 1")["mine"])
		self.assertEqual(data["me"], {"position": 2, "position_label": "2nd", "of": 3, "team": "Team 1",
			"basis": "share of team goal"})  # Brian: 150% and 150% beats Amina's 150% and 100%
		self.assertNotIn("people", data)
		text = json.dumps(data, default=str)
		for other in (self.brian, self.tess, self.chloe):
			self.assertNotIn(other, text)
		# a team lead is staff too
		self.assertNotIn("people", self.build(viewer=self.tess))

	def test_the_director_sees_everyone(self):
		data = self.build(viewer=self.dina)
		self.assertIsNone(data["me"])  # not in a team
		team_1 = [(p["user"], p["position_label"], p["score"]) for p in data["people"]["Team 1"]]
		self.assertEqual(team_1, [(self.brian, "1st", 150), (self.amina, "2nd", 125), (self.tess, "—", 0)])  # nothing done: no place
		self.assertEqual([p["user"] for p in data["people"]["Team 2"]], [self.chloe])

	def test_personal_goals_rank_a_person_against_their_own_goals(self):
		frappe.get_doc({"doctype": goals.GOAL, "scope": "Person", "user": self.amina, "metric": "meetings_held",
			"period": "Week", "target_value": 5, "start_date": "2026-11-23"}).insert()
		me = self.build()["me"]
		# 8 against 3 expected: capped 150%, level with Brian, and ahead on the raw total (9 to 6)
		self.assertEqual((me["position"], me["of"], me["basis"]), (1, 3, "personal goals"))

	def test_switching_period(self):
		week = self.build()
		self.assertEqual((week["from_date"], week["to_date"]), ("2026-11-23", "2026-11-29"))
		day = self.build(period="Day")
		self.assertEqual((day["period"], day["from_date"], day["to_date"]), ("Day", "2026-11-25", "2026-11-25"))
		# a weekly goal of 10 is 2 a day, all of it due by the end of the day
		self.assertEqual(self.row(day, "Team 1")["metrics"]["meetings_held"]["target"], 2)
		self.assertEqual(self.row(day, "Team 1")["metrics"]["meetings_held"]["expected"], 2)
		month = self.build(period="Month")
		working = goals.working_days(date(2026, 11, 1), date(2026, 11, 30))
		self.assertEqual(self.row(month, "Team 1")["metrics"]["meetings_held"]["target"], round(10 * working / 5, 1))
		self.assertEqual(self.calls[-1], (date(2026, 11, 1), date(2026, 11, 30)))
		# a goal set for the period wins over a scaled one
		self.goal(team="Team 2", metric="meetings_held", period="Day", target_value=3)
		self.assertEqual(self.row(self.build(period="Day"), "Team 2")["metrics"]["meetings_held"]["target"], 3)
		self.assertEqual(self.row(self.build(), "Team 2")["metrics"]["meetings_held"]["target"], 10)
		# an unknown period falls back to the week
		self.assertEqual(standings.get_standings(period="Year", date=str(WEDNESDAY))["period"], "Week")


class TestRace(TestStandings):
	"""The dashboard's race: a tab per metric, the lanes and the headline always on the same
	metric, and the period's progress against that period's target."""

	# only the race tests here, not TestStandings' again
	test_scores_pro_rated_capped_and_teams_without_a_goal_left_out = None
	test_overall_is_the_average_of_the_metrics_with_goals = None
	test_a_last_team_meeting_its_goal_is_amber_and_settings_change_the_zones = None
	test_settings_default_when_not_set = None
	test_staff_see_team_standings_and_only_their_own_position = None
	test_the_director_sees_everyone = None
	test_personal_goals_rank_a_person_against_their_own_goals = None
	test_switching_period = None

	def lane(self, data, team, metric):
		return self.row(data, team)["race"][metric]

	def test_a_tab_per_metric(self):
		data = self.build(viewer=self.dina)
		self.assertEqual([m["metric"] for m in data["race_metrics"]],
			["meetings_held", "new", "second", "slas_signed", "portal_given"])
		self.assertEqual([m["label"] for m in data["race_metrics"]], ["Meetings", "New", "Second", "SLAs", "Portal"])
		for row in data["rows"]:
			self.assertEqual(set(row["race"]), set(standings.RACE_METRICS))
		self.assertEqual(set(data["headline"]), set(standings.RACE_METRICS))

	def test_week_lanes_show_the_week_so_far_and_the_daily_rate(self):
		data = self.build(viewer=self.dina)
		one, two = self.lane(data, "Team 1", "meetings_held"), self.lane(data, "Team 2", "meetings_held")
		self.assertEqual(one["text"], "12 of 10 this week · 6 ahead of pace")
		self.assertEqual((one["actual"], one["target"], one["per_day"], one["progress"]), (12, 10, 2, 100))
		self.assertEqual(two["text"], "3 of 10 this week · 3 behind pace")
		self.assertEqual((one["position"], two["position"], two["zone"]), (1, 2, RED))
		# ranked on this metric alone: Team 2 has no SLA goal, so it has no place on SLAs
		slas = self.lane(data, "Team 1", "slas_signed"), self.lane(data, "Team 2", "slas_signed")
		self.assertEqual(slas[0]["text"], "3 of 5 this week · on pace")
		self.assertEqual(slas[0]["position"], 1)
		self.assertEqual(slas[1]["text"], "4 this week, no goal")
		self.assertIsNone(slas[1]["position"])

	def test_daily_lanes_read_of_the_days_target(self):
		data = self.build(viewer=self.dina, period="Day")
		self.assertEqual(self.lane(data, "Team 1", "meetings_held")["text"], "12 of 2 today · 10 ahead of pace")  # 10 a week is 2 a day
		self.goal(team="Team 2", metric="meetings_held", period="Day", target_value=16)
		data = self.build(viewer=self.dina, period="Day")
		self.assertEqual(self.lane(data, "Team 2", "meetings_held")["text"], "3 of 16 today · 13 behind pace")
		self.assertEqual(self.lane(data, "Team 2", "slas_signed")["text"], "4 today, no goal")

	def test_the_headline_is_the_same_metric_for_the_whole_company(self):
		data = self.build(viewer=self.dina)
		h = data["headline"]["meetings_held"]
		self.assertEqual((h["actual"], h["target"], h["label"]), (15, 20, "Sum of team goals"))
		self.assertEqual(h["text"], "15 of 20 this week · 3 ahead of pace")
		left = goals.remaining_working_days(WEDNESDAY, "Week") or 1
		self.assertEqual(h["needed_per_day"], -(-5 // left))
		self.assertIsNone(data["headline"]["portal_given"]["target"])  # no goal anywhere
		self.assertEqual(data["headline"]["portal_given"]["actual"], 1)
		# a Whole company goal wins over the sum of the teams' goals
		frappe.get_doc({"doctype": goals.GOAL, "scope": goals.COMPANY, "metric": "slas_signed", "period": "Week",
			"target_value": 12, "start_date": "2026-11-23"}).insert()
		h = self.build(viewer=self.dina)["headline"]["slas_signed"]
		self.assertEqual((h["actual"], h["target"], h["label"]), (7, 12, "Company goal"))

	def test_staff_get_no_company_headline_or_other_teams_lanes(self):
		data = self.build(viewer=self.amina)
		self.assertNotIn("headline", standings.for_viewer(data, self.amina))
		self.assertIn("race", self.row(data, "Team 1"))
		self.assertNotIn("race", self.row(data, "Team 2"))


class TestDashboardDefault(OperationsTestCase):
	def test_the_dashboard_opens_on_today(self):
		frappe.set_user(self.users["dina.director"])
		try:
			from vertex_outreach.operations import dashboard

			data = dashboard.get_dashboard(date="2026-11-25")
		finally:
			frappe.set_user("Administrator")
		self.assertEqual((data["period"], data["from_date"], data["to_date"]), ("Day", "2026-11-25", "2026-11-25"))


class TestSettingsPatch(OperationsTestCase):
	def test_stores_defaults_once_and_keeps_chosen_values(self):
		from vertex_outreach.patches.v1_9 import standings_settings

		frappe.db.sql("delete from `tabSingles` where `doctype` = 'Outreach Settings' and `field` like 'standings%%'")
		frappe.db.set_single_value("Outreach Settings", "standings_red_places", 2)
		standings_settings.execute()
		standings_settings.execute()
		get = lambda f: frappe.utils.cint(standings.stored_settings()[f])  # noqa: E731
		self.assertEqual((get("standings_score_cap"), get("standings_red_places"), get("standings_on_pace"),
			get("standings_amber_when_on_pace")), (150, 2, 100, 1))
