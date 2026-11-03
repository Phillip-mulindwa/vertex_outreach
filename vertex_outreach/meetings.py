# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Meeting Log: the bosses' record of meetings held, kept after each meeting.

A meeting belongs to a lead, found by its email OR WhatsApp number with the same normalizer and
find_leads as everything else (never by company name), and created when there is none. Saving a
meeting only ever moves its lead forward. Also the follow-up views, the daily reminder and the
importer for the old Daily Meeting Schedule spreadsheet.
"""

import csv
import io
import os
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import escape_html, get_url_to_list, getdate, now, now_datetime, today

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
MEETING_ROLES = (MEETING_LOGGER, "Outreach Manager", "System Manager")
IMPORT_ROLES = ("Outreach Manager", "System Manager")
LEAD_SOURCE = "Meeting Log"

IN_DISCUSSION = "In Discussion"
NOT_INTERESTED = "Not Interested"

DONE = "Done"
PENDING = "Pending"
SIGNED_OUTCOME = "Signed"
NOT_INTERESTED_OUTCOME = "Not interested"

# Outreach Settings table -> Meeting Log Select field it lists the options of
OPTION_TABLES = {
	"time_slots": "time_slot",
	"contacted_via_options": "contacted_via",
	"mailbox_options": "from_email",
}
DEFAULT_OPTIONS = {
	"time_slots": [
		f"{h:02d}:{m:02d} - {h + (m + 30) // 60:02d}:{(m + 30) % 60:02d}"
		for h in range(7, 16)
		for m in (0, 30)
	],
	"contacted_via_options": ["marketing", "admin", "Free WhatsApp", "Other"],
	"mailbox_options": ["marketing", "admin"],
}

# What Excel shows a long number as once it stops being text: 2.55715E+11
SCIENTIFIC_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)?[eE][+-]?\d+$")
# A country code and number with the + lost: 11 to 15 digits, not starting with 0
INTERNATIONAL_RE = re.compile(r"^[1-9]\d{10,14}$")

# Lead fields copied onto a meeting: meeting field -> lead field
AUTOFILL_FROM_LEAD = {"country": "country", "company_name": "organization", "contact_details": "whatsapp"}


def only_for(roles: tuple[str, ...]):
	"""PermissionError (HTTP 403) unless the user has one of `roles`. Not frappe.only_for, which lets
	everyone through in tests."""
	if frappe.session.user != "Administrator" and set(roles).isdisjoint(frappe.get_roles()):
		raise frappe.PermissionError


# Options
# -------


def seed_options():
	"""Fill each empty option table in Outreach Settings with its defaults. Idempotent: a table
	that has any row is left as the managers edited it."""
	settings = frappe.get_single(SETTINGS)
	changed = False
	for table, values in DEFAULT_OPTIONS.items():
		if not settings.get(table):
			for value in values:
				settings.append(table, {"value": value})
			changed = True
	if changed:
		settings.flags.ignore_mandatory = True
		settings.save(ignore_permissions=True)


def options() -> dict[str, list[str]]:
	"""{Meeting Log fieldname: [options]} from Outreach Settings."""
	settings = frappe.get_cached_doc(SETTINGS)
	return {
		field: [row.value for row in settings.get(table) or [] if row.value]
		for table, field in OPTION_TABLES.items()
	}


@frappe.whitelist()
def get_options() -> dict[str, list[str]]:
	only_for(MEETING_ROLES)
	return options()


# Identifiers
# -----------


def clean_email(raw: str | None) -> str | None:
	"""The one normalized address in `raw`: '"FIPTTC" <fipttc2006@gmail.com>' -> 'fipttc2006@gmail.com'.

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


def clean_contact_details(raw, country: str | None = None) -> tuple[str | None, str | None]:
	"""(text to store, E.164 WhatsApp number or None) for what was typed as contact details.

	A phone number is stored as +256772123456, read in `country` when it has no country code.
	Anything else (a number without a country code and no country, a handle) is kept as typed.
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


def last_contact_person(lead: str) -> str | None:
	"""Who the last meeting with this lead was with: leads have no contact person of their own."""
	return frappe.db.get_value(
		MEETING_LOG,
		{"lead": lead, "contact_person": ["is", "set"]},
		"contact_person",
		order_by="meeting_date desc, creation desc",
	)


def lead_values(lead) -> dict:
	"""What a new meeting with `lead` starts with."""
	values = {field: lead.get(lead_field) for field, lead_field in AUTOFILL_FROM_LEAD.items()}
	values["contact_person"] = last_contact_person(lead.name)
	values["lead"] = lead.name
	values["email"] = lead.email
	return values


@frappe.whitelist()
def find_lead(email: str | None = None, contact_details: str | None = None, country: str | None = None):
	"""For the form and the Meeting Sheet, as an email or contact details are typed: {"lead",
	"lead_status", "values"} of the matching lead, {"lead": None} without one, or {"error"} for input
	that can't be read or matches two leads."""
	only_for(MEETING_ROLES)
	try:
		email = clean_email(email)
		stored, whatsapp = clean_contact_details(contact_details, country)
		lead = match_lead(email, whatsapp)
	except frappe.ValidationError as e:
		frappe.clear_messages()
		return {"error": str(e)}
	cleaned = {"email": email, "contact_details": stored}
	if not lead:
		return {"lead": None, "cleaned": cleaned}
	values = lead_values(lead)
	values.pop("email")
	return {"lead": lead.name, "lead_status": lead.status, "values": values, "cleaned": cleaned}


@frappe.whitelist()
def new_meeting_values(lead: str) -> dict:
	"""Prefill for "Log Meeting" on a lead's form."""
	only_for(MEETING_ROLES)
	return lead_values(frappe.get_doc(CONTACT, lead))


def create_lead(meeting, whatsapp: str | None) -> str:
	"""A Contacted lead for a meeting with someone not in the system yet."""
	region = normalize_phone(whatsapp).region if whatsapp else None
	lead = frappe.get_doc(
		{
			"doctype": CONTACT,
			"status": CONTACTED,
			"organization": meeting.company_name,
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
	organization = meeting.company_name or lead.organization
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


# Views
# -----


def needs_follow_up_filters(as_of=None) -> dict:
	"""Done meetings whose follow-up isn't sent and is due (or has no date).

	Frappe compares an empty date as 0001-01-01, so `<= today` also matches meetings without one."""
	return {"status": DONE, "follow_up_sent": 0, "follow_up_date": ["<=", str(getdate(as_of or today()))]}


AWAITING_ANSWER_FILTERS = {"follow_up_sent": 1, "answered": PENDING}


def this_week_filters() -> dict:
	return {"meeting_date": ["Timespan", "this week"]}


@frappe.whitelist()
def list_filters() -> dict:
	"""The named views of the Meeting Log list, for its view buttons."""
	only_for(MEETING_ROLES)
	return {
		"today": {"meeting_date": today()},
		"needs_follow_up": needs_follow_up_filters(),
		"awaiting_answer": AWAITING_ANSWER_FILTERS,
		"this_week": this_week_filters(),
	}


# Daily reminder
# --------------

REMINDER_TIMEZONE = ZoneInfo("Europe/London")
REMINDER_HOUR = 8


def send_follow_up_reminders(force: bool = False) -> int:
	"""Hourly; at 08:00 London time, email each Meeting Logger their meetings needing a follow-up.

	Off unless Outreach Settings > Send Follow-up Reminders is ticked. Skipped without a word when
	there is no outgoing email account. Returns the number of emails queued."""
	if not frappe.db.get_single_value(SETTINGS, "send_followup_reminders"):
		return 0
	if not force and now_datetime().astimezone(REMINDER_TIMEZONE).hour != REMINDER_HOUR:
		return 0
	if not frappe.db.exists("Email Account", {"enable_outgoing": 1}):
		return 0

	sent = 0
	for user in users_with_role(MEETING_LOGGER):
		meetings = frappe.get_all(
			MEETING_LOG,
			filters={**needs_follow_up_filters(), "owner": user},
			fields=["name", "meeting_date", "company_name", "contact_person", "follow_up_date"],
			order_by="follow_up_date asc, meeting_date asc",
		)
		if not meetings:
			continue
		frappe.sendmail(
			recipients=[user],
			subject=_("{0} meeting follow-ups due").format(len(meetings)),
			message=_reminder_message(meetings),
			reference_doctype=MEETING_LOG,
		)
		sent += 1
	return sent


def users_with_role(role: str) -> list[str]:
	users = frappe.get_all(
		"Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent", distinct=True
	)
	return frappe.get_all(
		"User",
		filters={"name": ["in", users or [""]], "enabled": 1, "user_type": "System User"},
		pluck="name",
	)


def _reminder_message(meetings) -> str:
	rows = "".join(
		"<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
			frappe.utils.get_link_to_form(MEETING_LOG, m.name, escape_html(m.company_name or m.name)),
			escape_html(m.contact_person or ""),
			frappe.format(m.meeting_date, "Date"),
			frappe.format(m.follow_up_date, "Date") if m.follow_up_date else _("not set"),
		)
		for m in meetings
	)
	return (
		f"<p>{_('These meetings still need a follow-up:')}</p>"
		f"<table><tr><th>{_('Company')}</th><th>{_('Contact Person')}</th>"
		f"<th>{_('Met on')}</th><th>{_('Follow up by')}</th></tr>{rows}</table>"
		f'<p><a href="{get_url_to_list(MEETING_LOG)}">{_("Open the Meeting Log")}</a></p>'
	)


# Importer for the old spreadsheet
# --------------------------------

# Header cell (letters and digits only, lower case) -> field. The sheet has two "Status" columns:
# the first is the meeting's status, the second its outcome.
IMPORT_HEADERS = {
	"date": "meeting_date",
	"time": "time_slot",
	"country": "country",
	"companyname": "company_name",
	"company": "company_name",
	"email": "email",
	"contactperson": "contact_person",
	"contactedvia": "contacted_via",
	"contactdetails": "contact_details",
	"note": "note",
	"notes": "note",
	"followup": "follow_up",
	"answered": "answered",
	"fromemail": "from_email",
	"outcome": "outcome",
}
DATE_FORMATS = ("%d-%b-%y", "%d-%b-%Y", "%d %b %Y", "%d %b %y", "%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d")
YES = {"yes", "y", "true", "1", "sent", "done", "x", "✓", "✔"}
NO = {"no", "n", "false", "0"}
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
ROUND_ALIASES = {"first": "First", "second": "Second", "third": "Third"}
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
	parts = re.split("\\s*[-\u2013\u2014]\\s*", text)
	if len(parts) != 2:
		return text
	out = []
	for part in parts:
		m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", part.strip())
		if not m:
			return text
		out.append(f"{int(m.group(1)):02d}:{m.group(2)}")
	return " - ".join(out)


def _option(text: str, allowed: list[str]) -> str | None:
	"""The option in `allowed` that `text` names, ignoring case."""
	return next((option for option in allowed if option.lower() == text.lower()), None)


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
		if "meeting_date" in columns and ("company_name" in columns or "email" in columns):
			return i, columns
	return None


def parse_row(row: tuple, columns: dict[str, int], opts: dict[str, list[str]]) -> dict | None:
	"""Meeting Log values for one sheet row, or None for a row with no company, email or contact.

	Raises ValueError for a row that can't be imported."""

	def cell(field):
		col = columns.get(field)
		return row[col] if col is not None and col < len(row) else None

	company, email_text, contact = (_text(cell(f)) for f in ("company_name", "email", "contact_details"))
	if not (company or email_text or contact):
		return None

	values = {"company_name": company or None, "contact_person": _text(cell("contact_person")) or None}
	notes = [_text(cell("note"))]

	meeting_date = parse_date(cell("meeting_date"))
	if not meeting_date:
		raise ValueError(_("No date"))
	values["meeting_date"] = meeting_date

	if slot := parse_time_slot(cell("time_slot")):
		if slot not in opts["time_slot"]:
			raise ValueError(_("Time {0} is not one of the time slots in Outreach Settings").format(slot))
		values["time_slot"] = slot
	else:
		raise ValueError(_("No time"))

	# "Second" in the Country column is the meeting round; "Myanmar time" is a note
	country_text = _text(cell("country"))
	if country_text:
		words = _key(country_text)
		round_ = next((r for k, r in ROUND_ALIASES.items() if k in words), None)
		if round_:
			values["meeting_round"] = round_
		elif country_region(country_text):
			values["country"] = country_name(country_region(country_text))
		else:
			notes.insert(0, country_text)

	if email_text:
		try:
			values["email"] = clean_email(email_text)
		except frappe.ValidationError:
			frappe.clear_messages()
			raise ValueError(_("{0} is not a valid email address").format(email_text)) from None
	if contact:
		if is_scientific(contact):
			raise ValueError(scientific_message(contact))
		values["contact_details"] = contact

	# an option not in Outreach Settings is kept in the note rather than lost
	for field in ("contacted_via", "from_email"):
		text = _text(cell(field))
		if text:
			choice = _option(text, opts[field])
			if choice:
				values[field] = choice
			else:
				notes.append(f"{field.replace('_', ' ').title()}: {text}")

	if status := _text(cell("status")):
		values["status"] = STATUS_ALIASES.get(_key(status))
		if not values["status"]:
			raise ValueError(_("Unknown status {0}").format(status))
	if outcome := _text(cell("outcome")):
		values["outcome"] = OUTCOME_ALIASES.get(_key(outcome))
		if not values["outcome"]:
			notes.append(_("Outcome: {0}").format(outcome))

	follow_up = cell("follow_up")
	if isinstance(follow_up, date | datetime):
		values["follow_up_date"] = parse_date(follow_up)
	elif (sent := _yes_no(follow_up)) is not None:
		values["follow_up_sent"] = int(sent)
	elif text := _text(follow_up):
		try:
			values["follow_up_date"] = parse_date(text)
		except ValueError:
			notes.append(_("Follow up: {0}").format(text))

	answered = _yes_no(cell("answered"))
	if answered is not None:
		values["answered"] = "Yes" if answered else "No"

	values["note"] = "\n".join(n for n in notes if n) or None
	return values


def import_rows(rows: list[tuple]) -> dict:
	"""Create a Meeting Log per row of the old sheet. Returns counts and the problem rows."""
	header = find_header(rows)
	if not header:
		frappe.throw(_("No header row with Date and Company Name or Email columns was found."))
	header_row, columns = header
	opts = options()
	result = {CREATED: 0, MATCHED: 0, SKIPPED: 0, PROBLEM: 0, "problems": []}
	for number, row in enumerate(rows[header_row + 1 :], start=header_row + 2):
		frappe.db.savepoint(IMPORT_SAVEPOINT)
		try:
			values = parse_row(row, columns, opts)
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
