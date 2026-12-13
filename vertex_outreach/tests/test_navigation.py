# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Working days, reports counted per team, the standings' team panel, the managers' Vertex pages
(Reports, Partner wins, Teams), where each role lands, the workspaces each role sees, and the
Goals page order."""

import json
import re
from pathlib import Path

import frappe
from frappe.utils import getdate

from vertex_outreach import access
from vertex_outreach.operations import dashboard, goals, manage, metrics, quick, standings
from vertex_outreach.tests.test_access import make_user
from vertex_outreach.tests.test_goals import GoalsTestCase
from vertex_outreach.tests.test_operations import row, xlsx

APP = Path(__file__).resolve().parents[1]
JS = APP / "public" / "js"
PAGES = APP / "vertex_outreach" / "page"
FRIDAY, SATURDAY, SUNDAY = "2026-11-27", "2026-11-28", "2026-11-29"


class NavigationTestCase(GoalsTestCase):
	def reports(self):
		"""Amina (Team 1) reports for Monday to Friday of the week of 23 November; Chloe (Team 2)
		only for Monday."""
		self.upload(xlsx([row(day=d, company=f"Co {d}", email=f"c{d}@co-vo.example") for d in (23, 24, 25, 26, 27)]))
		self.upload(xlsx([row(day=d, staff="Chloe Nakato", company=f"Elm {d}", email=f"e{d}@elm-vo.example")
			for d in (23,)]), user=self.chloe)
		metrics.clear_cache()


class TestWorkingDays(NavigationTestCase):
	def test_weekends_never_count_as_missing(self):
		self.reports()
		self.assertEqual(metrics.report_dates(SATURDAY), [getdate(FRIDAY)])
		self.assertEqual(metrics.report_dates(SUNDAY, "Week")[-1], getdate(FRIDAY))
		self.assertEqual(len(metrics.report_dates(SUNDAY, "Week")), 5)
		week = metrics.team_reports(SUNDAY, "Week")
		team_1 = week["teams"]["Team 1"]
		self.assertEqual({k: team_1[k] for k in ("in", "expected", "missing_dates")},
			{"in": 5, "expected": 5, "missing_dates": []})
		self.assertEqual(len(team_1["sent"]), 5)  # who sent each day's report, and when
		# the weekend is never missing
		self.assertEqual(week["teams"]["Team 2"]["in"], 1)
		self.assertEqual([str(d) for d in week["teams"]["Team 2"]["missing_dates"]],
			["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"])

	def test_on_a_weekend_today_shows_fridays_reports_with_a_note(self):
		self.reports()
		data = dashboard.get_dashboard(date=SATURDAY)
		self.assertEqual(data["reports"]["day"], FRIDAY)
		self.assertEqual(data["reports"]["note"], "It's the weekend, so these are Friday's reports")
		self.assertEqual(data["attention"]["report_day"], FRIDAY)
		self.assertEqual([t["team"] for t in data["attention"]["no_report"]], ["Team 2"])  # Chloe sent no Friday
		self.assertIsNone(dashboard.get_dashboard(date=FRIDAY)["reports"]["note"])
		self.set_today(SATURDAY)
		home = self.as_user(self.amina, quick.get_home)
		self.assertEqual((home["report_day"], home["report_weekday"]), (FRIDAY, "Friday"))  # "Friday's report: ..."
		self.assertIsNotNone(home["report_at"])

	def test_standings_pace_ignores_the_weekend(self):
		self.assertEqual(goals.expected_share(getdate(FRIDAY), "Week"), 1.0)
		self.assertEqual(goals.expected_share(getdate(SATURDAY), "Week"), 1.0)
		self.assertEqual(goals.remaining_working_days(getdate(SATURDAY), "Week"), 1)


class TestReportsInCountsTeams(NavigationTestCase):
	def test_reports_in_is_teams_not_staff(self):
		self.reports()
		data = dashboard.get_dashboard(date="2026-11-24")
		teams = metrics.reporting_teams()
		self.assertEqual(set(teams), {"Team 1", "Team 2"})  # teams with Active members
		self.assertEqual((data["reports"]["in"], data["reports"]["expected"]), (1, 2))
		# missing reports are listed as teams, named after their lead
		frappe.db.set_value("Team", "Team 2", "team_lead", self.chloe)
		metrics.clear_cache()
		data = dashboard.get_dashboard(date="2026-11-24")
		self.assertEqual(data["attention"]["no_report"], [{"team": "Team 2", "name": "Chloe's team"}])
		card = next(c for c in data["team_cards"] if c["team"] == "Team 2")
		self.assertEqual((card["reports_in"], card["reports_expected"], card["missing"], card["label"]),
			(0, 1, 1, "Chloe's team"))
		week = dashboard.get_dashboard(date=FRIDAY, period="Week")
		self.assertEqual((week["reports"]["in"], week["reports"]["expected"], week["reports"]["unit"]),
			(6, 10, "team days"))

	def test_staff_without_a_team_only_appear_under_no_team(self):
		self.reports()
		frappe.db.set_value("Staff Profile", self.brian, "team", None)
		metrics.clear_cache()
		data = dashboard.get_dashboard(date="2026-11-24")
		brian = next(r for r in data["rows"] if r["user"] == self.brian)
		self.assertFalse(brian["missing"])
		self.assertIn(self.brian, [s["user"] for s in data["attention"]["no_team"]])
		self.assertNotIn(self.brian, [t.get("user") for t in data["attention"]["no_report"]])


class TestTeamPanel(NavigationTestCase):
	def test_figures_goals_people_and_recent_entries(self):
		self.reports()
		self.goal(team="Team 1", metric="meetings_held", target_value=10)
		self.goal(scope=goals.EVERY_TEAM, team=None, metric="slas_signed", target_value=3)
		data = self.as_user(self.dina, standings.team_panel, "Team 1", period="Week", date=FRIDAY)
		self.assertEqual((data["label"], data["lead_name"]), ("Tess's team", "Tess Lead"))
		self.assertEqual(data["totals"]["meetings_held"], 5)
		self.assertEqual(data["reports"], {"in": 5, "expected": 5, "missing_dates": []})
		self.assertEqual({g["metric"] for g in data["goals"]}, {"meetings_held", "slas_signed"})
		self.assertEqual(data["people"][0]["name"], "Amina Okello")
		self.assertTrue(data["recent"])
		self.assertTrue(all(set(e) == {"at", "date", "who", "text"} for e in data["recent"]))

	def test_a_team_lead_sees_only_their_team(self):
		self.assertEqual(self.as_user(self.tess, standings.team_panel, "Team 1")["team"], "Team 1")
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, standings.team_panel, "Team 2")
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.amina, standings.team_panel, "Team 1")

	def test_the_race_opens_the_panel_instead_of_listing_people(self):
		js = (JS / "standings.js").read_text()
		self.assertNotIn("select a team to see its people", js)
		self.assertIn("vertex_outreach.team_panel(team", js)
		self.assertIn("standings.team_panel", js)


class TestManagerPages(NavigationTestCase):
	def test_rail_links_open_vertex_pages(self):
		rail = (JS / "vertex_ui.js").read_text()
		nav = rail[rail.index("const NAV = ["):rail.index("];", rail.index("const NAV = ["))]
		keys = re.findall(r'key: "([a-z-]+)"', nav)
		self.assertEqual(keys, ["ops-dashboard", "my-work", "vertex-goals", "check-leads", "vertex-reports", "vertex-wins",
			"vertex-teams", "vertex-portfolio", "vertex-ops-lists", "vertex-import", "system-health", "devices"])  # devices: only with vertex_inventory
		self.assertNotIn("doctype:", nav)
		for key in ("vertex-reports", "vertex-wins", "vertex-teams", "ops-dashboard", "vertex-goals"):
			page = frappe.get_doc("Page", key)
			self.assertTrue(self.as_user(self.dina, page.is_permitted), key)
			# team users open the dashboard, goals and reports (their team's); never wins or teams
			self.assertEqual(bool(self.as_user(self.amina, page.is_permitted)), key not in ("vertex-wins", "vertex-teams"), key)
		# the managers' pages never send anyone to a Frappe list or form
		for path in [*(PAGES / p / f"{p}.js" for p in ("ops_dashboard", "vertex_goals", "vertex_reports", "vertex_wins",
			"vertex_teams")), JS / "manage.js", JS / "standings.js"]:
			text = path.read_text()
			self.assertNotIn("new_doc", text, path.name)
			self.assertNotRegex(text, r'set_route\("(List|Form)', path.name)
			for link in re.findall(r"/app/([a-z-]+)", text):
				self.assertIn(link, ("ops-dashboard", "my-work", "vertex-goals", "vertex-reports", "vertex-wins", "vertex-ops-lists",
					"vertex-teams", "vertex-portfolio"), path.name)

	def test_reports_page(self):
		self.reports()
		data = self.as_user(self.dina, manage.get_reports)
		self.assertEqual(data["total"], 2)
		first = data["reports"][0]
		self.assertEqual((first["by"], first["status"], first["counted"]), ("Chloe Nakato", "Done", 1))
		self.assertEqual(self.as_user(self.dina, manage.get_reports, team="Team 1")["total"], 1)
		bad = self.upload(xlsx([row(day=27, staff="Somebody Unknown")]))
		rows = self.as_user(self.dina, manage.report_rows, report=bad.name)["rows"]
		self.assertEqual((rows[0]["needs_fixing"], rows[0]["row"]), (True, 2))
		self.assertIn("isn't one we know", rows[0]["reason"])
		self.assertEqual(self.as_user(self.dina, manage.get_reports, status="problems")["total"], 1)
		# a team user reads their own team's reports only, with nothing to manage (live, 13 Dec)
		mine = self.as_user(self.amina, manage.get_reports, team="Team 2")
		self.assertFalse(mine["can_manage"])
		self.assertEqual((mine["total"], mine["requests"]), (2, []))  # Amina's two, never Chloe's
		self.assertTrue(all(r["team"] != "Chloe's team" for r in mine["reports"]))
		self.assertTrue(all(r["correct"] is None for r in mine["reports"]))

	def test_partner_wins_page_and_the_duplicate_review(self):
		lead = self.lead()
		self.record(self.amina, lead=lead)
		claim = self.record(self.chloe, lead=lead, claim_reason="I signed it")
		data = self.as_user(self.dina, manage.get_wins)
		self.assertEqual((data["total"], data["pending"]), (2, 1))
		self.assertEqual(self.as_user(self.dina, manage.get_wins, status="review")["wins"][0]["by"], "Chloe Nakato")
		self.assertEqual(self.as_user(self.dina, manage.get_wins, team="Team 2")["total"], 1)
		self.assertEqual(self.as_user(self.dina, manage.get_wins, search="sunrise")["total"], 2)
		self.assertEqual(self.as_user(self.dina, manage.get_wins, win_type="Portal access given")["total"], 0)
		pending = self.as_user(self.dina, manage.pending_claims)["claims"]
		self.assertEqual(len(pending), 1)
		self.assertEqual((pending[0]["id"], pending[0]["claimed_by"]["name"], pending[0]["counted_for"]["name"],
			pending[0]["reason"]), (claim["name"], "Chloe Nakato", "Amina Okello", "I signed it"))
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, manage.pending_claims)

	def test_teams_page_lead_goals_and_staff_without_a_team(self):
		self.goal(team="Team 1", metric="slas_signed", target_value=4)
		frappe.db.set_value("Staff Profile", self.brian, "team", None)
		data = self.as_user(self.dina, manage.get_teams, date=FRIDAY)
		team_1 = next(t for t in data["teams"] if t["team"] == "Team 1")
		self.assertEqual((team_1["lead_name"], team_1["label"]), ("Tess Lead", "Tess's team"))
		self.assertEqual(team_1["goals"][0]["target_value"], 4)
		self.assertIn(self.brian, [p["user"] for p in data["no_team"]])
		self.assertEqual(self.as_user(self.dina, manage.assign_team, self.brian, "Team 2")["message"],
			"Brian Mutua is now in Chloe's team")
		self.assertEqual(frappe.db.get_value("Staff Profile", self.brian, "team"), "Team 2")
		self.as_user(self.dina, manage.set_team_lead, "Team 2", self.chloe)
		self.assertEqual(frappe.db.get_value("Team", "Team 2", "team_lead"), self.chloe)
		with self.assertRaises(frappe.ValidationError):  # not in the team
			self.as_user(self.dina, manage.set_team_lead, "Team 2", self.amina)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, manage.assign_team, self.brian, "Team 1")


class TestLandingAndWorkspaces(NavigationTestCase):
	def test_landing_page_per_role(self):
		manager = make_user("om.landing@vertex-vo.example", "Outreach Manager").name
		checker = make_user("checker.landing@vertex-vo.example", "Outreach User", "Daily Reporter").name
		self.assertEqual(access.home_route(self.dina), "/app/ops-dashboard")
		self.assertEqual(access.home_route(manager), "/app/ops-dashboard")
		self.assertEqual(access.home_route(self.tess), "/app/my-work")
		self.assertEqual(access.home_route(self.amina), "/app/my-work")
		self.assertEqual(access.home_route(checker), "/app/my-work")  # Daily Reporter wins over Outreach User
		for user, home in ((self.dina, "ops-dashboard"), (self.tess, "my-work")):
			frappe.set_user(user)
			bootinfo = {"user": {}, "allowed_workspaces": []}
			access.trim_checker_boot(bootinfo)
			self.assertEqual(bootinfo["outreach_home"], home, user)
		frappe.set_user("Administrator")
		guard = (JS / "checker_routes.js").read_text()
		self.assertIn("landing_route(boot, parts)", guard)

	def test_standard_workspaces_hidden_but_system_manager_sees_all(self):
		system = make_user("sm.ws@vertex-vo.example", "System Manager", "Operations Director").name
		manager = make_user("om.ws@vertex-vo.example", "Outreach Manager").name
		frappe_workspaces = set(frappe.get_all("Workspace", filters={"module": ["!=", access.OWN_MODULE]}, pluck="name"))

		def sidebar(user):
			return {p.name for p in self.as_user(user, access.workspace_sidebar_items)["pages"]}

		for user in (self.dina, manager, self.tess, self.amina):
			names = sidebar(user)
			self.assertFalse(names & frappe_workspaces, user)
			self.assertNotIn("Operations", names, user)
			self.assertEqual(access.without_hidden([frappe._dict(name="Build"), frappe._dict(name="Outreach")],
				self.as_user(user, access.hidden_workspaces)), [frappe._dict(name="Outreach")])
		self.assertIn("Outreach", sidebar(manager))  # this app's lead workspaces stay
		everything = sidebar(system)
		self.assertIn("Operations", everything)
		self.assertTrue({"Build", "Users"} & everything)
		self.assertIsNone(self.as_user(system, access.hidden_workspaces))
		self.assertIsNone(access.hidden_workspaces("Administrator"))

	def test_vertex_pages_hide_the_breadcrumb_and_second_logo(self):
		css = (APP / "public" / "css" / "vertex_ui.bundle.css").read_text()
		for route in ("ops-dashboard", "my-work", "vertex-goals", "vertex-reports", "vertex-wins", "vertex-teams"):
			self.assertIn(f'body[data-route^="{route}"] .navbar .navbar-brand', css)
			self.assertIn(f'body[data-route^="{route}"] #navbar-breadcrumbs', css)
		block = css[css.index('body[data-route^="ops-dashboard"] .navbar .navbar-brand'):]
		block = block[: block.index("}")]
		self.assertIn("display: none", block)
		self.assertNotIn("search", block)
		self.assertNotIn("notification", block)


class TestPagesLoad(NavigationTestCase):
	def test_pages_render_placeholders_instead_of_freezing(self):
		for page in ("ops_dashboard", "vertex_goals", "vertex_reports", "vertex_wins", "vertex_teams"):
			text = (PAGES / page / f"{page}.js").read_text()
			self.assertNotIn("freeze", text, page)
			self.assertIn("ui.skeleton(", text, page)
		self.assertIn("ui.skeleton(4", (JS / "standings.js").read_text())


class TestGoalsOrder(NavigationTestCase):
	def test_universal_goals_first_then_each_team(self):
		self.goal(team="Team 2", metric="meetings_held", target_value=4)
		self.goal(scope=goals.EVERY_TEAM, team=None, metric="slas_signed", target_value=3)
		self.goal(scope=goals.COMPANY, team=None, metric="slas_signed", target_value=20)
		data = self.as_user(self.dina, goals.get_goals, date=FRIDAY)
		kinds = [g["kind"] for g in data["groups"]]
		self.assertEqual(kinds[:2], [goals.COMPANY, goals.EVERY_TEAM])
		teams = [g["team"] for g in data["groups"][2:] if g["team"]]
		self.assertEqual(teams, sorted(teams))
		self.assertEqual(next(g for g in data["groups"] if g["team"] == "Team 1")["label"], "Tess's team")
		js = (PAGES / "vertex_goals" / "vertex_goals.js").read_text()
		self.assertIn('ui.top($main, __("Goals"))', js)
		self.assertIn('title: __("Goals")', js)
		self.assertEqual(json.loads((PAGES / "vertex_goals" / "vertex_goals.json").read_text())["title"], "Goals")


class TestVertexHome(NavigationTestCase):
	"""get_vertex_home: one rule for login, the bare site address, /app and the logo."""

	def test_first_match_wins_for_every_role(self):
		from unittest.mock import patch

		from vertex_outreach.operations import inventory

		cases = {
			("Operations Director",): "/app/ops-dashboard",
			("Outreach Manager", "Outreach User"): "/app/ops-dashboard",
			("Team Lead", "Daily Reporter", "Outreach User"): "/app/my-work",
			("Daily Reporter", "Outreach User"): "/app/my-work",
			("Outreach User",): "/app/check-leads",
			("Inventory Clerk",): "/app/devices",
			("Inventory Manager", "Outreach User"): "/app/check-leads",  # an outreach role decides
			("System Manager",): None,
			("System Manager", "Outreach User"): None,
			("Meeting Logger",): "/app/meeting-log",
		}
		with patch.object(inventory, "installed", return_value=True):
			for i, (roles, home) in enumerate(cases.items()):
				user = make_user(f"home{i}@vertex-vo.example", *roles).name
				self.assertEqual(access.get_vertex_home(user), home, roles)
		self.assertIsNone(access.get_vertex_home("Administrator"))
		# without vertex_inventory the inventory-only user keeps the normal desk
		with patch.object(inventory, "installed", return_value=False):
			self.assertIsNone(access.get_vertex_home(make_user("inv@vertex-vo.example", "Inventory Clerk").name))

	def test_va_manager_keeps_his_workspace(self):
		va = make_user("va.home@vertex-vo.example", "VA Manager").name
		if not frappe.db.exists("Workspace", access.VA_MANAGER_WORKSPACE):
			self.assertEqual(access.get_vertex_home(va), access.CHECK_LEADS_ROUTE)
			ws = frappe.new_doc("Workspace")
			ws.update({"name": "VA Manager", "label": "VA Manager", "title": "VA Manager", "public": 1,
				"module": access.OWN_MODULE, "content": "[]"})
			ws.flags.name_set = True
			ws.db_insert()
		frappe.db.set_value("User", va, "default_workspace", "VA Manager")
		self.assertEqual(access.get_vertex_home(va), "/app/va-manager")

	def test_login_and_the_site_address_send_people_home(self):
		from types import SimpleNamespace
		from unittest.mock import patch

		frappe.set_user(self.tess)
		try:
			with (
				patch.object(frappe, "request", SimpleNamespace(path="/api/method/login", method="POST")),
				patch.object(frappe.local, "response", frappe._dict(message="Logged In", home_page="/app")),
			):
				access.set_login_home_page()
				self.assertEqual(frappe.local.response["home_page"], "/app/my-work")
			with patch.object(frappe, "request", SimpleNamespace(path="/", method="GET")):
				with self.assertRaises(access._Found) as found:
					access.set_login_home_page()
				self.assertEqual(found.exception.location, "/app/my-work")
				self.assertEqual(found.exception.get_response().status_code, 302)
			# any other page, opened or refreshed, is left alone
			with patch.object(frappe, "request", SimpleNamespace(path="/app/meeting-log/ML-1", method="GET")):
				access.set_login_home_page()
		finally:
			frappe.set_user("Administrator")

	def test_boot_names_the_home_and_the_pages_it_replaces(self):
		frappe.set_user(self.tess)
		bootinfo = {"user": {}, "allowed_workspaces": []}
		access.trim_checker_boot(bootinfo)
		frappe.set_user("Administrator")
		self.assertEqual(bootinfo["vertex_home"], "my-work")
		self.assertEqual(bootinfo["vertex_home_from"], ["", "welcome-workspace", "outreach"])
		guard = (JS / "checker_routes.js").read_text()
		self.assertIn('$(".navbar-home").attr("href", home_href(frappe.boot || {}))', guard)
		self.assertIn("frappe.route_flags.replace_route = true;\n\t\treturn frappe.set_route(boot.vertex_home);", guard)
		self.assertIn("frappe.boot.vertex_home || active", (JS / "vertex_ui.js").read_text())

	def test_welcome_workspace_only_for_system_managers(self):
		access.hide_welcome_workspace()
		roles = frappe.get_all("Has Role", filters={"parenttype": "Workspace", "parent": access.FALLBACK_WORKSPACE},
			pluck="role")
		self.assertEqual(roles, ["System Manager"])
		self.assertEqual(access.hide_welcome_workspace(), [])  # safe to run again
