# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import json
from datetime import date
from unittest.mock import patch

import frappe
from frappe.desk.desktop import get_workspace_sidebar_items
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today

from vertex_outreach import access, meetings
from vertex_outreach.contacts import CLAIMED, CONTACT, CONTACTED, SIGNED, SIGNED_PARTNER_DOCTYPE
from vertex_outreach.meetings import (
	AWAITING_ANSWER_FILTERS,
	IN_DISCUSSION,
	MEETING_LOG,
	NOT_INTERESTED,
	clean_contact_details,
	clean_email,
	find_lead,
	import_rows,
	needs_follow_up_filters,
	parse_date,
	parse_row,
	parse_time_slot,
)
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
			{"doctype": MEETING_LOG, "time_slot": "09:00 - 09:30", "meeting_date": today(), **values}
		).insert()


class TestLeadMatching(MeetingTestCase):
	def test_autofill_from_a_lead_found_by_email(self):
		lead = self.lead(email="info@acme-ml.example", organization="Acme", whatsapp=KE)
		self.meeting(email="info@acme-ml.example", contact_person="Grace", meeting_date=add_days(today(), -7))

		frappe.set_user(LOGGER)
		r = find_lead(email='"ACME" <Info@Acme-ML.example>')

		self.assertEqual(r["lead"], lead.name)
		self.assertEqual(r["cleaned"]["email"], "info@acme-ml.example")
		self.assertEqual(
			r["values"],
			{
				"lead": lead.name,
				"country": "Kenya",
				"company_name": "Acme",
				"contact_details": KE,
				"contact_person": "Grace",
			},
		)

	def test_autofill_from_a_lead_found_by_whatsapp(self):
		lead = self.lead(whatsapp=KE, organization="Beta")
		frappe.set_user(LOGGER)

		r = find_lead(contact_details="0712 123456", country="Kenya")
		self.assertEqual((r["lead"], r["values"]["company_name"]), (lead.name, "Beta"))
		self.assertEqual(find_lead(contact_details="+254 712 123 456")["lead"], lead.name)
		# never by company name
		self.assertIsNone(find_lead(email="other@beta-ml.example")["lead"])

	def test_saving_keeps_typed_values_and_links_the_lead(self):
		lead = self.lead(whatsapp=KE, organization="Beta")
		meeting = self.meeting(contact_details="+254712123456", company_name="Beta Travel")
		self.assertEqual((meeting.lead, meeting.company_name), (lead.name, "Beta Travel"))

	def test_unknown_contact_creates_a_lead_on_save(self):
		frappe.set_user(LOGGER)
		meeting = self.meeting(
			email="new@gamma-ml.example",
			contact_details="+254 722 123456",
			company_name="Gamma",
			country="Kenya",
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
		self.assertEqual(meeting.contact_details, KE_2)

	def test_email_and_number_on_two_leads_is_refused(self):
		self.lead(email="a@delta-ml.example")
		self.lead(whatsapp=KE)
		with self.assertRaises(frappe.ValidationError):
			self.meeting(email="a@delta-ml.example", contact_details=KE)

	def test_email_or_contact_details_required(self):
		with self.assertRaises(frappe.ValidationError):
			self.meeting(company_name="Nobody")


class TestCleaning(MeetingTestCase):
	def test_display_name_is_stripped_from_email(self):
		self.assertEqual(clean_email('"FIPTTC" <fipttc2006@gmail.com>'), "fipttc2006@gmail.com")
		self.assertEqual(clean_email(" mailto:Info@Acme-ML.example "), "info@acme-ml.example")
		for bad in ("not an email", "a@x-ml.example, b@x-ml.example"):
			with self.subTest(bad=bad), self.assertRaises(frappe.ValidationError):
				clean_email(bad)

	def test_phone_numbers_are_text_and_scientific_notation_is_refused(self):
		self.assertEqual(clean_contact_details(254712123456.0), (KE, KE))
		self.assertEqual(clean_contact_details("0712 123456", "Kenya"), (KE, KE))
		# kept as typed when it can't be read as a full number
		self.assertEqual(clean_contact_details("0712 123456"), ("0712 123456", None))
		for raw in ("2.55715E+11", "2,55715e+11", "2E11"):
			with self.subTest(raw=raw), self.assertRaisesRegex(frappe.ValidationError, "scientific notation"):
				clean_contact_details(raw)

	def test_meeting_saves_the_bare_email(self):
		meeting = self.meeting(email='"FIPTTC" <fipttc2006@gmail.com>')
		self.assertEqual(meeting.email, "fipttc2006@gmail.com")
		self.assertEqual(frappe.db.get_value(CONTACT, meeting.lead, "email"), "fipttc2006@gmail.com")


class TestLeadEffects(MeetingTestCase):
	def test_done_meeting_moves_claimed_and_contacted_leads_to_in_discussion(self):
		for status in (CLAIMED, CONTACTED):
			with self.subTest(status=status):
				lead = self.lead(
					status=status,
					whatsapp=KE if status == CLAIMED else KE_2,
					last_contacted_on="2026-10-01 10:00:00",
				)
				self.meeting(contact_details=lead.whatsapp, meeting_date="2026-11-02")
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
		self.meeting(email="s@sign-ml.example", outcome="Signed")

		self.assertEqual(frappe.db.get_value(CONTACT, lead.name, "status"), SIGNED)
		partner = frappe.get_doc(SIGNED_PARTNER_DOCTYPE, {"email": "s@sign-ml.example"})
		self.assertEqual((partner.whatsapp, partner.organization), (KE, "Sign Co"))

		# a second meeting updates the same record
		self.meeting(email="s@sign-ml.example", outcome="Signed", company_name="Sign Company")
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

	def test_follow_up_sent_on_is_set_when_ticked(self):
		meeting = self.meeting(email="f@fu-ml.example", follow_up_sent=1)
		self.assertEqual(getdate(meeting.follow_up_sent_on), getdate(today()))
		meeting.follow_up_sent = 0
		meeting.save()
		self.assertIsNone(meeting.follow_up_sent_on)


class TestViews(MeetingTestCase):
	def test_needs_follow_up_and_awaiting_answer(self):
		due = self.meeting(email="due@v-ml.example", follow_up_date=add_days(today(), -1))
		undated = self.meeting(email="undated@v-ml.example")
		self.meeting(email="later@v-ml.example", follow_up_date=add_days(today(), 3))
		self.meeting(email="noshow@v-ml.example", status="No-show")
		awaiting = self.meeting(email="sent@v-ml.example", follow_up_sent=1)
		self.meeting(email="answered@v-ml.example", follow_up_sent=1, answered="Yes")

		def names(filters):
			# only this test's meetings: the site may hold real ones
			filters = {**filters, "email": ["like", "%@v-ml.example"]}
			return set(frappe.get_list(MEETING_LOG, filters=filters, pluck="name"))

		self.assertEqual(names(needs_follow_up_filters()), {due.name, undated.name})
		self.assertEqual(names(AWAITING_ANSWER_FILTERS), {awaiting.name})

	def test_workspace_and_cards_use_the_same_filters(self):
		def evaluated(js):
			return json.loads(js.replace("frappe.datetime.get_today()", f'"{today()}"'))

		shortcuts = {s.label: s for s in frappe.get_doc("Workspace", "Meetings").shortcuts}
		self.assertEqual(evaluated(shortcuts["Needs follow-up"].stats_filter), needs_follow_up_filters())
		self.assertEqual(evaluated(shortcuts["Awaiting answer"].stats_filter), AWAITING_ANSWER_FILTERS)

		card = frappe.get_doc("Number Card", "Follow-ups Overdue")
		filters = json.loads(card.filters_json) + json.loads(card.dynamic_filters_json)
		self.assertEqual(
			{f[1]: f[3] if f[2] == "=" else [f[2], f[3]] for f in filters},
			{**needs_follow_up_filters(), "follow_up_date": ["<=", "frappe.datetime.get_today()"]},
		)

	def test_reminder_is_off_by_default_and_needs_an_email_account(self):
		self.assertFalse(frappe.get_single("Outreach Settings").send_followup_reminders)
		with patch.object(frappe, "sendmail") as sendmail:
			self.assertEqual(meetings.send_follow_up_reminders(force=True), 0)
			frappe.db.set_single_value("Outreach Settings", "send_followup_reminders", 1)
			with patch.object(frappe.db, "exists", return_value=False):
				self.assertEqual(meetings.send_follow_up_reminders(force=True), 0)
			sendmail.assert_not_called()

	def test_reminder_lists_each_loggers_own_follow_ups(self):
		frappe.db.set_single_value("Outreach Settings", "send_followup_reminders", 1)
		frappe.set_user(LOGGER)
		self.meeting(email="mine@r-ml.example", company_name="Mine Ltd")
		frappe.set_user("Administrator")
		self.meeting(email="admins@r-ml.example", company_name="Admins Ltd")

		with (
			patch.object(meetings, "users_with_role", return_value=[LOGGER]),
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(frappe, "sendmail") as sendmail,
		):
			self.assertEqual(meetings.send_follow_up_reminders(force=True), 1)
		message = sendmail.call_args.kwargs["message"]
		self.assertEqual(sendmail.call_args.kwargs["recipients"], [LOGGER])
		self.assertIn("Mine Ltd", message)
		self.assertNotIn("Admins Ltd", message)


class TestAccess(MeetingTestCase):
	def test_checkers_have_no_access(self):
		meeting = self.meeting(email="c@acc-ml.example")
		frappe.set_user(CHECKER)
		for ptype in ("read", "write", "create"):
			self.assertFalse(frappe.has_permission(MEETING_LOG, ptype), ptype)
		self.assertFalse(frappe.has_permission(MEETING_LOG, "read", doc=meeting.name))
		with self.assertRaises(frappe.PermissionError):
			find_lead(email="c@acc-ml.example")
		frappe.clear_messages()

	def test_only_loggers_and_managers_see_the_meetings_workspace(self):
		access.restrict_standard_workspaces()
		frappe.set_user(CHECKER)
		self.assertNotIn("Meetings", [p.name for p in get_workspace_sidebar_items()["pages"]])
		frappe.set_user(LOGGER)
		self.assertIn("Meetings", [p.name for p in get_workspace_sidebar_items()["pages"]])

	def test_logger_permissions(self):
		frappe.set_user(LOGGER)
		for ptype in ("read", "write", "create"):
			self.assertTrue(frappe.has_permission(MEETING_LOG, ptype), ptype)
		self.assertFalse(frappe.has_permission(MEETING_LOG, "delete"))
		with self.assertRaises(frappe.PermissionError):
			meetings.import_meeting_log("/private/files/x.csv")
		frappe.clear_messages()


class TestOptions(MeetingTestCase):
	def test_seeding_is_idempotent(self):
		meetings.seed_options()
		settings = frappe.get_single("Outreach Settings")
		self.assertEqual(len(settings.time_slots), 18)
		self.assertEqual(
			(settings.time_slots[0].value, settings.time_slots[-1].value), ("07:00 - 07:30", "15:30 - 16:00")
		)
		self.assertEqual([r.value for r in settings.mailbox_options], ["marketing", "admin"])

	def test_selects_take_only_the_options_in_settings(self):
		for field, value in (
			("time_slot", "18:00 - 18:30"),
			("contacted_via", "Pigeon"),
			("from_email", "ceo"),
		):
			with (
				self.subTest(field=field),
				self.assertRaisesRegex(frappe.ValidationError, "Outreach Settings"),
			):
				self.meeting(email="o@opt-ml.example", **{field: value})

		settings = frappe.get_single("Outreach Settings")
		settings.append("contacted_via_options", {"value": "Pigeon"})
		settings.save()
		self.assertEqual(
			self.meeting(email="o@opt-ml.example", contacted_via="Pigeon").contacted_via, "Pigeon"
		)


class TestImporter(MeetingTestCase):
	def setUp(self):
		super().setUp()
		self.columns = meetings.find_header([SHEET_HEADER])[1]
		self.opts = meetings.options()

	def row(self, status="", outcome="", **values):
		"""A sheet row; the two Status columns are `status` and `outcome`."""
		cells = {"Date": "2-Nov-26", "Time": "9:00 - 9:30", **values}
		row = [cells.get(h, "") for h in SHEET_HEADER]
		row[9], row[12] = status, outcome
		return tuple(row)

	def parse(self, **values):
		return parse_row(self.row(**values), self.columns, self.opts)

	def test_header_reads_the_second_status_as_outcome(self):
		self.assertEqual((self.columns["status"], self.columns["outcome"]), (9, 12))

	def test_dates_and_both_dash_types(self):
		self.assertEqual(parse_date("2-Nov-26"), date(2026, 11, 2))
		self.assertEqual(parse_time_slot("9:00-9:30"), "09:00 - 09:30")
		self.assertEqual(parse_time_slot("09:00 \u2013 09:30"), "09:00 - 09:30")
		values = self.parse(Time="15:30 \u2013 16:00", **{"Company Name": "Acme"})
		self.assertEqual((values["meeting_date"], values["time_slot"]), (date(2026, 11, 2), "15:30 - 16:00"))

	def test_round_and_time_zone_notes_in_the_country_column(self):
		values = self.parse(Country="second", **{"Company Name": "Acme"})
		self.assertEqual((values["meeting_round"], values.get("country")), ("Second", None))
		values = self.parse(Country="Myanmar time", Note="call back", **{"Company Name": "Acme"})
		self.assertEqual((values.get("country"), values["note"]), (None, "Myanmar time\ncall back"))
		self.assertEqual(self.parse(Country="Kenya", **{"Company Name": "Acme"})["country"], "Kenya")

	def test_row_without_company_email_or_contact_is_skipped(self):
		self.assertIsNone(self.parse(Note="lunch"))

	def test_problem_rows(self):
		with self.assertRaisesRegex(ValueError, "scientific notation"):
			self.parse(**{"Company Name": "Acme", "Contact Details": "2.55715E+11"})
		with self.assertRaisesRegex(ValueError, "time slots"):
			self.parse(Time="18:00 - 18:30", **{"Company Name": "Acme"})

	def test_import_creates_matches_skips_and_reports_problems(self):
		existing = self.lead(email="known@imp-ml.example")
		rows = [
			("Daily Meeting Schedule",),
			SHEET_HEADER,
			self.row(
				**{"Company Name": "Known", "Email": '"Known" <known@imp-ml.example>', "status": "Done"}
			),
			self.row(**{"Company Name": "New Co", "Contact Details": 254722123456.0, "Country": "second"}),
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
		new = frappe.get_doc(MEETING_LOG, {"contact_details": KE_2})
		self.assertEqual((new.meeting_round, new.company_name), ("Second", "New Co"))
