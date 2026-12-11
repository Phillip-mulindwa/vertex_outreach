# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Needs Checking that makes sense (workstream E): a real Edit company, "Signed" on a signed company adds no
win, wins always credited, Preview re-check changes nothing, only valid actions, a name for nameless ones."""

import frappe

from vertex_outreach.central import edit, recheck
from vertex_outreach.operations import company, panel
from vertex_outreach.tests.test_recompute import CONTACT, RecomputeTestCase

WIN, EVENT, CHECK = "Partner Win", "Company Event", "Needs Checking"


class TestEdit(RecomputeTestCase):
	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def save(self, user, values=None, **kwargs):
		return self.as_user(user, edit.save_edit, self.co, frappe.as_json(values or {}), **kwargs)

	def test_the_form_is_prefilled_and_a_save_writes_one_event(self):
		form = self.as_user(self.tess, edit.get_edit, self.co)
		self.assertEqual(form["values"]["organization"], "Baobab Lodge")
		self.assertIn("hello@baobab-vo.example", form["contacts"])
		out = self.save(self.tess, {"organization": "Baobab Lodge Ltd", "sla_ref": "SLA-77"})
		self.assertEqual(set(out["changed"]), {"Name", "SLA ref"})
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, ["organization", "sla_ref"]), ("Baobab Lodge Ltd", "SLA-77"))
		event = frappe.get_all(EVENT, filters={"lead": self.co, "event_type": "Edited"}, pluck="description")
		self.assertEqual(len(event), 1)
		self.assertIn("Baobab Lodge → Baobab Lodge Ltd", event[0])

	def test_contacts_are_added_and_removed_and_never_taken_from_another_company(self):
		self.save(self.tess, contacts="hello@baobab-vo.example\nsales@baobab-vo.example\n+254712345678")
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, "whatsapp"), "+254712345678")
		self.assertIn("sales@baobab-vo.example", edit._contacts(self.co))
		self.save(self.tess, contacts="hello@baobab-vo.example")
		self.assertEqual(edit._contacts(self.co), ["hello@baobab-vo.example"])
		frappe.get_doc({"doctype": CONTACT, "organization": "Other Place", "email": "taken@other-vo.example",
			"owner_type": "Team", "owner_team": "Team 1"}).insert(ignore_permissions=True)
		self.assertRaises(frappe.ValidationError, self.save, self.tess,
			contacts="hello@baobab-vo.example\ntaken@other-vo.example")

	def test_statuses_never_move_back_but_operations_may_correct_with_a_reason(self):
		frappe.db.set_value(CONTACT, self.co, "sla_status", "Signed")
		self.assertRaises(frappe.ValidationError, self.save, self.tess, {"sla_status": "Sent"})
		self.assertRaises(frappe.ValidationError, self.save, self.dina, {"sla_status": "Sent"})  # no reason
		self.save(self.dina, {"sla_status": "Sent"}, reason="Signed by mistake")
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, "sla_status"), "Sent")
		self.assertTrue(frappe.db.exists(EVENT, {"lead": self.co, "event_type": "Corrected backwards",
			"reason": "Signed by mistake"}))

	def test_another_team_cannot_edit_and_is_told_to_take_it(self):
		with self.assertRaises(frappe.PermissionError) as e:
			self.save(self.chloe, {"organization": "Mine now"})
		self.assertIn("Take this company", str(e.exception))

	def test_an_edit_that_answers_an_item_closes_it(self):
		item = self.item(lead=self.co, kind="Data problem", problem="Country wrong",
			recommended_resolution="Set country to Kenya")
		self.save(self.tess, {"country": "Kenya"})
		self.assertEqual(frappe.db.get_value(CHECK, item, "status"), "Resolved")


class TestNeedsChecking(RecomputeTestCase):
	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def win(self, lead, user, team=None):
		doc = frappe.get_doc({"doctype": WIN, "partner": lead, "company": frappe.db.get_value(CONTACT, lead,
			"organization"), "win_type": "SLA signed", "win_date": frappe.utils.nowdate(), "credited_to": user,
			"source": "Import"})
		doc.flags.ignore_permissions = True
		if team:
			doc.team = team
		return doc.insert()

	def test_signed_on_a_company_already_won_adds_no_win(self):
		self.win(self.co, self.tess)
		item = self.item(lead=self.co)
		before = frappe.db.count(WIN, {"partner": self.co})
		self.answer(self.tess, item, "signed")
		self.assertEqual(frappe.db.count(WIN, {"partner": self.co}), before)
		self.assertEqual(self.status(item), "Resolved")

	def test_signed_when_another_team_has_the_win_asks_operations(self):
		self.win(self.co, self.chloe, team="Team 2")
		item = self.item(lead=self.co)
		self.answer(self.tess, item, "signed")
		self.assertEqual(self.status(item), "Resolved")
		self.assertTrue(frappe.db.exists(CHECK, {"lead": self.co, "kind": "Ownership", "status": "Open",
			"category": "Win claimed by two teams"}))

	def test_a_win_by_someone_without_a_team_counts_for_the_owning_team(self):
		frappe.db.delete("Staff Profile", {"user": self.dina})
		win = self.win(self.co, self.dina)
		self.assertEqual(win.team, "Team 1")

	def test_an_imported_win_with_only_a_team_can_still_be_saved(self):
		# live: 306 imported wins name a team but no person; saving one (cancel, review, edit) used to fail
		doc = frappe.get_doc({"doctype": WIN, "partner": self.co, "win_type": "SLA signed", "team": "Team 1",
			"win_date": frappe.utils.nowdate(), "is_imported": 1, "source": "Import"})
		doc.flags.ignore_permissions = True
		doc.insert()
		doc.note = "checked"
		doc.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value(WIN, doc.name, "team"), "Team 1")
		by_hand = frappe.get_doc({"doctype": WIN, "partner": self.co, "win_type": "Portal access given",
			"win_date": frappe.utils.nowdate(), "source": "Quick", "credited_to": ""})
		by_hand.flags.ignore_permissions = True
		self.assertRaises(frappe.ValidationError, by_hand.insert)

	def test_only_actions_that_make_sense_are_offered(self):
		head = frappe._dict(owner_type="Team", owner_team="Team 1", sla_status="Signed", company_status="SLA signed",
			portal_status="")
		actions = self.as_user(self.tess, panel.actions_for, head)
		self.assertNotIn(panel.SLA_SENT, actions)
		self.assertNotIn(panel.SLA_SIGNED, actions)
		self.assertIn(panel.PORTAL_GIVEN, actions)

	def test_preview_recheck_changes_nothing_and_only_some_may_close(self):
		frappe.db.set_value(CONTACT, self.co, "sla_status", "Signed")
		item = self.item(lead=self.co)
		out = self.as_user(self.dina, recheck.preview_recheck)
		self.assertIn(item, [i["name"] for i in out["items"]])
		self.assertEqual(self.status(item), "Open")
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, recheck.preview_recheck)
		frappe.get_doc("User", self.dina).add_roles("Operations Director")
		self.as_user(self.dina, recheck.close_now)
		self.assertNotEqual(self.status(item), "Open")

	def test_a_nameless_company_shows_its_domain(self):
		self.assertEqual(company.best_name("", "info@kilimo-farms.example"), ("kilimo-farms.example", True))
		self.assertEqual(company.best_name("", None, None, None, "CMP-01594"), ("Company CMP-01594", True))
		self.assertEqual(company.best_name("Acme"), ("Acme", False))
