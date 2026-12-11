# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Check before sending (G1, P6): the daily report's rows sorted into new companies, moves forward, blocked
downgrades, other owners' companies, duplicates and unmatched rows, with nothing written."""

import json

import frappe

from vertex_outreach.operations import daily_report as DR
from vertex_outreach.tests.test_daily_report import FRIDAY, MEETING, WIN, ReportTestCase

CONTACT = "Outreach Contact"


class TestReportPreview(ReportTestCase):
	def preview(self, rows, win_rows=None):
		return self.as_user(self.tess, DR.preview_report, json.dumps(rows),
			win_rows=json.dumps(win_rows) if win_rows is not None else None)

	def companies(self, p, group):
		return sorted(i["company"] for i in p["groups"][group])

	def test_each_row_lands_in_its_group_and_nothing_is_written(self):
		self.booked(self.amina, "hello@kite-pv.example", "Kite School")
		kite = self.lead_of("hello@kite-pv.example")
		frappe.db.set_value(CONTACT, kite, {"owner_type": "Team", "owner_team": "Team 1", "lifecycle_stage": "Contacted"})
		self.booked(self.chloe, "info@oak-pv.example", "Oak College")  # Team 2's company, reported by Team 1
		oak = self.lead_of("info@oak-pv.example")
		frappe.db.set_value(CONTACT, oak, {"owner_type": "Team", "owner_team": "Team 2"})
		rows = self.report()["rows"]
		rows.append(DR.lead_row(oak, "Team 1", FRIDAY, self.amina))
		rows.append(DR.new_row("Fresh Co", "", "hi@fresh-pv.example", None, "Team 1", FRIDAY, self.amina))
		rows.append(dict(rows[0]))  # Kite twice
		before = (frappe.db.count(MEETING), frappe.db.count(WIN), frappe.db.count(CONTACT))
		p = self.preview(rows)
		self.assertEqual(before, (frappe.db.count(MEETING), frappe.db.count(WIN), frappe.db.count(CONTACT)))
		self.assertIn("Kite School", self.companies(p, DR.FORWARD))
		self.assertEqual(self.companies(p, DR.NEW_COMPANY), ["Fresh Co"])
		self.assertIn("Oak College", self.companies(p, DR.OTHER_OWNER))
		self.assertIn("Kite School", self.companies(p, DR.TWICE))
		self.assertGreaterEqual(p["needs_look"], 2)

	def test_a_new_company_already_in_the_system_offers_to_use_it(self):
		sun = self.lead(company="Sunrise Academy", email="info@sunrise-pv.example")
		row = DR.new_row("Sunrise", "", "info@sunrise-pv.example", None, "Team 1", FRIDAY, self.amina)
		item = self.preview([row])["groups"][DR.TWICE][0]
		self.assertEqual((item["fix"], item["use"]), ("use", sun))

	def test_a_no_show_on_a_met_company_is_a_blocked_downgrade(self):
		self.booked(self.amina, "hello@elm-pv.example", "Elm Academy", status="No-show")
		elm = self.lead_of("hello@elm-pv.example")
		frappe.db.set_value(CONTACT, elm, {"owner_type": "Team", "owner_team": "Team 1", "lifecycle_stage": "SLA sent"})
		p = self.preview(self.report()["rows"])
		self.assertEqual(self.companies(p, DR.BLOCKED), ["Elm Academy"])

	def test_an_sla_already_counted_is_flagged_not_counted_again(self):
		sun = self.lead(company="Sunrise Academy", email="info@sunrise-pv.example", owner_type="Team",
			owner_team="Team 1")
		self.record(self.tess, company="Sunrise Academy", lead=sun)
		row = self.win_row(sun, sla=True)
		p = self.preview([], win_rows=[row])
		self.assertIn("already counted", p["groups"][DR.TWICE][0]["reason"])

	def test_sending_still_works_after_the_shared_checks(self):
		self.booked(self.amina, "hello@kite-pv.example", "Kite School")
		d = self.report()
		out = self.send(d["rows"])
		self.assertTrue(out["ok"], out)


class TestReportsVsSystem(ReportTestCase):
	def rvs(self):
		from vertex_outreach.operations import metrics

		return metrics.reports_vs_system(days=3, today=FRIDAY)

	def test_a_sent_report_matches_until_the_records_differ(self):
		self.booked(self.amina, "hello@kite-rv.example", "Kite School")
		d = self.report()
		d["rows"][0]["wa_group"] = True
		self.send(d["rows"], whatsapp_cleared="Yes")
		self.assertEqual(self.rvs()["differences"], 0, self.rvs())
		meeting = frappe.db.get_value(MEETING, {"email": "hello@kite-rv.example"}, "name")
		frappe.db.set_value(MEETING, meeting, "whatsapp_group_created", 0)
		out = self.rvs()
		row = next(x for t in out["teams"] for x in t["rows"] if x["metric"] == "whatsapp")
		self.assertEqual((row["reported"], row["recorded"]), (1, 0))
		self.assertEqual([c["company"] for c in row["extra"]], ["Kite School"])

	def test_a_reported_sla_already_counted_says_why(self):
		sun = self.lead(company="Sunrise Academy", email="info@sunrise-rv.example", owner_type="Team",
			owner_team="Team 1")
		# signed in November, from the partner data export (as on live)
		old = frappe.get_doc({"doctype": WIN, "partner": sun, "company": "Sunrise Academy", "win_type": "SLA signed",
			"win_date": "2026-11-10", "team": "Team 1", "is_imported": 1, "source": "Import"})
		old.flags.ignore_permissions = True
		old.insert()
		self.send([], win_rows=[self.win_row(sun, sla=True)], whatsapp_cleared="Yes")
		row = next(x for t in self.rvs()["teams"] for x in t["rows"] if x["metric"] == "sla")
		self.assertEqual((row["reported"], row["recorded"]), (1, 0))
		self.assertIn("Already counted on 10 Nov", row["extra"][0]["why"])
