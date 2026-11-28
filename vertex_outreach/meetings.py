# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Meeting Log: the bosses' record of meetings held, entered through the Log Meeting dialog.

A meeting belongs to a lead, found by its email OR number with the same normalizer and find_leads
as everything else (never by company name), and created when there is none. Saving a meeting only
ever moves its lead forward. Also the importer for the old Daily Meeting Schedule spreadsheet.
"""

import csv
import html
import io
import os
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import escape_html, get_system_timezone, getdate, now, now_datetime, strip_html_tags

from vertex_outreach.contacts import (
	CLAIMED,
	CONTACT,
	CONTACTED,
	SETTINGS,
	SIGNED,
	SIGNED_PARTNER_DOCTYPE,
	country_name,
	country_region,
	find_leads,
	find_partner_records,
	lead_conflict_message,
)
from vertex_outreach.identifiers import extract_tables, normalize_phone, scan_emails

MEETING_LOG = "Meeting Log"
MEETING_LOGGER = "Meeting Logger"
# Daily Reporters and Team Leads log their own meetings from My Work
MEETING_ROLES = (MEETING_LOGGER, "Outreach Manager", "System Manager", "Daily Reporter", "Team Lead")
IMPORT_ROLES = ("Outreach Manager", "System Manager")
LEAD_SOURCE = "Meeting Log"

IN_DISCUSSION = "In Discussion"
NOT_INTERESTED = "Not Interested"

DONE = "Done"
SIGNED_OUTCOME = "Signed"
NOT_INTERESTED_OUTCOME = "Not interested"

PENDING, SENT, REPLIED = "Pending", "Sent", "Replied"
# The list's row action: follow-up -> the next one
NEXT_FOLLOW_UP = {PENDING: SENT, SENT: REPLIED}

# The fields a meeting is entered with, in the order of the form, the dialog and the list
MEETING_FIELDS = (
	"meeting_date",
	"time_slot",
	"email",
	"number",
	"company",
	"country",
	"contacted_by",
	"status",
	"follow_up",
	"outcome",
)

TIME_SLOTS = "time_slots"
DEFAULT_TIME_SLOTS = [
	f"{h:02d}:{m:02d} - {h + (m + 30) // 60:02d}:{(m + 30) % 60:02d}" for h in range(7, 16) for m in (0, 30)
]
# The slots are UK time
SLOT_TIMEZONE = ZoneInfo("Europe/London")
SLOT_RE = re.compile("^\\s*(\\d{1,2})[:.](\\d{2})\\s*[-\u2013\u2014]\\s*(\\d{1,2})[:.](\\d{2})\\s*$")

# What Excel shows a long number as once it stops being text: 2.55715E+11
SCIENTIFIC_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)?[eE][+-]?\d+$")
# A country code and number with the + lost: 11 to 15 digits, not starting with 0
INTERNATIONAL_RE = re.compile(r"^[1-9]\d{10,14}$")
SAVEPOINT = "meeting_log_insert"


def only_for(roles: tuple[str, ...]):
	"""PermissionError (HTTP 403) unless the user has one of `roles`. Not frappe.only_for, which lets
	everyone through in tests."""
	if frappe.session.user != "Administrator" and set(roles).isdisjoint(frappe.get_roles()):
		raise frappe.PermissionError


# Time slots
# ----------


def seed_options():
	"""Fill an empty time slot table in Outreach Settings with the defaults. Idempotent: a table
	with any row is left as the managers edited it."""
	settings = frappe.get_single(SETTINGS)
	if settings.get(TIME_SLOTS):
		return
	for value in DEFAULT_TIME_SLOTS:
		settings.append(TIME_SLOTS, {"value": value})
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)


def time_slots() -> list[str]:
	settings = frappe.get_cached_doc(SETTINGS)
	return [row.value for row in settings.get(TIME_SLOTS) or [] if row.value]


def current_time_slot(at: datetime | None = None, slots: list[str] | None = None) -> str | None:
	"""The slot London's clock is in now (or at `at`): the first slot before the day's first, the
	last after its last."""
	slots = time_slots() if slots is None else slots
	at = at or now_datetime()
	if at.tzinfo is None:  # in the system time zone, as now_datetime() is
		at = at.replace(tzinfo=ZoneInfo(get_system_timezone()))
	london = at.astimezone(SLOT_TIMEZONE)
	minute = london.hour * 60 + london.minute
	spans = []
	for slot in slots:
		if m := SLOT_RE.match(slot):
			h1, m1, h2, m2 = map(int, m.groups())
			spans.append((h1 * 60 + m1, h2 * 60 + m2, slot))
	if not spans:
		return slots[0] if slots else None
	spans.sort()
	for start, end, slot in spans:
		if start <= minute < end:
			return slot
	return spans[0][2] if minute < spans[0][0] else spans[-1][2]


@frappe.whitelist()
def get_options() -> dict:
	"""The time slots, and the one a new meeting starts on."""
	only_for(MEETING_ROLES)
	slots = time_slots()
	return {"time_slots": slots, "default_time_slot": current_time_slot(slots=slots)}


# Identifiers
# -----------


def clean_email(raw: str | None) -> str | None:
	"""The one normalized address in `raw`: '"FIPTTC" <FIPTTC2006@gmail.com>' -> 'fipttc2006@gmail.com'.

	Throws when there is text but no valid address, or more than one."""
	raw = (raw or "").strip()
	if not raw:
		return None
	found = scan_emails(raw)
	valid = list(dict.fromkeys(email for _original, email in found if email))
	if not valid:
		frappe.throw(_("{0} is not a valid email address").format(escape_html(raw)), title=_("Invalid email"))
	if len(valid) > 1:
		frappe.throw(
			_("Enter one email address, not {0}").format(escape_html(", ".join(valid))),
			title=_("Invalid email"),
		)
	return valid[0]


def is_scientific(text) -> bool:
	return bool(SCIENTIFIC_RE.match(str(text or "").strip()))


def scientific_message(text) -> str:
	return _(
		"{0} is a number Excel turned into scientific notation, so its last digits are lost. "
		"Type the full number (format the column as text in Excel)."
	).format(escape_html(str(text).strip()))


def clean_number(raw, country: str | None = None) -> tuple[str | None, str | None]:
	"""(text to store, E.164 number or None) for a typed phone/WhatsApp number.

	A phone number is stored as +256772123456, read in `country` when it has no country code.
	Anything else (a number without a country code and no country) is kept as typed.
	Excel's scientific notation (2.55715E+11) is refused: its digits are already lost."""
	if isinstance(raw, float) and raw.is_integer():
		raw = int(raw)
	text = str(raw if raw is not None else "").strip()
	if not text:
		return None, None
	if is_scientific(text):
		frappe.throw(scientific_message(text), title=_("Number in scientific notation"))
	phone = normalize_phone(text, country_region(country))
	if not phone.e164 and INTERNATIONAL_RE.match(text):
		# Excel drops the + of 256772123456; a long number not starting with 0 is international
		phone = normalize_phone("+" + text)
	if phone.e164:
		return phone.e164, phone.e164
	return text, None


def match_lead(email: str | None, whatsapp: str | None):
	"""The lead with this email OR WhatsApp number (normalized), or None. Throws when they are on
	two different leads."""
	by_email, by_whatsapp = find_leads([email], [whatsapp], fields=["*"])
	email_lead, whatsapp_lead = by_email.get(email), by_whatsapp.get(whatsapp)
	if email_lead and whatsapp_lead and email_lead.name != whatsapp_lead.name:
		frappe.throw(
			escape_html(lead_conflict_message(email_lead, whatsapp_lead)),
			title=_("Conflict between two leads"),
		)
	return email_lead or whatsapp_lead


def create_lead(meeting, whatsapp: str | None) -> str:
	"""A Contacted lead for a meeting with someone not in the system yet."""
	region = normalize_phone(whatsapp).region if whatsapp else None
	lead = frappe.get_doc(
		{
			"doctype": CONTACT,
			"status": CONTACTED,
			"organization": meeting.company,
			"email": meeting.email,
			"whatsapp": whatsapp,
			"whatsapp_country": country_name(region),
			"country": meeting.country,
			"uploaded_by": frappe.session.user,
			"source": LEAD_SOURCE,
			"last_contacted_on": getdate(meeting.meeting_date),
		}
	)
	lead.insert(ignore_permissions=True)
	return lead.name


# The dialog
# ----------


def error_text(e: Exception) -> str:
	"""The message the user would have seen for `e`, as plain text."""
	messages = [frappe.parse_json(m) if isinstance(m, str) else m for m in frappe.local.message_log]
	message = messages[-1].get("message") if messages and isinstance(messages[-1], dict) else str(e)
	return html.unescape(strip_html_tags(str(message).replace("<br>", " "))).strip() or _("Not saved")


def last_meeting(lead: str):
	return frappe.db.get_value(
		MEETING_LOG,
		{"lead": lead},
		["meeting_date", "contacted_by", "outcome", "company", "country"],
		as_dict=True,
		order_by="meeting_date desc, time_slot desc, creation desc",
	)


def found_message(company: str | None, country: str | None, meeting) -> str:
	"""'Found: GRO Consult (Togo). Last meeting 3 Nov by Ann, outcome Interested.'"""
	found = _("Found: {0}").format(company or _("a lead without a company name"))
	if country:
		found += f" ({_(country)})"
	if not meeting:
		return f"{found}. {_('No meetings logged with them yet.')}"
	day = getdate(meeting.meeting_date)
	when = day.strftime("%-d %b") if day.year == getdate().year else day.strftime("%-d %b %Y")
	last = _("Last meeting {0}").format(when)
	if meeting.contacted_by:
		last += " " + _("by {0}").format(meeting.contacted_by)
	if meeting.outcome:
		last += ", " + _("outcome {0}").format(_(meeting.outcome))
	return f"{found}. {last}."


@frappe.whitelist()
def search(email: str | None = None, number: str | None = None, country: str | None = None) -> dict:
	"""The dialog's Search buttons: the lead with exactly this email OR number, normalized.

	{"found": True, "lead", "message", "values": {company, country, email, number}, "cleaned"},
	{"found": False, "message", "cleaned"}, or {"error"} for input that can't be read or matches
	two leads. Never matches on an empty value or the company name."""
	only_for(MEETING_ROLES)
	try:
		email = clean_email(email)
		stored, whatsapp = clean_number(number, country)
		lead = match_lead(email, whatsapp) if (email or whatsapp) else None
	except frappe.ValidationError as e:
		error = error_text(e)
		frappe.clear_messages()
		return {"error": error}
	cleaned = {"email": email, "number": stored}
	if not lead:
		return {
			"found": False,
			"cleaned": cleaned,
			"message": _("Not found. This is a new company; type its name and country."),
		}
	meeting = last_meeting(lead.name)
	company = lead.organization or (meeting and meeting.company)
	country = lead.country or (meeting and meeting.country)
	return {
		"found": True,
		"lead": lead.name,
		"cleaned": cleaned,
		"message": found_message(company, country, meeting),
		"values": {"company": company, "country": country, "email": lead.email, "number": lead.whatsapp},
	}


@frappe.whitelist(methods=["POST"])
def log_meeting(values) -> dict:
	"""The dialog's Save: insert a Meeting Log as the form would, so its validation and the lead
	logic run. {"name"} or, without saving anything, {"error"} for the dialog to show inline."""
	only_for(MEETING_ROLES)
	values = frappe.parse_json(values)
	doc = frappe.get_doc(
		{"doctype": MEETING_LOG, **{f: values.get(f) for f in MEETING_FIELDS if f in values}}
	)
	frappe.clear_messages()
	frappe.db.savepoint(SAVEPOINT)
	try:
		doc.insert()
	except frappe.ValidationError as e:
		# undo it all, including a lead it created
		frappe.db.rollback(save_point=SAVEPOINT)
		error = error_text(e)
		frappe.clear_messages()
		return {"error": error}
	return {"name": doc.name, "lead": doc.lead}


@frappe.whitelist(methods=["POST"])
def advance_follow_up(name: str) -> dict:
	"""The list's row button: Pending -> Sent, Sent -> Replied."""
	only_for(MEETING_ROLES)
	doc = frappe.get_doc(MEETING_LOG, name)
	doc.check_permission("write")
	following = NEXT_FOLLOW_UP.get(doc.follow_up)
	if not following:
		frappe.throw(_("The follow-up of {0} is {1}; there is no next step.").format(name, _(doc.follow_up)))
	doc.follow_up = following
	doc.save()
	return {"name": doc.name, "follow_up": doc.follow_up}


# Effects on the lead
# -------------------

# Lead statuses in the order a lead moves through them. A meeting never moves one backwards.
STATUS_ORDER = (CLAIMED, CONTACTED, "Replied", IN_DISCUSSION, NOT_INTERESTED, SIGNED)


def _is_forward(current: str, new: str) -> bool:
	if current not in STATUS_ORDER:  # Unsubscribed, Bounced: a manager's call, not a meeting's
		return False
	return STATUS_ORDER.index(new) > STATUS_ORDER.index(current)


def apply_to_lead(meeting):
	"""Move the meeting's lead forward, never back:

	- Done: last contacted on the meeting date; Claimed or Contacted becomes In Discussion
	- outcome Signed: Signed Partner, with its Signed Partner record
	- outcome Not interested: Not Interested, unless already a Signed Partner
	"""
	lead = frappe.get_doc(CONTACT, meeting.lead)
	values = {}
	if meeting.status == DONE:
		meeting_day = getdate(meeting.meeting_date)
		if not lead.last_contacted_on or getdate(lead.last_contacted_on) < meeting_day:
			values["last_contacted_on"] = datetime.combine(meeting_day, datetime.min.time())
		if lead.status in (CLAIMED, CONTACTED):
			values["status"] = IN_DISCUSSION

	status = values.get("status", lead.status)
	if meeting.outcome == SIGNED_OUTCOME:
		# saving the Signed Partner record makes the lead a Signed Partner
		upsert_signed_partner(lead, meeting)
		values.pop("status", None)
	elif meeting.outcome == NOT_INTERESTED_OUTCOME and _is_forward(status, NOT_INTERESTED):
		values["status"] = NOT_INTERESTED

	if not values:
		return
	if values.get("status") == IN_DISCUSSION and not lead.replied_on:
		values["replied_on"] = now()  # as the lead form does
	frappe.db.set_value(CONTACT, lead.name, values)


def upsert_signed_partner(lead, meeting):
	"""Create the lead's Signed Partner record, or update its organization; saving it makes the
	lead a Signed Partner (SignedPartner.on_update)."""
	by_email, by_whatsapp = find_partner_records([lead.email], [lead.whatsapp])
	existing = by_email.get(lead.email) or by_whatsapp.get(lead.whatsapp)
	organization = meeting.company or lead.organization
	if existing:
		partner = frappe.get_doc(SIGNED_PARTNER_DOCTYPE, existing.name)
		if organization and partner.organization != organization:
			partner.organization = organization
		partner.save(ignore_permissions=True)
		return
	frappe.get_doc(
		{
			"doctype": SIGNED_PARTNER_DOCTYPE,
			"organization": organization,
			"email": lead.email,
			"whatsapp": lead.whatsapp,
			"whatsapp_country": lead.whatsapp_country,
			"signed_on": meeting.meeting_date,
		}
	).insert(ignore_permissions=True)


# Importer for the old spreadsheet
# --------------------------------

# Header cell (letters and digits only, lower case) -> what it holds. The sheet has two "Status"
# columns: the first is the meeting's status, the second its outcome. Other columns are ignored.
IMPORT_HEADERS = {
	"date": "meeting_date",
	"time": "time_slot",
	"country": "country",
	"companyname": "company",
	"company": "company",
	"email": "email",
	"contactdetails": "number",
	"number": "number",
	"followup": "follow_up",
	"answered": "answered",
	"outcome": "outcome",
}
DATE_FORMATS = ("%d-%b-%y", "%d-%b-%Y", "%d %b %Y", "%d %b %y", "%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d")
YES = {"yes", "y", "true", "1", "sent", "done", "replied", "x", "✓", "✔"}
NO = {"no", "n", "false", "0", "pending"}
STATUS_ALIASES = {
	"done": "Done",
	"held": "Done",
	"met": "Done",
	"noshow": "No-show",
	"rescheduled": "Rescheduled",
	"cancelled": "Cancelled",
	"canceled": "Cancelled",
}
OUTCOME_ALIASES = {
	"interested": "Interested",
	"notinterested": "Not interested",
	"signed": "Signed",
	"undecided": "Undecided",
}
CREATED, MATCHED, SKIPPED, PROBLEM = "created", "matched", "skipped", "problem"
IMPORT_SAVEPOINT = "meeting_log_import_row"


def _key(value) -> str:
	return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _text(value) -> str:
	if isinstance(value, float) and value.is_integer():
		value = int(value)  # a number typed into a numeric cell: 256772123456.0
	if isinstance(value, datetime):
		return value.strftime("%Y-%m-%d")
	return "" if value is None else str(value).strip()


def parse_date(value) -> date | None:
	"""'2-Nov-26', '02/11/2026', a spreadsheet date, ... -> date."""
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	text = _text(value)
	if not text:
		return None
	for fmt in DATE_FORMATS:
		try:
			return datetime.strptime(text, fmt).date()
		except ValueError:
			continue
	raise ValueError(_("{0} is not a date").format(text))


def parse_time_slot(value) -> str:
	"""'7:00-7:30', '07:00 - 07:30' with an en or em dash -> '07:00 - 07:30'."""
	text = _text(value)
	m = SLOT_RE.match(text)
	if not m:
		return text
	h1, m1, h2, m2 = m.groups()
	return f"{int(h1):02d}:{m1} - {int(h2):02d}:{m2}"


def _yes_no(value) -> bool | None:
	text = _text(value).lower()
	if text in YES:
		return True
	if text in NO:
		return False
	return None


def find_header(rows: list[tuple]) -> tuple[int, dict[str, int]] | None:
	"""(row index, {field: column}) of the first row naming Date and Company or Email."""
	for i, row in enumerate(rows[:20]):
		columns: dict[str, int] = {}
		for col, cell in enumerate(row):
			field = IMPORT_HEADERS.get(_key(cell))
			if _key(cell) == "status":
				field = "outcome" if "status" in columns else "status"
			if field and field not in columns:
				columns[field] = col
		if "meeting_date" in columns and ("company" in columns or "email" in columns):
			return i, columns
	return None


def follow_up_from(follow_up, answered) -> str:
	"""Replied if they answered, Sent if a follow-up was noted, else Pending."""
	if _yes_no(answered):
		return REPLIED
	if _text(follow_up) and _yes_no(follow_up) is not False:  # a date, "Yes", "sent 3 Nov"
		return SENT
	return PENDING


def parse_row(row: tuple, columns: dict[str, int], slots: list[str]) -> dict | None:
	"""Meeting Log values for one sheet row, or None for a row with no company, email or number.

	Raises ValueError for a row that can't be imported."""

	def cell(field):
		col = columns.get(field)
		return row[col] if col is not None and col < len(row) else None

	company, email_text, number = (_text(cell(f)) for f in ("company", "email", "number"))
	if not (company or email_text or number):
		return None
	if not company:
		raise ValueError(_("No company name"))
	values = {"company": company}

	meeting_date = parse_date(cell("meeting_date"))
	if not meeting_date:
		raise ValueError(_("No date"))
	values["meeting_date"] = meeting_date

	slot = parse_time_slot(cell("time_slot"))
	if not slot:
		raise ValueError(_("No time"))
	if slot not in slots:
		raise ValueError(_("Time {0} is not one of the time slots in Outreach Settings").format(slot))
	values["time_slot"] = slot

	# "Second" or "Myanmar time" in the Country column is not a country: left empty
	if region := country_region(_text(cell("country"))):
		values["country"] = country_name(region)

	if email_text:
		try:
			values["email"] = clean_email(email_text)
		except frappe.ValidationError:
			frappe.clear_messages()
			raise ValueError(_("{0} is not a valid email address").format(email_text)) from None
	if number:
		if is_scientific(number):
			raise ValueError(strip_html_tags(scientific_message(number)))
		values["number"] = number

	if status := _text(cell("status")):
		values["status"] = STATUS_ALIASES.get(_key(status))
		if not values["status"]:
			raise ValueError(_("Unknown status {0}").format(status))
	if outcome := OUTCOME_ALIASES.get(_key(cell("outcome"))):
		values["outcome"] = outcome

	values["follow_up"] = follow_up_from(cell("follow_up"), cell("answered"))
	return values


def import_rows(rows: list[tuple]) -> dict:
	"""Create a Meeting Log per row of the old sheet. Returns counts and the problem rows."""
	header = find_header(rows)
	if not header:
		frappe.throw(_("No header row with Date and Company Name or Email columns was found."))
	header_row, columns = header
	slots = time_slots()
	result = {CREATED: 0, MATCHED: 0, SKIPPED: 0, PROBLEM: 0, "problems": []}
	for number, row in enumerate(rows[header_row + 1 :], start=header_row + 2):
		frappe.db.savepoint(IMPORT_SAVEPOINT)
		try:
			values = parse_row(row, columns, slots)
			if values is None:
				result[SKIPPED] += 1
				continue
			doc = frappe.get_doc({"doctype": MEETING_LOG, **values}).insert()
		except (ValueError, frappe.ValidationError) as e:
			# undo the row, including a lead it created
			frappe.db.rollback(save_point=IMPORT_SAVEPOINT)
			frappe.clear_messages()
			result[PROBLEM] += 1
			result["problems"].append((number, re.sub(r"<[^>]+>", " ", str(e)).strip(), row))
			continue
		result[MATCHED if doc.flags.matched_lead else CREATED] += 1
	return result


def import_file(filename: str, content: bytes | str) -> dict:
	tables = extract_tables(filename, content)
	if tables is None:
		frappe.throw(_("Upload an XLSX or CSV file."))
	result = import_rows(tables[0])
	result["problems_file"] = _attach_problems(result["problems"]) if result["problems"] else None
	result["problems"] = [{"row": n, "error": e} for n, e, _row in result["problems"]]
	return result


def _attach_problems(problems) -> str:
	buf = io.StringIO()
	writer = csv.writer(buf)
	writer.writerow([_("Row"), _("Problem"), _("Row values")])
	for number, error, row in problems:
		writer.writerow([number, error, " | ".join(_text(v) for v in row if _text(v))])
	file_doc = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"meeting-log-import-problems-{now_datetime():%Y%m%d-%H%M%S}.csv",
			"is_private": 1,
			"content": buf.getvalue(),
		}
	)
	file_doc.insert(ignore_permissions=True)
	return file_doc.file_url


def import_log(path: str) -> dict:
	"""bench --site <site> execute vertex_outreach.meetings.import_log --args "['/path/sheet.xlsx']"

	Rows are created as Administrator unless frappe.set_user was called first."""
	with open(path, "rb") as f:
		content = f.read()
	result = import_file(os.path.basename(path), content)
	frappe.db.commit()
	print(
		"created {created}, matched {matched}, skipped {skipped}, problems {problem}".format(**result)
		+ (f"; problems file {result['problems_file']}" if result["problems_file"] else "")
	)
	return result


@frappe.whitelist(methods=["POST"])
def import_meeting_log(file_url: str) -> dict:
	"""The list's Import button: managers only."""
	only_for(IMPORT_ROLES)
	file_doc = frappe.get_doc("File", {"file_url": file_url})
	return import_file(file_doc.file_name or file_url, file_doc.get_content())
