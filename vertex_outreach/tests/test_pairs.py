# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Teams as pairs: a Lead (the scraper) and an IT partner, equal in the system. The team is named
by Team.display_name only (never worked out from a person); both of the
pair send, change and correct the team's report; "Report in" counts once per team and day with
who sent it; and every record keeps the team it was recorded for, so moving people never moves
history."""

import frappe

from vertex_outreach import access
from vertex_outreach.operations import dashboard, metrics, standings
from vertex_outreach.operations import daily_report as DR
from vertex_outreach.operations.demo import make_user
from vertex_outreach.operations.setup import team_label, team_leads
from vertex_outreach.tests.test_daily_report import FRIDAY, MEETING, ReportTestCase


class PairTestCase(ReportTestCase):
	def setUp(self):
		super().setUp()
		self.set_today(FRIDAY)
		# the IT partner: no Staff Profile, no roles of their own yet
		self.gilbert = make_user("gilbert.it@vertex-vo.example", "Gilbert", "Kato", [])
		self.pair("Team 1", it_partner=self.gilbert)

	def pair(self, team, **values):
		doc = frappe.get_doc("Team", team)
		doc.update(values)
		doc.save(ignore_permissions=True)
		metrics.clear_cache()
		return doc


class TestDisplayName(PairTestCase):
	def test_the_name_comes_from_the_team_with_the_lead_underneath(self):
		self.pair("Team 1", display_name="Gilbert's team")
		t = team_leads()["Team 1"]
		self.assertEqual((t["label"], t["lead_line"], t["it_partner"]), ("Gilbert's team", "Lead: Tess", self.gilbert))

	def test_a_person_never_names_the_team(self):
		# teams are named after the IT partner but led by the scraper lead: neither is worked out from a person
		self.pair("Team 1", display_name="")
		self.assertEqual(team_leads()["Team 1"]["label"], "Team 1")
		self.pair("Team 1", it_partner=None)
		self.assertEqual(team_leads()["Team 1"]["label"], "Team 1")
		self.assertEqual(team_label("Team 9", "Tess Lead", "Gilbert Partner"), "Team 9")

	def test_a_team_name_is_shown_everywhere_instead(self):
		self.pair("Team 1", display_name="Kite Crew")
		self.assertEqual(team_leads()["Team 1"]["label"], "Kite Crew")
		data = self.as_user(self.dina, dashboard.get_dashboard, date=FRIDAY)
		self.assertEqual(data["team_labels"]["Team 1"], "Kite Crew")
		card = next(c for c in data["team_cards"] if c["team"] == "Team 1")
		self.assertEqual((card["label"], card["lead_line"]), ("Kite Crew", "Lead: Tess"))
		race = standings.build(frappe.utils.getdate(FRIDAY), "Day", self.dina)
		self.assertEqual(next(r["label"] for r in race["rows"] if r["team"] == "Team 1"), "Kite Crew")

	def test_the_lead_and_the_it_partner_are_two_people(self):
		with self.assertRaises(frappe.ValidationError):
			self.pair("Team 1", it_partner=self.tess)
		frappe.clear_messages()


class TestAccess(PairTestCase):
	def test_the_it_partner_gets_team_lead_and_daily_reporter_but_not_check_leads(self):
		roles = set(frappe.get_roles(self.gilbert))
		self.assertTrue({"Team Lead", "Daily Reporter"} <= roles)
		self.assertNotIn(access.OUTREACH_USER, roles)
		self.assertFalse(access.is_checker(self.gilbert))
		self.assertTrue(access.lands_on_my_work(self.gilbert))

	def test_a_lead_who_checks_leads_keeps_check_leads(self):
		frappe.get_doc("User", self.tess).add_roles(access.OUTREACH_USER)
		self.pair("Team 1", it_partner=None)
		self.pair("Team 1", it_partner=self.gilbert)
		self.assertIn(access.OUTREACH_USER, frappe.get_roles(self.tess))

	def test_the_it_partner_sees_the_team_and_only_the_team(self):
		from vertex_outreach.operations.scope import allowed_teams, allowed_users

		frappe.set_user(self.gilbert)
		try:
			self.assertEqual(allowed_teams(), ["Team 1"])
			users = allowed_users()
		finally:
			frappe.set_user("Administrator")
		self.assertTrue({self.amina, self.brian, self.tess, self.gilbert} <= set(users))
		self.assertNotIn(self.chloe, users)


class TestReporting(PairTestCase):
	def test_both_of_the_pair_report_for_their_own_team_only(self):
		self.booked(self.amina, "hello@kite-pr.example", "Kite School")
		for who in (self.tess, self.gilbert):
			d = self.report(who)
			self.assertEqual((d["team"], d["editable"]), ("Team 1", True))
			self.assertEqual([r["company"] for r in d["rows"]], ["Kite School"])
			with self.assertRaises(frappe.PermissionError):
				self.report(who, team="Team 2")
			frappe.clear_messages()

	def test_the_report_counts_once_a_day_with_who_sent_it(self):
		self.booked(self.amina, "hello@kite-pr.example", "Kite School")
		rows = self.report(self.gilbert)["rows"]
		self.send(rows, self.gilbert, whatsapp_cleared="Yes")
		rows = self.report(self.tess)["rows"]
		signed = [self.win_row(self.lead_of("hello@kite-pr.example"), sla=True)]
		self.send(rows, self.tess, win_rows=signed)  # the lead changes it: still one report
		reports = metrics.team_reports(FRIDAY, "Day")["teams"]["Team 1"]
		self.assertEqual((reports["in"], reports["expected"]), (1, 1))
		self.assertEqual(metrics.per_team(FRIDAY, FRIDAY, teams=["Team 1"])["Team 1"]["report_in"], 1)
		card = next(c for c in self.as_user(self.dina, dashboard.get_dashboard, date=FRIDAY)["team_cards"]
			if c["team"] == "Team 1")
		self.assertTrue(card["sent_text"].startswith("Sent by Gilbert at "), card["sent_text"])
		self.assertEqual(card["reports_in"], 1)

	def test_each_entry_records_who_made_it(self):
		added = self.as_user(self.gilbert, DR.add_company, "Birch School", "hi@birch-pr.example")
		self.send([added["row"]], self.gilbert, whatsapp_cleared="Yes")
		meeting = frappe.db.get_value(MEETING, {"company": "Birch School"}, ["owner", "staff", "team"], as_dict=True)
		self.assertEqual((meeting.owner, meeting.staff, meeting.team), (self.gilbert, self.gilbert, "Team 1"))
		self.assertEqual(frappe.db.get_value("Report Import Row", {"meeting_log": frappe.db.get_value(MEETING,
			{"company": "Birch School"})}, "owner"), self.gilbert)

	def test_the_it_partner_can_correct_the_team_s_report_as_the_lead_can(self):
		self.booked(self.amina, "hello@kite-pr.example", "Kite School")
		rows = self.report(self.tess)["rows"]
		self.send(rows, self.tess, whatsapp_cleared="Yes")
		rows = self.report(self.gilbert)["rows"]
		self.row(rows, "Kite School")["outcome"] = "No-show"
		self.assertTrue(self.send(rows, self.gilbert)["ok"])
		self.assertEqual(frappe.db.get_value(MEETING, {"company": "Kite School"}, "status"), "No-show")


class TestHistory(PairTestCase):
	def test_moving_people_never_moves_what_they_recorded(self):
		self.booked(self.amina, "hello@kite-pr.example", "Kite School")
		self.lead(company="Elm Academy", email="info@elm-pr.example")
		elm = self.lead_of("info@elm-pr.example")
		self.record(self.amina, lead=elm)
		before = metrics.per_team(FRIDAY, FRIDAY)
		self.assertEqual((before["Team 1"]["meetings_held"], before["Team 1"]["slas_signed"]), (1, 1))

		profile = frappe.get_doc("Staff Profile", self.amina)
		profile.team = "Team 2"
		profile.save(ignore_permissions=True)
		self.pair("Team 1", it_partner=None)  # and the pair changes too
		metrics.clear_cache()

		after = metrics.per_team(FRIDAY, FRIDAY)
		self.assertEqual((after["Team 1"]["meetings_held"], after["Team 1"]["slas_signed"]), (1, 1))
		self.assertEqual(after.get("Team 2", metrics.empty())["meetings_held"], 0)
		race = standings.build(frappe.utils.getdate(FRIDAY), "Day", self.dina)
		lane = next(r for r in race["rows"] if r["team"] == "Team 1")["race"]["meetings_held"]
		self.assertEqual(lane["actual"], 1)
		# what Amina records from now on is Team 2's
		self.booked(self.amina, "info@oak-pr.example", "Oak College")
		self.assertEqual(frappe.db.get_value(MEETING, {"company": "Oak College"}, "team"), "Team 2")
		metrics.clear_cache()
		self.assertEqual(metrics.per_team(FRIDAY, FRIDAY)["Team 2"]["meetings_held"], 1)
