# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import io
import json
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, today

from vertex_outreach import access, meeting_sheet, meetings
from vertex_outreach.contacts import CONTACT, CONTACTED
from vertex_outreach.meeting_sheet import (
	AWAITING_ANSWER,
	EXPORT_HEADERS,
	FOLLOW_UPS_DUE,
	SHEET_COLUMNS,
	export_rows,
	load_day,
	load_follow_ups,
	save_rows,
)
from vertex_outreach.meetings import IN_DISCUSSION, MEETING_LOG
from vertex_outreach.tests.test_access import make_user

DAY = "2026-11-02"
SLOT = "09:00 - 09:30"
CHECKER = "checker.sheet@vertex-vo.example"
LOGGER = "boss.sheet@vertex-vo.example"
KE = "+254712123456"


class SheetTestCase(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		meetings.seed_options()
		make_user(CHECKER, "Outreach User")
		make_user(LOGGER, "Meeting Logger")
		frappe.set_user(LOGGER)

	def meeting(self, **values):
		return frappe.get_doc(
			{"doctype": MEETING_LOG, "meeting_date": DAY, "time_slot": SLOT, **values}
		).insert(ignore_permissions=True)


class TestSaveRows(SheetTestCase):
	def test_new_row_creates_a_meeting_and_its_lead(self):
		[result] = save_rows(
			[
				{
					"key": "new-1",
					"meeting_date": DAY,
					"time_slot": SLOT,
					"company_name": "Sheet Co",
					"email": '"Sheet Co" <Hello@Sheet-ML.example>',
				}
			]
		)
		self.assertEqual((result["key"], result["ok"]), ("new-1", True))
		row = result["row"]
		self.assertTrue(row["name"].startswith("ML-"))
		self.assertEqual(
			(row["email"], row["status"], row["answered"]), ("hello@sheet-ml.example", "Done", "Pending")
		)
		lead = frappe.get_doc(CONTACT, row["lead"])
		self.assertEqual(
			(lead.email, lead.source, lead.uploaded_by), ("hello@sheet-ml.example", "Meeting Log", LOGGER)
		)
		self.assertEqual(row["lead_status"], IN_DISCUSSION)

	def test_row_links_an_existing_lead_by_whatsapp(self):
		lead = frappe.get_doc({"doctype": CONTACT, "status": CONTACTED, "whatsapp": KE}).insert(
			ignore_permissions=True
		)
		[result] = save_rows(
			json.dumps(
				[{"key": "k", "meeting_date": DAY, "time_slot": SLOT, "contact_details": "+254 712 123456"}]
			)
		)
		self.assertEqual((result["row"]["lead"], result["row"]["contact_details"]), (lead.name, KE))

	def test_update_changes_only_the_fields_sent(self):
		meeting = self.meeting(email="u@sheet-ml.example", note="first", contact_person="Ann")
		[result] = save_rows(
			[{"key": meeting.name, "name": meeting.name, "note": "second", "follow_up_sent": 1}]
		)
		self.assertTrue(result["ok"], result)
		meeting.reload()
		self.assertEqual((meeting.note, meeting.contact_person, meeting.follow_up_sent), ("second", "Ann", 1))
		self.assertTrue(meeting.follow_up_sent_on)

	def test_each_row_gets_its_own_error(self):
		results = save_rows(
			[
				{"key": "a", "meeting_date": DAY, "time_slot": SLOT, "email": "a@sheet-ml.example"},
				{
					"key": "b",
					"meeting_date": DAY,
					"time_slot": "18:00 - 18:30",
					"email": "b@sheet-ml.example",
				},
				{"key": "c", "meeting_date": DAY, "time_slot": SLOT, "contact_details": "2.55715E+11"},
				{"key": "d", "meeting_date": DAY, "time_slot": SLOT, "company_name": "No contact"},
				{"key": "e", "meeting_date": DAY, "time_slot": SLOT, "email": "e@sheet-ml.example"},
			]
		)
		self.assertEqual([r["ok"] for r in results], [True, False, False, False, True])
		self.assertIn("Outreach Settings", results[1]["error"])
		self.assertIn("scientific notation", results[2]["error"])
		self.assertIn("Enter an email", results[3]["error"])
		self.assertNotIn("<", results[1]["error"])
		# a failed row leaves nothing behind, not even a lead
		self.assertFalse(frappe.db.exists(CONTACT, {"email": "b@sheet-ml.example"}))
		self.assertEqual(frappe.db.count(MEETING_LOG, {"meeting_date": DAY}), 2)

	def test_too_many_rows_at_once(self):
		with self.assertRaises(frappe.ValidationError):
			save_rows([{"key": str(i)} for i in range(meeting_sheet.MAX_ROWS_PER_SAVE + 1)])


class TestLoading(SheetTestCase):
	def test_day_has_every_slot_including_empty_ones(self):
		first = self.meeting(email="one@sheet-ml.example")
		second = self.meeting(email="two@sheet-ml.example")
		self.meeting(email="other-day@sheet-ml.example", meeting_date=add_days(DAY, 1))

		day = load_day(DAY)
		self.assertEqual(day["date"], DAY)
		self.assertEqual([s["time_slot"] for s in day["slots"]], meetings.options()["time_slot"])
		by_slot = {s["time_slot"]: [m.name for m in s["meetings"]] for s in day["slots"]}
		self.assertEqual(by_slot[SLOT], [first.name, second.name])
		self.assertEqual(sum(len(v) for v in by_slot.values()), 2)
		self.assertEqual(by_slot["07:00 - 07:30"], [])
		[slot] = [s for s in day["slots"] if s["time_slot"] == SLOT]
		self.assertEqual(slot["meetings"][0].lead_status, IN_DISCUSSION)

	def test_a_slot_removed_from_settings_still_shows(self):
		# saved before the slot was removed: set it directly, as validation now refuses it
		frappe.db.set_value(
			MEETING_LOG, self.meeting(email="old@sheet-ml.example").name, "time_slot", "16:00 - 16:30"
		)
		slots = [s["time_slot"] for s in load_day(DAY)["slots"]]
		self.assertEqual(slots[-1], "16:00 - 16:30")

	def test_follow_up_tabs(self):
		later = self.meeting(email="later@sheet-ml.example", follow_up_date=add_days(today(), 5))
		oldest = self.meeting(email="oldest@sheet-ml.example", follow_up_date=add_days(today(), -5))
		undated = self.meeting(email="undated@sheet-ml.example")
		self.meeting(email="noshow@sheet-ml.example", status="No-show")
		awaiting = self.meeting(email="sent@sheet-ml.example", follow_up_sent=1)
		self.meeting(email="answered@sheet-ml.example", follow_up_sent=1, answered="No")

		due = [r.name for r in load_follow_ups(FOLLOW_UPS_DUE) if r.email.endswith("@sheet-ml.example")]
		self.assertEqual(due, [oldest.name, later.name, undated.name])
		waiting = [r for r in load_follow_ups(AWAITING_ANSWER) if r.email.endswith("@sheet-ml.example")]
		self.assertEqual([r.name for r in waiting], [awaiting.name])
		self.assertEqual(str(waiting[0].meeting_date), DAY)
		with self.assertRaises(frappe.ValidationError):
			load_follow_ups("everything")


class TestExport(SheetTestCase):
	def test_export_is_in_the_spreadsheet_column_order(self):
		self.meeting(
			email="x@sheet-ml.example",
			company_name="Export Co",
			country="Kenya",
			follow_up_date="2026-11-09",
			follow_up_sent=1,
			outcome="Interested",
			contacted_via="admin",
			from_email="marketing",
		)
		rows = export_rows(DAY)
		self.assertEqual(
			rows[0],
			[
				"Date",
				"Time",
				"Country",
				"Company Name",
				"Email",
				"Contact Person",
				"Contacted via",
				"Contact Details",
				"Note",
				"Status",
				"Follow Up",
				"Follow-up sent",
				"Answered",
				"Status",
				"From email",
			],
		)
		self.assertEqual(len(rows), 1 + len(meetings.options()["time_slot"]))
		[row] = [r for r in rows if r[3] == "Export Co"]
		self.assertEqual(
			row,
			[
				"2-Nov-26",
				SLOT,
				"Kenya",
				"Export Co",
				"x@sheet-ml.example",
				"",
				"admin",
				"",
				"",
				"Done",
				"9-Nov-26",
				"Yes",
				"Pending",
				"Interested",
				"marketing",
			],
		)
		# empty slots are rows with just the date and time, which the importer skips
		self.assertEqual(rows[1][1:], ["07:00 - 07:30"] + [""] * 13)

	def test_export_reads_back_with_the_importer_header(self):
		self.assertEqual(
			meetings.find_header([EXPORT_HEADERS])[1]["outcome"], EXPORT_HEADERS.index("Status", 10)
		)

	def test_export_day_returns_an_xlsx(self):
		from openpyxl import load_workbook

		with patch.object(frappe.local, "response", frappe._dict()):
			meeting_sheet.export_day(DAY)
			self.assertEqual(frappe.local.response.type, "binary")
			self.assertEqual(frappe.local.response.filename, f"meetings-{DAY}.xlsx")
			sheet = load_workbook(io.BytesIO(frappe.local.response.filecontent)).active
		self.assertEqual([c.value for c in sheet[1]], EXPORT_HEADERS)


class TestSheetAccess(SheetTestCase):
	def test_checkers_are_denied(self):
		frappe.set_user(CHECKER)
		calls = [
			(meeting_sheet.get_setup, ()),
			(meeting_sheet.load_day, (DAY,)),
			(meeting_sheet.load_follow_ups, (FOLLOW_UPS_DUE,)),
			(meeting_sheet.save_rows, ([{"key": "x", "meeting_date": DAY, "time_slot": SLOT}],)),
			(meeting_sheet.export_day, (DAY,)),
			(meetings.find_lead, ("x@sheet-ml.example",)),
		]
		for method, args in calls:
			with self.subTest(method=method.__name__), self.assertRaises(frappe.PermissionError):
				method(*args)
		self.assertEqual(frappe.PermissionError.http_status_code, 403)
		self.assertFalse(frappe.get_doc("Page", "meeting-sheet").is_permitted())
		frappe.clear_messages()

	def test_loggers_and_managers_get_the_page(self):
		self.assertTrue(frappe.get_doc("Page", "meeting-sheet").is_permitted())
		self.assertEqual(get_setup_columns(), [f for f, _label in SHEET_COLUMNS])

	def test_meeting_loggers_land_on_the_sheet(self):
		make_user("boss.manager.sheet@vertex-vo.example", "Meeting Logger", "Outreach Manager")
		for user, home_page in (
			(LOGGER, access.MEETING_SHEET_ROUTE),
			(CHECKER, access.CHECK_LEADS_ROUTE),
			("boss.manager.sheet@vertex-vo.example", "/app"),
		):
			frappe.set_user(user)
			with (
				patch.object(frappe, "request", SimpleNamespace(path="/api/method/login")),
				patch.object(frappe.local, "response", frappe._dict(message="Logged In", home_page="/app")),
			):
				access.set_login_home_page()
				self.assertEqual(frappe.local.response["home_page"], home_page, user)

		frappe.set_user(LOGGER)
		bootinfo = {"user": {}, "page_info": {}}
		access.trim_checker_boot(bootinfo)
		self.assertEqual(bootinfo["outreach_home"], access.MEETING_SHEET_PAGE)


def get_setup_columns():
	return [f for f, _label in meeting_sheet.get_setup()["columns"]]


class TestSheetPageScript(SheetTestCase):
	"""Runs tests/js/meeting_sheet.test.js on the day the server loads, from this site's settings."""

	def test_page_renders_columns_and_slots_from_settings(self):
		node = shutil.which("node")
		if not node:
			self.skipTest("node is not installed")
		self.meeting(email="node@sheet-ml.example", company_name="Node Co")
		day = frappe.as_json(load_day(DAY))
		script = frappe.get_app_path("vertex_outreach", "tests", "js", "meeting_sheet.test.js")
		run = subprocess.run([node, script], input=day, capture_output=True, text=True, timeout=60)
		self.assertEqual(run.returncode, 0, run.stderr)

		rendered = json.loads(run.stdout)
		self.assertEqual(rendered["columns"], [f for f, _label in SHEET_COLUMNS])
		self.assertEqual(rendered["labels"], [label for _f, label in SHEET_COLUMNS])
		self.assertEqual(rendered["slots"], meetings.options()["time_slot"])
		self.assertEqual(rendered["rows"], len(meetings.options()["time_slot"]))
