# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Data health and follow-up health on the Ops Dashboard (workstream H): what to fix, each line opening the
companies behind it, duplicates biggest first, never merged by itself, and only for Operations."""

import frappe

from vertex_outreach.central import health
from vertex_outreach.tests.test_recompute import CONTACT, RecomputeTestCase


class TestDataHealth(RecomputeTestCase):
	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def company(self, **values):
		return frappe.get_doc({"doctype": CONTACT, "owner_type": "Team", "owner_team": "Team 1",
			"lifecycle_stage": "Contacted", **values}).insert(ignore_permissions=True).name

	def ids(self, kind):
		return [r["id"] for r in health.health_list(kind, 0, 50)["rows"]]

	def test_each_line_lists_the_worked_companies_behind_it(self):
		nameless = self.company(organization="(no name recorded)", email="ops@nameless-hl.example")
		pool = frappe.get_doc({"doctype": CONTACT, "email": "lead@pool-hl.example"}).insert(ignore_permissions=True).name
		frappe.db.set_value(CONTACT, nameless, "lifecycle_stage", "Contacted")
		frappe.db.set_value(CONTACT, pool, {"lifecycle_stage": "New", "owner_type": "Unassigned"})
		self.assertIn(nameless, self.ids("nameless"))
		self.assertNotIn(pool, self.ids("nameless"))  # a New pool lead is not a problem yet
		ownerless = self.company(organization="Loose Ends", email="hi@loose-hl.example")
		frappe.db.set_value(CONTACT, ownerless, {"owner_type": "Unassigned", "owner_team": None, "lifecycle_stage": "Met"})
		self.assertIn(ownerless, self.ids("no_owner"))
		silent = self.company(organization="No Line Ltd", email="gone@noline-hl.example")
		frappe.db.set_value(CONTACT, silent, "email", "")  # old data: saving requires a contact today
		self.assertIn(silent, self.ids("no_contact"))
		s = health.summary()
		self.assertLess(s["healthy"], s["total"])
		self.assertEqual({i["key"] for i in s["items"]}, {"duplicates", "nameless", "no_contact", "no_owner", "numbers"})

	def test_duplicates_come_biggest_first_and_nothing_is_merged(self):
		for i in range(3):
			self.company(organization=f"Twin Co {i}", email=f"a{i}@twins-hl.example")
		self.company(organization="Pair Co", email="one@pair-one-hl.example")
		self.company(organization="Pair Co", email="two@pair-two-hl.example")
		groups = health.health_list("duplicates", 0, 50)["groups"]
		sizes = [len(g["companies"]) for g in groups]
		self.assertEqual(sizes, sorted(sizes, reverse=True))
		self.assertTrue(any(g["value"] == "twins-hl.example" and len(g["companies"]) == 3 for g in groups))
		self.assertEqual(frappe.db.count(CONTACT, {"company_group": ["is", "set"], "email": ["like", "%twins-hl%"]}), 0)

	def test_follow_up_health_counts_each_team_and_lists_the_companies(self):
		self.held()
		from vertex_outreach.central.recompute import recompute_company

		recompute_company(self.co)
		group = frappe.db.get_value(CONTACT, self.co, "todo_group")
		key = {v: k for k, v in health.FOLLOWUP_KINDS.items()}[group]
		self.assertGreaterEqual(health.followup_by_team()["Team 1"][key], 1)
		self.assertIn(self.co, [r["id"] for r in self.as_user(self.dina, health.followup_list, "Team 1", key)["rows"]])

	def test_only_operations_see_data_health(self):
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, health.get_data_health)
		self.assertRaises(frappe.PermissionError, self.as_user, self.amina, health.followup_list, "Team 2", "overdue")
		self.assertIn("percent", self.as_user(self.dina, health.get_data_health))

	def test_signed_without_portal_opens_the_companies_behind_it(self):
		signed = self.company(organization="Signed Co", email="hi@signed-hl.example")
		frappe.db.set_value(CONTACT, signed, "lifecycle_stage", "SLA signed")
		self.assertIn(signed, [r["id"] for r in self.as_user(self.dina, health.signed_no_portal_list, "Team 1")["rows"]])
		self.assertNotIn(signed, [r["id"] for r in self.as_user(self.dina, health.signed_no_portal_list, "Team 2")["rows"]])

	def test_a_team_lead_sees_only_their_own_team_s_lists(self):
		frappe.db.set_value(CONTACT, self.co, "todo_group", "Overdue")
		self.assertIn(self.co, [r["id"] for r in self.as_user(self.tess, health.followup_list, "Team 1", "overdue")["rows"]])
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, health.followup_list, "Team 2", "overdue")
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, health.get_data_health)
		self.as_user(self.tess, health.signed_no_portal_list)  # their own team, without asking for it
