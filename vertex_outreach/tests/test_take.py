# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Take this company (workstream B): a team takes a company at once, with a reason; a warning first when
another team was active in the last 30 days; ownership history kept; Operations can give it back."""

import frappe

from vertex_outreach.central import take
from vertex_outreach.tests.test_recompute import CONTACT, RecomputeTestCase

CHANGE = "Company Owner Change"


class TestTake(RecomputeTestCase):
	def setUp(self):
		super().setUp()
		self.ops_co = frappe.get_doc({"doctype": CONTACT, "organization": "Kilimo Farms", "email": "hi@kilimo-vo.example",
			"owner_type": "Operations", "owner_basis": "Operations"}).insert(ignore_permissions=True).name

	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def owner(self, lead):
		return frappe.db.get_value(CONTACT, lead, ["owner_type", "owner_team", "owner_basis"])

	def test_a_team_takes_an_operations_company_at_once_with_history(self):
		item = self.item(lead=self.ops_co, owner_type="Operations")
		out = self.as_user(self.chloe, take.take_company, self.ops_co, "Mercy gave it")
		self.assertTrue(out["taken"])
		self.assertEqual(self.owner(self.ops_co), ("Team", "Team 2", "Taken"))
		row = frappe.get_all(CHANGE, filters={"lead": self.ops_co}, fields=["from_type", "to_team", "basis",
			"changed_by", "reason"])
		self.assertEqual(len(row), 1)
		self.assertEqual((row[0].from_type, row[0].to_team, row[0].basis, row[0].changed_by),
			("Operations", "Team 2", "Taken", self.chloe))
		self.assertEqual(frappe.db.get_value("Needs Checking", item, "owner_team"), "Team 2")
		self.assertTrue(frappe.db.exists("Company Event", {"lead": self.ops_co, "event_type": "Taken"}))

	def test_another_teams_recent_meeting_asks_first_then_raises_an_ownership_item(self):
		self.held(self.co)  # Team 1 met them today
		out = self.as_user(self.chloe, take.take_company, self.co, "We already met them")
		self.assertTrue(out.get("needs_confirm"))
		self.assertIn("today", out["warning"])
		self.assertEqual(self.owner(self.co)[1], "Team 1")  # nothing moved yet
		out = self.as_user(self.chloe, take.take_company, self.co, "We already met them", confirm=1)
		self.assertTrue(out["taken"])
		self.assertEqual(self.owner(self.co)[1], "Team 2")
		self.assertTrue(frappe.db.exists("Needs Checking", {"lead": self.co, "kind": "Ownership", "status": "Open"}))

	def test_a_reason_is_needed_and_other_needs_a_note(self):
		self.assertRaises(frappe.ValidationError, self.as_user, self.chloe, take.take_company, self.ops_co, "")
		self.assertRaises(frappe.ValidationError, self.as_user, self.chloe, take.take_company, self.ops_co, "Other")
		self.assertTrue(self.as_user(self.chloe, take.take_company, self.ops_co, "Other", "Met at a fair")["taken"])

	def test_own_company_is_not_offered_and_managers_do_not_take(self):
		self.assertFalse(self.as_user(self.tess, take.take_preview, self.co)["can_take"])
		self.assertFalse(self.as_user(self.dina, take.take_preview, self.ops_co)["can_take"])
		self.assertRaises(frappe.PermissionError, self.as_user, self.dina, take.take_company, self.ops_co,
			"Mercy gave it")

	def test_operations_see_it_in_recently_taken_and_give_it_back_once(self):
		self.as_user(self.chloe, take.take_company, self.ops_co, "They contacted us")
		rows = self.as_user(self.dina, take.recently_taken)["rows"]
		row = next(r for r in rows if r["lead"] == self.ops_co)
		self.assertEqual((row["from"], row["why"], row["given_back"]), ("Operations", "They contacted us", False))
		self.as_user(self.dina, take.give_back, row["id"])
		self.assertEqual(self.owner(self.ops_co)[0], "Operations")
		self.assertIn("already", self.as_user(self.dina, take.give_back, row["id"])["message"])
		self.assertRaises(frappe.PermissionError, self.as_user, self.chloe, take.recently_taken)

	def test_wins_stay_with_the_team_that_owned_the_company_when_won(self):
		win = frappe.get_doc({"doctype": "Partner Win", "partner": self.co, "company": "Baobab Lodge", "win_type": "SLA signed",
			"win_date": frappe.utils.nowdate(), "credited_to": self.tess}).insert(ignore_permissions=True)
		team_before = frappe.db.get_value("Partner Win", win.name, "team")
		self.as_user(self.chloe, take.take_company, self.co, "Mercy gave it", confirm=1)
		self.assertEqual(frappe.db.get_value("Partner Win", win.name, "team"), team_before)
