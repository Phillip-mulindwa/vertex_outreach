# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Team portfolio: the buckets (and the responding-days rule), each company counted once under
its owner, who sees which team, activity for a day or a range, the meeting search, the export, and
numbers that change as soon as a report is sent. Made-up companies only."""

import io
from pathlib import Path

import frappe
from frappe.utils import add_days, getdate
from openpyxl import load_workbook

from vertex_outreach.central.owner import advance_status
from vertex_outreach.meetings import time_slots
from vertex_outreach.operations import metrics, portfolio, quick
from vertex_outreach.tests.test_daily_report import FRIDAY, ReportTestCase
from vertex_outreach.tests.test_goals import PORTAL, SLA

CONTACT = "Outreach Contact"
APP = Path(__file__).resolve().parents[1]
DAY = getdate(FRIDAY)  # the tests' today


class PortfolioTestCase(ReportTestCase):
	def company(self, name, team="Team 1", owner_type="Team", **values) -> str:
		lead = self.lead(company=name, email=f"info@{name.lower().replace(' ', '-')}-pf.example")
		frappe.db.set_value(CONTACT, lead, {"owner_type": owner_type, "owner_team": team if owner_type == "Team" else None,
			"owner_since": "2026-11-01", **values})
		return lead

	def win(self, lead, win_type=SLA, day=FRIDAY, team="Team 1"):
		frappe.get_doc({"doctype": "Partner Win", "partner": lead, "win_type": win_type, "win_date": day,
			"credited_to": self.amina, "team": team, "source": "Manual", "review_status": "Approved",
			"name": frappe.generate_hash(length=10)}).db_insert()

	def meeting(self, lead, day=FRIDAY, status="Done", team="Team 1", meeting_type="New", **values):
		doc = frappe.get_doc({"doctype": "Meeting Log", "meeting_date": day, "time_slot": time_slots()[0],
			"lead": lead, "company": frappe.db.get_value(CONTACT, lead, "organization"), "staff": self.amina,
			"team": team, "status": status, "meeting_type": meeting_type, **values})
		doc.name = frappe.generate_hash(length=10)
		doc.db_insert()
		return doc.name

	def buckets(self, owners=("Team 1",)):
		return {c["company"]: c["bucket"] for c in metrics.portfolio_companies(list(owners), DAY)}


class TestBuckets(PortfolioTestCase):
	def test_each_company_is_in_exactly_one_bucket(self):
		both = self.company("Both Signed", sla_status="Signed", portal_status="Account activated")
		self.company("Pending Five", sla_status="Signed")
		pending_five = frappe.db.get_value(CONTACT, {"organization": "Pending Five"})
		self.win(pending_five, day=add_days(DAY, -5))
		pending_two = self.company("Pending Two", company_status="SLA signed")
		self.win(pending_two, day=add_days(DAY, -2))
		self.company("Replied Lately", company_status="Replied", replied_on=add_days(DAY, -10))
		self.company("Quiet One", company_status="No response", replied_on=add_days(DAY, -20))
		self.company("Never Heard", company_status="Contacted")
		self.company("Said No", company_status="Declined")
		got = self.buckets()
		self.assertEqual(got, {
			"Both Signed": "signed_portal", "Pending Five": "signed_pending", "Pending Two": "signed_pending",
			"Replied Lately": "responding", "Quiet One": "not_responding", "Never Heard": "not_responding",
			"Said No": "declined"})
		rows = {c["company"]: c for c in metrics.portfolio_companies(["Team 1"], DAY)}
		# days since signed, and over 3 days highlighted
		self.assertEqual((rows["Pending Five"]["days_since_signed"], rows["Pending Five"]["over_wait"]), (5, True))
		self.assertEqual((rows["Pending Two"]["days_since_signed"], rows["Pending Two"]["over_wait"]), (2, False))
		self.assertEqual(rows["Quiet One"]["last_heard"], add_days(DAY, -20))
		counts = metrics.portfolio(["Team 1"], DAY)["Team 1"]
		self.assertEqual((counts["owned"], counts["signed_portal"], counts["signed_pending"], counts["responding"],
			counts["not_responding"], counts["declined"]), (7, 1, 2, 1, 2, 1))
		self.assertTrue(both)

	def test_the_responding_days_rule_and_its_setting(self):
		self.company("Thirteen Days", replied_on=add_days(DAY, -13))
		self.company("Fourteen Days", replied_on=add_days(DAY, -14))
		inbound = self.company("Wrote To Us")
		frappe.get_doc({"doctype": "Company Event", "lead": inbound, "event_date": add_days(DAY, -3),
			"event_type": "Email", "direction": "Partner to Vertex"}).insert(ignore_permissions=True)
		met = self.company("Met Lately")
		self.meeting(met, day=add_days(DAY, -6))
		no_show = self.company("No Show")
		self.meeting(no_show, day=add_days(DAY, -6), status="No-show")
		booked = self.company("Booked Ahead")
		self.meeting(booked, day=add_days(DAY, 4), status="Upcoming")
		got = self.buckets()
		self.assertEqual(got["Thirteen Days"], "responding")
		self.assertEqual(got["Fourteen Days"], "not_responding")  # 14 days ago is outside the last 14 days
		self.assertEqual(got["Wrote To Us"], "responding")
		self.assertEqual(got["Met Lately"], "responding")
		self.assertEqual(got["No Show"], "not_responding")
		self.assertEqual(got["Booked Ahead"], "responding")
		frappe.db.set_single_value("Outreach Settings", "responding_days", 30)
		frappe.clear_document_cache("Outreach Settings", "Outreach Settings")
		self.assertEqual(metrics.responding_days(), 30)
		self.assertEqual(self.buckets()["Fourteen Days"], "responding")
		self.assertIn("30 days", metrics.card_definitions()["responding"])

	def test_linked_records_count_once_under_the_owner(self):
		main = self.company("Group Main")
		member = self.lead(company="Group Branch", email="branch@group-pf.example")
		frappe.db.set_value(CONTACT, member, {"company_group": main, "owner_type": "Unassigned"})
		self.win(member)  # the SLA was recorded on the linked record
		other = self.company("Ops Owned", owner_type="Operations")
		rows = metrics.portfolio_companies(None, DAY)
		names = [r["company"] for r in rows]
		self.assertEqual(names.count("Group Main"), 1)
		self.assertNotIn("Group Branch", names)
		self.assertEqual(self.buckets()["Group Main"], "signed_pending")
		counts = metrics.portfolio(["Team 1", "Operations"], DAY)
		self.assertEqual((counts["Team 1"]["owned"], counts["Operations"]["owned"], counts["total"]["owned"]), (1, 1, 2))
		self.assertTrue(other)

	def test_plus_today_and_the_message_text(self):
		lead = self.company("Signed Today", sla_status="Signed")
		self.win(lead)
		self.company("Older", company_status="Contacted")
		d = self.as_user(self.dina, portfolio.get_portfolio)
		card = d["cards"]["Team 1"]
		self.assertEqual((card["signed_pending"], card["today"]["signed_pending"]), (1, 1))
		self.assertTrue(d["updated"])
		label = d["labels"]["Team 1"]
		self.assertEqual(d["messages"]["Team 1"], "\n".join([label, "Total reviewed: 2",
			"Signed SLA + portal created: 0", "Signed SLA, portal pending: 1", "Responding, no signed SLA: 0",
			"Not responding: 1"]))
		self.assertEqual(set(d["definitions"]), {"owned", *metrics.BUCKETS})


class TestWhoSeesWhat(PortfolioTestCase):
	def test_managers_see_every_team_operations_and_the_total(self):
		self.company("One")
		self.company("Two", team="Team 2")
		self.company("Ops", owner_type="Operations")
		d = self.as_user(self.dina, portfolio.get_portfolio)
		self.assertTrue({"Team 1", "Team 2", "Operations", "total"} <= set(d["owners"]))
		self.assertEqual(d["cards"]["total"]["owned"], 3)
		rows = self.as_user(self.dina, portfolio.portfolio_list, "owned", owner="total")["rows"]
		self.assertEqual(sorted(r["company"] for r in rows), ["One", "Ops", "Two"])

	def test_a_team_lead_and_their_it_partner_see_only_their_own_team(self):
		self.company("Mine")
		self.company("Theirs", team="Team 2")
		frappe.db.set_value("Team", "Team 1", "it_partner", self.brian)
		frappe.get_doc({"doctype": "Has Role", "parenttype": "User", "parentfield": "roles", "parent": self.brian,
			"role": "Team Lead"}).insert(ignore_permissions=True)
		frappe.clear_cache(user=self.brian)
		for user in (self.tess, self.brian):
			d = self.as_user(user, portfolio.get_portfolio)
			self.assertEqual(d["owners"], ["Team 1"])
			self.assertNotIn("Team 2", d["cards"])
			self.assertEqual([r["company"] for r in self.as_user(user, portfolio.portfolio_list, "owned")["rows"]], ["Mine"])
			for fn, args in ((portfolio.portfolio_list, ("owned",)), (portfolio.activity_list, ("meetings_held",))):
				with self.assertRaises(frappe.PermissionError):
					self.as_user(user, fn, *args, owner="Team 2")
			with self.assertRaises(frappe.PermissionError):
				self.as_user(user, portfolio.search_meetings, team="Team 2")
			mine = self.as_user(user, portfolio.my_portfolio)
			self.assertEqual((mine["owner"], mine["card"]["owned"]), ("Team 1", 1))
		self.assertEqual(self.as_user(self.tess, quick.get_home)["portfolio"]["owner"], "Team 1")

	def test_staff_without_team_lead_get_403_and_managers_no_my_work_section(self):
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.amina, portfolio.get_portfolio)
		self.assertIsNone(self.as_user(self.amina, portfolio.my_portfolio))
		self.assertIsNone(self.as_user(self.dina, portfolio.my_portfolio))


class TestActivity(PortfolioTestCase):
	def test_a_day_or_a_range_and_imported_history_only_when_asked(self):
		lead = self.company("Busy School")
		wed = add_days(DAY, -2)
		self.meeting(lead, day=wed)
		self.meeting(lead, day=DAY, meeting_type="Second")
		self.meeting(lead, day=DAY, status="No-show")
		self.meeting(lead, day=DAY, is_imported=1)
		self.win(lead)
		day = self.as_user(self.dina, portfolio.get_activity, FRIDAY, FRIDAY)["activity"]["Team 1"]
		self.assertEqual((day["meetings_held"], day["second"], day["no_shows"], day["slas_signed"]), (1, 1, 1, 1))
		week = self.as_user(self.dina, portfolio.get_activity, str(wed), FRIDAY)["activity"]["Team 1"]
		self.assertEqual((week["meetings_held"], week["new"]), (2, 1))
		with_imported = self.as_user(self.dina, portfolio.get_activity, FRIDAY, FRIDAY, 1)["activity"]["Team 1"]
		self.assertEqual(with_imported["meetings_held"], 2)
		rows = self.as_user(self.dina, portfolio.activity_list, "meetings_held", owner="Team 1", from_date=str(wed),
			to_date=FRIDAY)["rows"]
		self.assertEqual(len(rows), 2)
		self.assertEqual({r["company"] for r in rows}, {"Busy School"})

	def test_assigned_and_statuses_moved_forward(self):
		lead = self.company("Moving School", company_status="Contacted")
		advance_status(lead, "Replied")
		frappe.get_doc({"doctype": "Company Event", "lead": lead, "event_date": DAY, "event_type": "Assigned from the pool",
			"team": "Team 1"}).insert(ignore_permissions=True)
		event_day = frappe.db.get_value("Company Event", {"lead": lead, "event_type": "Status changed"}, "event_date")
		days = sorted([getdate(event_day), DAY])
		got = self.as_user(self.dina, portfolio.get_activity, str(days[0]), str(days[1]))
		self.assertEqual((got["activity"]["Team 1"]["assigned"], got["activity"]["Team 1"]["status_forward"]), (1, 1))

	def test_meeting_search_shows_who_booked_who_held_the_time_and_the_outcome(self):
		lead = self.company("Search School")
		self.meeting(lead, booked_by=self.brian, held_by_va="Amina & Brian", meeting_time_uk="14:30:00")
		self.meeting(lead, status="No-show")
		r = self.as_user(self.dina, portfolio.search_meetings, FRIDAY, FRIDAY, outcome="Done", company="search")
		self.assertEqual(len(r["rows"]), 1)
		m = r["rows"][0]
		self.assertEqual((m["company"], m["time"], m["booked_by"], m["held_by"], m["outcome"]),
			("Search School", "14:30", "Brian Mutua", "Amina & Brian", "Done"))
		self.assertEqual(len(self.as_user(self.tess, portfolio.search_meetings, FRIDAY, FRIDAY)["rows"]), 2)


class TestExportAndLive(PortfolioTestCase):
	def test_every_list_exports_to_excel(self):
		lead = self.company("Export School", sla_status="Signed")
		self.win(lead, day=add_days(DAY, -4))
		self.meeting(lead)
		for kind, args in (("portfolio", {"owner": "Team 1", "bucket": "signed_pending"}),
			("activity", {"owner": "Team 1", "metric": "meetings_held", "from_date": FRIDAY, "to_date": FRIDAY}),
			("meetings", {"from_date": FRIDAY, "to_date": FRIDAY})):
			frappe.local.response = frappe._dict()
			self.as_user(self.tess, portfolio.export_xlsx, kind, **args)
			self.assertTrue(frappe.response["filename"].endswith(".xlsx"))
			sheet = load_workbook(io.BytesIO(frappe.response["filecontent"])).active
			values = [[c.value for c in row] for row in sheet.iter_rows()]
			self.assertEqual(len(values), 2, kind)
			self.assertIn("Export School", values[1])
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, portfolio.export_xlsx, "portfolio", owner="Team 2", bucket="owned")

	def test_a_sent_report_shows_on_the_portfolio_straight_away(self):
		self.booked(self.amina, "hello@kite-dr.example", "Kite School")
		kite = self.lead_of("hello@kite-dr.example")
		frappe.db.set_value(CONTACT, kite, {"owner_type": "Team", "owner_team": "Team 1"})
		before = self.as_user(self.tess, portfolio.get_portfolio)["cards"]["Team 1"]
		self.assertEqual(before["signed_portal"], 0)
		rows = self.report()["rows"]
		self.send(rows, win_rows=[self.win_row(kite, sla=True, portal=True, staff=self.amina)])
		after = self.as_user(self.tess, portfolio.get_portfolio)["cards"]["Team 1"]
		self.assertEqual((after["signed_portal"], after["today"]["signed_portal"]), (1, 1))
		activity = self.as_user(self.tess, portfolio.get_activity)["activity"]["Team 1"]
		self.assertEqual((activity["meetings_held"], activity["slas_signed"], activity["portal_given"]), (1, 1, 1))
		mine = self.as_user(self.tess, portfolio.my_portfolio)
		self.assertEqual(mine["card"]["today"]["signed_portal"], 1)

	def test_the_to_do_list(self):
		late = self.company("Late Portal", sla_status="Signed")
		self.win(late, day=add_days(DAY, -5))
		chase = self.company("Chase Me", sla_status="Sent", sla_last_sent=add_days(DAY, -9))
		gone = self.company("Gone Missing")
		self.meeting(gone, day=add_days(DAY, -3), status="No-show")
		pooled = self.company("From Pool", owner_basis="Assigned", pool_assigned_on=add_days(DAY, -2))
		todo = {t["company"]: t["kind"] for t in self.as_user(self.tess, portfolio.my_portfolio)["todo"]}
		self.assertEqual(todo["Late Portal"], "portal")
		self.assertEqual(todo["Chase Me"], "chase")
		self.assertEqual(todo["Gone Missing"], "rebook")
		self.assertEqual(todo["From Pool"], "pool")
		self.assertTrue(chase and pooled)

	def test_the_page_is_linked_from_the_rail_and_each_team_row(self):
		ui = (APP / "public" / "js" / "vertex_ui.js").read_text()
		self.assertIn('key: "vertex-portfolio"', ui)
		dash = (APP / "vertex_outreach" / "page" / "ops_dashboard" / "ops_dashboard.js").read_text()
		self.assertIn("/app/vertex-portfolio?team=", dash)
		page = (APP / "vertex_outreach" / "page" / "vertex_portfolio" / "vertex_portfolio.js").read_text()
		for text in ("Copy as message", "Export to Excel", "Include imported history", "Updated {0}"):
			self.assertIn(text, page)
		self.assertTrue(frappe.db.exists("Page", "vertex-portfolio"))
