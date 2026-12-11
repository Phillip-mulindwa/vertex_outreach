# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The one matcher (vertex_outreach/matcher.py), the identity clean-up (central/identity.py) and the
Merge tool: every phone format finds the same company, name-only matches are only possible, and a
merge keeps the old records as aliases with a Company Event."""

import frappe

from vertex_outreach import lifecycle as L
from vertex_outreach import matcher as M
from vertex_outreach.central import identity
from vertex_outreach.tests.test_recompute import RecomputeTestCase

CONTACT, EVENT = "Outreach Contact", "Company Event"


class TestMatcherFormats(RecomputeTestCase):
	def setUp(self):
		super().setUp()
		self.ke = frappe.get_doc({"doctype": CONTACT, "organization": "Kampala Tours Ltd", "whatsapp": "+254712345678",
			"email": "info@kampala-tours-vo.example", "owner_type": "Team", "owner_team": "Team 1",
			"owner_basis": "Assigned"}).insert(ignore_permissions=True).name
		self.ug = self.ke  # the name the other tests use
		# Uganda is an excluded country for new partners; a number already stored is still found
		self.kla = frappe.get_doc({"doctype": CONTACT, "organization": "Entebbe Agency", "email": "hi@entebbe-vo.example",
			"owner_type": "Operations", "owner_basis": "Operations"}).insert(ignore_permissions=True).name
		frappe.db.set_value(CONTACT, self.kla, "whatsapp", "+256772123456")
		self.uk = frappe.get_doc({"doctype": CONTACT, "organization": "Leeds Study Centre", "whatsapp": "+447911123456",
			"owner_type": "Team", "owner_team": "Team 1", "owner_basis": "Assigned"}).insert(ignore_permissions=True).name

	def test_every_phone_format_finds_the_same_company(self):
		for typed in ("+254 712 345 678", "254712345678", "+254-712-345678"):
			self.assertEqual(M.match(phone=typed)["main"], self.ke, typed)
		self.assertEqual(M.match(phone="0712 345 678", country_region="KE")["main"], self.ke)
		for typed in ("+256 772 123 456", "256772123456", "0772-123-456", "0772 123456"):
			self.assertEqual(M.match(phone=typed)["main"], self.kla, typed)
		for typed in ("+44 7911 123456", "07911 123456", "07911-123-456", "447911123456"):
			self.assertEqual(M.match(phone=typed)["main"], self.uk, typed)

	def test_email_first_then_domain_and_name_only_possible(self):
		self.assertEqual(M.match(email=" INFO@Kampala-Tours-VO.example ")["by"], M.EMAIL)
		by_site = M.match(website="https://www.kampala-tours-vo.example/contact")
		self.assertEqual((by_site["main"], by_site["by"]), (self.ug, M.DOMAIN))
		by_name = M.match(name="Kampala Tours Limited")
		self.assertIsNone(by_name["main"])
		self.assertEqual((by_name["possible"], by_name["by"]), ([self.ug], M.NAME))

	def test_free_email_domains_never_match_a_company(self):
		self.assertIsNone(M.domain_of("someone@gmail.com"))
		self.assertEqual(M.domain_of("https://WWW.Acme.co.uk/about?x=1"), "acme.co.uk")

	def test_a_grouped_record_matches_its_main_company(self):
		from vertex_outreach import company_groups

		company_groups.link(self.co, [self.kla])
		self.assertEqual(M.match(phone="0772 123456")["main"], self.co)


class TestIdentity(RecomputeTestCase):
	def test_dry_run_counts_and_changes_nothing(self):
		frappe.db.set_value(CONTACT, self.co, {"organization": "  Baobab Lodge  ", "email": "Hello@Baobab-VO.example"})
		result = identity.normalise(dry_run=True)
		self.assertGreaterEqual(result["changed"], 1)
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, "email"), "Hello@Baobab-VO.example")
		identity.normalise(dry_run=False)
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, ["email", "organization"]),
			("hello@baobab-vo.example", "Baobab Lodge"))
		self.assertEqual(identity.normalise(dry_run=True)["changed"], 0)

	def test_likely_duplicates_lists_companies_sharing_a_name_without_merging(self):
		twin = frappe.get_doc({"doctype": CONTACT, "organization": "Baobab Lodge Ltd", "email": "info@baobab2-vo.example",
			"owner_type": "Operations", "owner_basis": "Operations"}).insert(ignore_permissions=True).name
		groups = identity.likely_duplicates()["groups"]
		pair = next(g for g in groups if {c["id"] for c in g["companies"]} == {self.co, twin})
		self.assertEqual(pair["by"], "name")
		self.assertFalse(frappe.db.get_value(CONTACT, twin, "company_group"))


class TestMerge(RecomputeTestCase):
	def test_merge_keeps_the_old_record_as_an_alias_with_an_event(self):
		from vertex_outreach.operations import company

		twin = frappe.get_doc({"doctype": CONTACT, "organization": "Baobab Lodge Ltd", "email": "info@baobab2-vo.example",
			"owner_type": "Team", "owner_team": "Team 1", "owner_basis": "Assigned"}).insert(ignore_permissions=True).name
		self.held(lead=twin)  # the twin's meeting now counts for the surviving company
		out = self.as_user(self.dina, company.link_records, self.co, [twin])
		self.assertEqual(out["linked"], [twin])
		self.assertTrue(frappe.db.exists(CONTACT, twin))  # never deleted
		self.assertEqual(frappe.db.get_value(CONTACT, twin, ["company_group", "lifecycle_stage"]), (self.co, L.MERGED))
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, "lifecycle_stage"), L.MET)
		self.assertIn("Merged", frappe.get_all(EVENT, filters={"lead": self.co}, pluck="event_type"))
		# a team can't merge
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, company.link_records, self.co, [twin])
