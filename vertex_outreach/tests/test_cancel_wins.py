# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Cancelling wins outside reports (Partner wins page): managers only, with a reason; the win stops
counting at once and stays as Cancelled with who, when and why; cancelling an SLA offers to cancel
the portal win after it; leads see "Cancelled by Operations" and can ask Operations to correct a
win past its undo window."""

from datetime import timedelta

import frappe

from vertex_outreach.operations import dashboard, manage, metrics, quick, wins
from vertex_outreach.tests.test_daily_report import FRIDAY, ReportTestCase

SLA, PORTAL = wins.SLA_SIGNED, wins.PORTAL_GIVEN
WIN = wins.PARTNER_WIN


class CancelTestCase(ReportTestCase):
	def setUp(self):
		super().setUp()
		self.set_today(FRIDAY)
		self.kite = self.lead(company="Kite School", email="hello@kite-cw.example")
		self.sla = self.record(self.amina, lead=self.kite)["name"]
		metrics.clear_cache()

	def slas(self):
		metrics.clear_cache()
		return metrics.per_team(FRIDAY, FRIDAY).get("Team 1", metrics.empty())["slas_signed"]

	def cancel(self, name, reason="Signed by mistake", user=None, **kwargs):
		return self.as_user(user or self.dina, wins.cancel_win, name, reason, **kwargs)


class TestCancelling(CancelTestCase):
	def test_a_manager_cancels_with_a_reason_and_it_stops_counting(self):
		self.assertEqual(self.slas(), 1)
		r = self.cancel(self.sla)
		self.assertIn("It no longer counts", r["message"])
		self.assertEqual(self.slas(), 0)
		win = frappe.get_doc(WIN, self.sla)  # never deleted
		self.assertEqual((win.review_status, win.cancelled_by, win.cancel_reason), ("Cancelled", self.dina,
			"Signed by mistake"))
		self.assertTrue(win.cancelled_on)
		self.assertFalse(win.dedupe_key)
		self.assertTrue(frappe.db.exists("Version", {"ref_doctype": WIN, "docname": self.sla}))

	def test_it_stays_listed_as_cancelled_with_who_when_and_why(self):
		self.cancel(self.sla)
		data = self.as_user(self.dina, manage.get_wins, status="cancelled")
		row = data["wins"][0]
		self.assertEqual((row["id"], row["status"], row["counted"]), (self.sla, "Cancelled", False))
		self.assertEqual((row["cancelled"]["by"], row["cancelled"]["reason"]), ("Dina Director", "Signed by mistake"))
		self.assertFalse(self.as_user(self.dina, manage.get_wins, status="counted")["wins"])

	def test_only_managers_and_only_with_a_reason(self):
		for user in (self.tess, self.amina):
			with self.assertRaises(frappe.PermissionError):
				self.cancel(self.sla, user=user)
			frappe.clear_messages()
		with self.assertRaises(frappe.ValidationError):
			self.cancel(self.sla, reason="  ")
		frappe.clear_messages()
		self.assertEqual(self.slas(), 1)

	def test_any_date_and_any_entry_path(self):
		old = self.lead(company="Old School", email="info@old-cw.example")
		win = frappe.get_doc({"doctype": WIN, "partner": old, "company": "Old School", "win_type": SLA,
			"win_date": "2026-10-01", "credited_to": self.brian, "source": "Import"}).insert(ignore_permissions=True)
		self.cancel(win.name)
		self.assertEqual(frappe.db.get_value(WIN, win.name, "review_status"), "Cancelled")
		with self.assertRaises(frappe.ValidationError):  # cancelled already
			self.cancel(win.name)
		frappe.clear_messages()

	def test_a_new_win_can_be_counted_once_the_old_one_is_cancelled(self):
		self.cancel(self.sla)
		again = self.record(self.brian, lead=self.kite)
		self.assertEqual(again["status"], wins.COUNTED)
		self.assertEqual(self.slas(), 1)


class TestPortalAfterSla(CancelTestCase):
	def setUp(self):
		super().setUp()
		self.portal = self.record(self.amina, PORTAL, lead=self.kite)["name"]

	def test_cancelling_the_sla_warns_about_the_portal_win(self):
		info = self.as_user(self.dina, wins.cancel_info, self.sla)
		self.assertEqual([p["id"] for p in info["portal"]], [self.portal])
		self.assertFalse(self.as_user(self.dina, wins.cancel_info, self.portal)["portal"])

	def test_the_portal_win_can_be_cancelled_too(self):
		r = self.cancel(self.sla, also_portal=1)
		self.assertEqual(set(r["names"]), {self.sla, self.portal})
		metrics.clear_cache()
		day = metrics.per_team(FRIDAY, FRIDAY).get("Team 1", metrics.empty())
		self.assertEqual((day["slas_signed"], day["portal_given"]), (0, 0))
		self.assertEqual(frappe.db.get_value(WIN, self.portal, "cancel_reason"), "Signed by mistake")
		self.assertEqual(frappe.db.get_value("Outreach Contact", self.kite, "partner_stage"), "Meeting held")

	def test_or_left_counting(self):
		self.cancel(self.sla, also_portal=0)
		metrics.clear_cache()
		self.assertEqual(metrics.per_team(FRIDAY, FRIDAY)["Team 1"]["portal_given"], 1)


class TestLeadsSeeIt(CancelTestCase):
	def now_day(self):
		return wins.london_date(frappe.utils.now_datetime())

	def test_cancelled_by_operations_on_recently_added(self):
		self.set_today(self.now_day())
		self.cancel(self.sla)
		entry = next(e for e in self.as_user(self.amina, quick.recently_added, self.amina, self.now_day()) if e["id"] == self.sla)
		self.assertEqual(entry["note"], "Cancelled by Operations")
		self.assertFalse(entry["undo"] or entry["ask"])

	def test_ask_operations_about_a_win_past_its_undo_window(self):
		self.set_today(self.now_day())
		frappe.db.set_value(WIN, self.sla, "creation", frappe.utils.now_datetime() - timedelta(days=1),
			update_modified=False)
		entry = next(e for e in self.as_user(self.amina, quick.recently_added, self.amina, self.now_day()) if e["id"] == self.sla)
		self.assertTrue(entry["ask"] and not entry["undo"])
		r = self.as_user(self.amina, wins.ask_to_correct_win, self.sla, "It was Elm, not Kite")
		self.assertIn("Sent to Operations", r["message"])
		entry = next(e for e in self.as_user(self.amina, quick.recently_added, self.amina, self.now_day()) if e["id"] == self.sla)
		self.assertEqual((entry["ask"], entry["note"]), (False, "Asked Operations to correct it"))
		requests = self.as_user(self.dina, dashboard.get_dashboard, date=str(self.now_day()))["attention"][
			"correction_requests"]
		request = next(q for q in requests if q["win"] == self.sla)
		self.assertEqual((request["win_text"], request["request"]), ("Kite School, SLA signed", "It was Elm, not Kite"))
		# cancelling it answers the request
		self.cancel(self.sla, reason="Was Elm")
		self.assertEqual(frappe.db.get_value("Report Correction", request["id"], "status"), "Corrected")

	def test_sending_the_report_again_never_brings_it_back(self):
		self.booked(self.amina, "hello@kite-cw.example", "Kite School")
		self.cancel(self.sla)
		d = self.report()
		self.assertEqual(d["win_rows"], [])  # nothing counted that day any more
		kite = self.win_row(self.lead_of("hello@kite-cw.example"))
		self.assertEqual((kite["sla_locked"], kite["sla_state"]["text"]), (True, "Cancelled by Operations"))
		kite["sla"] = True  # ticked anyway
		self.send(d["rows"], whatsapp_cleared="Yes", win_rows=[kite])
		self.assertEqual(frappe.db.get_value(WIN, self.sla, "review_status"), "Cancelled")
		self.assertEqual(self.slas(), 0)
