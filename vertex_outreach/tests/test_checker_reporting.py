# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Checkers (Outreach User) also send their daily report from the same login, while Check Leads
and its lockdown stay as they are."""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.boot import get_bootinfo

from vertex_outreach import access
from vertex_outreach.contacts import CONTACT, CONTACTED
from vertex_outreach.operations import dashboard, metrics, my_work, wins
from vertex_outreach.patches.v1_8 import checker_staff_profiles
from vertex_outreach.tests.test_access import desk_opens, make_user
from vertex_outreach.tests.test_operations import OperationsTestCase, row, xlsx

CHECKER = "checker.one@vertex-vo.example"
DISABLED = "checker.off@vertex-vo.example"
MANAGER = "manager.one@vertex-vo.example"
NOT_OUTREACH = "someone.else@vertex-vo.example"


class CheckerReportingTestCase(OperationsTestCase):
	def setUp(self):
		# runs after the rollback, so the Page permissions cache matches the database again
		self.addCleanup(frappe.clear_cache, doctype="Page")
		super().setUp()
		make_user(CHECKER, "Outreach User")
		make_user(DISABLED, "Outreach User")
		frappe.db.set_value("User", DISABLED, "enabled", 0)
		make_user(MANAGER, "Outreach User", "Outreach Manager")
		make_user(NOT_OUTREACH)
		access.restrict_standard_workspaces()
		frappe.db.delete("Custom DocPerm", {"parent": "Page", "role": access.OUTREACH_USER})
		frappe.clear_cache(doctype="Page")

	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")


class TestPatch(CheckerReportingTestCase):
	def test_creates_a_profile_without_a_team_for_each_enabled_checker_only(self):
		users = frappe.db.count("User")
		before = set(frappe.get_all("Staff Profile", pluck="name"))
		checker_staff_profiles.execute()
		profile = frappe.get_doc("Staff Profile", CHECKER)
		self.assertEqual((profile.team, profile.status, profile.full_name), (None, "Active", "checker.one"))
		self.assertIn("Daily Reporter", frappe.get_roles(CHECKER))
		for user in (DISABLED, MANAGER, NOT_OUTREACH):
			self.assertFalse(frappe.db.exists("Staff Profile", user), user)
		self.assertNotIn("Daily Reporter", frappe.get_roles(MANAGER))
		created = set(frappe.get_all("Staff Profile", pluck="name")) - before
		self.assertIn(CHECKER, created)
		self.assertTrue(all(access.is_checker(u) for u in created))
		self.assertTrue(all(frappe.db.get_value("User", u, "enabled") for u in created))

		profiles = frappe.db.count("Staff Profile")
		checker_staff_profiles.execute()  # runs again harmlessly
		self.assertEqual(frappe.db.count("Staff Profile"), profiles)
		self.assertEqual(frappe.db.count("User"), users)  # never creates users
		self.assertEqual(frappe.get_roles(CHECKER).count("Daily Reporter"), 1)

	def test_existing_staff_keep_their_team(self):
		frappe.get_doc({"doctype": "Staff Profile", "user": CHECKER, "team": "Team 2"}).insert()
		checker_staff_profiles.execute()
		self.assertEqual(frappe.db.get_value("Staff Profile", CHECKER, "team"), "Team 2")
		self.assertIn("Daily Reporter", frappe.get_roles(CHECKER))


class TestReportingChecker(CheckerReportingTestCase):
	def setUp(self):
		super().setUp()
		checker_staff_profiles.execute()

	def boot(self):
		frappe.set_user(CHECKER)
		try:
			return get_bootinfo()
		finally:
			frappe.set_user("Administrator")

	def test_lands_on_my_work(self):
		# Team Lead and Daily Reporter come before Outreach User in get_vertex_home
		self.assertEqual(access.home_route(CHECKER), access.MY_WORK_ROUTE)
		frappe.set_user(CHECKER)
		with (
			patch.object(frappe, "request", SimpleNamespace(path="/api/method/login")),
			patch.object(frappe.local, "response", frappe._dict(message="Logged In", home_page="/app")),
		):
			access.set_login_home_page()
			self.assertEqual(frappe.local.response["home_page"], access.MY_WORK_ROUTE)

	def test_opens_my_work_and_its_records_and_nothing_else(self):
		bootinfo = self.boot()
		for path in ("/app/check-leads", "/app/my-work", "/app/report-import/new", "/app/report-import",
			"/app/meeting-log", "/app/vertex-goal", "/app/outreach", "/app/outreach-contact"):
			self.assertEqual(desk_opens(bootinfo, path), path, path)
		for path in ("/app/ops-dashboard", "/app/vertex-goals", "/app/operations", "/app/partner-win",
			"/app/team", "/app/staff-profile", "/app/import-template", "/app/report-import-row",
			"/app/user", "/app/leaderboard"):
			self.assertEqual(desk_opens(bootinfo, path), access.CHECK_LEADS_ROUTE, path)
		self.assertEqual(sorted(bootinfo["user"]["can_create"]), ["Meeting Log", "Report Import"])
		self.assertEqual(bootinfo["checker_own_records"], ["report-import", "meeting-log", "vertex-goal"])
		self.assertNotIn("Operations", [w["name"] for w in bootinfo["allowed_workspaces"]])
		self.assertEqual([p.name for p in self.as_user(CHECKER, access.workspace_sidebar_items)["pages"]],
			["Outreach"])

	def test_plain_checker_lockdown_is_unchanged(self):
		make_user("checker.two@vertex-vo.example", "Outreach User")
		frappe.set_user("checker.two@vertex-vo.example")
		bootinfo = get_bootinfo()
		frappe.set_user("Administrator")
		self.assertEqual(desk_opens(bootinfo, "/app/my-work"), access.CHECK_LEADS_ROUTE)
		self.assertEqual(bootinfo["user"]["can_create"], [])

	def test_my_work_is_next_to_check_leads(self):
		ws = frappe.get_doc("Workspace", "Outreach")
		blocks = [b["data"]["shortcut_name"] for b in frappe.parse_json(ws.content) if b["type"] == "shortcut"]
		self.assertEqual(blocks[:2], ["Check Leads", "My Work"])
		self.assertIn(("Page", "my-work"), [(s.type, s.link_to) for s in ws.shortcuts])

	def test_uploads_a_report_that_counts_in_report_in(self):
		report = self.upload(xlsx([row(day=24, staff="checker.one", company="Kite School",
			email="hello@kite-vo.example")]), user=CHECKER)
		self.assertEqual(report.status, "Done", report.as_dict())
		self.assertTrue(self.as_user(CHECKER, access.checker_can_open, "Report Import", report.name))
		other = self.upload(xlsx([row(day=24)]))  # Amina's
		self.assertFalse(self.as_user(CHECKER, access.checker_can_open, "Report Import", other.name))
		self.assertFalse(self.as_user(CHECKER, access.checker_can_open, "Partner Win", "PW-00001"))
		metrics.clear_cache()
		data = dashboard.get_dashboard(date="2026-11-24")
		mine = next(r for r in data["rows"] if r["user"] == CHECKER)
		self.assertEqual((mine["report_in"], mine["meetings_held"], mine["team"], mine["missing"]), (1, 1, "", False))

	def test_records_an_sla_and_sees_it_on_my_work(self):
		lead = frappe.get_doc({"doctype": CONTACT, "status": CONTACTED, "organization": "Kite School",
			"email": "hello@kite-vo.example"}).insert(ignore_permissions=True).name
		with patch("vertex_outreach.operations.goals.london_today", return_value=frappe.utils.getdate("2026-11-27")):
			result = self.as_user(CHECKER, wins.record_win, "SLA signed", {"lead": lead})
			self.assertEqual(result["status"], wins.COUNTED)
			data = self.as_user(CHECKER, my_work.get_my_work)
		self.assertEqual([(e["kind"], e["status"]) for e in data["recent"]], [("SLA signed", "Counted")])
		self.assertIsNone(data["team"])

	def test_no_team_shows_on_the_dashboard(self):
		data = dashboard.get_dashboard(date="2026-11-24")
		self.assertIn(CHECKER, [s["user"] for s in data["attention"]["no_team"]])
		only = dashboard.get_dashboard(date="2026-11-24", team=dashboard.NO_TEAM_FILTER)
		users = {r["user"] for r in only["rows"]}
		self.assertIn(CHECKER, users)
		self.assertNotIn(self.amina, users)  # Team 1
		self.assertEqual(only["team_cards"], [])
