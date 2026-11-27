# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Seeding (teams, the Daily Meetings v1 template) and the downloadable template XLSX. Every
seed is idempotent and leaves what people edited alone."""

import io

import frappe
from frappe import _

from vertex_outreach.contacts import SETTINGS
from vertex_outreach.operations.importer import DEFAULT_TEMPLATE, IMPORT_TEMPLATE, TARGETS
from vertex_outreach.operations.normalize import MEETING_TYPES, STATUSES, split_headers

TEAMS = "teams"
DEFAULT_TEAMS = ("Team 1", "Team 2", "Team 3", "Team 4")
TEMPLATE_ROWS = 1000


def teams() -> list[str]:
	settings = frappe.get_cached_doc(SETTINGS)
	return [row.value for row in settings.get(TEAMS) or [] if row.value]


@frappe.whitelist()
def get_teams() -> list[str]:
	return teams()


def seed_teams():
	settings = frappe.get_single(SETTINGS)
	if settings.get(TEAMS):
		return
	for team in DEFAULT_TEAMS:
		settings.append(TEAMS, {"value": team})
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)


def seed_template():
	"""The Daily Meetings v1 template, created once."""
	if frappe.db.exists(IMPORT_TEMPLATE, DEFAULT_TEMPLATE):
		return
	doc = frappe.get_doc(
		{
			"doctype": IMPORT_TEMPLATE,
			"template_name": DEFAULT_TEMPLATE,
			"source_kind": "Upload",
			"header_row": 1,
			"columns": [
				{"target_field": target, "accepted_headers": "\n".join([header, *others])}
				for target, (header, others) in TARGETS.items()
			],
		}
	)
	doc.insert(ignore_permissions=True)


def after_migrate():
	seed_teams()
	seed_template()


# The template XLSX
# -----------------


def template_xlsx(template_name: str) -> bytes:
	"""A ready-made sheet: the template's headers (row 1, locked and frozen), dropdowns for meeting
	type, status and the yes/no columns, and dates formatted day first."""
	from openpyxl import Workbook
	from openpyxl.styles import Font, PatternFill, Protection
	from openpyxl.utils import get_column_letter
	from openpyxl.worksheet.datavalidation import DataValidation

	template = frappe.get_doc(IMPORT_TEMPLATE, template_name)
	wb = Workbook()
	ws = wb.active
	ws.title = (template.sheet_name or "Daily report")[:31]
	targets = [c.target_field for c in template.columns]
	lists = {
		"meeting_type": MEETING_TYPES,
		"status": STATUSES,
		"sla_signed": ("Yes", "No"),
		"portal_given": ("Yes", "No"),
	}
	last = TEMPLATE_ROWS + 1
	for index, column in enumerate(template.columns, start=1):
		accepted = split_headers(column.accepted_headers)
		header = accepted[0] if accepted else TARGETS.get(column.target_field, (column.target_field,))[0]
		cell = ws.cell(row=1, column=index, value=header)
		cell.font = Font(bold=True, color="FFFFFF")
		cell.fill = PatternFill("solid", fgColor="1F4E79")
		letter = get_column_letter(index)
		ws.column_dimensions[letter].width = max(14, len(header) + 4)
		for row in range(2, last + 1):
			ws.cell(row=row, column=index).protection = Protection(locked=False)
		if column.target_field in ("date", "next_action_date"):
			for row in range(2, last + 1):
				ws.cell(row=row, column=index).number_format = "DD/MM/YYYY"
		if column.target_field in lists:
			dv = DataValidation(
				type="list",
				formula1='"' + ",".join(lists[column.target_field]) + '"',
				allow_blank=column.target_field in ("sla_signed", "portal_given"),
				showErrorMessage=True,
				errorTitle=_("Pick from the list"),
				error=_("Choose one of: {0}").format(", ".join(lists[column.target_field])),
			)
			ws.add_data_validation(dv)
			dv.add(f"{letter}2:{letter}{last}")
	ws.freeze_panes = "A2"
	# the header row is locked; everything below it stays editable, sortable and filterable
	ws.protection.sheet = True
	allowed = ("formatCells", "formatColumns", "formatRows", "sort", "autoFilter", "insertRows", "deleteRows")
	for option in allowed:
		setattr(ws.protection, option, False)
	if targets:
		ws.auto_filter.ref = f"A1:{get_column_letter(len(targets))}{last}"
	buf = io.BytesIO()
	wb.save(buf)
	return buf.getvalue()


@frappe.whitelist()
def download_template(template: str = DEFAULT_TEMPLATE):
	frappe.get_doc(IMPORT_TEMPLATE, template).check_permission("read")
	frappe.response["filename"] = f"{template}.xlsx"
	frappe.response["filecontent"] = template_xlsx(template)
	frappe.response["type"] = "binary"
