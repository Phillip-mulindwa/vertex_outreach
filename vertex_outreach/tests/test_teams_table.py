# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Ops Dashboard teams table (live, 13 Dec): unique team badges ("Jude's team" and "Jordan's team" were both
"JT"), and no sideways scroll at 1280px with the details on their own line."""

import unittest

import frappe

from vertex_outreach.operations.setup import team_badges


def lead(label, lead_name, partner=None):
	return {"label": label, "lead_name": lead_name, "it_partner_name": partner}


class TestTeamBadges(unittest.TestCase):
	def test_no_two_teams_share_a_badge(self):
		badges = team_badges({
			"TEAM-JU": lead("Jude's team", "Jude Kato", "Brivia Nantale"),
			"TEAM-JO": lead("Jordan's team", "Jordan Okot", "Brenda Akello"),
			"TEAM-J3": lead("Kim's team", "Kim Auma"),
			"TEAM-J4": lead("Jane's team", "Jane Apio"),
			"TEAM-X": lead("TEAM-X", None),
		})
		texts = [b["text"] for b in badges.values()]
		self.assertEqual(len(texts), len(set(texts)), texts)
		self.assertEqual((badges["TEAM-JU"]["text"], badges["TEAM-JO"]["text"]), ("JU", "JO"))
		self.assertNotIn("JT", texts)
		colours = [b["colour"] for b in badges.values()]
		self.assertEqual(len(colours), len(set(colours)))

	def test_same_initials_still_differ(self):
		badges = team_badges({f"T{i}": lead(f"Jo{i}'s team", f"Jo{i} Bo", "Jim Bee") for i in range(6)})
		texts = [b["text"] for b in badges.values()]
		self.assertEqual(len(texts), len(set(texts)), texts)

	def test_the_table_fits_and_keeps_details_on_their_own_line(self):
		js = open(frappe.get_app_path("vertex_outreach", "vertex_outreach", "page", "ops_dashboard",
			"ops_dashboard.js")).read()
		self.assertIn('class="vx-tm-detail"', js)
		self.assertIn("card.badge.text", js)
		css = open(frappe.get_app_path("vertex_outreach", "public", "css", "vertex_ui.bundle.css")).read()
		self.assertIn("table.vx-teams-table {\n\ttable-layout: fixed;", css)
