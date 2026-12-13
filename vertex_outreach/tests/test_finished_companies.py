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


class TestValidActionsOnly(RecomputeTestCase):
	"""A signed or portal-active company never offers Signed, SLA sent or Not interested; Operations may record
	that the partner stopped working with us, under More, with a reason, and undo it."""

	def signed(self):
		self.held()
		frappe.db.set_value(CONTACT, self.oak, "sla_status", "Signed")
		recompute.recompute_company(self.oak)

	def test_the_buttons_a_signed_company_gets(self):
		from vertex_outreach.central import actions as X
		from vertex_outreach.central import journey as J
		from vertex_outreach.operations import panel

		self.signed()
		j = self.as_user(self.tess, J.journey, self.oak)
		self.assertTrue(j["signed"])
		self.assertFalse(j["can_end"], "a team can't end a partnership")
		self.assertTrue(self.as_user(self.dina, J.journey, self.oak)["can_end"])
		head = panel._head(self.oak)
		acts = self.as_user(self.dina, panel.actions_for, head)
		self.assertNotIn(panel.SLA_SIGNED, acts)
		self.assertNotIn(panel.SLA_SENT, acts)
		sla = self.item(lead=self.oak)
		item = next(i for i in self.as_user(self.dina, X.describe, X.open_rows(leads=[self.oak]), self.dina)
			if i["name"] == sla)
		self.assertEqual([b["label"] for b in item["buttons"] if not b["more"]], ["Yes, it is signed"])
		self.assertNotIn("Signed", [b["label"] for b in item["buttons"]])
		self.assertNotIn("sent", [b["action"] for b in item["buttons"]])
		self.assertRaises(frappe.ValidationError, self.as_user, self.tess, J.not_interested, self.oak)
		js = (frappe.get_app_path("vertex_outreach", "public", "js", "company_panel.js"))
		self.assertIn('j.signed ? "" :', open(js).read())

	def test_partner_stopped_working_with_us(self):
		from vertex_outreach.central import journey as J

		self.signed()
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, J.partner_stopped, self.oak, "gone")
		self.assertRaises(frappe.ValidationError, self.as_user, self.dina, J.partner_stopped, self.oak, "")
		self.as_user(self.dina, J.partner_stopped, self.oak, "They closed their agency")
		self.assertEqual(self.head().lifecycle_stage, L.DECLINED)
		self.assertTrue(frappe.db.exists("Company Event", {"lead": self.oak,
			"event_type": "Partner stopped working with us", "reason": "They closed their agency"}))
		self.assertEqual(frappe.db.get_value(CONTACT, self.oak, "sla_status"), "Signed", "history kept")
		self.as_user(self.dina, J.partner_back, self.oak)
		self.assertEqual(self.head().lifecycle_stage, L.SLA_SIGNED)
