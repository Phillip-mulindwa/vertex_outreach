# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Daily report import: read the file, map its columns by header name, check each row, and hand
good rows to distribute.py. Runs as a background job (process_import), one transaction per row.

A row's key is a hash of its date, staff user, partner (email, else WhatsApp), meeting type and
time (or, without a time, how many rows before it in the file have the same date, staff, partner
and type). The same key on a later upload updates the same records instead of adding new ones.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time

import frappe
from frappe import _
from frappe.utils import escape_html, get_url, get_url_to_form, getdate, today

from vertex_outreach.identifiers import extract_tables
from vertex_outreach.operations import normalize as N
from vertex_outreach.operations.distribute import remove_win
from vertex_outreach.operations.scope import STAFF_PROFILE

REPORT_IMPORT = "Report Import"
IMPORT_ROW = "Report Import Row"
IMPORT_TEMPLATE = "Import Template"
DEFAULT_TEMPLATE = "Daily Meetings v1"
JOB_TIMEOUT = 60 * 60
HEADER_SCAN_ROWS = 20

# Row statuses
IMPORTED, UPDATED, WARNING, ERROR, DUPLICATE, REMOVED = (
	"Imported",
	"Updated",
	"Warning",
	"Error",
	"Duplicate",
	"Removed from source",
)
COUNTED_ROW_STATUSES = (IMPORTED, UPDATED, WARNING)
# Report Import statuses
QUEUED, PROCESSING, DONE, DONE_WITH_ERRORS, FAILED, SKIPPED = (
	"Queued",
	"Processing",
	"Done",
	"Done with errors",
	"Failed",
	"Skipped",
)

# target field -> (header in the downloadable template, other accepted headers)
TARGETS = {
	"date": ("Date", ["Meeting date", "Day"]),
	"staff": ("Staff", ["Staff name", "Name", "Done by", "Contacted by", "Team member"]),
	"company": ("Company", ["Company name", "Organisation", "Organization", "Partner"]),
	"email": ("Email", ["Email address", "E-mail"]),
	"whatsapp": ("WhatsApp", ["WhatsApp number", "Phone", "Number", "Contact number", "Mobile"]),
	"meeting_type": ("Meeting type", ["Type", "Meeting"]),
	"status": ("Status", ["Meeting status"]),
	"outcome": ("Outcome", ["Result", "Notes"]),
	"sla_signed": ("SLA signed", ["SLA", "Signed SLA"]),
	"portal_given": ("Portal given", ["Portal access", "Portal access given", "Portal"]),
	"next_action": ("Next action", ["Next step", "Action"]),
	"next_action_date": ("Next action date", ["Next step date", "Follow-up date", "Due date"]),
	"time": ("Time", ["Meeting time", "Start time"]),
}
REQUIRED_TARGETS = ("date", "staff", "meeting_type", "status")


class ImportFailure(Exception):
	"""The whole file can't be imported (no header row, a required column missing...)."""


@dataclass
class ParsedRow:
	row_number: int
	raw: dict
	cells: dict
	date: date | None = None
	time: time | None = None
	staff: str | None = None
	staff_name: str | None = None
	company: str | None = None
	email: str | None = None
	whatsapp: str | None = None
	meeting_type: str | None = None
	status: str | None = None
	outcome: str | None = None
	sla_signed: bool = False
	portal_given: bool = False
	next_action: str | None = None
	next_action_date: date | None = None
	errors: list = field(default_factory=list)
	warnings: list = field(default_factory=list)
	row_key: str | None = None

	@property
	def identity(self) -> str | None:
		return self.email or self.whatsapp


# Reading the file
# ----------------


def read_rows(filename: str, content: bytes | str, sheet_name: str | None = None) -> list[tuple]:
	"""The rows of the template's sheet (or the first sheet) of an XLSX, or of a CSV."""
	ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
	if ext in ("xlsx", "xlsm"):
		from openpyxl import load_workbook

		data = content.encode("utf-8") if isinstance(content, str) else content
		wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
		try:
			ws = wb.worksheets[0]
			if sheet_name:
				wanted = N.key(sheet_name)
				ws = next((s for s in wb.worksheets if N.key(s.title) == wanted), ws)
			return list(ws.iter_rows(values_only=True))
		finally:
			wb.close()
	if ext == "csv":
		return extract_tables(filename, content)[0]
	raise ImportFailure(_("Upload an XLSX or CSV file, not {0}.").format(filename))


def accepted_headers(template) -> dict[str, set[str]]:
	"""target field -> the header keys that mean it (the target's own name is always one)."""
	accepted: dict[str, set[str]] = defaultdict(set)
	for column in template.columns:
		accepted[column.target_field].add(N.key(column.target_field))
		accepted[column.target_field].update(N.key(h) for h in N.split_headers(column.accepted_headers))
	return accepted


def map_headers(header: tuple, accepted: dict[str, set[str]]) -> dict[str, int]:
	"""{target field: column index} for one header row. Matched by name only; the first column
	with a name wins, so column order never matters."""
	by_key = {k: target for target, keys in accepted.items() for k in keys}
	columns: dict[str, int] = {}
	for index, cell in enumerate(header):
		target = by_key.get(N.key(cell))
		if target and target not in columns:
			columns[target] = index
	return columns


def _missing(columns: dict[str, int], accepted) -> list[str]:
	missing = [t for t in REQUIRED_TARGETS if t in accepted and t not in columns]
	if "email" not in columns and "whatsapp" not in columns:
		missing.append("email or whatsapp")
	return missing


def find_header(rows: list[tuple], accepted, header_row: int | None = None) -> tuple[int, dict[str, int]]:
	"""(row index, columns). Tries the template's header row, then the first 20 rows."""
	candidates = []
	if header_row and 0 < header_row <= len(rows):
		candidates.append(header_row - 1)
	candidates += [i for i in range(min(HEADER_SCAN_ROWS, len(rows))) if i not in candidates]
	best = None
	for i in candidates:
		columns = map_headers(rows[i], accepted)
		if not _missing(columns, accepted):
			return i, columns
		if best is None or len(columns) > len(best[1]):
			best = (i, columns)
	missing = _missing(best[1], accepted) if best else list(REQUIRED_TARGETS)
	raise ImportFailure(
		_(
			"No header row with these columns was found: {0}. Columns are matched by their header name."
		).format(
			", ".join(missing)
		)
	)


# Matching people and partners
# ----------------------------


class StaffMatcher:
	"""Finds the user a name in a sheet means: a Staff Profile's alias, full name or user, then an
	enabled user's full name or email. Case, spaces and punctuation are ignored."""

	def __init__(self):
		self.profiles: dict[str, set[str]] = defaultdict(set)
		self.users: dict[str, set[str]] = defaultdict(set)
		self.full_names: dict[str, str] = {}
		for p in frappe.get_all(STAFF_PROFILE, fields=["name", "user", "full_name"]):
			for value in (p.user, p.full_name):
				if value:
					self.profiles[N.key(value)].add(p.user)
			self.full_names[p.user] = p.full_name
		for a in frappe.get_all(
			"Staff Alias", filters={"parenttype": STAFF_PROFILE}, fields=["parent", "alias"]
		):
			if a.alias:
				self.profiles[N.key(a.alias)].add(a.parent)
		for u in frappe.get_all(
			"User",
			filters={
				"enabled": 1,
				"user_type": "System User",
				"name": ["not in", ["Administrator", "Guest"]],
			},
			fields=["name", "full_name"],
		):
			for value in (u.name, u.full_name):
				if value:
					self.users[N.key(value)].add(u.name)
			self.full_names.setdefault(u.name, u.full_name)

	def match(self, name) -> tuple[str | None, str | None]:
		"""(user, None) or (None, problem)."""
		raw = N.text(name)
		if not raw:
			return None, _("Staff is empty")
		k = N.key(raw)
		found = self.profiles.get(k) or self.users.get(k) or set()
		if len(found) == 1:
			return next(iter(found)), None
		if len(found) > 1:
			return None, _(
				"Staff '{0}' matches more than one person: {1}. Add an alias to a Staff Profile."
			).format(
				raw, ", ".join(sorted(found))
			)
		return None, _("Unknown staff '{0}'. Add it as an alias on their Staff Profile.").format(raw)


def match_staff_quietly(name: str | None) -> str | None:
	"""The user `name` means, or None. For filling Meeting Log.staff from Contacted by."""
	if not N.text(name):
		return None
	user, _problem = StaffMatcher().match(name)
	return user


# Rows
# ----


def parse_row(row_number: int, row: tuple, header: tuple, columns: dict[str, int], staff: StaffMatcher):
	"""A ParsedRow with its errors and the warnings that need no database; None for a blank row."""

	def cell(target):
		index = columns.get(target)
		return row[index] if index is not None and index < len(row) else None

	if not any(N.text(v) for v in row):
		return None
	raw = {
		N.text(h) or f"Column {i + 1}": _json_value(row[i] if i < len(row) else None)
		for i, h in enumerate(header)
	}
	parsed = ParsedRow(row_number=row_number, raw=raw, cells={t: cell(t) for t in columns})
	errors, warnings = parsed.errors, parsed.warnings

	try:
		parsed.date = N.parse_date(cell("date"))
		if not parsed.date:
			errors.append(_("Date is missing"))
		elif parsed.date > getdate(today()):
			errors.append(_("Date {0} is in the future").format(parsed.date.strftime("%d/%m/%Y")))
	except ValueError as e:
		errors.append(str(e))

	parsed.staff, problem = staff.match(cell("staff"))
	if problem:
		errors.append(problem)
	else:
		parsed.staff_name = staff.full_names.get(parsed.staff) or parsed.staff

	meeting_type = N.text(cell("meeting_type"))
	parsed.meeting_type = N.parse_meeting_type(meeting_type)
	if not meeting_type:
		errors.append(_("Meeting type is missing (New, Second or Follow-up)"))
	elif not parsed.meeting_type:
		errors.append(_("Meeting type '{0}' is not New, Second or Follow-up").format(meeting_type))

	status = N.text(cell("status"))
	parsed.status = N.parse_status(status)
	if not status:
		errors.append(_("Status is missing (Held, No-show, Rescheduled or Cancelled)"))
	elif not parsed.status:
		errors.append(_("Status '{0}' is not Held, No-show, Rescheduled or Cancelled").format(status))

	parsed.email, problem = N.parse_email(cell("email"))
	if problem:
		warnings.append(problem)
	parsed.whatsapp, problem = N.parse_phone(cell("whatsapp"))
	if problem:
		warnings.append(problem)
	if not parsed.identity:
		errors.append(_("No valid email or WhatsApp number to identify the partner"))

	parsed.company = N.text(cell("company")) or None
	parsed.outcome = N.text(cell("outcome")) or None
	parsed.next_action = N.text(cell("next_action")) or None
	for target in ("sla_signed", "portal_given"):
		value, problem = N.parse_bool(cell(target))
		setattr(parsed, target, value)
		if problem:
			warnings.append(f"{TARGETS[target][0]}: {problem}")
	try:
		parsed.next_action_date = N.parse_date(cell("next_action_date"))
	except ValueError as e:
		warnings.append(_("Next action date: {0}").format(e))
	if N.text(cell("time")):
		parsed.time = N.parse_time(cell("time"))
		if not parsed.time:
			warnings.append(_("Time '{0}' could not be read").format(N.text(cell("time"))))
	return parsed


def _json_value(value):
	if isinstance(value, datetime | date | time):
		return value.isoformat()
	return value


def row_key(row: ParsedRow, position: int) -> str:
	parts = [
		row.date.isoformat(),
		row.staff.lower(),
		row.identity.lower(),
		row.meeting_type,
		row.time.strftime("%H:%M") if row.time else f"#{position}",
	]
	return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def assign_keys(rows: list[ParsedRow]):
	"""Set row_key on every row without errors. Without a time, the key holds the row's position
	among the file's rows with the same date, staff, partner and meeting type."""
	positions: Counter = Counter()
	for row in rows:
		if row.errors:
			continue
		group = (row.date, row.staff, row.identity, row.meeting_type)
		if not row.time:
			positions[group] += 1
		row.row_key = row_key(row, positions[group])


# The job
# -------


def enqueue(name: str):
	frappe.enqueue(
		"vertex_outreach.operations.importer.process_import",
		queue="long",
		timeout=JOB_TIMEOUT,
		enqueue_after_commit=True,
		job_id=f"report_import::{name}",
		deduplicate=True,
		name=name,
	)


def _commit():
	# one transaction per row; tests keep everything in one transaction they roll back
	if not frappe.flags.in_test:
		frappe.db.commit()


def _rollback():
	if frappe.flags.in_test:
		frappe.db.rollback(save_point="report_import_job")
	else:
		frappe.db.rollback()


def file_content(doc) -> tuple[str, bytes]:
	file_name = frappe.db.get_value(
		"File",
		{"file_url": doc.file, "attached_to_doctype": doc.doctype, "attached_to_name": doc.name},
		"name",
	) or frappe.db.get_value("File", {"file_url": doc.file}, "name", order_by="creation desc")
	if not file_name:
		raise ImportFailure(_("The attached file {0} was not found.").format(doc.file))
	file_doc = frappe.get_doc("File", file_name)
	content = file_doc.get_content()
	if isinstance(content, str):
		content = content.encode("utf-8")
	return file_doc.file_name or doc.file, content


def fingerprint(content: bytes) -> str:
	return hashlib.sha256(content).hexdigest()


def identical_import(doc, digest: str) -> str | None:
	"""An earlier import of the same template with this exact file."""
	return frappe.db.get_value(
		REPORT_IMPORT,
		{
			"source_fingerprint": digest,
			"template": doc.template,
			"name": ["!=", doc.name],
			"status": ["in", [QUEUED, PROCESSING, DONE, DONE_WITH_ERRORS]],
			"creation": ["<=", doc.creation],
		},
		"name",
		order_by="creation asc",
	)


def process_import(name: str):
	"""Background job: read, check and distribute every row of a Report Import."""
	from vertex_outreach.operations import metrics

	doc = frappe.get_doc(REPORT_IMPORT, name)
	if frappe.flags.in_test:
		frappe.db.savepoint("report_import_job")
	try:
		filename, content = file_content(doc)
		digest = fingerprint(content)
		earlier = identical_import(doc, digest)
		if earlier:
			doc.db_set(
				{"status": SKIPPED, "source_fingerprint": digest, "identical_to": earlier, "error_log": None},
				notify=True,
			)
			_commit()
			return
		doc.db_set({"status": PROCESSING, "source_fingerprint": digest}, notify=True)
		_commit()
		counts = import_rows(doc, filename, content)
		doc.db_set(
			{
				"status": DONE_WITH_ERRORS if counts["errors"] else DONE,
				"error_log": None,
				**counts,
			},
			notify=True,
		)
		_commit()
	except Exception as e:
		_rollback()
		message = str(e) if isinstance(e, ImportFailure) else frappe.get_traceback()
		doc.db_set({"status": FAILED, "error_log": message}, notify=True)
		_commit()
	finally:
		metrics.clear_cache()
	frappe.publish_realtime("vo_operations_refresh", {"report_import": name})
	doc.reload()
	notify_uploader(doc)


def import_rows(doc, filename: str, content: bytes) -> dict:
	from vertex_outreach.operations.distribute import distribute

	template = frappe.get_doc(IMPORT_TEMPLATE, doc.template)
	if template.source_kind != "Upload":
		raise ImportFailure(_("Only uploaded files can be imported for now."))
	rows = read_rows(filename, content, template.sheet_name)
	header_index, columns = find_header(rows, accepted_headers(template), template.header_row)
	header = rows[header_index]
	staff = StaffMatcher()

	counts = Counter()
	parsed_rows: list[ParsedRow] = []
	for offset, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
		parsed = parse_row(offset, row, header, columns, staff)
		if parsed is None:
			counts["skipped"] += 1
			continue
		parsed_rows.append(parsed)
	counts["rows_total"] = len(parsed_rows)
	assign_keys(parsed_rows)

	seen: dict[str, int] = {}
	# by date, so a Second meeting is checked after the New one in the same file
	for parsed in sorted(parsed_rows, key=lambda r: (r.date or date.max, r.row_number)):
		if parsed.errors:
			_save_row(doc, parsed, ERROR)
			counts["errors"] += 1
			_commit()
			continue
		if parsed.row_key in seen:
			parsed.warnings = [_("Same meeting as row {0}, so it was skipped").format(seen[parsed.row_key])]
			_save_row(doc, parsed, DUPLICATE)
			counts["skipped"] += 1
			_commit()
			continue
		seen[parsed.row_key] = parsed.row_number
		frappe.db.savepoint("report_import_row")
		try:
			ensure_staff_profile(parsed.staff, template.default_team)
			result = distribute(parsed, doc)
		except Exception as e:
			frappe.db.rollback(save_point="report_import_row")
			parsed.errors.append(_error_text(e))
			frappe.clear_messages()
			_save_row(doc, parsed, ERROR)
			counts["errors"] += 1
			_commit()
			continue
		status = WARNING if parsed.warnings else (UPDATED if result["updated"] else IMPORTED)
		_save_row(doc, parsed, status, result)
		counts["updated" if result["updated"] else "imported"] += 1
		if parsed.warnings:
			counts["warnings"] += 1
		_commit()

	dates = [r.date for r in parsed_rows if r.date and not r.errors]
	counts["removed"] = mark_removed_from_source(doc, parsed_rows)
	_commit()
	result = {
		k: counts.get(k, 0)
		for k in ("rows_total", "imported", "updated", "skipped", "errors", "warnings", "removed")
	}
	result["date_from"] = min(dates) if dates else None
	result["date_to"] = max(dates) if dates else None
	return result


def _error_text(e: Exception) -> str:
	from vertex_outreach.meetings import error_text

	return error_text(e) if isinstance(e, frappe.ValidationError) else f"{type(e).__name__}: {e}"


def ensure_staff_profile(user: str, team: str | None):
	"""Staff named in a report get a Staff Profile (in the template's default team) if they have none.

	Only for an existing, enabled user: the row's name was already matched to one by StaffMatcher, and
	a name that matches nobody is an "Unknown staff" error. Never creates a user."""
	if frappe.db.exists(STAFF_PROFILE, {"user": user}):
		return
	if not frappe.db.get_value("User", {"name": user, "enabled": 1}, "name"):
		frappe.throw(_("Unknown staff '{0}'. Add it as an alias on their Staff Profile.").format(user))
	frappe.get_doc(
		{"doctype": STAFF_PROFILE, "user": user, "team": team or None, "status": "Active"}
	).insert(ignore_permissions=True)


def _save_row(doc, parsed: ParsedRow, status: str, result: dict | None = None):
	result = result or {}
	messages = [*parsed.errors, *parsed.warnings]
	row = frappe.get_doc(
		{
			"doctype": IMPORT_ROW,
			"report_import": doc.name,
			"template": doc.template,
			"row_number": parsed.row_number,
			"status": status,
			"action": (
				("Updated" if result.get("updated") else "Inserted") if status == WARNING else None
			),
			"messages": "\n".join(messages) or None,
			"row_key": parsed.row_key,
			"row_date": parsed.date,
			"staff": parsed.staff,
			"company": result.get("company") or parsed.company,
			"partner": result.get("partner"),
			"meeting_log": result.get("meeting_log"),
			"sla_win": result.get("sla_win"),
			"portal_win": result.get("portal_win"),
			"todo": result.get("todo"),
			"raw_json": json.dumps(parsed.raw, default=str, ensure_ascii=False),
		}
	)
	row.insert(ignore_permissions=True)
	links = (("Meeting Log", "meeting_log"), ("Partner Win", "sla_win"), ("Partner Win", "portal_win"))
	for doctype, link in links:
		if result.get(link):
			frappe.db.set_value(doctype, result[link], "source_import_row", row.name, update_modified=False)
	return row


# Removed from source
# -------------------


def mark_removed_from_source(doc, parsed_rows: list[ParsedRow]) -> int:
	"""Rows of earlier uploads of this template, for a staff member and date this upload covers,
	whose key is missing from it: marked Removed from source, and their records stop counting.
	Nothing is deleted."""
	pairs = {(r.staff, r.date) for r in parsed_rows if not r.errors and r.row_key}
	if not pairs:
		return 0
	keys_now = {r.row_key for r in parsed_rows if r.row_key}
	staff = sorted({s for s, _d in pairs})
	dates = [d for _s, d in pairs]
	earlier = frappe.get_all(
		IMPORT_ROW,
		filters={
			"template": doc.template,
			"report_import": ["!=", doc.name],
			"status": ["in", COUNTED_ROW_STATUSES],
			"staff": ["in", staff],
			"row_date": ["between", [min(dates), max(dates)]],
			"creation": ["<", doc.creation],
		},
		fields=["name", "row_key", "staff", "row_date", "todo"],
	)
	gone = [r for r in earlier if (r.staff, getdate(r.row_date)) in pairs and r.row_key not in keys_now]
	for r in gone:
		frappe.db.set_value(
			IMPORT_ROW,
			r.name,
			{"status": REMOVED, "messages": _("Missing from {0}").format(doc.name)},
			update_modified=False,
		)
	gone_keys = sorted({r.row_key for r in gone})
	if gone_keys:
		for name in frappe.get_all("Meeting Log", filters={"import_row_key": ["in", gone_keys]}, pluck="name"):
			frappe.db.set_value("Meeting Log", name, "removed_from_source", 1)
		for name in frappe.get_all("Partner Win", filters={"import_row_key": ["in", gone_keys]}, pluck="name"):
			remove_win(name)
		for todo in {r.todo for r in gone if r.todo}:
			if frappe.db.get_value("ToDo", todo, "status") == "Open":
				frappe.db.set_value("ToDo", todo, "status", "Cancelled")
	return len(gone_keys)


# Feedback
# --------


@frappe.whitelist()
def problem_rows(name: str) -> list[dict]:
	"""The form's table: rows with errors or warnings, in file order."""
	frappe.get_doc(REPORT_IMPORT, name).check_permission("read")
	return frappe.get_all(
		IMPORT_ROW,
		filters={"report_import": name, "status": ["in", [ERROR, WARNING, DUPLICATE]]},
		fields=["name", "row_number", "status", "messages", "company"],
		order_by="row_number asc",
		ignore_permissions=True,
	)


@frappe.whitelist(methods=["POST"])
def process_again(name: str):
	"""The form's button for an import that failed: queue it again."""
	doc = frappe.get_doc(REPORT_IMPORT, name)
	doc.check_permission("write")
	if doc.status != FAILED:
		frappe.throw(_("Only a failed import can be processed again."))
	doc.db_set({"status": QUEUED, "error_log": None})
	enqueue(name)


def has_outgoing_email() -> bool:
	return bool(frappe.db.exists("Email Account", {"enable_outgoing": 1}))


def notify_uploader(doc):
	"""Email the uploader a short summary, if an outgoing email account exists."""
	recipient = doc.uploaded_by or doc.owner
	if not recipient or "@" not in recipient or not has_outgoing_email():
		return
	try:
		if doc.status == SKIPPED:
			summary = _("This file was already imported as {0}, so nothing was imported again.").format(
				doc.identical_to
			)
		elif doc.status == FAILED:
			last_line = (doc.error_log or "").strip().splitlines()[-1:] or [""]
			summary = _("The import failed: {0}").format(escape_html(last_line[0]))
		else:
			summary = _(
				"{0} rows: {1} imported, {2} updated, {3} skipped, {4} with errors, {5} with warnings."
			).format(doc.rows_total, doc.imported, doc.updated, doc.skipped, doc.errors, doc.warnings)
		from vertex_outreach.access import MY_WORK_ROUTE, lands_on_my_work

		# staff see their upload's result on My Work, never the Report Import form
		staff = lands_on_my_work(recipient)
		link = (get_url(MY_WORK_ROUTE), _("Open My Work")) if staff else (
			get_url_to_form(REPORT_IMPORT, doc.name), _("Open the import"))
		subject = _("Your daily report: {0}").format(_(doc.status)) if staff else _("Daily report {0}: {1}").format(
			doc.name, _(doc.status))
		frappe.sendmail(
			recipients=[recipient],
			subject=subject,
			message=f"<p>{summary}</p><p><a href='{link[0]}'>{link[1]}</a></p>",
			reference_doctype=REPORT_IMPORT,
			reference_name=doc.name,
		)
		_commit()
	except Exception:
		frappe.log_error(title=f"Report Import {doc.name}: summary email")
