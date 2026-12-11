# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Permissions in layers (P8): a team user reads and writes their own team's companies, items and events
only; Operations everything; the Custom DocPerm patch only ever adds."""

import frappe

from vertex_outreach.central import docperms
from vertex_outreach.tests.test_recompute import RecomputeTestCase

CONTACT, CHECK, EVENT = "Outreach Contact", "Needs Checking", "Company Event"


class TestRecordScope(RecomputeTestCase):
	def setUp(self):
		super().setUp()
		self.other = frappe.get_doc({"doctype": CONTACT, "organization": "Nile Partners", "email": "hi@nile-vo.example",
			"owner_type": "Team", "owner_team": "Team 2", "owner_basis": "Assigned"}).insert(ignore_permissions=True).name
		self.ops = frappe.get_doc({"doctype": CONTACT, "organization": "Ops Holdings", "email": "hi@opsh-vo.example",
			"owner_type": "Operations", "owner_basis": "Operations"}).insert(ignore_permissions=True).name

	def can(self, user, doctype, name, ptype="read"):
		return frappe.has_permission(doctype, ptype, doc=frappe.get_doc(doctype, name), user=user)

	def listed(self, user, doctype, names):
		frappe.set_user(user)
		try:
			return set(frappe.get_list(doctype, filters={"name": ["in", names]}, pluck="name"))
		finally:
			frappe.set_user("Administrator")

	def test_a_team_user_sees_and_edits_only_their_own_teams_companies(self):
		for user in (self.tess, self.amina):
			self.assertTrue(self.can(user, CONTACT, self.co, "write"), user)
			self.assertFalse(self.can(user, CONTACT, self.other, "read"), user)
			self.assertFalse(self.can(user, CONTACT, self.ops, "write"), user)
			self.assertEqual(self.listed(user, CONTACT, [self.co, self.other, self.ops]), {self.co}, user)

	def test_operations_see_everything(self):
		self.assertEqual(self.listed(self.dina, CONTACT, [self.co, self.other, self.ops]), {self.co, self.other, self.ops})
		self.assertTrue(self.can(self.dina, CONTACT, self.other, "write"))

	def test_items_and_events_follow_the_team(self):
		mine = self.item(lead=self.co)
		theirs = self.item(lead=self.other, team="Team 2")
		self.assertEqual(self.listed(self.tess, CHECK, [mine, theirs]), {mine})
		self.assertFalse(self.can(self.tess, CHECK, theirs, "write"))
		from vertex_outreach.central.owner import log_event

		e_mine, e_theirs = log_event(self.co, "Note", "x"), log_event(self.other, "Note", "y")
		self.assertEqual(self.listed(self.tess, EVENT, [e_mine, e_theirs]), {e_mine})


class TestCustomDocPerm(RecomputeTestCase):
	def test_ensure_adds_missing_rows_and_never_removes(self):
		doctype = "Report Draft"
		if not frappe.db.exists("Custom DocPerm", {"parent": doctype}):
			frappe.get_doc({"doctype": "Custom DocPerm", "parent": doctype, "parenttype": "DocType",
				"parentfield": "permissions", "role": "System Manager", "permlevel": 0, "read": 1, "write": 1,
				"create": 1, "delete": 1}).insert(ignore_permissions=True)
		frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": "Daily Reporter"})
		frappe.db.set_value("Custom DocPerm", {"parent": doctype, "role": "Team Lead"}, "delete", 0)
		before = frappe.db.count("Custom DocPerm", {"parent": doctype})
		changed = docperms.ensure()
		self.assertTrue(any("Daily Reporter" in c for c in changed))
		self.assertTrue(frappe.db.get_value("Custom DocPerm", {"parent": doctype, "role": "Team Lead"}, "delete"))
		self.assertGreater(frappe.db.count("Custom DocPerm", {"parent": doctype}), before - 1)
		self.assertEqual(docperms.ensure(), [])  # a second run adds nothing
		self.assertTrue(frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": "System Manager"}))
