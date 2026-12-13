# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Search (live, 13 Dec): one result per likely company, "+n similar records" for unlinked look-alikes, and the
placeholder that says what it finds."""

import frappe

from vertex_outreach.tests.test_company import CompanyTestCase


class TestSearchSimilar(CompanyTestCase):
	def test_look_alikes_fold_under_the_best_match(self):
		results = self.search("Afrique")
		self.assertEqual(len(results), 1, [r["company"] for r in results])
		self.assertEqual(results[0]["id"], self.africo)
		self.assertEqual([s["id"] for s in results[0]["similar"]], [self.africo2])

	def test_different_companies_stay_apart(self):
		self.lead(company="Afrique Voyages", email="hello@afvoyages-vo.example")
		results = self.search("Afrique")
		self.assertEqual(len(results), 2)
		self.assertEqual(sum(len(r["similar"]) for r in results), 1)

	def test_the_placeholder(self):
		js = open(frappe.get_app_path("vertex_outreach", "public", "js", "company.js")).read()
		self.assertIn("Find any company — name, email, number or website", js)
		self.assertIn("+{0} similar records", js)
