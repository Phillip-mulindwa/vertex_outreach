# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Universal goals: "Every team" (the same goal for each active team, unless a team has its own)
and "Whole company" (one target for all teams combined), all read through goals.resolve()."""

from unittest.mock import patch

import frappe

from vertex_outreach.operations import dashboard, goals, metrics, my_work, standings
from vertex_outreach.tests.test_access import make_user
from vertex_outreach.tests.test_goals import GOAL, WED, GoalsTestCase
from vertex_outreach.tests.test_operations import row, xlsx

KEY = ("meetings_held", "Week")


class UniversalGoalsTestCase(GoalsTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Team", "Team 2", "team_lead", self.brian)

	def universal(self, scope, by=None, **values):
		return self.goal(by=by, **{"scope": scope, "team": None, "metric": "meetings_held", "target_value": 10, **values})

	def meetings(self):
		"""Amina (Team 1) holds 2 meetings this week, Chloe (Team 2) 1."""
		self.upload(xlsx([
			row(day=24, company="Kite School", email="hello@kite-vo.example"),
			row(day=25, company="Oak College", email="hi@oak-vo.example"),
		]))
		self.upload(xlsx([row(day=24, staff="Chloe Nakato", company="Elm Academy", email="elm@elm-vo.example")]),
			user=self.chloe)


class TestResolver(UniversalGoalsTestCase):
	def test_an_every_team_goal_applies_to_each_team(self):
		g = self.universal(goals.EVERY_TEAM)
		self.assertEqual((g.team, g.title), (None, "Every team · Meetings held · 10 per week"))
		eff = goals.resolve(goals.london_today())
		teams = goals.active_teams()
		self.assertGreaterEqual(len(teams), 2)
		for t in teams:
			mine = eff.teams[t][KEY]
			self.assertEqual((mine.inherited_from, mine.team, mine.target_value), (g.name, t, 10), t)
		self.assertEqual(eff.every_team[g.name], {"applies_to": teams, "overridden_by": {}})

	def test_a_team_goal_overrides_it_for_that_team_only(self):
		every = self.universal(goals.EVERY_TEAM)
		own = self.goal(team="Team 2", metric="meetings_held", target_value=4)
		monthly = self.goal(team="Team 1", metric="meetings_held", period="Month", target_value=30)
		eff = goals.resolve(goals.london_today())
		self.assertEqual(eff.teams["Team 2"][KEY].name, own.name)
		self.assertIsNone(eff.teams["Team 2"][KEY].get("inherited_from"))
		# a monthly goal is a different period: Team 1 keeps the weekly Every team goal as well
		self.assertEqual(eff.teams["Team 1"][KEY].inherited_from, every.name)
		self.assertEqual(eff.teams["Team 1"][("meetings_held", "Month")].name, monthly.name)
		self.assertEqual(eff.every_team[every.name]["overridden_by"], {"Team 2": own.name})
		self.assertNotIn("Team 2", eff.every_team[every.name]["applies_to"])

	def test_a_new_team_inherits_it(self):
		every = self.universal(goals.EVERY_TEAM)
		frappe.get_doc({"doctype": "Team", "team_name": "Quillwort Team", "active": 1}).insert()
		eff = goals.resolve(goals.london_today())
		self.assertEqual(eff.teams["Quillwort Team"][KEY].inherited_from, every.name)
		data = standings.build(frappe.utils.getdate(WED), "Week", self.amina)
		new = next(r for r in data["rows"] if r["team"] == "Quillwort Team")
		self.assertEqual(new["metrics"]["meetings_held"]["target"], 10)
		self.assertIsNotNone(new["position"])

	def test_whole_company_progress_is_the_sum_of_team_totals(self):
		self.meetings()
		company = self.universal(goals.COMPANY)
		day = frappe.utils.getdate(WED)
		eff = goals.resolve(day)
		self.assertEqual(eff.company[KEY].name, company.name)
		progress = goals.progress(eff.company[KEY], day)
		per_team = metrics.per_team(*metrics.period_range(day, "Week"))
		team_totals = sum(per_team.get(t, metrics.empty())["meetings_held"] for t in goals.active_teams())
		self.assertEqual((progress["actual"], team_totals, progress["who"]), (3, 3, "Whole company"))

	def test_standings_and_my_work_read_goals_through_the_resolver(self):
		self.meetings()
		every = self.universal(goals.EVERY_TEAM)
		with patch.object(goals, "resolve", wraps=goals.resolve) as resolve:
			data = standings.build(frappe.utils.getdate(WED), "Week", self.amina)
			self.assertTrue(resolve.called)
			resolve.reset_mock()
			self.set_today(WED)
			work = self.as_user(self.amina, my_work.get_my_work)
			self.assertTrue(resolve.called)
		self.assertEqual(next(r for r in data["rows"] if r["team"] == "Team 1")["metrics"]["meetings_held"]["target"], 10)
		inherited = next(g for g in work["team_goals"] if g["metric"] == "meetings_held")
		self.assertEqual((inherited["inherited_from"], inherited["actual"], inherited["contributed"]), (every.name, 2, 2))

	def test_goals_page_lists_universal_goals_first_with_who_they_apply_to(self):
		every = self.universal(goals.EVERY_TEAM)
		own = self.goal(team="Team 2", metric="meetings_held", target_value=4)
		company = self.universal(goals.COMPANY, target_value=40)
		data = self.as_user(self.dina, goals.get_goals, date=WED)
		self.assertEqual([g["kind"] for g in data["groups"][:2]], [goals.COMPANY, goals.EVERY_TEAM])
		self.assertEqual(data["groups"][0]["goals"][0]["name"], company.name)
		row = data["groups"][1]["goals"][0]
		self.assertEqual((row["name"], row["overridden_by"]), (every.name, {"Team 2": own.name}))
		self.assertEqual(len(row["applies_to"]), data["active_teams"] - 1)
		team_1 = next(g for g in data["groups"] if g["team"] == "Team 1")
		self.assertIn(every.name, [g["inherited_from"] for g in team_1["goals"]])
		self.assertTrue(data["can_set_universal"])


class TestDashboard(UniversalGoalsTestCase):
	def test_the_hero_shows_the_company_goal_or_the_sum_of_team_goals(self):
		self.goal(scope=goals.EVERY_TEAM, team=None, metric="slas_signed", target_value=5)
		data = dashboard.get_dashboard(date=WED, period="Week")
		teams = len(dashboard.team_options())
		self.assertEqual((data["sla_card"]["source"], data["sla_card"]["label"], data["sla_card"]["target"]),
			("teams", "Sum of team goals", 5 * teams))
		company = self.goal(scope=goals.COMPANY, team=None, metric="slas_signed", target_value=12)
		data = dashboard.get_dashboard(date=WED, period="Week")
		self.assertEqual((data["sla_card"]["source"], data["sla_card"]["label"], data["sla_card"]["target"],
			data["sla_card"]["goal"]), ("company", "Company goal", 12, company.name))
		# 12 to sign over the 3 working days left, Wednesday included
		self.assertEqual(data["sla_needed_per_day"], 4)
		# one team in view, or a team lead: the teams' own goals
		self.assertEqual(dashboard.get_dashboard(date=WED, period="Week", team="Team 1")["sla_card"]["target"], 5)
		lead = self.as_user(self.tess, dashboard.get_dashboard, date=WED, period="Week")
		self.assertEqual(lead["sla_card"]["source"], "teams")

	def test_needs_attention_includes_universal_goals_below_concern(self):
		self.set_today("2026-11-27")  # Friday: all of the week due
		company = self.universal(goals.COMPANY, concern_value=8)
		every = self.universal(goals.EVERY_TEAM, concern_value=8)
		below = dashboard.get_dashboard(date="2026-11-27", period="Week")["attention"]["goals_below_concern"]
		names = [g["name"] for g in below]
		self.assertIn(company.name, names)
		self.assertIn(every.name, names)
		self.assertIn(f"{every.title} (Tess's team)", [g["title"] for g in below])


class TestPermissionsAndNotifications(UniversalGoalsTestCase):
	def test_only_the_director_and_outreach_managers_set_universal_goals(self):
		manager = make_user("om.universal@vertex-vo.example", "Outreach Manager").name
		system = make_user("sm.universal@vertex-vo.example", "System Manager").name
		for scope in goals.UNIVERSAL:
			self.assertTrue(self.universal(scope, by=self.dina).name)
			self.assertTrue(self.universal(scope, by=manager, start_date="2026-11-30").name)
			for user in (self.tess, system):
				with self.assertRaises(frappe.PermissionError, msg=(scope, user)):
					self.universal(scope, by=user, start_date="2026-12-07")
		# a team lead can't turn a goal into an Every team goal either
		mine = self.goal(by=self.dina, scope=goals.PERSON, team=None, user=self.amina)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, lambda: frappe.get_doc(GOAL, mine.name).update({"scope": goals.EVERY_TEAM}).save())
		# nobody can set the Goals page's universal choices but those two roles
		self.assertFalse(self.as_user(system, goals.get_goals, date=WED)["can_set_universal"])

	def test_everyone_can_read_universal_goals(self):
		every = self.universal(goals.EVERY_TEAM)
		company = self.universal(goals.COMPANY)
		for user in (self.chloe, self.amina, self.tess):
			for doc in (every, company):
				self.assertTrue(frappe.has_permission(GOAL, "read", doc.name, user=user), (user, doc.scope))
			listed = self.as_user(user, frappe.get_list, GOAL, pluck="name")
			self.assertTrue({every.name, company.name} <= set(listed), user)

	def test_every_team_lead_is_notified(self):
		leads = set(frappe.get_all("Team", filters={"active": 1, "team_lead": ["is", "set"]}, pluck="team_lead"))
		self.assertTrue({self.tess, self.brian} <= leads)
		for scope in goals.UNIVERSAL:
			g = self.universal(scope)
			notes = self.notifications(g.name)
			self.assertEqual({n.for_user for n in notes}, leads - {self.dina}, scope)
			doc = frappe.get_doc(GOAL, g.name)
			doc.target_value = 12
			self.as_user(self.dina, doc.save)
			changed = [n for n in self.notifications(g.name) if n.subject.startswith("Goal changed")]
			self.assertEqual({n.for_user for n in changed}, leads - {self.dina}, scope)
		self.assertIn("for each team", self.notifications(frappe.get_all(GOAL, filters={"scope": goals.EVERY_TEAM},
			pluck="name")[0])[0].subject)
