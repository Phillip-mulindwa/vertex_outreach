# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Operations' Conflicts: one row per company in conflict, answered in one click, logged, and the
company moving between the two teams' numbers at once."""

import frappe

from vertex_outreach.central import conflicts as K
from vertex_outreach.central import lists
from vertex_outreach.operations import metrics
from vertex_outreach.tests.test_check_actions import ChecksTestCase

CONTACT = "Outreach Contact"


class ConflictsTestCase(ChecksTestCase):
	def setUp(self):
		super().setUp()
		# Afrique Conseil is owned by Team 1; Team 2 then holds a meeting with it too
		self.booked(self.chloe, "contact@cabinet-africo-vo.example", "Afrique Conseil", day="2026-11-26")
		frappe.db.set_value(CONTACT, self.africo, "also_met_by", "Team 2", update_modified=False)

	def rows(self):
		return {r["id"]: r for r in self.as_user(self.dina, K.get_conflicts)["rows"]}

	def owned(self, team):
		metrics.clear_cache()
		return metrics.portfolio([team]).get(team, {}).get("owned", 0)


class TestConflicts(ConflictsTestCase):
	def test_one_row_per_company_with_why_and_the_buttons(self):
		self.item(kind="Ownership", problem="Met by Team 1 and Team 2")
		row = self.rows()[self.africo]
		self.assertIn("Met by more than one team", row["reasons"])
		self.assertEqual(len(row["items"]), 1)
		actions = [b["action"] for b in row["buttons"]]
		self.assertEqual(actions[0], K.KEEP)
		self.assertIn({"action": K.MOVE, "value": "Team 2"}, [{k: b.get(k) for k in ("action", "value")}
			for b in row["buttons"] if b["action"] == K.MOVE])
		self.assertEqual(K.count(), len(self.rows()))
		self.assertEqual(lists.dashboard_flags()["conflicts"], K.count())

	def test_operations_only(self):
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, K.get_conflicts)
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, K.resolve_conflict, self.africo, K.KEEP)
		self.assertRaises(frappe.PermissionError, self.as_user, self.va, K.get_conflicts)

	def test_moving_moves_the_numbers_at_once_and_settles_it(self):
		item = self.item(kind="Ownership", problem="Met by Team 1 and Team 2")
		t1, t2 = self.owned("Team 1"), self.owned("Team 2")
		self.as_user(self.dina, K.resolve_conflict, self.africo, K.MOVE, "Team 2", "Team 2 held the most meetings")
		c = frappe.db.get_value(CONTACT, self.africo, ["owner_type", "owner_team", "ownership_check", "also_met_by"],
			as_dict=True)
		self.assertEqual((c.owner_type, c.owner_team, c.ownership_check), ("Team", "Team 2", 0))
		self.assertIn("Team 1", c.also_met_by)  # added to its history, nothing removed
		self.assertEqual((self.owned("Team 1"), self.owned("Team 2")), (t1 - 1, t2 + 1))
		self.assertEqual(self.status(item), "Resolved")
		self.assertNotIn(self.africo, self.rows())
		events = frappe.get_all("Company Event", filters={"lead": self.africo}, fields=["event_type", "reason"])
		self.assertIn(("Owner changed", "Team 2 held the most meetings"), [(e.event_type, e.reason) for e in events])
		self.assertEqual(self.panel(self.africo, self.chloe)["owner_team"], "Team 2")

	def test_keeping_leaves_the_history_and_comes_back_only_for_a_new_team(self):
		self.as_user(self.dina, K.resolve_conflict, self.africo, K.KEEP)
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "owner_team"), "Team 1")
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "also_met_by"), "Team 2")
		self.assertNotIn(self.africo, self.rows())
		frappe.db.set_value(CONTACT, self.africo, "also_met_by", "Team 2, Team 3", update_modified=False)
		self.assertIn(self.africo, self.rows())

	def test_move_needs_a_real_team(self):
		self.assertRaises(frappe.ValidationError, self.as_user, self.dina, K.resolve_conflict, self.africo, K.MOVE, "Nope")
