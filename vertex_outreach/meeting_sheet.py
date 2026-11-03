# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Server side of the Meeting Sheet page: the Meeting Log laid out like the bosses' spreadsheet.

A thin layer over the Meeting Log DocType. Every save goes through the DocType, so its validation,
lead matching and effects on the lead apply exactly as they do on the form.
"""

import html

import frappe
from frappe import _
from frappe.utils import getdate, strip_html_tags, today

from vertex_outreach.contacts import CONTACT
from vertex_outreach.meetings import (
	AWAITING_ANSWER_FILTERS,
	DONE,
	MEETING_LOG,
	MEETING_ROLES,
	only_for,
	options,
)

# The day grid's columns, in the spreadsheet's order: (fieldname, label)
SHEET_COLUMNS = [
	("time_slot", "Time"),
	("country", "Country"),
	("company_name", "Company Name"),
	("email", "Email"),
	("contact_person", "Contact Person"),
	("contacted_via", "Contacted via"),
	("contact_details", "Contact Details"),
	("note", "Note"),
	("status", "Status"),
	("follow_up_date", "Follow Up"),
	("follow_up_sent", "Follow-up sent"),
	("answered", "Answered"),
	("outcome", "Status 2"),
	("from_email", "From email"),
]
# Fields a row may set; a row sent with a name only changes the fields it holds
SAVE_FIELDS = ("meeting_date", *(field for field, _label in SHEET_COLUMNS))
ROW_FIELDS = ["name", "lead", "follow_up_sent_on", "modified", *SAVE_FIELDS]
# The export reads back into the importer: Date first and "Status" for the outcome, as in the sheet
EXPORT_HEADERS = ["Date", *("Status" if f == "outcome" else label for f, label in SHEET_COLUMNS)]
FOLLOW_UPS_DUE = "follow_ups_due"
AWAITING_ANSWER = "awaiting_answer"
MAX_ROWS_PER_SAVE = 100
SAVEPOINT = "meeting_sheet_row"


@frappe.whitelist()
def get_setup() -> dict:
	"""What the page needs once: the dropdown options, countries and the user's rights."""
	only_for(MEETING_ROLES)
	meta = frappe.get_meta(MEETING_LOG)
	selects = {
		field: (meta.get_field(field).options or "").split("\n")
		for field in ("status", "answered", "outcome")
	}
	return {
		"options": {**options(), **selects},
		"countries": frappe.get_all("Country", pluck="name", order_by="name asc"),
		"columns": SHEET_COLUMNS,
		"today": today(),
	}


@frappe.whitelist()
def load_day(date: str | None = None) -> dict:
	"""Every time slot of the day, empty or not, with its meetings:
	{"date", "slots": [{"time_slot", "meetings": [row, ...]}]}."""
	only_for(MEETING_ROLES)
	day = getdate(date or today())
	rows = with_lead_status(
		frappe.get_list(
			MEETING_LOG,
			filters={"meeting_date": day},
			fields=ROW_FIELDS,
			order_by="creation asc",
			limit_page_length=0,
		)
	)
	# a slot removed from Outreach Settings still shows on days that used it
	slots = list(dict.fromkeys([*options()["time_slot"], *sorted(r.time_slot for r in rows if r.time_slot)]))
	return {
		"date": str(day),
		"slots": [{"time_slot": s, "meetings": [r for r in rows if r.time_slot == s]} for s in slots],
	}


@frappe.whitelist()
def load_follow_ups(view: str) -> list[dict]:
	"""Meetings across all dates for the Follow-ups due and Awaiting answer tabs."""
	only_for(MEETING_ROLES)
	if view == FOLLOW_UPS_DUE:
		filters = {"status": DONE, "follow_up_sent": 0}
	elif view == AWAITING_ANSWER:
		filters = AWAITING_ANSWER_FILTERS
	else:
		frappe.throw(_("Unknown view {0}").format(view))
	rows = frappe.get_list(MEETING_LOG, filters=filters, fields=ROW_FIELDS, limit_page_length=0)
	# oldest follow-up date first, meetings without one after those with one
	rows.sort(
		key=lambda r: (
			r.follow_up_date is None,
			r.follow_up_date or getdate(r.meeting_date),
			r.meeting_date,
			r.time_slot or "",
		)
	)
	return with_lead_status(rows)


def with_lead_status(rows: list) -> list:
	statuses = dict(
		frappe.get_all(
			CONTACT,
			filters={"name": ["in", list({r.lead for r in rows if r.lead}) or [""]]},
			fields=["name", "status"],
			as_list=True,
		)
	)
	for row in rows:
		row["lead_status"] = statuses.get(row.lead)
	return rows


@frappe.whitelist(methods=["POST"])
def save_rows(rows) -> list[dict]:
	"""Create or update a Meeting Log per row. Each row is saved on its own, so one row's error
	never stops the others: [{"key", "ok": True, "row"}] or [{"key", "ok": False, "error"}]."""
	only_for(MEETING_ROLES)
	rows = frappe.parse_json(rows)
	if len(rows) > MAX_ROWS_PER_SAVE:
		frappe.throw(_("Save at most {0} rows at a time.").format(MAX_ROWS_PER_SAVE))
	return [save_row(row) for row in rows]


def save_row(row: dict) -> dict:
	key = row.get("key")
	values = {field: row[field] for field in SAVE_FIELDS if field in row}
	frappe.clear_messages()
	frappe.db.savepoint(SAVEPOINT)
	try:
		if row.get("name"):
			doc = frappe.get_doc(MEETING_LOG, row["name"])
			doc.update(values)
			doc.save()
		else:
			doc = frappe.get_doc({"doctype": MEETING_LOG, **values}).insert()
	except (frappe.ValidationError, frappe.PermissionError) as e:
		# undo the row, including a lead it created
		frappe.db.rollback(save_point=SAVEPOINT)
		error = error_text(e)
		frappe.clear_messages()
		return {"key": key, "ok": False, "error": error}
	saved = frappe._dict({field: doc.get(field) for field in ROW_FIELDS})
	return {"key": key, "ok": True, "row": with_lead_status([saved])[0]}


def error_text(e: Exception) -> str:
	"""The message the user would have seen for `e`, as plain text."""
	messages = [frappe.parse_json(m) if isinstance(m, str) else m for m in frappe.local.message_log]
	message = messages[-1].get("message") if messages and isinstance(messages[-1], dict) else str(e)
	return html.unescape(strip_html_tags(str(message).replace("<br>", " "))).strip() or _("Not saved")


def export_rows(date: str | None = None) -> list[list]:
	"""The day as the spreadsheet had it: a header row, then a row per meeting and per empty slot."""
	rows = [EXPORT_HEADERS]
	day = load_day(date)
	for slot in day["slots"]:
		for meeting in slot["meetings"] or [frappe._dict(time_slot=slot["time_slot"])]:
			cells = [getdate(day["date"]).strftime("%-d-%b-%y")]
			for field, _label in SHEET_COLUMNS:
				value = meeting.get(field)
				if field == "follow_up_sent":
					value = _("Yes") if value else ""
				elif field == "follow_up_date" and value:
					value = getdate(value).strftime("%-d-%b-%y")
				cells.append(value or "")
			rows.append(cells)
	return rows


@frappe.whitelist()
def export_day(date: str | None = None):
	"""XLSX download of the day shown on the sheet."""
	from frappe.utils.xlsxutils import make_xlsx

	only_for(MEETING_ROLES)
	day = getdate(date or today())
	frappe.response["filename"] = f"meetings-{day}.xlsx"
	frappe.response["filecontent"] = make_xlsx(export_rows(str(day)), "Meetings").getvalue()
	frappe.response["type"] = "binary"
