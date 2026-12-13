# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Seeding (teams, the Daily Meetings v1 template) and the downloadable template XLSX. Every
seed is idempotent and leaves what people edited alone."""

import io

import frappe
from frappe import _

from vertex_outreach.operations.importer import DEFAULT_TEMPLATE, IMPORT_TEMPLATE, TARGETS
from vertex_outreach.operations.normalize import MEETING_TYPES, STATUSES, split_headers

TEAM = "Team"
DEFAULT_TEAMS = ("Team 1", "Team 2", "Team 3", "Team 4")
TEMPLATE_ROWS = 1000


def teams() -> list[str]:
	"""Active teams, by name."""
	return frappe.get_all(TEAM, filters={"active": 1}, pluck="name", order_by="name")


def team_leads() -> dict[str, dict]:
	"""{team: {"lead", "lead_name", "it_partner", "it_partner_name", "label", "lead_line"}} for every
	team in one query. The label is Team.display_name ("Gilbert's team"), else the team's own name;
	lead_line is "Lead: Dorothy" (shown underneath)."""
	rows = frappe.db.sql(
		"""select t.`name`, t.`team_lead`, t.`it_partner`, t.`display_name`,
			l.`full_name` as lead_full, p.`full_name` as partner_full
		from `tabTeam` t
		left join `tabUser` l on l.`name` = t.`team_lead`
		left join `tabUser` p on p.`name` = t.`it_partner`""",
		as_dict=True,
	)
	out = {}
	for r in rows:
		lead_name = (r.lead_full or r.team_lead) if r.team_lead else None
		partner_name = (r.partner_full or r.it_partner) if r.it_partner else None
		out[r.name] = {
			"lead": r.team_lead,
			"lead_name": lead_name,
			"it_partner": r.it_partner,
			"it_partner_name": partner_name,
			"label": team_label(r.name, lead_name, partner_name, r.display_name),
			"lead_line": _("Lead: {0}").format(first_name(lead_name)) if lead_name else "",
		}
	return out


BADGE_COLOURS = 8  # .vx-av.t0 … .t7 in the stylesheet


def _initial(name: str | None) -> str:
	word = (name or "").strip().split("@")[0].replace(".", " ").split()
	return word[0][0].upper() if word else ""


def team_badges(leads: dict | None = None) -> dict[str, dict]:
	"""{team: {"text", "colour"}}: a badge no two teams share (live, 13 Dec: "Jude's team" and "Jordan's team"
	were both "JT"). The first two letters of the name the team goes by ("Jude's team" -> JU); on a clash the
	lead's and IT partner's initials, the lead's first two letters, then a number. Each team has its own colour
	(in name order)."""
	leads = leads if leads is not None else team_leads()
	out, used = {}, set()
	for i, team in enumerate(sorted(leads)):
		x = leads[team]
		lead, partner = x.get("lead_name") or "", x.get("it_partner_name") or ""
		label_words = [w for w in (x.get("label") or team).replace("'s", "").split() if w.lower() != "team"]
		options = [
			# the name people know the team by first: "Jude's team" -> JU, "Jordan's team" -> JO
			label_words[0][:2].upper() if label_words else "",
			(_initial(lead) + _initial(partner)) if lead and partner else "",
			_initial(lead) + (lead.split()[0][1:2].upper() if lead.split() else ""),
			"".join(_initial(w) for w in label_words[:2]),
			team[:2].upper(),
		]
		text = next((o for o in options if len(o) >= 2 and o not in used), None)
		if not text:
			base = next((o for o in options if o), team[:1].upper() or "T")
			n = 2
			while f"{base[:2]}{n}" in used:
				n += 1
			text = f"{base[:2]}{n}"
		used.add(text)
		out[team] = {"text": text, "colour": i % BADGE_COLOURS}
	return out


def team_labels() -> dict[str, str]:
	"""{team: "<lead first name>'s team"}, or the stored name for a team without a lead."""
	from vertex_outreach.operations import metrics

	return metrics.shared(("team_labels",), lambda: {t: x["label"] for t, x in team_leads().items()})


def display_team(team: str | None) -> str:
	return team_labels().get(team, team) if team else ""


def full_names_of(users) -> dict[str, str]:
	users = [u for u in users if u]
	return dict(frappe.get_all("User", filters={"name": ["in", users or [""]]}, fields=["name", "full_name"],
		as_list=True))


def first_name(name: str | None) -> str:
	return (name or "").split("@")[0].split()[0] if (name or "").strip() else ""


def team_label(team: str, lead_name: str | None = None, partner_name: str | None = None,
	display_name: str | None = None) -> str:
	"""Team.display_name, else the team's own name. Never worked out from a person: teams are named after
	their IT partner and led by their scraper lead, so the lead's name is not the team's (DECISIONS: P9)."""
	return (display_name or "").strip() or team


@frappe.whitelist()
def get_teams() -> list[str]:
	return teams()


def seed_teams():
	"""Four teams on a new site; never touches a site that has any."""
	if frappe.db.count(TEAM):
		return
	for team in DEFAULT_TEAMS:
		frappe.get_doc({"doctype": TEAM, "team_name": team, "active": 1}).insert(ignore_permissions=True)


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


def seed_report_template():
	"""The template behind reports sent from My Work ("Send today's report"): its own, so an Excel
	upload and a report sent from My Work never take each other's rows out."""
	from vertex_outreach.operations.daily_report import TEMPLATE

	if frappe.db.exists(IMPORT_TEMPLATE, TEMPLATE):
		return
	frappe.get_doc(
		{
			"doctype": IMPORT_TEMPLATE,
			"template_name": TEMPLATE,
			"source_kind": "Upload",
			"header_row": 1,
			"columns": [
				{"target_field": target, "accepted_headers": "\n".join([header, *others])}
				for target, (header, others) in TARGETS.items()
			],
		}
	).insert(ignore_permissions=True)


def after_migrate():
	seed_teams()
	seed_template()
	seed_report_template()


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
