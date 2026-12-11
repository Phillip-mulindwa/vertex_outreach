# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The lifecycle and journey rules (vertex_outreach/lifecycle.py): pure functions, no database."""

import unittest
from datetime import date, timedelta

from vertex_outreach import lifecycle as L

TODAY = date(2026, 12, 11)


def f(**kw):
	return L.Facts(**kw)


class TestStage(unittest.TestCase):
	def test_evidence_moves_along_the_main_path(self):
		self.assertEqual(L.stage(f()), L.NEW)
		self.assertEqual(L.stage(f(contacted_on=TODAY)), L.CONTACTED)
		self.assertEqual(L.stage(f(replied_on=TODAY)), L.RESPONDING)
		self.assertEqual(L.stage(f(meeting_booked=True)), L.RESPONDING)
		self.assertEqual(L.stage(f(met_on=TODAY, held_meetings=1)), L.MET)
		self.assertEqual(L.stage(f(met_on=TODAY, held_meetings=1, whatsapp_group=True)), L.FOLLOWING_UP)
		self.assertEqual(L.stage(f(met_on=TODAY, held_meetings=1, follow_up_email_on=TODAY)), L.FOLLOWING_UP)
		self.assertEqual(L.stage(f(sla_sent_on=TODAY)), L.SLA_SENT)
		self.assertEqual(L.stage(f(sla_signed=True)), L.SLA_SIGNED)
		self.assertEqual(L.stage(f(sla_signed=True, portal=True)), L.PORTAL_ACTIVE)

	def test_the_old_company_status_counts_as_evidence(self):
		self.assertEqual(L.stage(f(company_status="Active partner")), L.PORTAL_ACTIVE)
		self.assertEqual(L.stage(f(company_status="Meeting booked")), L.RESPONDING)
		self.assertEqual(L.stage(f(company_status="Needs follow-up")), L.NEW)

	def test_never_moves_back_on_its_own(self):
		# the stored stage is a floor: evidence that reads lower changes nothing
		self.assertEqual(L.stage(f(contacted_on=TODAY), stored=L.SLA_SENT), L.SLA_SENT)
		self.assertEqual(L.stage(f(sla_signed=True), stored=L.MET), L.SLA_SIGNED)

	def test_side_states(self):
		self.assertEqual(L.stage(f(merged=True, sla_signed=True)), L.MERGED)
		self.assertEqual(L.stage(f(not_a_company=True)), L.NOT_A_COMPANY)
		self.assertEqual(L.stage(f(do_not_contact=True, met_on=TODAY)), L.DO_NOT_CONTACT)
		self.assertEqual(L.stage(f(company_status="Declined", met_on=TODAY)), L.DECLINED)

	def test_a_signed_partner_is_never_declined_or_do_not_contact_by_itself(self):
		self.assertEqual(L.stage(f(company_status="Declined", sla_signed=True)), L.SLA_SIGNED)
		self.assertEqual(L.stage(f(do_not_contact=True), stored=L.PORTAL_ACTIVE), L.PORTAL_ACTIVE)

	def test_progress_after_declining_moves_them_on(self):
		# a meeting logged after "Declined" moves company_status on; the stage follows
		self.assertEqual(L.stage(f(company_status="Met", met_on=TODAY), stored=L.DECLINED), L.MET)

	def test_is_forward(self):
		self.assertTrue(L.is_forward(L.MET, L.SLA_SENT))
		self.assertFalse(L.is_forward(L.SLA_SIGNED, L.MET))
		self.assertTrue(L.is_forward(L.MET, L.DECLINED))
		self.assertTrue(L.is_forward(None, L.NEW))


class TestJourney(unittest.TestCase):
	def test_no_step_before_a_meeting_or_for_a_side_state(self):
		self.assertIsNone(L.next_step(f(contacted_on=TODAY), L.CONTACTED))
		self.assertIsNone(L.next_step(f(met_on=TODAY), L.DECLINED))

	def test_steps_in_order_and_the_second_meeting_is_optional(self):
		met = TODAY - timedelta(days=2)
		self.assertEqual(L.next_step(f(met_on=met, held_meetings=1), L.MET), L.STEP_EMAIL)
		self.assertEqual(L.next_step(f(met_on=met, held_meetings=1, follow_up_email_on=met), L.FOLLOWING_UP),
			L.STEP_WHATSAPP)
		self.assertEqual(L.next_step(f(met_on=met, held_meetings=1, follow_up_email_on=met, whatsapp_group=True),
			L.FOLLOWING_UP), L.STEP_SLA_SENT)
		facts = f(met_on=met, follow_up_email_on=met, whatsapp_group=True, sla_sent_on=met)
		self.assertEqual(L.next_step(facts, L.SLA_SENT), L.STEP_SLA_SIGNED)
		self.assertEqual(L.next_step(f(sla_signed=True, met_on=met, whatsapp_group=True), L.SLA_SIGNED), L.STEP_PORTAL)
		self.assertIsNone(L.next_step(f(sla_signed=True, portal=True, whatsapp_group=True), L.PORTAL_ACTIVE))

	def test_an_sla_sent_ticks_the_email_step(self):
		done = L.steps_done(f(sla_sent_on=TODAY))
		self.assertTrue(done[L.STEP_EMAIL])
		self.assertFalse(done[L.STEP_WHATSAPP])

	def test_due_dates(self):
		met = TODAY
		self.assertEqual(L.due_date(f(met_on=met), L.STEP_EMAIL, TODAY), met)
		self.assertEqual(L.due_date(f(met_on=met), L.STEP_WHATSAPP, TODAY), met + timedelta(days=1))
		sent = TODAY - timedelta(days=1)
		self.assertEqual(L.due_date(f(sla_sent_on=sent), L.STEP_SLA_SIGNED, TODAY), sent + timedelta(days=3))
		sent = TODAY - timedelta(days=5)
		self.assertEqual(L.due_date(f(sla_sent_on=sent), L.STEP_SLA_SIGNED, TODAY), sent + timedelta(days=7))

	def test_groups(self):
		met = TODAY - timedelta(days=3)
		facts = f(met_on=met, held_meetings=1, replied_on=met)
		self.assertEqual(L.group_of(facts, L.MET, L.STEP_EMAIL, met, TODAY), L.OVERDUE)
		self.assertEqual(L.group_of(facts, L.MET, L.STEP_EMAIL, TODAY, TODAY), L.DUE_TODAY)
		sent = TODAY - timedelta(days=1)
		chased = f(sla_sent_on=sent, replied_on=sent)
		self.assertEqual(L.group_of(chased, L.SLA_SENT, L.STEP_SLA_SIGNED, sent + timedelta(days=3), TODAY), L.WAITING)
		snoozed = f(met_on=met, held_meetings=1, snoozed_until=TODAY + timedelta(days=3))
		self.assertEqual(L.group_of(snoozed, L.MET, L.STEP_EMAIL, met, TODAY), L.WAITING)

	def test_cold_after_14_days_without_a_reply(self):
		sent = TODAY - timedelta(days=14)
		self.assertTrue(L.is_cold(f(contacted_on=sent), L.CONTACTED, TODAY))
		self.assertFalse(L.is_cold(f(contacted_on=sent, replied_on=TODAY), L.RESPONDING, TODAY))
		self.assertFalse(L.is_cold(f(contacted_on=sent, sla_signed=True), L.SLA_SIGNED, TODAY))
		self.assertFalse(L.is_cold(f(contacted_on=TODAY - timedelta(days=13)), L.CONTACTED, TODAY))
