# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The company panel: what each role sees, the quick actions (each one logged, never a downgrade),
the 30-second cache cleared by any change, and the VA Manager's read-only access (Check Leads and
the panel only, no contact details anywhere, no buttons), all checked on the server."""

import json

import frappe

from vertex_outreach import access, api, install
from vertex_outreach.operations import company as C
from vertex_outreach.operations import panel as P
from vertex_outreach.tests.test_access import make_user
from vertex_outreach.tests.test_company import CompanyTestCase

VA = "jason.va-panel@example.com"
EVENT = "Company Event"


class PanelTestCase(CompanyTestCase):
	def setUp(self):
		super().setUp()
		install.ensure_role()
		self.va = make_user(VA, P.VA_MANAGER).name
		frappe.cache.delete_value(P.changes.panel_key(self.africo))

	def panel(self, lead, user):
		return self.as_user(user, P.get_company_panel, lead)

	def act(self, user, action, lead=None, **kwargs):
		return self.as_user(user, P.company_action, lead or self.africo, action, **kwargs)

	def events(self, lead=None):
		return frappe.get_all(EVENT, filters={"lead": lead or self.africo}, pluck="event_type")


class TestWhoSeesWhat(PanelTestCase):
	def test_the_owning_team_sees_everything_with_its_buttons(self):
		d = self.panel(self.africo, self.tess)
		self.assertEqual(d["company"], "Afrique Conseil")
		self.assertEqual(d["owner_team"], "Team 1")
		self.assertIn("contact@cabinet-africo-vo.example", d["contacts"]["emails"])
		# no Portal given before the SLA is signed (it would be refused)
		self.assertEqual(d["can"]["actions"], [a for a in P.ACTIONS if a != P.PORTAL_GIVEN])
		self.assertTrue(d["can"]["full_page"])
		self.assertTrue(d["timeline"])
		for key in ("company_status", "sla_status", "portal_status", "sla_ref", "mcl_no", "also_met_by", "vertex_id",
			"country", "owner", "checks"):
			self.assertIn(key, d)

	def test_a_daily_reporter_of_the_owning_team_gets_the_buttons_too(self):
		self.assertIn(P.SLA_SIGNED, self.panel(self.africo, self.amina)["can"]["actions"])

	def test_another_team_can_t_open_a_company_it_never_worked_with(self):
		self.assertRaises(frappe.PermissionError, self.panel, self.africo, self.chloe)
		self.assertRaises(frappe.PermissionError, self.act, self.chloe, P.NOTE, note="x")

	def test_another_team_that_met_it_sees_it_without_buttons(self):
		self.booked(self.chloe, "contact@cabinet-africo-vo.example", "Afrique Conseil", day="2026-11-26")
		d = self.panel(self.africo, self.chloe)
		self.assertEqual(d["can"]["actions"], [])
		self.assertRaises(frappe.PermissionError, self.act, self.chloe, P.NOTE, note="x")

	def test_operations_see_every_company_with_the_buttons(self):
		d = self.panel(self.oak, self.dina)
		self.assertIn(P.SLA_SENT, d["can"]["actions"])

	def test_the_full_page_shows_the_same_header_and_buttons(self):
		page = self.page(self.africo, self.tess)
		d = self.panel(self.africo, self.tess)
		self.assertEqual(page["quick"]["actions"], d["can"]["actions"])
		self.assertEqual(page["quick"]["owner"], d["owner"])
		self.assertEqual(len(page["timeline"]), len(d["timeline"]) + d["timeline_more"])


class TestQuickActions(PanelTestCase):
	def test_sla_sent_then_signed_each_logged_and_never_back(self):
		self.act(self.tess, P.SLA_SENT, note="Sent by email")
		c = frappe.db.get_value("Outreach Contact", self.africo, ["sla_status", "company_status", "sla_first_sent"],
			as_dict=True)
		self.assertEqual((c.sla_status, c.company_status), ("Sent", "SLA sent"))
		self.assertTrue(c.sla_first_sent)
		self.assertIn("SLA sent", self.events())

		result = self.act(self.tess, P.SLA_SIGNED, win_date="2026-11-27")
		self.assertTrue(result["ok"], result)
		self.assertEqual(result["state"], "done")  # the owning team's own mark counts at once
		c = frappe.db.get_value("Outreach Contact", self.africo, ["sla_status", "company_status"], as_dict=True)
		self.assertEqual((c.sla_status, c.company_status), ("Signed", "SLA signed"))
		self.assertIn("SLA signed marked", self.events())
		self.assertEqual(self.slas(), 1)

		self.assertRaises(frappe.ValidationError, self.act, self.tess, P.SLA_SENT)
		self.assertEqual(frappe.db.get_value("Outreach Contact", self.africo, "sla_status"), "Signed")

	def test_portal_given_after_the_sla(self):
		self.act(self.tess, P.SLA_SIGNED, win_date="2026-11-27")
		self.assertTrue(self.act(self.tess, P.PORTAL_GIVEN, win_date="2026-11-27")["ok"])
		self.assertEqual(frappe.db.get_value("Outreach Contact", self.africo, "portal_status"), "Account activated")
		self.assertIn("Portal given marked", self.events())

	def test_portal_without_an_sla_is_not_offered_refused_and_changes_nothing(self):
		self.assertNotIn(P.PORTAL_GIVEN, self.panel(self.africo, self.tess)["can"]["actions"])
		with self.assertRaisesRegex(frappe.ValidationError, "Mark the SLA signed first"):
			self.act(self.tess, P.PORTAL_GIVEN, win_date="2026-11-27")
		self.assertNotEqual(frappe.db.get_value("Outreach Contact", self.africo, "portal_status"), "Account activated")
		self.assertNotIn("Portal given marked", self.events())

	def test_a_note_needs_text_and_is_logged(self):
		self.assertRaises(frappe.ValidationError, self.act, self.tess, P.NOTE, note="  ")
		self.act(self.tess, P.NOTE, note="Called, they want the French SLA")
		self.assertIn("Note", self.events())
		self.assertEqual(frappe.db.get_value("Outreach Contact", self.africo, "latest_note"),
			"Called, they want the French SLA")

	def test_unknown_actions_are_refused(self):
		self.assertRaises(frappe.ValidationError, self.act, self.tess, "delete")


class TestCache(PanelTestCase):
	def test_cached_until_the_company_changes(self):
		first = self.panel(self.africo, self.tess)
		# a change behind the cache's back (no doc event) is not seen for 30 seconds...
		frappe.db.set_value("Outreach Contact", self.africo, "mcl_no", "MCL-9", update_modified=False)
		self.assertEqual(self.panel(self.africo, self.tess)["mcl_no"], first["mcl_no"])
		# ...but any change through a record clears it at once
		self.act(self.tess, P.NOTE, note="Hello")
		d = self.panel(self.africo, self.tess)
		self.assertEqual(d["mcl_no"], "MCL-9")
		self.assertEqual(d["timeline"][0]["text"], "Note")

	def test_each_viewer_has_their_own_copy(self):
		self.assertTrue(self.panel(self.africo, self.tess)["can"]["actions"])
		self.assertFalse(self.panel(self.africo, self.va)["contacts"])


class TestVaManager(PanelTestCase):
	def test_the_role_is_created_once_and_never_changed(self):
		self.assertTrue(frappe.db.exists("Role", P.VA_MANAGER))
		install.ensure_role()
		self.assertEqual(frappe.db.count("Role", {"name": P.VA_MANAGER}), 1)

	def test_lands_on_his_workspace_else_check_leads(self):
		expected = "/app/va-manager" if frappe.db.exists("Workspace", access.VA_MANAGER_WORKSPACE) \
			else access.CHECK_LEADS_ROUTE
		self.assertEqual(access.home_route(self.va), expected)

	def test_sees_any_company_with_no_contact_details_and_no_buttons(self):
		frappe.get_doc({"doctype": "Company Contact Point", "parent": self.africo, "parenttype": "Outreach Contact",
			"parentfield": "contact_points", "contact_type": "Phone", "value": "+221 77 999 88 77"}).db_insert()
		self.act(self.tess, P.NOTE, note="Spoke to lamine@cabinet-africo-vo.example on +221 77 123 45 67")
		for lead in (self.africo, self.oak):
			d = self.panel(lead, self.va)
			text = json.dumps(d, default=str)
			for secret in ("@cabinet-africo-vo.example", "@oak-co-vo.example", "771234567", "77 123 45 67",
				"999 88 77"):
				self.assertNotIn(secret, text, lead)
			self.assertIsNone(d["contacts"])
			self.assertTrue(d["read_only"])
			self.assertEqual(d["can"], {"actions": [], "take": False, "full_page": False})
		self.assertIn("Spoke to", json.dumps(self.panel(self.africo, self.va)["timeline"]))

	def test_every_other_door_is_closed_on_the_server(self):
		for action in P.ACTIONS:
			self.assertRaises(frappe.PermissionError, self.act, self.va, action, note="x")
		self.assertRaises(frappe.PermissionError, self.as_user, self.va, C.get_company, self.africo)
		self.assertRaises(frappe.PermissionError, self.as_user, self.va, C.search, "afrique")
		self.assertRaises(frappe.PermissionError, self.as_user, self.va, api.mark_contacted, [self.africo])
		self.assertRaises(frappe.PermissionError, self.as_user, self.va, api.check_leads,
			emails="new-va@nowhere-vo.example", claim=1)
		self.assertRaises(frappe.PermissionError, self.as_user, self.va, api.check_one,
			email="new-va@nowhere-vo.example", claim=1)
		self.assertFalse(frappe.db.exists("Outreach Contact", {"email": "new-va@nowhere-vo.example"}))
		from vertex_outreach.operations import dashboard, my_work, portfolio

		for fn in (dashboard.get_dashboard, my_work.get_my_work, portfolio.get_portfolio):
			self.assertRaises(frappe.PermissionError, self.as_user, self.va, fn)

	def test_check_leads_hides_everything_but_what_was_typed(self):
		# typed the email: the lead's WhatsApp number and claimer's address stay hidden
		out = self.as_user(self.va, api.check_leads, emails="contact@cabinet-africo-vo.example")
		self.assertTrue(out["read_only"])
		row = out["results"][0]
		self.assertEqual(row["email"], "contact@cabinet-africo-vo.example")
		self.assertEqual(row["lead"], self.africo)
		text = json.dumps(row, default=str)
		self.assertNotIn("771234567", text)
		self.assertIn("contact@cabinet-africo-vo.example", text)

		one = self.as_user(self.va, api.check_one, whatsapp="+221771234567")
		self.assertNotIn("contact@cabinet-africo-vo.example", json.dumps(one, default=str))

		found = self.as_user(self.va, api.search_company, "Afrique Conseil")
		self.assertTrue(found["matches"])
		self.assertTrue(all(not m["email"] and not m["whatsapp"] for m in found["matches"]))

	def test_a_va_manager_with_a_fuller_role_is_not_read_only(self):
		frappe.get_doc("User", self.tess).add_roles(P.VA_MANAGER)
		self.assertFalse(P.is_va_reader(self.tess))
		self.assertTrue(self.panel(self.africo, self.tess)["contacts"])
