# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""recompute_company (central/recompute.py), the numbers check (central/numbers.py) and the
re-check switch: every change works the company out again, nothing moves back on its own, a
second run changes nothing, and the numbers agree with the records."""

import frappe
from frappe.utils import add_days, getdate, nowdate

from vertex_outreach import lifecycle as L
from vertex_outreach.central import numbers, recheck, recompute
from vertex_outreach.tests.test_check_actions import CHECK, ChecksTestCase

CONTACT, EVENT, MEETING = "Outreach Contact", "Company Event", "Meeting Log"


class RecomputeTestCase(ChecksTestCase):
	def setUp(self):
		super().setUp()
		# a company of Team 1's with no history, so each test starts from New
		self.co = frappe.get_doc({"doctype": CONTACT, "organization": "Baobab Lodge", "email": "hello@baobab-vo.example",
			"owner_type": "Team", "owner_team": "Team 1", "owner_basis": "Assigned"}).insert(ignore_permissions=True).name
		self.oak = self.co

	def head(self, lead=None, *fields):
		return frappe.db.get_value(CONTACT, lead or self.oak, list(fields or recompute.DERIVED), as_dict=True)

	def held(self, lead=None, day=None, **values):
		lead = lead or self.oak
		c = frappe.db.get_value(CONTACT, lead, ["organization", "email", "whatsapp"], as_dict=True)
		return frappe.get_doc({"doctype": MEETING, "lead": lead, "meeting_date": day or recompute.today(),
			"status": "Done", "company": c.organization, "email": c.email, "number": c.whatsapp, "staff": self.tess,
			**values}).insert(ignore_permissions=True)


class TestRecompute(RecomputeTestCase):
	def test_a_held_meeting_moves_the_company_to_met_with_the_email_due_today(self):
		self.held()
		h = self.head()
		self.assertEqual(h.lifecycle_stage, L.MET)
		self.assertEqual(h.next_step, L.NEXT_LABELS[L.STEP_EMAIL])
		self.assertEqual(getdate(h.next_step_due), recompute.today())
		self.assertEqual(h.todo_group, L.DUE_TODAY)
		self.assertEqual(getdate(h.met_on), recompute.today())

	def test_each_journey_step_moves_the_card_on(self):
		meeting = self.held()
		meeting.follow_up_email_sent = 1
		meeting.save(ignore_permissions=True)
		self.assertEqual(self.head().lifecycle_stage, L.FOLLOWING_UP)
		self.assertEqual(self.head().next_step, L.NEXT_LABELS[L.STEP_WHATSAPP])
		meeting.whatsapp_group_created = 1
		meeting.save(ignore_permissions=True)
		h = self.head()
		self.assertEqual((h.whatsapp_group, h.next_step), (1, L.NEXT_LABELS[L.STEP_SLA_SENT]))

	def test_never_moves_back_when_the_evidence_goes(self):
		meeting = self.held()
		self.assertEqual(self.head().lifecycle_stage, L.MET)
		meeting.delete(ignore_permissions=True)
		self.assertEqual(self.head().lifecycle_stage, L.MET)

	def test_a_second_run_changes_nothing(self):
		self.held()
		self.assertEqual(recompute.recompute_company(self.oak), {})
		self.assertEqual(recompute.recompute_all(dry_run=True)["changed"], 0)

	def test_a_stage_move_is_logged_and_company_status_is_left_as_recorded(self):
		self.held()
		self.held(day=add_days(nowdate(), -1))  # a second meeting: Following up
		self.assertEqual(self.head().lifecycle_stage, L.FOLLOWING_UP)
		self.assertIn(recompute.STAGE_EVENT, frappe.get_all(EVENT, filters={"lead": self.oak}, pluck="event_type"))
		# what was recorded (here a pool marker) is evidence, never rewritten by the recompute
		frappe.db.set_value(CONTACT, self.oak, "company_status", "Needs follow-up")
		recompute.recompute_company(self.oak)
		self.assertEqual(frappe.db.get_value(CONTACT, self.oak, "company_status"), "Needs follow-up")
		self.assertEqual(self.head().lifecycle_stage, L.FOLLOWING_UP)

	def test_a_signed_sla_elsewhere_closes_the_earlier_items_with_a_reason(self):
		follow = self.item(lead=self.oak, kind="Follow-up", problem="No follow-up after the meeting")
		frappe.db.set_value(CONTACT, self.oak, "sla_status", "Signed")
		recompute.recompute_company(self.oak)
		self.assertEqual(self.status(follow), "Resolved")
		self.assertIn("the SLA is now signed", frappe.db.get_value(CHECK, follow, "resolution_reason"))
		self.assertEqual(self.head().lifecycle_stage, L.SLA_SIGNED)

	def test_a_new_item_is_never_closed_on_the_spot(self):
		frappe.db.set_value(CONTACT, self.oak, "sla_status", "Signed")
		recompute.recompute_company(self.oak)
		item = self.item(lead=self.oak, kind="Follow-up", problem="No follow-up after the meeting")
		self.assertEqual(self.status(item), "Open")


class TestNumbersCheck(RecomputeTestCase):
	def test_no_differences_after_ordinary_work(self):
		self.held()
		self.held(lead=self.africo)
		result = numbers.check()
		self.assertEqual(result["differences"], 0, result["rows"])

	def test_a_field_changed_behind_its_back_is_listed(self):
		self.held()
		frappe.db.set_value(CONTACT, self.oak, "lifecycle_stage", L.NEW)  # nothing moves it back by itself
		frappe.db.set_value(CONTACT, self.oak, "whatsapp_group", 1)
		result = numbers.check()
		self.assertTrue(any(r["where"] == self.oak and r["note"] == "whatsapp_group" for r in result["rows"]))


class TestRecheckSwitch(RecomputeTestCase):
	def stale(self):
		item = self.item(lead=self.oak, kind="SLA unclear")
		frappe.db.set_value(CONTACT, self.oak, "sla_status", "Signed")  # no hook: the item stays open
		return item

	def test_the_daily_run_only_previews_while_auto_re_check_is_off(self):
		item = self.stale()
		frappe.db.set_single_value("Outreach Settings", "auto_recheck", 0)
		recheck.daily()
		self.assertEqual(self.status(item), "Open")
		self.assertIn("Preview", frappe.db.get_single_value("Outreach Settings", "last_recheck_result"))
		frappe.db.set_single_value("Outreach Settings", "auto_recheck", 1)
		recheck.daily()
		self.assertEqual(self.status(item), "Resolved")

	def test_the_re_check_touches_only_needs_checking_and_company_events(self):
		self.stale()
		tables = [d for d in frappe.get_all("DocType", filters={"module": "Vertex Outreach", "istable": 0,
			"issingle": 0, "is_virtual": 0}, pluck="name") if d not in (CHECK, EVENT)]

		def snapshot():
			return {d: frappe.db.sql(f"select count(*), max(modified) from `tab{d}`")[0] for d in tables}  # noqa: S608

		before = snapshot()
		self.assertTrue(recheck.recheck()["closed"])
		self.assertEqual(snapshot(), before)
