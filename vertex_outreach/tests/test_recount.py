# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The full recalculation check: every total the pages show equals a fresh count from the records,
after meetings, wins, a conflict answer and a company hidden as "Not a company"."""

import frappe

from vertex_outreach.central import conflicts as K
from vertex_outreach.central import junk, recount
from vertex_outreach.operations import metrics
from vertex_outreach.tests.test_conflicts import ConflictsTestCase

CONTACT = "Outreach Contact"


class TestRecount(ConflictsTestCase):
	def assert_same(self):
		result = recount.check(date="2026-11-27", period="Week")
		self.assertEqual(result["differences"], [])
		self.assertTrue(result["ok"])
		self.assertGreater(result["checked"], 10)

	def test_every_total_matches_the_records(self):
		self.assert_same()
		self.as_user(self.dina, K.resolve_conflict, self.africo, K.MOVE, "Team 2")
		self.assert_same()

	def test_booked_counts_every_meeting_but_cancelled(self):
		metrics.clear_cache()
		before = metrics.per_team("2026-11-23", "2026-11-29")["Team 2"]
		name = frappe.get_all("Meeting Log", filters={"lead": self.africo, "staff": self.chloe}, pluck="name")[0]
		frappe.db.set_value("Meeting Log", name, "status", "Cancelled")
		metrics.clear_cache()
		after = metrics.per_team("2026-11-23", "2026-11-29")["Team 2"]
		self.assertEqual(after["meetings_booked"], before["meetings_booked"] - 1)
		self.assert_same()

	def test_a_hidden_company_counts_nowhere_and_is_asked_about_once(self):
		lead = frappe.get_doc({"doctype": CONTACT, "email": "no-reply@zoom.us", "organization": "Zoom",
			"owner_type": "Team", "owner_team": "Team 1"}).insert(ignore_permissions=True).name
		self.assertEqual(junk.reason("Zoom", "zoom.us")[:9], "Its email")
		self.assertIsNone(junk.reason("Acme Recruitment", "gmail.com"))  # a partner on Gmail is normal
		self.assertEqual(junk.flag_junk_companies(dry_run=1)["created"], 0)
		first = junk.flag_junk_companies()
		self.assertEqual(junk.flag_junk_companies()["created"], 0)  # safe to run twice
		self.assertIn(lead, [c["id"] for c in first["companies"]])
		item = frappe.db.get_value("Needs Checking", {"vertex_id": junk.vertex_id_for(lead)})
		owned = metrics.portfolio(["Team 1"])["Team 1"]["owned"]
		self.answer(self.tess, item, "not_company")
		self.assertEqual(frappe.db.get_value(CONTACT, lead, "not_a_company"), 1)
		metrics.clear_cache()
		self.assertEqual(metrics.portfolio(["Team 1"])["Team 1"]["owned"], owned - 1)
		self.assertTrue(frappe.db.exists(CONTACT, lead))  # never deleted
		self.assert_same()
