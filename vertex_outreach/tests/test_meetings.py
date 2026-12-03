# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import json
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import frappe
from frappe.desk.desktop import get_workspace_sidebar_items
from frappe.tests.utils import FrappeTestCase
from frappe.utils import getdate, today

from vertex_outreach import access, meetings
from vertex_outreach.contacts import CLAIMED, CONTACT, CONTACTED, SIGNED, SIGNED_PARTNER_DOCTYPE
from vertex_outreach.meetings import (
	IN_DISCUSSION,
	MEETING_FIELDS,
	MEETING_LOG,
	NOT_INTERESTED,
	advance_follow_up,
	clean_email,
	clean_number,
	current_time_slot,
	import_rows,
	log_meeting,
	parse_date,
	parse_row,
	parse_time_slot,
	search,
)
from vertex_outreach.patches.v1_6 import simplify_meeting_log
from vertex_outreach.tests.test_access import make_user

KE = "+254712123456"
KE_2 = "+254722123456"
CHECKER = "checker.ml@vertex-vo.example"
LOGGER = "boss.ml@vertex-vo.example"
SHEET_HEADER = (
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
	"Answered",
	"Status",
	"From email",
)
LONDON = ZoneInfo("Europe/London")


class MeetingTestCase(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		meetings.seed_options()
		make_user(CHECKER, "Outreach User")
		make_user(LOGGER, "Meeting Logger")

	def lead(self, status=CONTACTED, **values):
		return frappe.get_doc({"doctype": CONTACT, "status": status, **values}).insert(
			ignore_permissions=True
		)

	def meeting(self, **values):
		return frappe.get_doc(
			{
				"doctype": MEETING_LOG,
				"time_slot": "09:00 - 09:30",
				"meeting_date": today(),
				"company": "Acme",
				**values,
			}
		).insert()


class TestDocType(MeetingTestCase):
	def test_fields_and_their_order(self):
		meta = frappe.get_meta(MEETING_LOG)
		data_fields = [f for f in meta.fields if f.fieldtype not in ("Section Break", "Column Break")]
		# the daily report's fields come last and show only on imported meetings
		self.assertEqual(
			[f.fieldname for f in data_fields],
			[*MEETING_FIELDS, "lead", "staff", "team", "meeting_type", "whatsapp_group_created", "follow_up_email_sent",
				"source_import_row", "notes", "removed_from_source", "import_row_key",
				# the central database's fields: shown only on saved meetings
				"vertex_id", "booked_by", "held_by_va", "operations_meeting", "meeting_time_uk", "slot_text",
				"meeting_number", "held_number", "label_in_sheet", "participants", "follow_up_requested",
				"original_outcome", "outcome_confidence", "outcome_basis", "sequence_check", "outcome_confirmed_by",
				"outcome_confirmed_on", "is_imported", "import_source"],
		)
		self.assertEqual(
			[f.label for f in data_fields if not f.hidden and not f.depends_on],
			[
				"Date",
				"Time",
				"Email",
				"Number",
				"Company",
				"Country",
				"Contacted by",
				"Status",
				"Follow-up",
				"Outcome",
			],
		)
		self.assertTrue(meta.get_field("lead").hidden)
		self.assertEqual(
			{
				f: (meta.get_field(f).options, meta.get_field(f).default)
				for f in ("status", "follow_up", "outcome")
			},
			{
				"status": ("Done\nNo-show\nRescheduled\nCancelled\nUpcoming\nNot recorded", "Done"),
				"follow_up": ("Pending\nSent\nReplied\nNot needed", "Pending"),
				"outcome": ("Undecided\nInterested\nNot interested\nSigned", "Undecided"),
			},
		)
		self.assertEqual(
			[f.fieldname for f in meta.fields if f.reqd], ["meeting_date", "time_slot", "company"]
		)
		# rows of two: Date | Time, Email | Number, Company | Country, then Contacted by, then the rest
		rows, row = [], None
		for f in meta.fields:
			if f.fieldtype == "Section Break":
				row = [[]]
				rows.append(row)
			elif f.fieldtype == "Column Break":
				row.append([])
			elif not f.hidden and not f.depends_on:  # depends_on: only on imported meetings
				row[-1].append(f.fieldname)
		self.assertEqual(
			[[c for c in r if c] for r in rows if any(r)],
			[
				[["meeting_date"], ["time_slot"]],
				[["email"], ["number"]],
				[["company"], ["country"]],
				[["contacted_by"]],
				[["status", "follow_up", "outcome"]],
			],
		)
		self.assertEqual(len(meta.get_table_fields()), 0)

	def test_settings_keep_only_the_time_slots(self):
		meta = frappe.get_meta("Outreach Settings")
		for gone in ("contacted_via_options", "mailbox_options", "send_followup_reminders"):
			self.assertIsNone(meta.get_field(gone), gone)
		self.assertNotIn(
			"vertex_outreach.meetings.send_follow_up_reminders",
			json.dumps(frappe.get_hooks("scheduler_events")),
		)
		meetings.seed_options()
		settings = frappe.get_single("Outreach Settings")
		self.assertEqual(len(settings.time_slots), 18)
		self.assertEqual(
			(settings.time_slots[0].value, settings.time_slots[-1].value), ("07:00 - 07:30", "15:30 - 16:00")
		)


class TestTimeSlot(MeetingTestCase):
	def test_default_slot_is_the_current_london_half_hour(self):
		def at(*args, tz=LONDON):
			return current_time_slot(datetime(*args, tzinfo=tz))

		self.assertEqual(at(2026, 11, 3, 9, 0), "09:00 - 09:30")
		self.assertEqual(at(2026, 11, 3, 9, 29), "09:00 - 09:30")
		self.assertEqual(at(2026, 11, 3, 15, 45), "15:30 - 16:00")
		# Johannesburg is 2 hours ahead of London in November, 1 in British Summer Time
		self.assertEqual(at(2026, 11, 3, 11, 10, tz=ZoneInfo("Africa/Johannesburg")), "09:00 - 09:30")
		self.assertEqual(at(2026, 7, 1, 11, 10, tz=ZoneInfo("Africa/Johannesburg")), "10:00 - 10:30")
		# before and after the day's slots
		self.assertEqual(at(2026, 11, 3, 6, 0), "07:00 - 07:30")
		self.assertEqual(at(2026, 11, 3, 18, 0), "15:30 - 16:00")

	def test_new_meeting_without_a_time_gets_the_current_slot(self):
		with patch.object(
			meetings, "now_datetime", return_value=datetime(2026, 11, 3, 10, 40, tzinfo=LONDON)
		):
			meeting = self.meeting(email="t@slot-ml.example", time_slot=None)
			self.assertEqual(meeting.time_slot, "10:30 - 11:00")
			frappe.set_user(LOGGER)
			self.assertEqual(meetings.get_options()["default_time_slot"], "10:30 - 11:00")

	def test_time_takes_only_the_slots_in_settings(self):
		with self.assertRaisesRegex(frappe.ValidationError, "time slots"):
			self.meeting(email="o@opt-ml.example", time_slot="18:00 - 18:30")


class TestSearch(MeetingTestCase):
	def test_search_by_email(self):
		lead = self.lead(email="info@gro-ml.example", organization="GRO Consult", country="Togo", whatsapp=KE)
		self.meeting(
			email="info@gro-ml.example",
			meeting_date="2026-11-03",
			contacted_by="Ann Boss",
			outcome="Interested",
		)

		frappe.set_user(LOGGER)
		r = search(email='"GRO" <Info@GRO-ML.example>')

		self.assertEqual((r["found"], r["lead"]), (True, lead.name))
		self.assertEqual(r["cleaned"]["email"], "info@gro-ml.example")
		self.assertEqual(
			r["values"],
			{"company": "GRO Consult", "country": "Togo", "email": "info@gro-ml.example", "number": KE},
		)
		self.assertEqual(
			r["message"], "Found: GRO Consult (Togo). Last meeting 3 Nov by Ann Boss, outcome Interested."
		)

	def test_search_by_number(self):
		lead = self.lead(whatsapp=KE, organization="Beta")
		frappe.set_user(LOGGER)

		r = search(number="0712 123456", country="Kenya")
		self.assertEqual((r["lead"], r["cleaned"]["number"]), (lead.name, KE))
		self.assertEqual(r["message"], "Found: Beta (Kenya). No meetings logged with them yet.")
		self.assertEqual(search(number="+254 712 123 456")["lead"], lead.name)

	def test_not_found_and_never_on_empty_values_or_company(self):
		self.lead(organization="Beta", email="b@beta-ml.example")
		frappe.set_user(LOGGER)
		for kwargs in (
			{"email": "other@beta-ml.example"},
			{"number": "+254 799 000111"},
			{},
			{"email": "  ", "number": ""},
		):
			with self.subTest(**kwargs):
				r = search(**kwargs)
				self.assertFalse(r["found"])
				self.assertEqual(r["message"], "Not found. This is a new company; type its name and country.")
		self.assertIn("scientific notation", search(number="2.55715E+11")["error"])
		self.assertIn("not a valid email", search(email="nope")["error"])


class TestSaving(MeetingTestCase):
	def test_dialog_save_links_the_lead_and_keeps_typed_values(self):
		lead = self.lead(whatsapp=KE, organization="Beta")
		frappe.set_user(LOGGER)
		r = log_meeting(
			{
				"meeting_date": today(),
				"time_slot": "09:00 - 09:30",
				"number": "+254712123456",
				"company": "Beta Travel",
				"contacted_by": "Ann",
			}
		)
		meeting = frappe.get_doc(MEETING_LOG, r["name"])
		self.assertEqual(
			(meeting.lead, meeting.company, meeting.contacted_by), (lead.name, "Beta Travel", "Ann")
		)
		self.assertEqual(
			(meeting.status, meeting.follow_up, meeting.outcome), ("Done", "Pending", "Undecided")
		)

	def test_dialog_save_returns_errors_and_saves_nothing(self):
		frappe.set_user(LOGGER)
		leads = frappe.db.count(CONTACT)
		for values, error in (
			({"company": "Nobody"}, "Enter an email, a number, or both."),
			({"email": "x@nocompany-ml.example"}, "Enter the company."),
			({"company": "Excel", "number": "2.55715E+11"}, "scientific notation"),
			({"company": "Bad", "email": "not an email"}, "not a valid email"),
		):
			with self.subTest(values=values):
				r = log_meeting({"meeting_date": today(), "time_slot": "09:00 - 09:30", **values})
				self.assertIn(error, r["error"])
		self.assertEqual(frappe.db.count(CONTACT), leads)

	def test_unknown_contact_creates_a_lead(self):
		frappe.set_user(LOGGER)
		meeting = self.meeting(
			email="new@gamma-ml.example", number="+254 722 123456", company="Gamma", country="Kenya"
		)

		lead = frappe.get_doc(CONTACT, meeting.lead)
		self.assertEqual(
			(
				lead.status,
				lead.organization,
				lead.email,
				lead.whatsapp,
				lead.country,
				lead.uploaded_by,
				lead.source,
			),
			(IN_DISCUSSION, "Gamma", "new@gamma-ml.example", KE_2, "Kenya", LOGGER, "Meeting Log"),
		)
		self.assertEqual(meeting.number, KE_2)

	def test_email_and_number_on_two_leads_is_refused(self):
		self.lead(email="a@delta-ml.example")
		self.lead(whatsapp=KE)
		with self.assertRaisesRegex(frappe.ValidationError, "needs to review this conflict"):
			self.meeting(email="a@delta-ml.example", number=KE)

	def test_validation(self):
		with self.assertRaisesRegex(frappe.ValidationError, "email, a number"):
			self.meeting(company="Nobody")
		with self.assertRaises(frappe.MandatoryError):
			self.meeting(email="c@nocompany-ml.example", company="  ")
		with self.assertRaisesRegex(frappe.ValidationError, "scientific notation"):
			self.meeting(number="2.55715E+11")
		meeting = self.meeting(email='"FIPTTC" <FIPTTC2006@Gmail.com>')
		self.assertEqual(meeting.email, "fipttc2006@gmail.com")
		self.assertEqual(frappe.db.get_value(CONTACT, meeting.lead, "email"), "fipttc2006@gmail.com")

	def test_cleaning(self):
		self.assertEqual(clean_email(" mailto:Info@Acme-ML.example "), "info@acme-ml.example")
		for bad in ("not an email", "a@x-ml.example, b@x-ml.example"):
			with self.subTest(bad=bad), self.assertRaises(frappe.ValidationError):
				clean_email(bad)
		self.assertEqual(clean_number(254712123456.0), (KE, KE))
		self.assertEqual(clean_number("0712 123456", "Kenya"), (KE, KE))
		self.assertEqual(clean_number("0712 123456"), ("0712 123456", None))
		for raw in ("2.55715E+11", "2,55715e+11", "2E11"):
			with self.subTest(raw=raw), self.assertRaisesRegex(frappe.ValidationError, "scientific notation"):
				clean_number(raw)


class TestFollowUpAction(MeetingTestCase):
	def test_pending_to_sent_to_replied(self):
		meeting = self.meeting(email="f@fu-ml.example")
		frappe.set_user(LOGGER)
		self.assertEqual(advance_follow_up(meeting.name)["follow_up"], "Sent")
		self.assertEqual(advance_follow_up(meeting.name)["follow_up"], "Replied")
		self.assertEqual(frappe.db.get_value(MEETING_LOG, meeting.name, "follow_up"), "Replied")
		with self.assertRaisesRegex(frappe.ValidationError, "no next step"):
			advance_follow_up(meeting.name)

	def test_needs_permission(self):
		meeting = self.meeting(email="p@fu-ml.example")
		frappe.set_user(CHECKER)
		with self.assertRaises(frappe.PermissionError):
			advance_follow_up(meeting.name)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value(MEETING_LOG, meeting.name, "follow_up"), "Pending")
		frappe.clear_messages()


class TestLeadEffects(MeetingTestCase):
	def test_done_meeting_moves_claimed_and_contacted_leads_to_in_discussion(self):
		for status, number in ((CLAIMED, KE), (CONTACTED, KE_2)):
			with self.subTest(status=status):
				lead = self.lead(status=status, whatsapp=number, last_contacted_on="2026-10-01 10:00:00")
				self.meeting(number=number, meeting_date="2026-11-02")
				lead.reload()
				self.assertEqual(lead.status, IN_DISCUSSION)
				self.assertEqual(getdate(lead.last_contacted_on), date(2026, 11, 2))
				self.assertTrue(lead.replied_on)

	def test_done_meeting_never_moves_a_lead_back(self):
		lead = self.lead(status=SIGNED, email="p@signed-ml.example", last_contacted_on="2026-11-05 10:00:00")
		self.meeting(email="p@signed-ml.example", meeting_date="2026-11-02")
		lead.reload()
		self.assertEqual(lead.status, SIGNED)
		self.assertEqual(getdate(lead.last_contacted_on), date(2026, 11, 5))

	def test_meeting_not_held_leaves_the_lead(self):
		lead = self.lead(email="x@noshow-ml.example", last_contacted_on="2026-10-01 10:00:00")
		self.meeting(email="x@noshow-ml.example", status="No-show")
		lead.reload()
		self.assertEqual((lead.status, getdate(lead.last_contacted_on)), (CONTACTED, date(2026, 10, 1)))

	def test_signed_outcome_makes_a_signed_partner(self):
		lead = self.lead(email="s@sign-ml.example", whatsapp=KE, organization="Sign Co")
		self.meeting(email="s@sign-ml.example", outcome="Signed", company="Sign Co")

		self.assertEqual(frappe.db.get_value(CONTACT, lead.name, "status"), SIGNED)
		partner = frappe.get_doc(SIGNED_PARTNER_DOCTYPE, {"email": "s@sign-ml.example"})
		self.assertEqual((partner.whatsapp, partner.organization), (KE, "Sign Co"))

		# a second meeting updates the same record
		self.meeting(email="s@sign-ml.example", outcome="Signed", company="Sign Company")
		self.assertEqual(frappe.db.count(SIGNED_PARTNER_DOCTYPE, {"email": "s@sign-ml.example"}), 1)
		partner.reload()
		self.assertEqual(partner.organization, "Sign Company")

	def test_not_interested_outcome_unless_signed(self):
		lead = self.lead(email="n@ni-ml.example")
		self.meeting(email="n@ni-ml.example", outcome="Not interested")
		self.assertEqual(frappe.db.get_value(CONTACT, lead.name, "status"), NOT_INTERESTED)

		signed = self.lead(status=SIGNED, email="n@signed-ml.example")
		self.meeting(email="n@signed-ml.example", outcome="Not interested")
		self.assertEqual(frappe.db.get_value(CONTACT, signed.name, "status"), SIGNED)

		# and a later Done meeting doesn't bring Not Interested back to In Discussion
		self.meeting(email="n@ni-ml.example")
		self.assertEqual(frappe.db.get_value(CONTACT, lead.name, "status"), NOT_INTERESTED)


class TestAccess(MeetingTestCase):
	def test_checkers_are_denied_everything(self):
		meeting = self.meeting(email="c@acc-ml.example")
		frappe.set_user(CHECKER)
		for ptype in ("read", "write", "create"):
			self.assertFalse(frappe.has_permission(MEETING_LOG, ptype), ptype)
		self.assertFalse(frappe.has_permission(MEETING_LOG, "read", doc=meeting.name))
		self.assertFalse(frappe.get_doc("Page", "log-meeting").is_permitted())
		for call in (
			lambda: meetings.get_options(),
			lambda: search(email="c@acc-ml.example"),
			lambda: log_meeting({"company": "X", "email": "x@acc-ml.example"}),
			lambda: advance_follow_up(meeting.name),
			lambda: meetings.import_meeting_log("/private/files/x.csv"),
		):
			with self.assertRaises(frappe.PermissionError):
				call()
		frappe.clear_messages()

	def test_loggers_and_managers(self):
		access.restrict_standard_workspaces()
		frappe.set_user(CHECKER)
		self.assertNotIn("Meetings", [p.name for p in get_workspace_sidebar_items()["pages"]])
		frappe.set_user(LOGGER)
		self.assertIn("Meetings", [p.name for p in get_workspace_sidebar_items()["pages"]])
		self.assertTrue(frappe.get_doc("Page", "log-meeting").is_permitted())
		for ptype in ("read", "write", "create"):
			self.assertTrue(frappe.has_permission(MEETING_LOG, ptype), ptype)
		self.assertFalse(frappe.has_permission(MEETING_LOG, "delete"))
		with self.assertRaises(frappe.PermissionError):
			meetings.import_meeting_log("/private/files/x.csv")
		frappe.clear_messages()

	def test_logger_lands_on_the_meeting_log_list(self):
		frappe.set_user(LOGGER)
		with (
			patch.object(frappe, "request", SimpleNamespace(path="/api/method/login")),
			patch.object(frappe.local, "response", frappe._dict(message="Logged In", home_page="/app")),
		):
			access.set_login_home_page()
			self.assertEqual(frappe.local.response["home_page"], "/app/meeting-log")
		bootinfo = {"user": {}}
		access.trim_checker_boot(bootinfo)
		self.assertEqual(bootinfo["outreach_home"], "meeting-log")

	def test_workspace(self):
		workspace = frappe.get_doc("Workspace", "Meetings")
		self.assertEqual(
			[s.label for s in workspace.shortcuts],
			["Log Meeting", "Today", "Follow-up pending", "All meetings"],
		)
		self.assertEqual(
			[c.number_card_name for c in workspace.number_cards], ["Meetings Today", "Follow-ups Pending"]
		)
		follow_ups = frappe.get_doc("Number Card", "Follow-ups Pending")
		self.assertEqual(
			json.loads(follow_ups.filters_json), [["Meeting Log", "follow_up", "=", "Pending", False]]
		)
		for gone in (
			("Page", "meeting-sheet"),
			("Report", "Meeting Log Report"),
			("Number Card", "Awaiting Answer"),
		):
			self.assertFalse(frappe.db.exists(*gone), gone)


class TestPatch(FrappeTestCase):
	"""The patch alters the table, which commits: it works on rows it adds and removes itself."""

	NAMES = ("ML-PATCH-1", "ML-PATCH-2", "ML-PATCH-3", "ML-PATCH-4")

	def setUp(self):
		self.addCleanup(self.clean_up)
		for column, kind in (
			("company_name", "varchar(140)"),
			("contact_details", "varchar(140)"),
			("note", "text"),
			("follow_up_sent", "int(1) not null default 0"),
			("answered", "varchar(140)"),
		):
			frappe.db.sql_ddl(f"alter table `tabMeeting Log` add column if not exists `{column}` {kind}")

	def clean_up(self):
		frappe.db.delete(MEETING_LOG, {"name": ["in", self.NAMES]})
		frappe.db.commit()
		simplify_meeting_log.execute()  # drops any old column left behind

	def test_maps_old_records_and_is_idempotent(self):
		old = (
			# name, company_name, contact_details, follow_up_sent, answered, outcome
			("ML-PATCH-1", "Acme", "+254712123456", 1, "Yes", None),
			("ML-PATCH-2", "Beta", None, 1, "Pending", "Interested"),
			("ML-PATCH-3", "Gamma", "+254722123456", 0, "Yes", None),
			("ML-PATCH-4", "Delta", "0712 123456", 0, "Pending", "Signed"),
		)
		for name, company, contact, sent, answered, outcome in old:
			frappe.db.sql(
				"""insert into `tabMeeting Log` (name, meeting_date, time_slot, company_name, contact_details,
					follow_up_sent, answered, outcome, note, status, follow_up, creation, modified)
				values (%s, '2026-11-02', '09:00 - 09:30', %s, %s, %s, %s, %s, 'old note', 'Done', 'Pending', now(), now())""",
				(name, company, contact, sent, answered, outcome),
			)
		frappe.db.commit()

		def mapped():
			return frappe.get_all(
				MEETING_LOG,
				filters={"name": ["in", self.NAMES]},
				fields=["name", "company", "number", "follow_up", "outcome"],
				order_by="name",
				as_list=True,
			)

		expected = [
			("ML-PATCH-1", "Acme", "+254712123456", "Replied", "Undecided"),
			("ML-PATCH-2", "Beta", None, "Sent", "Interested"),
			("ML-PATCH-3", "Gamma", "+254722123456", "Pending", "Undecided"),
			("ML-PATCH-4", "Delta", "0712 123456", "Pending", "Signed"),
		]
		simplify_meeting_log.execute()
		self.assertEqual([tuple(r) for r in mapped()], expected)
		self.assertFalse(simplify_meeting_log.table_columns() & set(simplify_meeting_log.OLD_COLUMNS))

		simplify_meeting_log.execute()
		self.assertEqual([tuple(r) for r in mapped()], expected)


class TestImporter(MeetingTestCase):
	def setUp(self):
		super().setUp()
		self.columns = meetings.find_header([SHEET_HEADER])[1]
		self.slots = meetings.time_slots()

	def row(self, status="", outcome="", **values):
		"""A sheet row; the two Status columns are `status` and `outcome`."""
		cells = {"Date": "2-Nov-26", "Time": "9:00 - 9:30", **values}
		row = [cells.get(h, "") for h in SHEET_HEADER]
		row[9], row[12] = status, outcome
		return tuple(row)

	def parse(self, **values):
		return parse_row(self.row(**values), self.columns, self.slots)

	def test_header_reads_the_second_status_as_outcome(self):
		self.assertEqual((self.columns["status"], self.columns["outcome"]), (9, 12))
		self.assertEqual(self.columns["number"], 7)

	def test_dates_and_both_dash_types(self):
		self.assertEqual(parse_date("2-Nov-26"), date(2026, 11, 2))
		self.assertEqual(parse_time_slot("9:00-9:30"), "09:00 - 09:30")
		self.assertEqual(parse_time_slot("09:00 \u2013 09:30"), "09:00 - 09:30")
		values = self.parse(Time="15:30 \u2013 16:00", **{"Company Name": "Acme"})
		self.assertEqual((values["meeting_date"], values["time_slot"]), (date(2026, 11, 2), "15:30 - 16:00"))

	def test_mapping(self):
		values = self.parse(
			Country="second",
			outcome="Interested",
			status="Done",
			**{
				"Company Name": "Acme",
				"Contact Details": "+254712123456",
				"Contact Person": "Grace",
				"Note": "x",
			},
		)
		self.assertEqual(
			values,
			{
				"company": "Acme",
				"meeting_date": date(2026, 11, 2),
				"time_slot": "09:00 - 09:30",
				"number": "+254712123456",
				"status": "Done",
				"outcome": "Interested",
				"follow_up": "Pending",
			},
		)
		self.assertNotIn("country", self.parse(Country="Myanmar time", **{"Company Name": "Acme"}))
		self.assertEqual(self.parse(Country="Kenya", **{"Company Name": "Acme"})["country"], "Kenya")

	def test_follow_up_mapping(self):
		for follow_up, answered, expected in (
			("", "", "Pending"),
			("No", "", "Pending"),
			("Yes", "", "Sent"),
			("5-Nov-26", "", "Sent"),
			(datetime(2026, 11, 5), "No", "Sent"),
			("Yes", "Yes", "Replied"),
			("", "Yes", "Replied"),
		):
			with self.subTest(follow_up=follow_up, answered=answered):
				values = self.parse(**{"Company Name": "Acme", "Follow Up": follow_up, "Answered": answered})
				self.assertEqual(values["follow_up"], expected)

	def test_skipped_and_problem_rows(self):
		self.assertIsNone(self.parse(Note="lunch"))
		with self.assertRaisesRegex(ValueError, "scientific notation"):
			self.parse(**{"Company Name": "Acme", "Contact Details": "2.55715E+11"})
		with self.assertRaisesRegex(ValueError, "time slots"):
			self.parse(Time="18:00 - 18:30", **{"Company Name": "Acme"})
		with self.assertRaisesRegex(ValueError, "No company"):
			self.parse(Email="a@x-ml.example")

	def test_import_creates_matches_skips_and_reports_problems(self):
		existing = self.lead(email="known@imp-ml.example")
		rows = [
			("Daily Meeting Schedule",),
			SHEET_HEADER,
			self.row(
				**{"Company Name": "Known", "Email": '"Known" <known@imp-ml.example>', "status": "Done"}
			),
			self.row(
				**{
					"Company Name": "New Co",
					"Contact Details": 254722123456.0,
					"Country": "second",
					"Answered": "Yes",
				}
			),
			self.row(Note="empty"),
			self.row(**{"Company Name": "Bad", "Contact Details": "2.55715E+11"}),
		]
		result = import_rows(rows)

		self.assertEqual(
			(result["created"], result["matched"], result["skipped"], result["problem"]), (1, 1, 1, 1)
		)
		[(row_number, error, _row)] = result["problems"]
		self.assertEqual(row_number, 6)
		self.assertIn("scientific notation", error)
		self.assertEqual(frappe.db.get_value(CONTACT, existing.name, "status"), IN_DISCUSSION)
		new = frappe.get_doc(MEETING_LOG, {"number": KE_2})
		self.assertEqual((new.company, new.country, new.follow_up), ("New Co", None, "Replied"))


class TestDialogScript(FrappeTestCase):
	def test_dialog_fields_in_order_with_search_buttons(self):
		node = shutil.which("node")
		if not node:
			self.skipTest("node is not installed")
		script = Path(__file__).parent / "js" / "log_meeting_dialog.test.js"
		out = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=60)
		self.assertEqual(out.returncode, 0, out.stderr)
		result = json.loads(out.stdout)
		self.assertEqual(result["fields"], list(MEETING_FIELDS))
		self.assertEqual(result["after_email"], "search_email")
		self.assertEqual(result["after_number"], "search_number")
