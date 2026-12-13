# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Team leads: their roles, staying on My Work, never seeing another team, teams named after
their lead, My Work's report and goal lines, people with nothing done shown without a place, and
UK dates on the Vertex pages."""

import re
from datetime import datetime
from pathlib import Path

import frappe

from vertex_outreach import access
from vertex_outreach.operations import dashboard, goals, manage, metrics, quick, standings
from vertex_outreach.patches.v1_10 import team_lead_roles
from vertex_outreach.tests.test_access import make_user
from vertex_outreach.tests.test_goals import SLA, GoalsTestCase
from vertex_outreach.tests.test_operations import row, xlsx

APP = Path(__file__).resolve().parents[1]
JS = APP / "public" / "js"
PAGES = APP / "vertex_outreach" / "page"
VERTEX_PAGES = ("ops_dashboard", "my_work", "vertex_goals", "vertex_reports", "vertex_wins", "vertex_teams")
FRIDAY, SATURDAY = "2026-11-27", "2026-11-28"


def roles(user) -> set[str]:
	return set(frappe.get_roles(user))


class LeadTestCase(GoalsTestCase):
	def reports(self):
		"""Amina (Team 1) and Chloe (Team 2) each send a report with a meeting on 24 November."""
		self.upload(xlsx([row(day=24, company="Kite School", email="hello@kite-vo.example")]))
		self.upload(xlsx([row(day=24, staff="Chloe Nakato", company="Elm Academy", email="elm@elm-vo.example")]),
			user=self.chloe)
		metrics.clear_cache()


class TestLeadRoles(LeadTestCase):
	def test_leading_a_team_gives_team_lead_and_daily_reporter(self):
		lead = make_user("new.lead@vertex-vo.example").name
		frappe.get_doc({"doctype": "Staff Profile", "user": lead, "team": "Team 2", "status": "Active"}).insert()
		self.assertFalse({"Team Lead", "Daily Reporter"} & roles(lead))
		team = frappe.get_doc("Team", "Team 2")
		team.team_lead = lead
		team.save()
		self.assertTrue({"Team Lead", "Daily Reporter"} <= roles(lead))
		home = self.as_user(lead, quick.get_home)
		self.assertTrue(home["can"]["upload"] and home["can"]["mark"] and home["can"]["log_meeting"])

	def test_the_lead_on_a_staff_profile_and_the_team_lead_role_count_too(self):
		named = make_user("named.lead@vertex-vo.example").name
		frappe.get_doc({"doctype": "Staff Profile", "user": named, "team": "Team 2", "status": "Active"}).insert()
		team = frappe.get_doc("Team", "Team 2")  # the lead is set on the Team (P9); profiles follow it
		team.team_lead = named
		team.save()
		self.assertEqual(frappe.db.get_value("Staff Profile", self.chloe, "team_lead"), named)
		self.assertTrue({"Team Lead", "Daily Reporter"} <= roles(named))
		with_role = make_user("role.lead@vertex-vo.example", "Team Lead").name
		frappe.get_doc({"doctype": "Staff Profile", "user": with_role, "team": "Team 2", "status": "Active"}).insert()
		self.assertIn("Daily Reporter", roles(with_role))

	def test_managers_are_left_alone(self):
		manager = make_user("om.lead@vertex-vo.example", "Outreach Manager").name
		team = frappe.get_doc("Team", "Team 2")
		team.team_lead = manager
		team.save()
		self.assertFalse({"Team Lead", "Daily Reporter"} & roles(manager))

	def test_the_patch_fixes_existing_leads_and_their_my_work_shows_the_upload(self):
		frappe.db.delete("Has Role", {"parent": self.tess, "role": "Daily Reporter"})
		frappe.clear_cache(user=self.tess)
		self.assertNotIn("Daily Reporter", roles(self.tess))
		team_lead_roles.execute()
		self.assertIn("Daily Reporter", roles(self.tess))
		team_lead_roles.execute()  # runs again harmlessly
		self.assertEqual(frappe.db.count("Has Role", {"parent": self.tess, "role": "Daily Reporter"}), 1)
		home = self.as_user(self.tess, quick.get_home)
		self.assertTrue(home["can"]["upload"], "Upload today's report")
		self.assertTrue(home["can"]["mark"] and home["can"]["log_meeting"])


class TestLeadsStayOnMyWork(LeadTestCase):
	def test_no_dashboard_link_and_manager_pages_send_them_to_my_work(self):
		frappe.set_user(self.tess)
		bootinfo = {"user": {}, "page_info": {p: {} for p in (*access.MANAGER_PAGES, "my-work")}}
		access.trim_checker_boot(bootinfo)
		frappe.set_user("Administrator")
		# the dashboard, goals and reports have a team view (live, 13 Dec); wins and teams stay Operations'
		self.assertEqual(list(bootinfo["page_info"]), ["ops-dashboard", "vertex-goals", "vertex-reports", "my-work"])
		self.assertEqual(set(bootinfo["my_work_only"]), {"vertex-wins", "vertex-teams"})
		guard = (JS / "checker_routes.js").read_text()
		self.assertIn("(boot.my_work_only || []).includes(first)", guard)
		my_work = (PAGES / "my_work" / "my_work.js").read_text()
		# My Work's header links each page the person may open (page_info), the dashboard among them
		self.assertIn('["ops-dashboard", __("Dashboard")]', my_work)
		self.assertIn("can[key]", my_work)
		# managers keep everything
		frappe.set_user(self.dina)
		bootinfo = {"user": {}, "page_info": {p: {} for p in access.MANAGER_PAGES}}
		access.trim_checker_boot(bootinfo)
		frappe.set_user("Administrator")
		self.assertNotIn("my_work_only", bootinfo)
		self.assertEqual(len(bootinfo["page_info"]), len(access.MANAGER_PAGES))

	def test_their_team_place_and_goal_stay_on_my_work(self):
		self.reports()
		self.goal(team="Team 1", metric="meetings_held", target_value=10)
		home = self.as_user(self.tess, quick.get_home)
		self.assertEqual((home["goal"]["main"]["label"], home["goal"]["label"]), ("Meetings", "Tess's team"))
		self.assertRegex(home["goal"]["place"], r"^\d(st|nd|rd|th) place$")


class TestNoOtherTeamsData(LeadTestCase):
	def assert_403(self, fn, *args, **kwargs):
		with self.assertRaises(frappe.PermissionError) as raised:
			self.as_user(self.tess, lambda: fn(*args, **kwargs))
		self.assertEqual(raised.exception.http_status_code, 403)

	def test_a_team_lead_asking_for_another_team_gets_403(self):
		self.reports()
		self.assert_403(dashboard.get_dashboard, date="2026-11-24", team="Team 2")
		self.assert_403(dashboard.get_dashboard, date="2026-11-24", team=dashboard.NO_TEAM_FILTER)
		self.assert_403(dashboard.get_records, "meetings_held", date="2026-11-24", team="Team 2")
		self.assert_403(dashboard.get_records, "meetings_held", date="2026-11-24", user=self.chloe)
		self.assert_403(dashboard.export_xlsx, date="2026-11-24", team="Team 2")
		self.assert_403(standings.team_panel, "Team 2")
		for api in (manage.get_teams, manage.get_wins, manage.pending_claims):
			self.assert_403(api)
		# reports: only their own team's, whatever team is asked for
		self.assertTrue(all(r["team"] != "Chloe's team" for r in
			self.as_user(self.tess, manage.get_reports, team="Team 2")["reports"]))

	def test_what_a_team_lead_gets_holds_only_their_team(self):
		self.reports()
		data = self.as_user(self.tess, dashboard.get_dashboard, date="2026-11-24")
		users = {r["user"] for r in data["rows"]}
		self.assertNotIn(self.chloe, users)
		self.assertEqual([c["team"] for c in data["team_cards"]], ["Team 1"])
		self.assertEqual(data["teams"], ["Team 1"])
		self.assertNotIn("Team 2", str(data["attention"]))
		records = self.as_user(self.tess, dashboard.get_records, "meetings_held", date="2026-11-24")["records"]
		self.assertEqual({r.user for r in records}, {self.amina})
		ranking = self.as_user(self.tess, standings.get_standings, period="Week", date="2026-11-24")
		self.assertNotIn("people", ranking)
		for r in ranking["rows"]:
			if r["team"] == "Team 1":
				self.assertIn("metrics", r)
			else:  # another team: its place only, never its figures
				self.assertEqual(set(r), {"team", "label", "position", "position_label", "zone", "mine"}, r["team"])
		panel = self.as_user(self.tess, standings.team_panel, "Team 1", date="2026-11-24")
		self.assertNotIn(self.chloe, [p["user"] for p in panel["people"]])
		self.assertTrue(all(p["position_label"] is None for p in panel["people"]))  # places are for managers


class TestTeamNames(LeadTestCase):
	def test_teams_are_named_after_their_lead_everywhere(self):
		self.reports()
		frappe.db.set_value("Team", "Team 2", "team_lead", self.chloe)
		self.goal(team="Team 2", metric="meetings_held", target_value=4)
		self.goal(scope=goals.EVERY_TEAM, team=None, metric="slas_signed", target_value=3)
		metrics.clear_cache()
		ranking = standings.get_standings(period="Week", date="2026-11-24")
		self.assertEqual({r["team"]: r["label"] for r in ranking["rows"]}["Team 2"], "Chloe's team")
		data = dashboard.get_dashboard(date="2026-11-24")
		self.assertEqual(data["team_labels"]["Team 1"], "Tess's team")
		self.assertEqual(next(r for r in data["rows"] if r["user"] == self.chloe)["team_label"], "Chloe's team")
		self.assertEqual(next(c for c in data["team_cards"] if c["team"] == "Team 2")["label"], "Chloe's team")
		self.assertEqual(standings.team_panel("Team 2", date="2026-11-24")["label"], "Chloe's team")
		self.assertEqual(next(t for t in manage.get_teams()["teams"] if t["team"] == "Team 2")["label"], "Chloe's team")
		page = goals.get_goals(date="2026-11-24")
		self.assertEqual(next(g for g in page["groups"] if g.get("team") == "Team 2")["label"], "Chloe's team")
		self.assertEqual(page["team_labels"]["Team 2"], "Chloe's team")
		own = next(g for g in page["groups"] if g.get("team") == "Team 2")["goals"][0]
		self.assertEqual((own["who"], own["title"]), ("Chloe's team", "Chloe's team · Meetings held · 4 per week"))
		# the export's Team column
		from io import BytesIO

		from openpyxl import load_workbook

		dashboard.export_xlsx(date="2026-11-24")
		sheet = list(load_workbook(BytesIO(frappe.response["filecontent"])).active.iter_rows(values_only=True))
		self.assertIn(("Chloe Nakato", "Chloe's team"), [r[:2] for r in sheet])

	def test_a_team_without_a_display_name_shows_its_own_name_whoever_leads_it(self):
		frappe.db.set_value("Team", "Team 2", {"team_lead": self.chloe, "display_name": None})
		self.assertEqual(standings.team_panel("Team 2")["label"], "Team 2")
		self.assertEqual(dashboard.get_dashboard()["team_labels"]["Team 2"], "Team 2")

	def test_the_saved_title_keeps_the_team_name_so_a_new_lead_needs_no_change(self):
		g = self.goal(team="Team 2", metric="meetings_held", target_value=4)
		self.assertEqual(g.title, "Team 2 · Meetings held · 4 per week")
		frappe.db.set_value("Team", "Team 2", "team_lead", self.chloe)
		self.assertEqual(goals.progress(frappe.get_doc("Vertex Goal", g.name))["title"],
			"Chloe's team · Meetings held · 4 per week")

	def test_my_work_says_counted_for_the_lead_s_team(self):
		frappe.db.set_value("Team", "Team 2", "team_lead", self.chloe)
		self.upload(xlsx([row(day=24, company="Kite School", email="hello@kite-vo.example")]))
		kite = frappe.db.get_value("Outreach Contact", {"email": "hello@kite-vo.example"})
		self.as_user(self.chloe, quick.mark, kite, SLA)
		again = self.as_user(self.amina, quick.mark, kite, SLA)
		self.assertEqual(again["message"], "Kite School is already counted for Chloe's team")


class TestMyWorkLines(LeadTestCase):
	def test_report_line_on_a_working_day_and_at_the_weekend(self):
		home = self.as_user(self.amina, quick.get_home)  # Friday 27 November
		self.assertIsNone(home["report_weekday"])
		self.set_today(SATURDAY)
		home = self.as_user(self.amina, quick.get_home)
		self.assertEqual((home["report_day"], home["report_weekday"]), (FRIDAY, "Friday"))
		self.assertNotIn("report_note", home)
		js = (PAGES / "my_work" / "my_work.js").read_text()
		# "Today's report: Sent by Gilbert at 17:05" (whoever of the pair sent it)
		for words in ("Today's report: Not sent yet", "Today's report: {0}", "{0}'s report: Not sent",
			"{0}'s report: {1}", "Sent by {0} at {1}"):
			self.assertIn(words, js)
		self.assertNotIn("It's the weekend", js)  # one line, never a second contradicting phrase

	def test_report_times_are_uk_time(self):
		# stored in the system time zone (Africa/Johannesburg here); shown in UK time
		from zoneinfo import ZoneInfo

		from frappe.utils import get_system_timezone

		at = datetime(2026, 11, 27, 16, 2, tzinfo=ZoneInfo("Europe/London"))
		stored = at.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)
		self.assertEqual(dashboard.london_clock(stored), "16:02")

	def test_no_goals_set_yet(self):
		home = self.as_user(self.amina, quick.get_home)
		self.assertIsNone(home["goal"]["main"])
		js = (PAGES / "my_work" / "my_work.js").read_text()
		self.assertIn('__("No goals set yet")', js)
		self.assertRegex(js, r'vx-muted">\$\{__\("No goals set yet"\)\}')


class TestPlaces(LeadTestCase):
	def test_nothing_done_shows_a_dash_not_a_place(self):
		self.goal(team="Team 1", metric="meetings_held", target_value=10)
		# no activity at all: nobody has a place
		empty = standings.build(frappe.utils.getdate("2026-11-24"), "Week", self.dina)["people"]["Team 1"]
		self.assertTrue(empty)
		self.assertTrue(all(p["position"] is None and p["position_label"] == "—" for p in empty))
		# Amina did something, Brian and Tess nothing: only Amina is placed
		self.reports()
		people = {p["user"]: p for p in standings.build(frappe.utils.getdate("2026-11-24"), "Week", self.dina)["people"]["Team 1"]}
		self.assertEqual(people[self.amina]["position_label"], "1st")
		self.assertEqual((people[self.brian]["position"], people[self.brian]["position_label"]), (None, "—"))
		panel = {p["user"]: p for p in standings.team_panel("Team 1", date="2026-11-24")["people"]}
		self.assertEqual((panel[self.amina]["position_label"], panel[self.brian]["position_label"]), ("1st", "—"))
		# and nobody is told they are placed with nothing done
		mine = standings.build(frappe.utils.getdate("2026-11-24"), "Week", self.brian)
		self.assertIsNone(mine["me"])
		js = (JS / "standings.js").read_text()
		self.assertIn('esc(p.position_label || "—")', js)


class TestUkDates(LeadTestCase):
	def test_no_browser_locale_date_inputs_on_vertex_pages(self):
		for page in VERTEX_PAGES:
			text = (PAGES / page / f"{page}.js").read_text()
			self.assertNotIn('type="date"', text, page)
			self.assertNotIn("str_to_user", text, page)
			self.assertNotRegex(text, r'moment\([^)]*\)\.format\("D MMM', page)
		for name in ("manage.js", "standings.js"):
			self.assertNotRegex((JS / name).read_text(), r'moment\([^)]*\)\.format\("(ddd )?D MMM', name)
		ui = (JS / "vertex_ui.js").read_text()
		control = ui[ui.index("ui.date_control = function"):]
		control = control[: control.index("};")]
		self.assertIn("ui.uk_date_input", control)
		self.assertNotIn("make_control", control)
		self.assertIn('placeholder="${__("dd/mm/yyyy")}"', ui)
		for page in ("my_work", "vertex_wins"):
			self.assertIn("ui.uk_date_input(", (PAGES / page / f"{page}.js").read_text(), page)
		bundle = (JS / "vertex_outreach.bundle.js").read_text()
		self.assertLess(bundle.index('"./uk_date"'), bundle.index('"./vertex_ui"'))
		self.assertTrue(re.search(r"\.uk_date = \{", (JS / "uk_date.js").read_text()))
