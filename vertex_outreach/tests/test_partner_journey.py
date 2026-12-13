# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Ops Dashboard's partner journey never shows over 100% (live, 13 Dec: "Portal active 6 — 120%")."""

import unittest

import frappe

from vertex_outreach.operations import metrics


class TestPartnerJourney(unittest.TestCase):
	def test_percentages_never_over_100(self):
		self.assertEqual(metrics.percent(6, 5), 100)
		self.assertEqual(metrics.percent(3, 4), 75)
		self.assertEqual(metrics.percent(1, 0), 0)
		for part in range(0, 30):
			for whole in range(1, 12):
				self.assertLessEqual(metrics.percent(part, whole), 100)

	def test_the_portal_line_is_counts(self):
		lines = metrics.journey_lines({"meetings_held": 4, "slas_signed": 5, "portal_given": 6}, 24)
		self.assertEqual(lines, {"sla_rate": 100, "portal_given": 6, "signed_no_portal": 24})
		self.assertIsNone(metrics.journey_lines({"meetings_held": 0, "slas_signed": 2}, 0)["sla_rate"])
		js = open(frappe.get_app_path("vertex_outreach", "vertex_outreach", "page", "ops_dashboard",
			"ops_dashboard.js")).read()
		self.assertIn("{0} portals given · {1} signed without portal", js)
		self.assertNotIn("% of signed companies have portal access", js)
