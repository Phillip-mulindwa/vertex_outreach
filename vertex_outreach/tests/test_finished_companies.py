# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Finished companies are never overdue (live, 13 Dec: "WhatsApp group overdue since 3 Nov" on portal-active
companies): once the SLA is signed or the portal active, the steps before are optional."""

import frappe
from frappe.utils import add_days

from vertex_outreach import lifecycle as L
from vertex_outreach.central import recompute
from vertex_outreach.central.journey import journeys
from vertex_outreach.patches.v1_16 import finished_companies_off_todo as patch
from vertex_outreach.tests.test_recompute import CONTACT, RecomputeTestCase

CHECK = "Needs Checking"


class TestFinishedCompanies(RecomputeTestCase):
	def met_long_ago(self):
		self.held(day=add_days(recompute.today(), -40))
		recompute.recompute_company(self.oak)
		self.assertEqual(self.head().todo_group, L.OVERDUE, "before signing the step is overdue")

	def test_portal_active_is_never_overdue_and_the_steps_before_are_optional(self):
		self.met_long_ago()
		frappe.db.set_value(CONTACT, self.oak, {"sla_status": "Signed", "portal_status": "Account activated"})
		recompute.recompute_company(self.oak)
		h = self.head()
		self.assertEqual(h.lifecycle_stage, L.PORTAL_ACTIVE)
		self.assertNotIn(h.todo_group, (L.OVERDUE, L.DUE_TODAY))
		self.assertFalse(h.next_step)
		steps = {s["step"]: s for s in journeys([self.oak])[self.oak]["steps"]}
		self.assertTrue(steps[L.STEP_WHATSAPP]["optional"] and not steps[L.STEP_WHATSAPP]["done"])

	def test_signed_waits_only_for_the_portal(self):
		self.met_long_ago()
		frappe.db.set_value(CONTACT, self.oak, "sla_status", "Signed")
		recompute.recompute_company(self.oak)
		self.assertEqual(self.head().next_step, L.NEXT_LABELS[L.STEP_PORTAL])

	def test_the_patch_closes_their_old_follow_up_items(self):
		self.met_long_ago()
		follow = self.item(lead=self.oak, kind="Follow-up", problem="No follow-up after the meeting")
		frappe.db.set_value(CONTACT, self.oak, {"sla_status": "Signed", "portal_status": "Account activated",
			"lifecycle_stage": "Portal active"})
		self.assertIn(self.oak, patch.candidates())
		patch.execute()
		self.assertEqual(self.status(follow), "Resolved")
		self.assertNotIn(self.head().todo_group, (L.OVERDUE, L.DUE_TODAY))
		patch.execute()  # again: nothing breaks
