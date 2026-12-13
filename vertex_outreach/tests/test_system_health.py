# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""System health (J1), page errors from the browser (J2) and inventory link failures (K1)."""

import json
import time
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from vertex_outreach.central import system_health as sh
from vertex_outreach.operations import inventory
from vertex_outreach.tests.test_inventory_link import with_inventory

CHECKER = "sh-checker@example.com"


class TestSystemHealth(FrappeTestCase):
	def setUp(self):
		frappe.cache.delete_value(sh.SLOW_KEY)
		if not frappe.db.exists("User", CHECKER):
			frappe.get_doc({"doctype": "User", "email": CHECKER, "first_name": "Health", "send_welcome_email": 0,
				"roles": [{"role": "Outreach User"}]}).insert(ignore_permissions=True)
		frappe.cache.delete_value(f"vo_client_errors|{CHECKER}")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.cache.delete_value(sh.SLOW_KEY)

	def call(self, path, seconds):
		frappe.local.vo_started = time.monotonic() - seconds
		sh.note_slow(None, SimpleNamespace(path=path))

	def test_only_calls_over_a_second_are_listed_and_grouped(self):
		self.call("/api/method/vertex_outreach.operations.dashboard.get_dashboard", 2.5)
		self.call("/api/method/vertex_outreach.operations.dashboard.get_dashboard", 1.5)
		self.call("/api/method/frappe.client.get", 0.2)
		slow = sh.slow_calls()
		self.assertEqual(len(slow), 1)
		self.assertEqual(slow[0]["what"], "vertex_outreach.operations.dashboard.get_dashboard")
		self.assertEqual((slow[0]["count"], slow[0]["worst"], slow[0]["average"]), (2, 2.5, 2.0))

	def test_page_errors_are_kept_once_and_within_a_budget(self):
		frappe.set_user(CHECKER)
		error = {"kind": "error", "message": "x is undefined", "route": "check-leads", "stack": "at f (a.js:1)"}
		self.assertEqual(sh.report_client_errors(json.dumps([error, error]))["kept"], 1)
		self.assertEqual(sh.report_client_errors(json.dumps([error]))["kept"], 0, "the same error twice in an hour")
		frappe.set_user("Administrator")
		log = frappe.get_last_doc("Error Log", filters={"method": ["like", f"{sh.CLIENT_TITLE}%"]})
		self.assertIn("x is undefined", log.method)
		self.assertIn(CHECKER, log.error)
		frappe.set_user(CHECKER)
		many = [{"kind": "error", "message": f"boom {i}"} for i in range(sh.CLIENT_PER_HOUR + 5)]
		kept = sum(sh.report_client_errors(json.dumps(many[i:i + 10]))["kept"] for i in range(0, len(many), 10))
		self.assertEqual(kept, sh.CLIENT_PER_HOUR - 1)
		frappe.set_user("Guest")
		self.assertEqual(sh.report_client_errors(json.dumps([{"message": "guest"}]))["kept"], 0)

	def test_only_system_managers_see_the_page(self):
		frappe.set_user(CHECKER)
		self.assertRaises(frappe.PermissionError, sh.get_system_health)
		frappe.set_user("Administrator")
		self.call("/api/method/vertex_outreach.central.health.get_data_health", 1.2)
		d = sh.get_system_health()
		self.assertEqual({"errors", "slow", "jobs", "numbers", "recheck", "page_errors"} - set(d), set())
		self.assertEqual(d["slow"][0]["count"], 1)

	def test_an_inventory_fault_is_logged_but_a_refusal_is_not(self):
		def refuse():
			frappe.throw("No", frappe.PermissionError)

		with with_inventory(), patch("frappe.get_attr", return_value=refuse), patch("frappe.log_error") as log:
			self.assertIsNone(inventory.summary())
		log.assert_not_called()
		with with_inventory(), patch("frappe.get_attr", side_effect=ImportError("old version")), \
			patch("frappe.log_error") as log:
			self.assertIsNone(inventory.summary())
		self.assertTrue(log.call_args.kwargs["title"].startswith(sh.INVENTORY_TITLE))
		self.assertTrue(log.call_args.kwargs["defer_insert"])


class TestScheduler(FrappeTestCase):
	"""Live, 13 Dec: the numbers check showed "never". Every Vertex job is registered (the heavy two on the long
	queue), and System health says whether the scheduler is on and when each job last and next runs."""

	def test_every_job_is_registered_and_the_heavy_ones_run_long(self):
		from vertex_outreach import hooks

		daily = hooks.scheduler_events["daily"] + hooks.scheduler_events["daily_long"]
		self.assertEqual(set(daily), set(sh.JOB_LABELS))
		self.assertIn("vertex_outreach.central.numbers.nightly", hooks.scheduler_events["daily_long"])
		out = sh.scheduler()
		self.assertEqual(out["not_registered"], [])
		jobs = {j["label"]: j for j in out["jobs"]}
		self.assertEqual(jobs["Nightly numbers check"]["frequency"], "Daily Long")
		self.assertTrue(jobs["Nightly numbers check"]["next_due"])
		self.assertIn("on", out)

	def test_a_run_shows_with_its_result(self):
		name = frappe.db.get_value("Scheduled Job Type", {"method": "vertex_outreach.central.numbers.nightly"})
		frappe.db.set_value("Scheduled Job Type", name, "last_execution", "2026-12-13 00:00:05")
		frappe.get_doc({"doctype": "Scheduled Job Log", "scheduled_job_type": name, "status": "Complete"}).insert(
			ignore_permissions=True)
		job = next(j for j in sh.scheduler()["jobs"] if j["job"] == name)
		self.assertEqual((job["last_run"][:10], job["last_status"]), ("2026-12-13", "Complete"))
		js = open(frappe.get_app_path("vertex_outreach", "vertex_outreach", "page", "system_health",
			"system_health.js")).read()
		self.assertIn("d.scheduler", js)
		frappe.db.rollback()
