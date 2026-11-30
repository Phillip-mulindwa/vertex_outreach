# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""My Work's Team standings card for team leads (standings.my_work_standings)."""

import json
from pathlib import Path

import frappe

from vertex_outreach.operations import metrics, quick, standings
from vertex_outreach.tests.test_goals import SLA, WED, GoalsTestCase

APP = Path(__file__).resolve().parents[1]
PLACE_KEYS = {"team", "label", "position", "position_label", "zone", "mine"}


class TestStandingsCard(GoalsTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Team", "Team 2", "team_lead", self.chloe)

	def card(self, user=None) -> dict:
		metrics.clear_cache()
		return self.as_user(user or self.tess, standings.my_work_standings)

	def goals_and_work(self):
		self.goal(team="Team 1", metric="slas_signed", target_value=12)
		self.goal(team="Team 2", metric="slas_signed", target_value=12)
		self.goal(team="Team 2", metric="meetings_held", target_value=5)
		for i in range(3):
			self.record(self.chloe, SLA, lead=self.lead(company=f"Chloe Co {i}", email=f"c{i}@card-vo.example"),
				win_date=WED)
		self.record(self.amina, SLA, lead=self.lead(company="Amina Co", email="a@card-vo.example"), win_date=WED)
		self.meetings(self.chloe, 4, email="m@card-vo.example")

	def test_a_lead_sees_every_team_s_place_but_no_other_team_s_figures(self):
		self.goals_and_work()
		card = self.card()
		self.assertTrue(card["show"])
		self.assertEqual([r["label"] for r in card["rows"]][:2], ["Chloe's team", "Tess's team"])
		others = [r for r in card["rows"] if not r["mine"]]
		self.assertTrue(others)
		for r in others:
			self.assertEqual(set(r), PLACE_KEYS, r["team"])
		for m in card["metrics"]:
			for r in m["rows"]:
				self.assertEqual(set(r) - {"progress"}, PLACE_KEYS)
				self.assertNotIn("progress", r)
		# nothing about other teams but their place: no figures, percentages or people
		elsewhere = json.dumps([others, [m["rows"] for m in card["metrics"]]])
		for leaked in ('"actual"', '"target"', '"score"', '"progress"', "chloe.nakato", "amina.okello"):
			self.assertNotIn(leaked, elsewhere)
		self.assertNotIn('"people"', json.dumps(card))

	def test_the_own_team_is_highlighted_with_its_progress(self):
		self.goals_and_work()
		mine = [r for r in self.card()["rows"] if r["mine"]]
		self.assertEqual(len(mine), 1)
		self.assertEqual((mine[0]["team"], mine[0]["position_label"]), ("Team 1", "2nd"))
		self.assertEqual(mine[0]["progress"], [{"metric": "slas_signed", "label": "SLAs", "actual": 1, "target": 12}])
		js = (APP / "vertex_outreach" / "page" / "my_work" / "my_work.js").read_text()
		self.assertIn('__("{0} {1} of {2}", [g.label, g.actual, g.target])', js)  # "SLAs 1 of 12"
		self.assertIn('class="${p.mine ? "mine" : ""}"', js)

	def test_expanded_it_shows_the_places_per_metric(self):
		self.goals_and_work()
		card = self.card()
		self.assertEqual([m["label"] for m in card["metrics"]], ["Meetings", "SLAs", "Portal"])
		by_metric = {m["metric"]: {r["team"]: r for r in m["rows"]} for m in card["metrics"]}
		self.assertEqual((by_metric["slas_signed"]["Team 2"]["position_label"],
			by_metric["slas_signed"]["Team 1"]["position_label"]), ("1st", "2nd"))
		# only Team 2 has a meetings goal: the others have no place there
		self.assertEqual(by_metric["meetings_held"]["Team 2"]["position_label"], "1st")
		self.assertEqual(by_metric["meetings_held"]["Team 1"]["position_label"], "—")
		self.assertTrue(all(r["position"] is None for r in by_metric["portal_given"].values()))

	def test_the_same_zones_as_the_dashboard(self):
		self.goals_and_work()
		card = {r["team"]: r for r in self.card()["rows"]}
		dashboard = {r["team"]: r for r in standings.build(frappe.utils.getdate("2026-11-27"), "Week", self.dina)["rows"]}
		for team, r in card.items():
			self.assertEqual((r["position"], r["zone"]), (dashboard[team]["position"], dashboard[team]["zone"]), team)
		self.assertEqual(card["Team 1"]["zone"], "red")

	def test_no_red_when_there_is_no_real_last_place(self):
		self.goal(team="Team 1", metric="slas_signed", target_value=12)
		self.goal(team="Team 2", metric="slas_signed", target_value=12)
		ranked = [r for r in self.card()["rows"] if r["position"]]
		self.assertEqual({r["zone"] for r in ranked}, {"green"})  # everyone level on nothing yet

	def test_hidden_until_goals_are_set(self):
		card = self.card()
		self.assertFalse(card["show"])
		self.assertEqual(card["empty"], "Standings start once goals are set")
		js = (APP / "vertex_outreach" / "page" / "my_work" / "my_work.js").read_text()
		self.assertIn('if (!s.show) return `<p class="vx-s-empty vx-muted">${__("Standings start once goals are set")}</p>`', js)

	def test_only_for_team_leads(self):
		self.assertTrue(self.as_user(self.tess, quick.get_home)["can"]["standings"])
		self.assertFalse(self.as_user(self.amina, quick.get_home)["can"]["standings"])
		with self.assertRaises(frappe.PermissionError):
			self.card(self.amina)
		js = (APP / "vertex_outreach" / "page" / "my_work" / "my_work.js").read_text()
		actions = js.index('class="vx-s-actions"')
		self.assertLess(actions, js.index('class="vx-s-standings"'))  # under the main actions

	def test_phone_friendly(self):
		css = (APP / "public" / "css" / "vertex_ui.bundle.css").read_text()
		block = css[css.index("/* Team standings on My Work"):css.index("/* Send today's report")]
		self.assertIn(".vertex-ui .vx-s-places > li.mine {", block)
		phone = block[block.index("@media (max-width: 640px)"):]
		self.assertIn("grid-template-columns: 1fr;", phone)
		self.assertIn("min-height: 40px;", block)  # rows big enough to tap
