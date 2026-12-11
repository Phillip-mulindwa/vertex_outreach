# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The follow-up journey (workstream C): steps read from the records, one Next step that writes the record
and moves the card on, batch marking, Snooze and Not interested (never on a signed company)."""

import frappe

from vertex_outreach import lifecycle as L
from vertex_outreach.central import journey
from vertex_outreach.tests.test_recompute import CONTACT, RecomputeTestCase


class TestJourney(RecomputeTestCase):
	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def test_no_journey_before_a_meeting(self):
		j = journey.journey(self.co)
		self.assertEqual(j["steps"], [])
		self.assertIsNone(j["next"])

	def test_each_next_step_writes_its_record_and_moves_the_card_on(self):
		meeting = self.held(self.co)
		j = journey.journey(self.co)
		self.assertEqual(j["next"]["step"], L.STEP_EMAIL)
		self.assertEqual(j["next"]["due_words"], "today")
		out = self.as_user(self.tess, journey.do_next_step, self.co, L.STEP_EMAIL)
		self.assertEqual(frappe.db.get_value("Meeting Log", meeting.name, "follow_up_email_sent"), 1)
		self.assertEqual(out["journey"]["next"]["step"], L.STEP_WHATSAPP)
		out = self.as_user(self.tess, journey.do_next_step, self.co, L.STEP_WHATSAPP)
		self.assertTrue(out["journey"]["whatsapp"])
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, "whatsapp_group"), 1)
		self.assertEqual(out["journey"]["next"]["step"], L.STEP_SLA_SENT)
		out = self.as_user(self.tess, journey.do_next_step, self.co, L.STEP_SLA_SENT)
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, "lifecycle_stage"), L.SLA_SENT)
		self.assertEqual(out["journey"]["next"]["step"], L.STEP_SLA_SIGNED)

	def test_another_team_is_refused_with_a_message_that_offers_take(self):
		self.held(self.co)
		with self.assertRaises(frappe.PermissionError) as e:
			self.as_user(self.chloe, journey.do_next_step, self.co, L.STEP_EMAIL)
		self.assertIn("Take this company", str(e.exception))

	def test_batch_marks_several_and_lists_what_it_skipped(self):
		other = frappe.get_doc({"doctype": CONTACT, "organization": "Nile Partners", "email": "hi@nile-vo.example",
			"owner_type": "Team", "owner_team": "Team 2", "owner_basis": "Assigned"}).insert(ignore_permissions=True).name
		self.held(self.co)
		out = self.as_user(self.tess, journey.do_step_many, [self.co, other], L.STEP_WHATSAPP)
		self.assertEqual(out["done"], [self.co])
		self.assertEqual([s["id"] for s in out["skipped"]], [other])
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, "whatsapp_group"), 1)

	def test_snooze_and_not_interested(self):
		self.held(self.co)
		out = self.as_user(self.tess, journey.snooze, self.co)
		self.assertEqual(str(frappe.db.get_value(CONTACT, self.co, "snoozed_until")), out["until"])
		self.as_user(self.tess, journey.not_interested, self.co)
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, "lifecycle_stage"), L.DECLINED)

	def test_a_signed_company_is_never_marked_not_interested(self):
		frappe.db.set_value(CONTACT, self.co, "sla_status", "Signed")
		self.assertRaises(frappe.ValidationError, self.as_user, self.tess, journey.not_interested, self.co)
