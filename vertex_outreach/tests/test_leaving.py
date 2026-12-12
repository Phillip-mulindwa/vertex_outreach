# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Someone is leaving (P9, K5): they can no longer log in, their upcoming meetings move to their team's lead,
their history keeps their name, and inventory's leaving checklist is offered only when inventory is there."""

from unittest.mock import patch

import frappe
from frappe.utils import add_days, nowdate

from vertex_outreach.central import leaving
from vertex_outreach.tests.test_recompute import CONTACT, EVENT, MEETING, RecomputeTestCase


class TestLeaving(RecomputeTestCase):
	def upcoming(self, day=None, staff=None):
		doc = frappe.get_doc({"doctype": MEETING, "lead": self.co, "meeting_date": day or add_days(nowdate(), 2),
			"status": "Upcoming", "company": "Baobab Lodge", "staff": staff or self.amina, "team": "Team 1"})
		doc.name = frappe.generate_hash(length=10)
		doc.db_insert()
		return doc.name

	def mark_left(self, user, by=None):
		frappe.set_user(by or self.dina)
		try:
			return leaving.mark_left(user)
		finally:
			frappe.set_user("Administrator")

	def test_upcoming_meetings_move_to_the_lead_and_history_keeps_the_name(self):
		ahead = self.upcoming()
		past = self.upcoming(day=add_days(nowdate(), -3))
		with patch("vertex_outreach.operations.inventory.installed", return_value=False):
			r = self.mark_left(self.amina)
		self.assertEqual(frappe.db.get_value(MEETING, ahead, "staff"), self.tess)
		self.assertEqual(frappe.db.get_value(MEETING, past, "staff"), self.amina, "the past stays as it was")
		self.assertEqual(frappe.db.get_value("Staff Profile", self.amina, "status"), "Left")
		self.assertEqual(frappe.db.get_value("User", self.amina, "enabled"), 0)
		self.assertTrue(frappe.db.exists("User", self.amina), "never deleted")
		self.assertEqual(r["meetings"], 1)
		self.assertIn("1 upcoming meetings moved", r["message"])
		self.assertIsNone(r["devices"])
		self.assertTrue(frappe.db.exists(EVENT, {"lead": self.co, "event_type": "Meeting moved"}))
		self.assertEqual(leaving.reassign(self.amina)["meetings"], 0, "a second run moves nothing")

	def test_inventory_checklist_is_offered_when_inventory_is_installed(self):
		with patch("vertex_outreach.operations.inventory.installed", return_value=True):
			r = self.mark_left(self.brian)
		self.assertEqual(r["devices"], f"/app/devices?person={frappe.utils.quote(self.brian)}")

	def test_a_lead_who_leaves_is_named_for_a_new_pick_and_only_managers_can_do_it(self):
		frappe.set_user(self.tess)
		self.assertRaises(frappe.PermissionError, leaving.mark_left, self.amina)
		frappe.set_user("Administrator")
		self.upcoming(staff=self.tess)
		r = self.mark_left(self.tess)
		self.assertEqual(r["pair_of"], ["Team 1"])
		self.assertIn("Pick someone new", r["message"])

	def test_disabling_in_the_desk_leaves_the_same_way(self):
		ahead = self.upcoming()
		user = frappe.get_doc("User", self.amina)
		user.enabled = 0
		user.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value(MEETING, ahead, "staff"), self.tess)
		self.assertEqual(frappe.db.get_value("Staff Profile", self.amina, "status"), "Left")


class TestWorkspaces(RecomputeTestCase):
	def test_no_count_on_a_shortcut_to_a_single_doctype(self):
		"""K7: a count on a Single DocType's shortcut raised TableMissingError on live (an inventory lesson)."""
		import glob
		import json
		import os

		root = os.path.dirname(os.path.dirname(__file__))
		for path in glob.glob(f"{root}/vertex_outreach/workspace/*/*.json"):
			for s in json.load(open(path)).get("shortcuts", []):
				if s.get("type") == "DocType" and frappe.get_meta(s["link_to"]).issingle:
					self.assertFalse(s.get("stats_filter") or s.get("format"), f"{path}: {s['link_to']}")
