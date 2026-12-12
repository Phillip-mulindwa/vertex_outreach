# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import io
from datetime import date, datetime, time
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from openpyxl import Workbook, load_workbook

from vertex_outreach.api import check_leads
from vertex_outreach.contacts import CONTACT, FRESH
from vertex_outreach.operations import dashboard, demo, metrics
from vertex_outreach.operations import normalize as N
from vertex_outreach.operations.distribute import APPROVED, PENDING_REVIEW, REJECTED, SUPERSEDED
from vertex_outreach.operations.importer import (
	DEFAULT_TEMPLATE,
	ImportFailure,
	StaffMatcher,
	accepted_headers,
	find_header,
	map_headers,
	process_import,
)
from vertex_outreach.operations.setup import template_xlsx
from vertex_outreach.vertex_outreach.doctype.partner_win.partner_win import review_claim

FIXTURE = Path(__file__).parent / "fixtures" / "daily_report_fixture.xlsx"
DOMAIN = "vertex-vo.example"
TODAY = "2026-11-27"
HEADER = ["Date", "Staff", "Company", "Email", "WhatsApp", "Meeting type", "Status", "Outcome",
	"SLA signed", "Portal given", "Next action", "Next action date", "Time"]


def xlsx(rows, header=HEADER) -> bytes:
	wb = Workbook()
	ws = wb.active
	ws.append(header)
	for row in rows:
		ws.append(list(row))
	buf = io.BytesIO()
	wb.save(buf)
	return buf.getvalue()


def row(day=23, staff="Amina Okello", company="Sunrise Academy", email="info@sunrise-vo.example",
	whatsapp=None, meeting_type="New", status="Held", outcome="Interested", sla="No", portal="No",
	next_action=None, next_date=None, at="09:00"):
	return (datetime(2026, 11, day), staff, company, email, whatsapp, meeting_type, status, outcome, sla,
		portal, next_action, next_date, at)


# Every staff name the tests write in sheets
STAFF_NAMES = ("Amina Okello", "Brian Mutua", "Chloe Nakato", "Tess Lead", "Dina Director", "Dan Newstaff",
	"Lena Left")
FIXTURE_NUMBERS = ("+254712000001", "+255754123456")


def start_from_a_clean_slate():
	"""Make the tests independent of what the site holds (the Operations demo, real imports...).

	Inside the test's transaction, which is rolled back afterwards: removes operations records,
	meetings credited to anyone, the leads and signed partners the tests' emails and numbers would
	match, and disables other users who share the tests' staff names. Only DML, so nothing commits."""
	sql = frappe.db.sql
	for table in ("Report Import Row", "Report Import", "Partner Win", "Staff Profile", "Vertex Goal"):
		sql(f"delete from `tab{table}`")
	sql("delete from `tabStaff Alias` where parenttype = 'Staff Profile'")
	numbers = {"numbers": FIXTURE_NUMBERS}
	leads = sql(
		"""select name from `tabOutreach Contact`
		where email like '%%-vo.example' or whatsapp in %(numbers)s""",
		numbers,
		pluck=True,
	)
	if leads:
		sql("delete from `tabToDo` where reference_type = 'Outreach Contact' and reference_name in %(l)s",
			{"l": leads})
		sql("delete from `tabMeeting Log` where lead in %(l)s", {"l": leads})
		sql("delete from `tabOutreach Contact` where name in %(l)s", {"l": leads})
	sql("delete from `tabSigned Partner` where email like '%%-vo.example' or whatsapp in %(numbers)s", numbers)
	sql("delete from `tabMeeting Log` where ifnull(staff, '') != '' or ifnull(import_row_key, '') != ''")
	sql("update `tabUser` set enabled = 0 where full_name in %(names)s", {"names": STAFF_NAMES})


TEST_TEAM_NAMES = {"Team 1": "Tess's team", "Team 2": "Chloe's team"}


class OperationsTestCase(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		start_from_a_clean_slate()
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		self.today = patch("vertex_outreach.operations.importer.today", return_value=TODAY)
		self.today.start()
		self.addCleanup(self.today.stop)
		metrics.clear_cache()
		self.users = demo.setup_staff(DOMAIN)
		self.amina, self.brian, self.chloe = (self.users[k] for k in ("amina.okello", "brian.mutua", "chloe.nakato"))
		# teams show Team.display_name only, never a person's name (DECISIONS: team names); as on live
		for team, name in TEST_TEAM_NAMES.items():
			if frappe.db.exists("Team", team):
				frappe.db.set_value("Team", team, "display_name", name)

	def upload(self, content: bytes, filename="report.xlsx", user=None):
		"""Upload as `user` (Amina by default) and run the job as the worker would."""
		frappe.set_user(user or self.amina)
		file_doc = frappe.get_doc(
			{"doctype": "File", "file_name": filename, "is_private": 1, "content": content}
		).insert(ignore_permissions=True)
		doc = frappe.get_doc({"doctype": "Report Import", "template": DEFAULT_TEMPLATE, "file": file_doc.file_url})
		with patch("vertex_outreach.operations.importer.enqueue") as enqueue:
			doc.insert()
			enqueue.assert_called_once_with(doc.name)
		process_import(doc.name)
		frappe.set_user("Administrator")
		return frappe.get_doc("Report Import", doc.name)

	def rows(self, report_import):
		return {
			r.row_number: r
			for r in frappe.get_all(
				"Report Import Row", filters={"report_import": report_import.name}, fields=["*"]
			)
		}


class TestNormalize(FrappeTestCase):
	def test_dates_are_day_first(self):
		for value in ("03/04/2026", "3/4/2026", "03-04-2026", "03.04.2026", "03/04/26", "2026-04-03",
			"3 Apr 2026", "3rd April 2026", "Friday 3 April 2026", "03-Apr-26", "April 3, 2026",
			datetime(2026, 4, 3, 10, 30), date(2026, 4, 3), 46115, "46115"):
			self.assertEqual(N.parse_date(value), date(2026, 4, 3), value)
		self.assertIsNone(N.parse_date(""))
		self.assertIsNone(N.parse_date(None))
		for bad in ("31/02/2026", "tomorrow", "13/13/2026", 12):
			with self.assertRaises(ValueError, msg=bad):
				N.parse_date(bad)

	def test_emails_are_lowercased_and_trimmed(self):
		self.assertEqual(N.parse_email("  Info@Sunrise-VO.example "), ("info@sunrise-vo.example", None))
		self.assertEqual(N.parse_email(""), (None, None))
		email, problem = N.parse_email("not an email")
		self.assertIsNone(email)
		self.assertIn("not a valid email", problem)

	def test_phones_become_e164(self):
		self.assertEqual(N.parse_phone("+254 712 000 001"), ("+254712000001", None))
		self.assertEqual(N.parse_phone("254712000001"), ("+254712000001", None))  # Excel lost the +
		self.assertEqual(N.parse_phone(254712000001), ("+254712000001", None))
		self.assertEqual(N.parse_phone("00256 772 123 456"), ("+256772123456", None))
		self.assertEqual(N.parse_phone("wa.me/256772123456"), ("+256772123456", None))
		self.assertEqual(N.parse_phone("0712 000 001", "KE"), ("+254712000001", None))
		self.assertIsNone(N.parse_phone("0712 000 001")[0])
		self.assertIn("scientific", N.parse_phone("2.54712E+11")[1])

	def test_booleans(self):
		for value in ("Yes", "yes", "Y", "y", "True", "TRUE", "1", 1, "✓", "✔", "x", True):
			self.assertEqual(N.parse_bool(value), (True, None), value)
		for value in ("No", "n", "False", "0", 0, "", None, "-", False):
			self.assertEqual(N.parse_bool(value), (False, None), value)
		self.assertEqual(N.parse_bool("maybe")[0], False)
		self.assertIn("not Yes or No", N.parse_bool("maybe")[1])

	def test_meeting_type_synonyms(self):
		cases = {
			"New": "New", "new meeting": "New", "First": "New", "1st": "New",
			"Second": "Second", "2nd": "Second", "second meeting": "Second", "2nd Meeting": "Second",
			"Follow-up": "Follow-up", "follow up": "Follow-up", "f/u": "Follow-up", "F/U": "Follow-up",
			"followup": "Follow-up", "Follow Up": "Follow-up",
		}
		for raw, expected in cases.items():
			self.assertEqual(N.parse_meeting_type(raw), expected, raw)
		self.assertIsNone(N.parse_meeting_type("third"))

	def test_statuses(self):
		for raw, expected in {"Held": "Held", "done": "Held", "No-show": "No-show", "no show": "No-show",
			"NOSHOW": "No-show", "Rescheduled": "Rescheduled", "Canceled": "Cancelled",
			"cancelled": "Cancelled"}.items():
			self.assertEqual(N.parse_status(raw), expected, raw)
		self.assertIsNone(N.parse_status("maybe"))

	def test_times(self):
		self.assertEqual(N.parse_time("14:30"), time(14, 30))
		self.assertEqual(N.parse_time("2.30pm"), time(14, 30))
		self.assertEqual(N.parse_time("9am"), time(9, 0))
		self.assertEqual(N.parse_time("10:00 - 10:30"), time(10, 0))
		self.assertEqual(N.parse_time(time(9, 15, 12)), time(9, 15))
		self.assertEqual(N.parse_time(0.5), time(12, 0))
		self.assertIsNone(N.parse_time("lunch"))


class TestHeaders(FrappeTestCase):
	def setUp(self):
		self.accepted = accepted_headers(frappe.get_doc("Import Template", DEFAULT_TEMPLATE))

	def test_reordered_and_renamed_columns_are_matched_by_name(self):
		header = ("  e-MAIL ", "Next Step Date", "STAFF NAME", "meeting type", "Day", "Phone", "status",
			"Unrelated", "SLA")
		columns = map_headers(header, self.accepted)
		self.assertEqual(columns, {"email": 0, "next_action_date": 1, "staff": 2, "meeting_type": 3,
			"date": 4, "whatsapp": 5, "status": 6, "sla_signed": 8})

	def test_target_names_themselves_are_accepted(self):
		columns = map_headers(("meeting_type", "next_action_date", "portal_given"), self.accepted)
		self.assertEqual(columns, {"meeting_type": 0, "next_action_date": 1, "portal_given": 2})

	def test_header_found_below_a_title_row(self):
		rows = [("Daily report - week 48",), (), tuple(HEADER), tuple(row())]
		index, columns = find_header(rows, self.accepted, header_row=1)
		self.assertEqual(index, 2)
		self.assertEqual(columns["staff"], 1)

	def test_missing_required_column_fails_the_file(self):
		with self.assertRaises(ImportFailure) as e:
			find_header([("Date", "Staff", "Email", "Status")], self.accepted, 1)
		self.assertIn("meeting_type", str(e.exception))

	def test_template_xlsx_has_dropdowns_and_a_locked_header(self):
		wb = load_workbook(io.BytesIO(template_xlsx(DEFAULT_TEMPLATE)))
		ws = wb.active
		header = [c.value for c in ws[1]]
		self.assertEqual(header[:12], ["Date", "Staff", "Company", "Email", "WhatsApp", "Meeting type",
			"Status", "Outcome", "SLA signed", "Portal given", "Next action", "Next action date"])
		formulas = {dv.formula1 for dv in ws.data_validations.dataValidation}
		self.assertIn('"New,Second,Follow-up"', formulas)
		self.assertIn('"Held,No-show,Rescheduled,Cancelled"', formulas)
		self.assertTrue(ws.protection.sheet)
		self.assertTrue(ws["A1"].protection.locked)
		self.assertFalse(ws["A2"].protection.locked)
		self.assertEqual(ws.freeze_panes, "A2")


class TestStaffMatching(OperationsTestCase):
	def test_full_name_email_and_alias(self):
		matcher = StaffMatcher()
		self.assertEqual(matcher.match("Brian Mutua"), (self.brian, None))
		self.assertEqual(matcher.match("  brian   MUTUA "), (self.brian, None))
		self.assertEqual(matcher.match("bri"), (self.brian, None))
		self.assertEqual(matcher.match(self.chloe.upper()), (self.chloe, None))
		user, problem = matcher.match("Zed Unknown")
		self.assertIsNone(user)
		self.assertIn("Unknown staff", problem)

	def test_misspelled_name_is_an_error_and_creates_nothing(self):
		users, profiles = frappe.db.count("User"), frappe.db.count("Staff Profile")
		imp = self.upload(xlsx([row(staff="Amina Okelo"), row(staff="Ann Unknown", at="10:00")]))
		rows = self.rows(imp)
		for n in (2, 3):
			self.assertEqual(rows[n].status, "Error")
			self.assertIn("Unknown staff", rows[n].messages)
			self.assertFalse(rows[n].staff)
			self.assertFalse(rows[n].meeting_log)
		self.assertEqual((imp.errors, imp.imported), (2, 0))
		self.assertEqual(frappe.db.count("User"), users)
		self.assertEqual(frappe.db.count("Staff Profile"), profiles)
		self.assertFalse(frappe.db.exists(CONTACT, {"email": "info@sunrise-vo.example"}))

	def test_profile_only_for_an_enabled_user_without_one(self):
		from vertex_outreach.operations.importer import ensure_staff_profile
		from vertex_outreach.tests.test_access import make_user

		new = make_user("dan.newstaff@vertex-vo.example", "Daily Reporter").name
		frappe.db.set_value("User", new, {"first_name": "Dan", "last_name": "Newstaff"})
		self.assertFalse(frappe.db.exists("Staff Profile", new))
		imp = self.upload(xlsx([row(staff="Dan Newstaff")]))
		self.assertEqual(imp.imported, 1)
		profile = frappe.get_doc("Staff Profile", new)
		self.assertEqual((profile.status, profile.team), ("Active", None))

		gone = make_user("left.staff@vertex-vo.example", "Daily Reporter").name
		frappe.db.set_value("User", gone, {"enabled": 0, "first_name": "Lena", "last_name": "Left"})
		imp = self.upload(xlsx([row(staff="Lena Left")]))
		self.assertIn("Unknown staff", self.rows(imp)[2].messages)
		with self.assertRaises(frappe.ValidationError):
			ensure_staff_profile(gone, None)
		with self.assertRaises(frappe.ValidationError):
			ensure_staff_profile("nobody@vertex-vo.example", None)
		self.assertFalse(frappe.db.exists("Staff Profile", gone))
		self.assertFalse(frappe.db.exists("Staff Profile", "nobody@vertex-vo.example"))

	def test_an_alias_names_one_person(self):
		doc = frappe.get_doc("Staff Profile", self.amina)
		doc.append("aliases", {"alias": " BRI "})
		with self.assertRaises(frappe.ValidationError):
			doc.save()


class TestFixtureImport(OperationsTestCase):
	def setUp(self):
		super().setUp()
		self.lakeview = demo.setup_lakeview(self.brian)
		self.imp = self.upload(FIXTURE.read_bytes(), "daily_report_fixture.xlsx")
		self.by_row = self.rows(self.imp)

	def test_counts_and_error_rows(self):
		imp = self.imp
		self.assertEqual(imp.status, "Done with errors")
		self.assertEqual(imp.uploaded_by, self.amina)
		self.assertEqual((imp.rows_total, imp.imported, imp.updated, imp.errors), (20, 18, 0, 2))
		self.assertEqual(len(imp.source_fingerprint), 64)
		self.assertEqual((str(imp.date_from), str(imp.date_to)), ("2026-11-23", "2026-11-26"))
		self.assertEqual(self.by_row[10].status, "Error")
		self.assertIn("Unknown staff 'Zed Unknown'", self.by_row[10].messages)
		self.assertEqual(self.by_row[11].status, "Error")
		self.assertIn("31/02/2026 is not a date", self.by_row[11].messages)
		for n in (10, 11):
			self.assertFalse(self.by_row[n].meeting_log)
		self.assertFalse(frappe.db.exists(CONTACT, {"email": "m@mystery-vo.example"}))

	def test_whatsapp_only_match_and_alias(self):
		lakeview = self.by_row[5]
		self.assertEqual(lakeview.partner, self.lakeview)
		self.assertFalse(lakeview.messages)
		self.assertEqual(lakeview.status, "Imported")  # a Second after the held New of 10 Nov
		meeting = frappe.get_doc("Meeting Log", lakeview.meeting_log)
		self.assertEqual((meeting.lead, meeting.number, meeting.staff), (self.lakeview, "+254712000001", self.brian))
		self.assertEqual(self.by_row[4].staff, self.brian)  # "Bri"
		self.assertEqual(frappe.db.count(CONTACT, {"organization": ["like", "Lakeview%"]}), 1)

	def test_new_companies_become_prospects_with_a_warning(self):
		first = self.by_row[2]
		self.assertEqual(first.status, "Warning")
		self.assertIn("New company: Sunrise Academy", first.messages)
		lead = frappe.get_doc(CONTACT, first.partner)
		self.assertEqual(lead.email, "info@sunrise-vo.example")
		self.assertEqual(lead.partner_stage, "Meeting held")
		self.assertEqual(self.by_row[8].status, "Imported")  # same partner, already known

	def test_meeting_type_history_warnings(self):
		self.assertIn("Looks like a Second or Follow-up meeting", self.by_row[17].messages)
		self.assertIn("Marked Second, but there is no earlier held meeting", self.by_row[18].messages)
		self.assertNotIn("Marked Second", self.by_row[8].messages or "")

	def test_records_and_stage(self):
		meeting = frappe.get_doc("Meeting Log", self.by_row[2].meeting_log)
		self.assertEqual((meeting.status, meeting.meeting_type, meeting.time_slot), ("Done", "New", "09:00 - 09:30"))
		self.assertEqual(meeting.source_import_row, self.by_row[2].name)
		rift = frappe.get_doc(CONTACT, self.by_row[20].partner)
		self.assertEqual(rift.partner_stage, "Portal active")
		self.assertEqual(rift.status, "Signed Partner")  # SLA signed -> outcome Signed

	def test_duplicate_sla_claim_goes_to_review(self):
		chloe_win = frappe.get_doc("Partner Win", self.by_row[6].sla_win)
		amina_claim = frappe.get_doc("Partner Win", self.by_row[13].sla_win)
		self.assertEqual((chloe_win.credited_to, chloe_win.duplicate_of), (self.chloe, None))
		self.assertEqual(amina_claim.credited_to, self.amina)
		self.assertEqual((amina_claim.duplicate_of, amina_claim.review_status), (chloe_win.name, PENDING_REVIEW))
		self.assertIn("already credited to", self.by_row[13].messages)
		self.assertEqual(self.metric("slas_signed", self.amina, 25), 0)
		self.assertEqual(self.metric("slas_signed", self.chloe, 24), 1)
		pending = frappe.get_all("Partner Win", filters={"review_status": PENDING_REVIEW}, pluck="name")
		self.assertEqual(pending, [amina_claim.name])

	def test_review_approve_moves_the_credit(self):
		claim = self.by_row[13].sla_win
		frappe.set_user(self.amina)
		with self.assertRaises(frappe.PermissionError):
			review_claim(claim, APPROVED)
		frappe.set_user(self.users["dina.director"])
		review_claim(claim, APPROVED)
		frappe.set_user("Administrator")
		original = frappe.get_doc("Partner Win", self.by_row[6].sla_win)
		self.assertEqual((original.duplicate_of, original.review_status), (claim, SUPERSEDED))
		self.assertEqual(self.metric("slas_signed", self.amina, 25), 1)
		self.assertEqual(self.metric("slas_signed", self.chloe, 24), 0)

	def test_review_records_who_when_and_why_in_the_history(self):
		claim = self.by_row[13].sla_win
		original = self.by_row[6].sla_win
		frappe.set_user(self.users["dina.director"])
		result = review_claim(claim, APPROVED, reason="  Amina closed it; Chloe only did the intro  ")
		frappe.set_user("Administrator")
		self.assertEqual(result["decided_by"], self.users["dina.director"])
		for name, status in ((claim, APPROVED), (original, SUPERSEDED)):
			doc = frappe.get_doc("Partner Win", name)
			self.assertEqual(doc.review_status, status)
			self.assertEqual(doc.decided_by, self.users["dina.director"])
			self.assertTrue(doc.decided_on)
			self.assertEqual(doc.decision_reason, "Amina closed it; Chloe only did the intro")
			changed = [
				field
				for v in frappe.get_all("Version", filters={"ref_doctype": "Partner Win", "docname": name},
					pluck="data")
				for field, _old, _new in frappe.parse_json(v).get("changed", [])
			]
			for field in ("review_status", "decided_by", "decided_on", "decision_reason"):
				self.assertIn(field, changed, (name, field))
		meta = frappe.get_meta("Partner Win")
		self.assertEqual(meta.get_field("decision_section").depends_on,
			'eval:["Approved", "Rejected", "Superseded"].includes(doc.review_status)')
		self.assertTrue(meta.track_changes)
		with self.assertRaises(frappe.ValidationError):
			review_claim(claim, REJECTED)  # already decided

	def test_reject_without_a_reason(self):
		claim = self.by_row[13].sla_win
		review_claim(claim, REJECTED)
		doc = frappe.get_doc("Partner Win", claim)
		self.assertEqual((doc.decided_by, doc.decision_reason), ("Administrator", None))
		self.assertTrue(doc.decided_on)

	def test_review_reject_keeps_it_out(self):
		claim = self.by_row[13].sla_win
		review_claim(claim, REJECTED)
		self.assertEqual(frappe.db.get_value("Partner Win", claim, "review_status"), REJECTED)
		self.assertEqual(self.metric("slas_signed", self.amina, 25), 0)
		self.assertEqual(self.metric("slas_signed", self.chloe, 24), 1)

	def test_todos(self):
		todo = frappe.get_doc("ToDo", self.by_row[2].todo)
		self.assertEqual((todo.allocated_to, str(todo.date)), (self.amina, "2026-11-25"))
		self.assertEqual((todo.reference_type, todo.reference_name), (CONTACT, self.by_row[2].partner))
		self.assertIn("Send brochure", todo.description)

	def test_metrics_per_user_and_date(self):
		day = metrics.per_user_date("2026-11-23", "2026-11-26")
		self.assertEqual(day[(self.amina, date(2026, 11, 23))] | {}, {**metrics.empty(), "meetings_held": 1,
			"meetings_booked": 2, "new": 1, "no_shows": 1, "report_in": 1})
		self.assertEqual(day[(self.brian, date(2026, 11, 23))], {**metrics.empty(), "meetings_held": 2,
			"meetings_booked": 2, "new": 1, "second": 1, "slas_signed": 1, "report_in": 1})
		self.assertEqual(day[(self.chloe, date(2026, 11, 25))], {**metrics.empty(), "meetings_held": 1,
			"meetings_booked": 2, "follow_up": 1, "no_shows": 1, "portal_given": 1, "report_in": 1})
		amina_26 = day[(self.amina, date(2026, 11, 26))]
		self.assertEqual((amina_26["meetings_held"], amina_26["slas_signed"], amina_26["portal_given"]), (2, 1, 1))
		week = metrics.per_user("2026-11-23", "2026-11-29")
		self.assertEqual(week[self.brian]["meetings_held"], 5)
		self.assertEqual(week[self.brian]["rescheduled"], 1)
		self.assertEqual(week[self.amina]["report_in"], 4)
		teams = metrics.per_team("2026-11-23", "2026-11-29")
		self.assertEqual(teams["Team 1"]["meetings_held"], week[self.amina]["meetings_held"] + 5)
		self.assertEqual(teams["Team 2"]["slas_signed"], 1)

	def test_dashboard_totals_equal_the_records(self):
		data = dashboard.get_dashboard(date="2026-11-25", period="Week")
		self.assertEqual((data["from_date"], data["to_date"]), ("2026-11-23", "2026-11-29"))
		for metric in metrics.METRICS:
			total = data["totals"][metric]
			self.assertEqual(total, sum(r[metric] for r in data["rows"]), metric)
			records = dashboard.get_records(metric, date="2026-11-25", period="Week")["records"]
			if metric == "report_in":
				self.assertEqual(total, len({(r.user, r.day) for r in records}), metric)
			else:
				self.assertEqual(total, len(records), metric)
			for r in data["rows"]:
				self.assertEqual(r[metric], metrics.count(metric, "2026-11-23", "2026-11-29", [r["user"]]), metric)
		held = dashboard.get_records("meetings_held", date="2026-11-23", user=self.amina)["records"]
		self.assertEqual([(r.company, r.time, r.row_number) for r in held], [("Sunrise Academy", "09:00 - 09:30", 2)])
		self.assertEqual(held[0].report_import, self.imp.name)
		# Frappe adds a suffix when a file of that name is already on disk (from an earlier run)
		self.assertRegex(held[0].file, r"/daily_report_fixture\w*\.xlsx$")

	def test_needs_attention(self):
		data = dashboard.get_dashboard(date="2026-11-24")
		# one report per team: Amina reported for Team 1 and Chloe for Team 2, so neither is
		# missing although Brian's only 24 Nov row has the bad date
		self.assertEqual(data["attention"]["no_report"], [])
		frappe.db.sql("delete from `tabReport Import Row` where staff = %s", self.chloe)
		metrics.clear_cache()
		data = dashboard.get_dashboard(date="2026-11-24")
		self.assertEqual(data["attention"]["no_report"], [{"team": "Team 2", "name": "Chloe's team"}])
		self.assertEqual(data["attention"]["report_day"], "2026-11-24")
		self.assertEqual(data["attention"]["duplicate_claims"], 1)
		self.assertEqual(data["attention"]["warning_rows"], frappe.db.count(
			"Report Import Row", {"row_date": "2026-11-24", "status": "Warning"}))

	def test_export(self):
		dashboard.export_xlsx(date="2026-11-26", period="Week")
		wb = load_workbook(io.BytesIO(frappe.response["filecontent"]))
		rows = list(wb.active.iter_rows(values_only=True))
		self.assertEqual(rows[0][:4], ("Name", "Team", "Meetings held", "Booked"))
		self.assertEqual(rows[-1][0], "Total")

	def test_team_lead_sees_only_their_team(self):
		frappe.set_user(self.users["tess.lead"])
		data = dashboard.get_dashboard(date="2026-11-25", period="Week")
		users = {r["user"] for r in data["rows"]}
		self.assertIn(self.amina, users)
		self.assertNotIn(self.chloe, users)
		self.assertEqual(data["teams"], ["Team 1"])
		with self.assertRaises(frappe.PermissionError):  # another team: refused, never empty figures
			dashboard.get_dashboard(date="2026-11-25", period="Week", team="Team 2")
		with self.assertRaises(frappe.PermissionError):
			dashboard.get_records("meetings_held", date="2026-11-25", period="Week", user=self.chloe)
		everyone = dashboard.get_records("portal_given", date="2026-11-25", period="Week")["records"]
		self.assertNotIn(self.chloe, {r.user for r in everyone})
		# the lists are scoped too
		self.assertFalse(frappe.get_list("Meeting Log", filters={"staff": self.chloe}))
		self.assertTrue(frappe.get_list("Meeting Log", filters={"staff": self.amina}))
		chloe_meeting = frappe.get_doc("Meeting Log", self.by_row[6].meeting_log)
		self.assertFalse(chloe_meeting.has_permission("read"))

	def test_reporters_cannot_open_the_dashboard(self):
		frappe.set_user(self.amina)
		with self.assertRaises(frappe.PermissionError):
			dashboard.get_dashboard()

	def test_daily_table_lists_every_active_staff_member_missing_first(self):
		frappe.db.set_value("Staff Profile", self.brian, "status", "On leave")
		metrics.clear_cache()
		data = dashboard.get_dashboard(date="2026-11-24")
		rows = {r["user"]: r for r in data["rows"]}
		tess = rows[self.users["tess.lead"]]  # Active, no records at all, but Amina reported for Team 1
		self.assertEqual({m: tess[m] for m in metrics.METRICS}, metrics.empty())
		self.assertFalse(tess["missing"])
		brian = rows[self.brian]  # on leave and no report that day: shown, never missing
		self.assertEqual((brian["status"], brian["report_in"], brian["missing"]), ("On leave", 0, False))
		self.assertFalse(rows[self.amina]["missing"])
		self.assertEqual(len(data["rows"]), 4)
		# reports in counts teams, not staff profiles
		self.assertEqual((data["reports"]["in"], data["reports"]["expected"], data["reports"]["unit"]), (2, 2, "teams"))
		# Team 2's report missing: everyone Active in Team 2 is marked, and listed first
		frappe.db.sql("delete from `tabReport Import Row` where staff = %s and row_date = '2026-11-24'", self.chloe)
		metrics.clear_cache()
		data = dashboard.get_dashboard(date="2026-11-24")
		self.assertEqual((data["reports"]["in"], data["reports"]["expected"]), (1, 2))
		self.assertEqual([(r["name"], r["missing"]) for r in data["rows"]][0], ("Chloe Nakato", True))

	def test_missing_staff_sort_before_busier_ones(self):
		data = dashboard.get_dashboard(date="2026-11-26")
		held = [(r["missing"], r["meetings_held"]) for r in data["rows"]]
		self.assertEqual(held, sorted(held, key=lambda x: (not x[0], -x[1])))

	def test_workspace_number_cards(self):
		with patch("vertex_outreach.operations.dashboard.today", return_value="2026-11-26"):
			self.assertEqual(dashboard.card_reports_in_today(), "2 of 2")  # Team 1 and Team 2
			self.assertEqual(dashboard.card_slas_today()["value"], 1)  # Rift Valley
			self.assertEqual(dashboard.card_portal_today()["value"], 1)
			self.assertEqual(dashboard.card_open_duplicate_claims()["value"], 1)
			frappe.set_user(self.users["tess.lead"])  # her team
			self.assertEqual(dashboard.card_reports_in_today(), "1 of 1")
			self.assertEqual(dashboard.card_open_duplicate_claims()["value"], 1)  # Amina's claim
			frappe.set_user(self.chloe)  # a reporter sees only her own
			self.assertEqual(dashboard.card_reports_in_today(), "1 of 1")
			self.assertEqual(dashboard.card_slas_today()["value"], 0)
			self.assertEqual(dashboard.card_open_duplicate_claims()["value"], 0)

	def metric(self, name, user, day):
		return metrics.per_user(f"2026-11-{day}", f"2026-11-{day}", [user]).get(user, {}).get(name, 0)


class TestReimport(OperationsTestCase):
	def test_identical_file_is_skipped(self):
		content = xlsx([row()])
		first = self.upload(content)
		second = self.upload(content, "again.xlsx")
		self.assertEqual(first.status, "Done")
		self.assertEqual((second.status, second.identical_to), ("Skipped", first.name))
		self.assertEqual(frappe.db.count("Meeting Log", {"staff": self.amina}), 1)
		self.assertFalse(self.rows(second))

	def test_same_key_updates_the_records(self):
		first = self.upload(xlsx([row(next_action="Send brochure", next_date=datetime(2026, 11, 25))]))
		r1 = self.rows(first)[2]
		second = self.upload(xlsx([row(outcome="Very keen", next_action="Send the price list",
			next_date=datetime(2026, 11, 26)), row(company="Other", email="o@other-vo.example", at="11:00")]))
		r2 = self.rows(second)
		self.assertEqual(r2[2].row_key, r1.row_key)
		self.assertEqual(r2[2].status, "Updated")
		self.assertEqual(r2[2].meeting_log, r1.meeting_log)
		self.assertEqual((second.imported, second.updated), (1, 1))
		self.assertEqual(frappe.db.count("Meeting Log", {"staff": self.amina}), 2)
		self.assertEqual(frappe.db.get_value("Meeting Log", r1.meeting_log, "notes"), "Very keen")
		# the ToDo is updated, not added again
		self.assertEqual(r2[2].todo, r1.todo)
		todo = frappe.get_doc("ToDo", r1.todo)
		self.assertIn("Send the price list", todo.description)
		self.assertEqual(str(todo.date), "2026-11-26")
		self.assertEqual(frappe.db.count("ToDo", {"reference_name": r1.partner}), 1)

	def test_key_without_a_time_uses_position_in_the_group(self):
		rows = [row(at=None, outcome="first"), row(at=None, outcome="second")]
		first = self.rows(self.upload(xlsx(rows)))
		self.assertNotEqual(first[2].row_key, first[3].row_key)
		again = self.rows(self.upload(xlsx([*rows, row(day=24, at=None)])))
		self.assertEqual((again[2].row_key, again[3].row_key), (first[2].row_key, first[3].row_key))
		self.assertEqual(frappe.db.get_value("Meeting Log", first[2].meeting_log, "time_slot"), None)

	def test_repeated_row_in_one_file_is_a_duplicate(self):
		imp = self.upload(xlsx([row(), row(outcome="typed twice")]))
		rows = self.rows(imp)
		self.assertEqual((rows[3].status, imp.skipped, imp.imported), ("Duplicate", 1, 1))
		self.assertIn("Same meeting as row 2", rows[3].messages)

	def test_rows_missing_from_a_newer_upload_are_removed_from_source(self):
		kept = row(company="Kept", email="kept@kept-vo.example", at="10:00")
		gone = row(company="Gone", email="gone@gone-vo.example", at="11:00", sla="Yes")
		other_day = row(day=24, company="Other day", email="day@day-vo.example", at="12:00")
		first = self.rows(self.upload(xlsx([kept, gone, other_day])))
		self.assertEqual(metrics.per_user("2026-11-23", "2026-11-23", [self.amina])[self.amina]["meetings_held"], 2)

		newer = self.upload(xlsx([kept]))
		self.assertEqual(newer.removed, 1)
		self.assertEqual(frappe.db.get_value("Report Import Row", first[3].name, "status"), "Removed from source")
		self.assertEqual(frappe.db.get_value("Report Import Row", first[2].name, "status"), first[2].status)
		# 24 Nov isn't in the newer file, so its row stays
		self.assertEqual(frappe.db.get_value("Report Import Row", first[4].name, "status"), first[4].status)
		self.assertTrue(frappe.db.exists("Meeting Log", first[3].meeting_log))  # never deleted
		self.assertEqual(frappe.db.get_value("Meeting Log", first[3].meeting_log, "removed_from_source"), 1)
		self.assertEqual(frappe.db.get_value("Partner Win", first[3].sla_win, "removed_from_source"), 1)
		m = metrics.per_user("2026-11-23", "2026-11-23", [self.amina])[self.amina]
		self.assertEqual((m["meetings_held"], m["slas_signed"]), (1, 0))
		records = metrics.records("meetings_held", "2026-11-23", "2026-11-23", [self.amina])
		self.assertEqual([r.company for r in records], ["Kept"])

		# back in a later upload: counted again
		self.upload(xlsx([kept, gone, row(company="New", email="new@new-vo.example", at="13:00")]))
		self.assertEqual(frappe.db.get_value("Meeting Log", first[3].meeting_log, "removed_from_source"), 0)

	def test_errors_skip_the_row_warnings_import_it(self):
		imp = self.upload(xlsx([
			row(day=28),  # future
			row(meeting_type="Third"),
			row(status="Maybe", at="10:00"),
			(None, "Amina Okello", "No date", "nd@nd-vo.example", None, "New", "Held", None, None, None, None, None, None),
			row(email=None, whatsapp=None, at="11:00"),
			row(sla="perhaps", at="12:00"),
		]))
		rows = self.rows(imp)
		self.assertIn("in the future", rows[2].messages)
		self.assertIn("'Third' is not New, Second or Follow-up", rows[3].messages)
		self.assertIn("'Maybe' is not Held", rows[4].messages)
		self.assertIn("Date is missing", rows[5].messages)
		self.assertIn("No valid email or WhatsApp", rows[6].messages)
		for n in range(2, 7):
			self.assertEqual(rows[n].status, "Error", n)
			self.assertFalse(rows[n].meeting_log)
		self.assertEqual(rows[7].status, "Warning")
		self.assertTrue(rows[7].meeting_log)
		self.assertIn("not Yes or No", rows[7].messages)
		self.assertEqual((imp.errors, imp.warnings, imp.imported, imp.status), (5, 1, 1, "Done with errors"))

	def test_unreadable_file_fails(self):
		imp = self.upload(xlsx([("x", "y")], header=["Nothing", "Useful"]))
		self.assertEqual(imp.status, "Failed")
		self.assertIn("No header row", imp.error_log)

	def test_one_partner_one_credit_across_uploads(self):
		self.upload(xlsx([row(sla="Yes")]))
		self.upload(xlsx([row(day=24, staff="Brian Mutua", meeting_type="Second", sla="Yes")]), user=self.brian)
		wins = frappe.get_all("Partner Win", filters={"win_type": "SLA signed"}, fields=["credited_to", "duplicate_of"],
			order_by="creation")
		self.assertEqual([(w.credited_to, bool(w.duplicate_of)) for w in wins], [(self.amina, False), (self.brian, True)])
		total = metrics.total(metrics.per_user("2026-11-23", "2026-11-24").values())
		self.assertEqual(total["slas_signed"], 1)

	def test_feedback_email_only_with_an_outgoing_account(self):
		with patch("vertex_outreach.operations.importer.has_outgoing_email", return_value=False), patch(
			"frappe.sendmail"
		) as sendmail:
			self.upload(xlsx([row()]))
			sendmail.assert_not_called()
		with patch("vertex_outreach.operations.importer.has_outgoing_email", return_value=True), patch(
			"frappe.sendmail"
		) as sendmail:
			imp = self.upload(xlsx([row(day=24)]))
			sendmail.assert_called_once()
			self.assertEqual(sendmail.call_args.kwargs["recipients"], [self.amina])
			# Amina is staff: a plain subject and a link to My Work, never the Report Import form
			self.assertNotIn(imp.name, sendmail.call_args.kwargs["subject"])
			self.assertIn("/app/my-work", sendmail.call_args.kwargs["message"])
			self.assertNotIn("report-import", sendmail.call_args.kwargs["message"])

	def test_problem_rows_for_the_form(self):
		from vertex_outreach.operations.importer import problem_rows

		imp = self.upload(xlsx([row(), row(meeting_type="bad", at="10:00")]))
		frappe.set_user(self.amina)
		problems = problem_rows(imp.name)
		# row 2 is a new company (a warning), row 3 can't be imported
		self.assertEqual([(p.row_number, p.status) for p in problems], [(2, "Warning"), (3, "Error")])

	def test_csv_upload(self):
		csv = "Date,Staff,Email,Meeting type,Status,Company\n23/11/2026,Amina Okello,a@csv-vo.example,2nd,Held,CSV Co\n"
		imp = self.upload(csv.encode(), "report.csv")
		self.assertEqual((imp.status, imp.imported), ("Done", 1))
		self.assertEqual(frappe.db.get_value("Meeting Log", {"email": "a@csv-vo.example"}, "meeting_type"), "Second")


class TestDemoNeedsDeveloperMode(FrappeTestCase):
	def test_load_and_clear_refuse_without_developer_mode(self):
		self.addCleanup(frappe.db.rollback)
		users = frappe.db.count("User")
		for developer_mode in (0, None):
			with patch.dict(frappe.conf, {"developer_mode": developer_mode}):
				for command in (demo.load, demo.clear):
					with self.assertRaises(frappe.ValidationError) as e:
						command()
					self.assertIn("only runs on a development site", str(e.exception))
					frappe.clear_messages()
		self.assertEqual(frappe.db.count("User"), users)
		with patch.dict(frappe.conf, {"developer_mode": 1}):
			demo.require_developer_mode()  # no error


class TestMeetingLogStillWorks(OperationsTestCase):
	def test_dialog_meeting_gets_staff_from_contacted_by(self):
		from vertex_outreach.meetings import log_meeting

		result = log_meeting({"meeting_date": "2026-11-26", "time_slot": "09:00 - 09:30",
			"email": "dialog@dialog-vo.example", "company": "Dialog Co", "contacted_by": "Bri", "status": "Done"})
		self.assertNotIn("error", result)
		self.assertEqual(frappe.db.get_value("Meeting Log", result["name"], "staff"), self.brian)


class TestRoutes(FrappeTestCase):
	"""/app/<route> opens a Workspace before a Page with the same route, so a Page whose name
	matches a Workspace (or a DocType) can never be opened."""

	def routes(self) -> dict[str, set[tuple[str, str]]]:
		from frappe.desk.utils import slug

		routes: dict[str, set] = {}
		for name in frappe.get_all("Page", pluck="name"):
			routes.setdefault(slug(name), set()).add(("Page", name))
		for w in frappe.get_all("Workspace", fields=["name", "title"]):
			for value in {w.name, w.title} - {None, ""}:
				routes.setdefault(slug(value), set()).add(("Workspace", w.name))
		for name in frappe.get_all("DocType", filters={"istable": 0}, pluck="name"):
			routes.setdefault(slug(name), set()).add(("DocType", name))
		return routes

	def test_no_page_workspace_or_doctype_share_a_route(self):
		clashes = {
			route: sorted(items)
			for route, items in self.routes().items()
			if len({kind for kind, _name in items}) > 1
		}
		self.assertEqual(clashes, {})

	def test_dashboard_page_and_operations_workspace(self):
		from frappe.desk.utils import slug

		self.assertTrue(frappe.db.exists("Page", "ops-dashboard"))
		self.assertFalse(frappe.db.exists("Page", "operations"))
		self.assertEqual(frappe.db.get_value("Page", "ops-dashboard", "title"), "Operations Dashboard")
		self.assertNotEqual(slug("ops-dashboard"), slug("Operations"))
		self.assertEqual(self.routes()["ops-dashboard"], {("Page", "ops-dashboard")})
		ws = frappe.get_doc("Workspace", "Operations")
		first = ws.shortcuts[0]
		self.assertEqual((first.type, first.link_to, first.label), ("Page", "ops-dashboard", "Open dashboard"))
		blocks = frappe.parse_json(ws.content)
		self.assertEqual(blocks[1]["data"], {"shortcut_name": "Open dashboard", "col": 12})
		cards = [c.number_card_name for c in ws.number_cards]
		self.assertEqual(cards, ["Reports in today", "SLAs signed today", "Portal access today",
			"Open duplicate claims"])
		for card in cards:
			method = frappe.db.get_value("Number Card", card, "method")
			self.assertTrue(callable(frappe.get_attr(method)), card)

	def test_patch_removes_the_old_page(self):
		from vertex_outreach.patches.v1_8 import remove_operations_page

		self.addCleanup(frappe.db.rollback)
		# as an old site still has it: Frappe itself now refuses to insert a clashing Page
		frappe.get_doc(
			{"doctype": "Page", "name": "operations", "page_name": "operations", "title": "Old",
				"module": "Vertex Outreach", "standard": "No"}
		).db_insert()
		self.assertTrue(frappe.db.exists("Page", "operations"))
		remove_operations_page.execute()
		self.assertFalse(frappe.db.exists("Page", "operations"))
		remove_operations_page.execute()  # runs again harmlessly


class TestCheckLeadsLockdownUnchanged(FrappeTestCase):
	def test_outreach_user_is_still_locked_to_check_leads(self):
		from vertex_outreach import access
		from vertex_outreach.tests.test_access import make_user

		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		checker = make_user("checker.ops@vertex-vo.example", "Outreach User").name
		self.assertTrue(access.is_checker(checker))
		self.assertEqual(access.home_route(checker), "/app/check-leads")
		frappe.set_user(checker)
		for doctype in ("Report Import", "Staff Profile", "Partner Win", "Import Template",
			"Vertex Integration Settings", "Report Import Row"):
			self.assertFalse(frappe.has_permission(doctype, "read"), doctype)
		self.assertFalse(frappe.get_doc("Page", "ops-dashboard").is_permitted())
		self.assertTrue(frappe.get_doc("Page", "check-leads").is_permitted())
		with self.assertRaises(frappe.PermissionError):
			dashboard.get_dashboard()
		result = check_leads("fresh.ops@acc-vo.example", claim=0)
		self.assertEqual(result["results"][0]["verdict"], FRESH)
