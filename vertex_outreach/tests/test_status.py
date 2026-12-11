# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Anyone can see where any company stands (workstream F): search finds other teams' companies as their status
only, the status view never carries a contact value, contacts reach VAs only when shared, and searches are
logged for 30 days."""

import frappe
from frappe.utils import add_days, now_datetime

from vertex_outreach.central import status
from vertex_outreach.operations import company, panel
from vertex_outreach.tests.test_access import make_user
from vertex_outreach.tests.test_recompute import CONTACT, RecomputeTestCase

LOG = "Company Search Log"
VA = "vic.va-status@example.com"


class TestStatus(RecomputeTestCase):
	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def test_another_team_finds_the_company_as_its_status_only(self):
		out = self.as_user(self.chloe, company.search, "Baobab")
		self.assertNotIn(self.co, [r["id"] for r in out["results"]])
		row = next(r for r in out["others"] if r["id"] == self.co)
		self.assertEqual(row["company"], "Baobab Lodge")
		self.assertNotIn("hello@baobab-vo.example", frappe.as_json(out["others"]))
		# the owning team finds it as its own
		self.assertIn(self.co, [r["id"] for r in self.as_user(self.tess, company.search, "Baobab")["results"]])

	def test_the_status_view_is_one_sentence_and_no_contacts(self):
		self.held()
		x = self.as_user(self.chloe, status.company_status, self.co)
		self.assertIn("today", x["sentence"])
		self.assertTrue(x["sentence"].startswith("Met") or x["sentence"].startswith("Being followed up"), x["sentence"])
		self.assertEqual(x["last_contact"]["date"], str(frappe.utils.getdate(x["last_contact"]["date"])))
		text = frappe.as_json(x)
		self.assertNotIn("hello@baobab-vo.example", text)
		self.assertNotIn("baobab-vo.example", text.replace('"company": "Baobab Lodge"', ""))

	def test_a_nameless_company_shows_its_domain_but_never_the_address(self):
		frappe.db.set_value(CONTACT, self.co, "organization", "")
		x = self.as_user(self.chloe, status.company_status, self.co)
		self.assertEqual(x["company"], "baobab-vo.example")
		self.assertNotIn("hello@", frappe.as_json(x))

	def test_contacts_reach_vas_only_when_shared(self):
		va = make_user(VA, panel.VA_MANAGER).name
		self.assertFalse(self.as_user(va, panel.get_company_panel, self.co)["contacts"])
		frappe.db.set_single_value("Outreach Settings", "share_contacts_with_vas", 1)
		from vertex_outreach.central.changes import clear_panel

		clear_panel(self.co)
		shown = self.as_user(va, panel.get_company_panel, self.co)["contacts"]
		self.assertIn("hello@baobab-vo.example", shown["emails"])

	def test_searches_are_logged_once_per_typing_and_kept_30_days(self):
		frappe.cache.delete_value(f"vo_last_search:{self.chloe}")
		before = frappe.db.count(LOG, {"user": self.chloe})
		for q in ("Bao", "Baob", "Baobab"):
			self.as_user(self.chloe, company.search, q)
		rows = frappe.get_all(LOG, filters={"user": self.chloe}, fields=["name", "query"], order_by="creation desc")
		self.assertEqual(len(rows), before + 1)
		self.assertEqual(rows[0].query, "Baobab")
		frappe.db.set_value(LOG, rows[0].name, "creation", add_days(now_datetime(), -31), update_modified=False)
		status.clean_search_log()
		self.assertFalse(frappe.db.exists(LOG, rows[0].name))
