# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Send today's report: the team's day on one screen of My Work, sent in one go.

The screen starts with the team's meetings already booked for the report date and what was
recorded during the day (Log a meeting, Mark SLAs and portal). More companies come from a pasted
list, matched exactly like My Work's paste list: by email or WhatsApp, a name only as a choice to
pick from. One row per company: what happened (Held, No-show, Rescheduled), the meeting type (set
from the company's history), SLA signed and Portal given.

Sending saves each row in its own transaction, idempotently by the row's key (team, date,
company), with the same rules as a daily report upload (distribute.py): the Meeting Log is
updated or added, never twice; a ticked SLA or portal becomes a Partner Win (source Daily report)
unless the team already has it counted; a company counted for another team goes to the review
list; portal only after an SLA; only Held meetings count. The send is kept as a Report Import of
its own template, with a row per company, so "Report in" and every number come from metrics.py as
for an upload. Sending the same date again the same day changes what was sent: rows taken out
stop counting, nothing is added twice, and every change is in the records' version history.

Excel upload stays as the other way to report."""

import csv
import hashlib
import io
import json
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import getdate

from vertex_outreach.contacts import CONTACT, find_partner_records
from vertex_outreach.meetings import DONE, MEETING_LOG, clean_email, clean_number, error_text, match_lead, only_for
from vertex_outreach.operations import goals, importer, metrics, quick, wins
from vertex_outreach.operations import normalize as N
from vertex_outreach.operations.distribute import (
	MEETING_HELD,
	MEETING_LOG_STATUS,
	PARTNER_WIN,
	PORTAL_ACTIVE,
	PORTAL_GIVEN,
	PROSPECT,
	REJECTED,
	SLA_SIGNED,
	STAGE_SLA,
	SUPERSEDED,
	advance_stage,
	credited_win,
	remove_win,
	upsert_meeting_log,
	upsert_todo,
	upsert_win,
)
from vertex_outreach.operations.scope import DAILY_REPORTER, SEE_ALL_ROLES, TEAM_LEAD, sees_everyone

TEMPLATE = "My Work report"
REPORT_ROLES = (DAILY_REPORTER, TEAM_LEAD, *SEE_ALL_ROLES)
OUTCOMES = (N.HELD, N.NO_SHOW, N.RESCHEDULED)
TYPES = N.MEETING_TYPES
MAX_DAYS_BACK = 7
MAX_ROWS = 300
SAVEPOINT = "daily_report_row"
STATUS_OF = {v: k for k, v in MEETING_LOG_STATUS.items()}  # Meeting Log status -> Held / No-show...
CLAIM_REASON = "Sent with the daily report from My Work"


# Who, which team, which day
# --------------------------


def report_team(team: str | None = None) -> str:
	"""The team the report is for: the user's own. Managers may name any active team."""
	user = frappe.session.user
	mine = quick.my_team(user)
	if team and team != mine:
		if not sees_everyone(user):
			raise frappe.PermissionError(_("You can send the report only for your own team."))
		if not frappe.db.exists("Team", {"name": team, "active": 1}):
			frappe.throw(_("Pick an active team."))
		return team
	if not mine:
		frappe.throw(_("You're not in a team yet. Ask Operations to add you to one."), title=_("No team"))
	return mine


def can_pick_date(user: str | None = None) -> bool:
	user = user or frappe.session.user
	return sees_everyone(user) or TEAM_LEAD in frappe.get_roles(user)


def default_day():
	"""Today; on a weekend, Friday (weekends never count as missing)."""
	return metrics.last_working_day(goals.london_today())


def report_day(date: str | None = None):
	"""The report date: the default, or (team leads) a day up to 7 days back, never ahead."""
	default = default_day()
	if not date:
		return default
	day = getdate(date)
	if day == default:
		return day
	today = goals.london_today()
	if day > today:
		frappe.throw(_("The report can't be for a day that hasn't happened yet."), title=_("Date in the future"))
	if day < today - timedelta(days=MAX_DAYS_BACK):
		frappe.throw(_("You can send a report up to {0} days back. Ask Operations about an older one.").format(
			MAX_DAYS_BACK), title=_("Too far back"))
	if not can_pick_date():
		frappe.throw(_("Only team leads can send a report for another day."), frappe.PermissionError)
	return day


def row_key(team: str, day, company_key: str) -> str:
	return hashlib.sha256(f"my-work|{team}|{day}|{company_key}".encode()).hexdigest()[:32]


def fingerprint(team: str, day) -> str:
	"""Marks the one Report Import holding a team's report sent from My Work for a day."""
	return f"my-work|{team}|{day}"


def sent_report(team: str, day):
	return frappe.db.get_value(
		importer.REPORT_IMPORT,
		{"template": TEMPLATE, "source_fingerprint": fingerprint(team, day)},
		["name", "creation", "uploaded_by", "modified"],
		as_dict=True,
	)


def editable(report) -> bool:
	"""Not sent yet, or sent today (UK): changes are allowed on the day. Managers anytime."""
	if not report or sees_everyone():
		return True
	# both from the clock: the day it was sent against the day it is now (UK)
	return wins.london_date(report.creation) == wins.london_date(frappe.utils.now_datetime())


# Rows
# ----


def history_counts(leads: list[str], day) -> dict[str, int]:
	"""{lead: held meetings before `day`}."""
	if not leads:
		return {}
	return dict(
		frappe.db.sql(
			f"""select `lead`, count(*) from `tab{MEETING_LOG}` where `lead` in %(leads)s and `status` = %(done)s
			and `removed_from_source` = 0 and `meeting_date` < %(day)s group by `lead`""",  # noqa: S608
			{"leads": tuple(leads), "done": DONE, "day": getdate(day)},
		)
	)


def auto_type(earlier: int) -> str:
	"""New with no earlier held meeting, Second after exactly one, Follow-up after more."""
	return N.NEW if not earlier else N.SECOND if earlier == 1 else N.FOLLOW_UP


def credit_states(leads: list[str], team: str, today_wins: dict) -> dict:
	"""{(lead, win type): what the box shows} for wins counted on another day or for another team."""
	credits = quick.credits_for(leads)
	teams = quick.team_of({c.credited_to for c in credits.values()})
	out = {}
	from vertex_outreach.operations.setup import display_team

	for (lead, win_type), win in credits.items():
		if (lead, win_type) in today_wins:
			continue
		theirs = teams.get(win.credited_to)
		if theirs == team:
			out[(lead, win_type)] = {"state": "done", "text": _("Already counted")}
		else:
			out[(lead, win_type)] = {"state": "other", "text": _("Counted for {0}").format(
				display_team(theirs) if theirs else _("another team"))}
	return out


def blank_row(company: str, contact: str, staff: str, earlier: int, **values) -> dict:
	kind = auto_type(earlier)
	return {
		"key": None,
		"lead": None,
		"signed_partner": None,
		"new": None,
		"company": company,
		"contact": contact,
		"staff": staff,
		"meeting": None,
		"outcome": N.HELD,
		"new_date": None,
		"type": kind,
		"auto_type": kind,
		"sla": False,
		"portal": False,
		"sla_state": None,
		"portal_state": None,
		"sla_locked": False,
		"portal_locked": False,
		**values,
	}


def team_rows(team: str, day) -> list[dict]:
	"""The team's day: its meetings on `day` (booked, logged or sent before) and its wins that
	day, one row per company."""
	members = goals.members(team)
	if not members:
		return []
	meetings = frappe.get_all(
		MEETING_LOG,
		filters={"staff": ["in", members], "meeting_date": getdate(day), "removed_from_source": 0,
			"status": ["!=", N.CANCELLED], "lead": ["is", "set"]},
		fields=["name", "lead", "company", "email", "number", "staff", "status", "meeting_type", "import_row_key"],
		order_by="time_slot, creation",
	)
	day_wins = frappe.get_all(
		PARTNER_WIN,
		filters={"credited_to": ["in", members], "win_date": getdate(day), "removed_from_source": 0,
			"review_status": ["not in", [REJECTED, SUPERSEDED]]},
		fields=["name", "partner", "company", "win_type", "source", "review_status", "credited_to", "import_row_key"],
		order_by="creation",
	)
	today_wins = {}
	for w in day_wins:
		today_wins.setdefault((w.partner, w.win_type), w)
	leads = sorted({m.lead for m in meetings} | {w.partner for w in day_wins if w.partner})
	contacts = {
		c.name: c
		for c in frappe.get_all(CONTACT, filters={"name": ["in", leads or [""]]},
			fields=["name", "organization", "email", "whatsapp"])
	}
	earlier = history_counts(leads, day)
	states = credit_states(leads, team, today_wins)
	sent = sent_rows(team, day)
	rows: dict[str, dict] = {}
	for m in meetings:
		if m.lead in rows:
			continue
		c = contacts.get(m.lead) or frappe._dict()
		raw = sent.get(m.import_row_key) or {}
		rows[m.lead] = blank_row(
			c.organization or m.company or "",
			c.email or c.whatsapp or m.email or m.number or "",
			m.staff,
			earlier.get(m.lead, 0),
			key=m.import_row_key if m.import_row_key in sent else row_key(team, day, m.lead),
			lead=m.lead,
			meeting=m.name,
			outcome=STATUS_OF.get(m.status, N.HELD),
			type=m.meeting_type or auto_type(earlier.get(m.lead, 0)),
			new_date=raw.get("new_date"),
		)
	for (lead, _win_type), w in today_wins.items():
		if lead and lead not in rows:
			c = contacts.get(lead) or frappe._dict()
			rows[lead] = blank_row(c.organization or w.company or "", c.email or c.whatsapp or "", w.credited_to,
				earlier.get(lead, 0), key=row_key(team, day, lead), lead=lead)
	for lead, row in rows.items():
		for win_type, box in ((SLA_SIGNED, "sla"), (PORTAL_GIVEN, "portal")):
			w = today_wins.get((lead, win_type))
			if w:
				row[box] = True
				# recorded during the day (Mark SLAs and portal): change it there, not here
				row[f"{box}_locked"] = w.source in wins.HAND
				if w.review_status == wins.PENDING_REVIEW:
					row[f"{box}_state"] = {"state": "review", "text": _("Operations is checking it")}
				elif w.source in wins.HAND:
					row[f"{box}_state"] = {"state": "today", "text": _("Recorded today")}
			else:
				row[f"{box}_state"] = states.get((lead, win_type))
	return list(rows.values())


def sent_rows(team: str, day) -> dict[str, dict]:
	"""{row key: the row as last sent} for the team's report of `day`."""
	report = sent_report(team, day)
	if not report:
		return {}
	out = {}
	for r in frappe.get_all(importer.IMPORT_ROW, filters={"report_import": report.name,
		"status": ["in", importer.COUNTED_ROW_STATUSES]}, fields=["row_key", "raw_json"]):
		try:
			out[r.row_key] = json.loads(r.raw_json or "{}")
		except ValueError:
			out[r.row_key] = {}
	return out


def lead_row(lead: str, team: str, day, staff: str) -> dict:
	"""A row for a company picked or matched outside the team's day."""
	c = frappe.db.get_value(CONTACT, lead, ["name", "organization", "email", "whatsapp"], as_dict=True)
	earlier = history_counts([lead], day).get(lead, 0)
	row = blank_row(c.organization or c.email or c.whatsapp or "", c.email or c.whatsapp or "", staff, earlier,
		key=row_key(team, day, lead), lead=lead)
	states = credit_states([lead], team, {})
	row["sla_state"] = states.get((lead, SLA_SIGNED))
	row["portal_state"] = states.get((lead, PORTAL_GIVEN))
	return row


def partner_row(partner, team: str, day, staff: str) -> dict:
	"""A signed partner with no lead yet: the lead is made when the report is sent."""
	return blank_row(partner.organization or partner.email or partner.whatsapp or "", partner.email or partner.whatsapp
		or "", staff, 0, key=row_key(team, day, f"sp:{partner.name}"), signed_partner=partner.name)


def reporter(team: str) -> str:
	"""Who new rows are credited to: the sender when in the team, else the team's lead."""
	user = frappe.session.user
	if user in goals.members(team):
		return user
	return frappe.db.get_value("Team", team, "team_lead") or user


# The API
# -------


@frappe.whitelist()
def get_report(date: str | None = None, team: str | None = None) -> dict:
	"""The report screen: the date, whether it was sent, and the rows."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	report = sent_report(team, day)
	today = goals.london_today()
	from vertex_outreach.operations.setup import display_team

	return {
		"date": str(day),
		"default_date": str(default_day()),
		"today": str(today),
		"earliest": str(today - timedelta(days=MAX_DAYS_BACK)),
		"can_pick_date": can_pick_date(),
		"weekday": _(day.strftime("%A")),
		"is_today": day == today,
		"team": team,
		"team_label": display_team(team),
		"sent": {"at": quick.london_time(report.modified), "first_at": quick.london_time(report.creation)} if report
		else None,
		"editable": editable(report),
		"rows": team_rows(team, day),
	}


@frappe.whitelist(methods=["POST"])
def match_lines(text: str | None = None, lines=None, date: str | None = None, team: str | None = None) -> dict:
	"""Pasted companies (one per line: email, WhatsApp number or name), matched like My Work's
	paste list: Ready (with the row to add), Not found, or More than one match (with the
	choices). Lines for the same company are merged."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	items = frappe.parse_json(lines) if lines else quick._lines(text)
	if len(items) > quick.MAX_LINES:
		frappe.throw(_("Paste up to {0} companies at a time.").format(quick.MAX_LINES))
	staff = reporter(team)
	seen: dict[str, int] = {}
	out = []
	merged = 0
	for item in items:
		line = (item.get("line") or "").strip()
		if not line:
			continue
		pick = item.get("pick")
		if pick and (pick.get("lead") or pick.get("signed_partner")):
			matches, problem = quick.picked(pick), None
		else:
			matches, problem = quick.find_line(line)
		result = {"line": line, "status": None, "text": "", "choices": [], "row": None}
		if problem == quick.UNREADABLE:
			result.update(status=quick.UNREADABLE, text=_("Not an email, WhatsApp number or name we can read"))
		elif not matches:
			result.update(status=quick.NOT_FOUND, text=_("Not found"))
		elif len(matches) > 1:
			result.update(status=quick.MANY, text=_("More than one match"), choices=[quick._choice(m) for m in matches])
		else:
			m = matches[0]
			company_key = m["lead"] or f"sp:{m['signed_partner']}"
			if company_key in seen:
				merged += 1
				continue
			seen[company_key] = len(out)
			if m["lead"]:
				row = lead_row(m["lead"], team, day, staff)
			else:
				row = partner_row(frappe._dict(name=m["signed_partner"], organization=m["organization"],
					email=m["email"], whatsapp=m["whatsapp"]), team, day, staff)
			result.update(status=quick.READY, text=_("Ready"), row=row)
		out.append(result)
	return {"lines": out, "merged": merged}


@frappe.whitelist(methods=["POST"])
def add_company(company: str | None = None, email: str | None = None, whatsapp: str | None = None,
	date: str | None = None, team: str | None = None) -> dict:
	"""A company that wasn't found, added from its email or WhatsApp number (never twice: an
	existing company with either is used)."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	company = (company or "").strip()
	try:
		email = clean_email(email)
		stored, number = clean_number(whatsapp)
	except frappe.ValidationError as e:
		frappe.clear_messages()
		return {"ok": False, "message": error_text(e)}
	if not email and not number:
		return {"ok": False, "message": _("Add an email or a WhatsApp number (with the country code).")}
	staff = reporter(team)
	lead = match_lead(email, number)
	if lead:
		return {"ok": True, "row": lead_row(lead.name, team, day, staff)}
	by_email, by_whatsapp = find_partner_records([email], [number])
	if partner := (by_email.get(email) or by_whatsapp.get(number)):
		return {"ok": True, "row": partner_row(partner, team, day, staff)}
	if not company:
		return {"ok": False, "message": _("Add the company name.")}
	return {
		"ok": True,
		"row": blank_row(company, email or stored, staff, 0, key=row_key(team, day, f"new:{email or number}"),
			new={"company": company, "email": email, "whatsapp": number}),
	}


# Sending
# -------


def check_row(raw: dict, team: str, day, members: set[str], staff: str) -> frappe._dict:
	"""A sent row, checked: only known outcomes and types, a team member's meeting of that day."""
	row = frappe._dict(raw)
	row.outcome = row.outcome if row.outcome in OUTCOMES else N.HELD
	if row.type not in TYPES:
		row.type = row.auto_type if row.auto_type in TYPES else N.NEW
	row.sla, row.portal = bool(row.sla), bool(row.portal)
	if row.meeting:
		m = frappe.db.get_value(MEETING_LOG, row.meeting, ["name", "staff", "meeting_date", "lead"], as_dict=True)
		if not m or m.staff not in members or getdate(m.meeting_date) != getdate(day):
			raise frappe.PermissionError(_("That meeting isn't one of your team's on this day."))
		row.lead, row.staff = m.lead, m.staff
	elif row.staff not in members:
		row.staff = staff
	if row.lead and not frappe.db.exists(CONTACT, row.lead):
		frappe.throw(_("That company is no longer in the system. Add it again."))
	company_key = row.lead or (f"sp:{row.signed_partner}" if row.signed_partner else None)
	if not company_key and row.new:
		company_key = f"new:{(row.new.get('email') or row.new.get('whatsapp') or '').strip().lower()}"
	if not company_key or company_key == "new:":
		frappe.throw(_("A company needs an email or WhatsApp number."))
	expected = row_key(team, day, company_key)
	# a row sent before keeps its key (a signed partner's or new company's is kept on its meeting)
	sent_key = row.meeting and frappe.db.get_value(MEETING_LOG, row.meeting, "import_row_key")
	row.key = row.key if row.key and row.key == sent_key else expected
	if row.outcome == N.RESCHEDULED:
		row.new_date = getdate(row.new_date) if row.new_date else None
		if not row.new_date:
			frappe.throw(_("{0}: pick the new date.").format(row.company or _("A rescheduled meeting")))
		if row.new_date <= getdate(day):
			frappe.throw(_("{0}: the new date must be after the meeting's day.").format(row.company))
	else:
		row.new_date = None
	return row


def resolve(row, day) -> tuple[str, str]:
	if row.lead:
		c = frappe.db.get_value(CONTACT, row.lead, ["organization"], as_dict=True)
		return row.lead, c.organization or row.company or row.lead
	if row.signed_partner:
		return wins.resolve_company({"signed_partner": row.signed_partner}, day)
	return wins.resolve_company(dict(row.new or {}), day)


def report_win(p, lead: str, company: str, win_type: str, claimed: bool, team: str, members: set[str]) -> dict:
	"""One ticked (or unticked) box. Returns {"name", "state"}: counted, review, already, kept."""
	ours = frappe.db.get_value(PARTNER_WIN, {"import_row_key": p.row_key, "win_type": win_type}, "name")
	day_win = any(
		w.import_row_key != p.row_key
		for w in frappe.get_all(
			PARTNER_WIN,
			filters={"partner": lead, "win_type": win_type, "win_date": p.date, "credited_to": ["in", list(members)],
				"removed_from_source": 0, "review_status": ["not in", [REJECTED, SUPERSEDED]]},
			fields=["name", "import_row_key"],
		)
	)
	if not claimed:
		if ours:
			upsert_win(p, lead, company, win_type, False)
		return {"name": None, "state": None}
	if day_win and not ours:  # recorded during the day: it stays as it is
		return {"name": None, "state": "kept"}
	if not ours:
		original = credited_win(lead, win_type)
		if original and quick.team_of([original.credited_to]).get(original.credited_to) == team:
			return {"name": None, "state": "already"}
		if win_type == PORTAL_GIVEN and not credited_win(lead, SLA_SIGNED):
			frappe.throw(_("{0}: portal access comes after the SLA. Tick SLA signed too.").format(company))
	name = upsert_win(p, lead, company, win_type, True, source=wins.DAILY_REPORT)
	doc = frappe.db.get_value(PARTNER_WIN, name, ["review_status", "claim_reason"], as_dict=True)
	if doc.review_status == wins.PENDING_REVIEW:
		if not doc.claim_reason:
			frappe.db.set_value(PARTNER_WIN, name, "claim_reason", _(CLAIM_REASON), update_modified=False)
		return {"name": name, "state": "review"}
	return {"name": name, "state": "counted"}


def send_row(row, day, report, team: str, members: set[str]) -> dict:
	lead, company = resolve(row, day)
	contact = frappe.db.get_value(CONTACT, lead, ["email", "whatsapp"], as_dict=True)
	p = frappe._dict(
		row_key=row.key,
		date=getdate(day),
		staff=row.staff,
		staff_name=frappe.db.get_value("User", row.staff, "full_name") or row.staff,
		company=company,
		email=contact.email,
		whatsapp=contact.whatsapp,
		meeting_type=row.type,
		status=row.outcome,
		outcome=None,
		sla_signed=row.sla,
		portal_given=row.portal,
		next_action=_("Rescheduled meeting with {0}").format(company) if row.new_date else None,
		next_action_date=row.new_date,
		time=None,
		warnings=[],
	)
	name = row.meeting or frappe.db.get_value(MEETING_LOG, {"import_row_key": row.key}, "name")
	if name:
		doc = frappe.get_doc(MEETING_LOG, name)
		doc.update({
			"status": MEETING_LOG_STATUS[row.outcome],
			"meeting_type": row.type,
			"removed_from_source": 0,
			"import_row_key": doc.import_row_key or row.key,
		})
		if p.sla_signed:
			doc.outcome = "Signed"
		doc.flags.ignore_mandatory = not doc.time_slot
		doc.save(ignore_permissions=True, ignore_version=False)  # kept in the version history
		updated = True
	else:
		doc, updated = upsert_meeting_log(p, lead, company)
	result = {"partner": lead, "company": company, "meeting_log": doc.name, "updated": updated}
	sla = report_win(p, lead, company, SLA_SIGNED, p.sla_signed, team, members)
	portal = report_win(p, lead, company, PORTAL_GIVEN, p.portal_given, team, members)
	result.update(sla_win=sla["name"], portal_win=portal["name"], sla_state=sla["state"],
		portal_state=portal["state"])
	result["todo"] = upsert_todo(p, lead, company, report)
	stage = MEETING_HELD if row.outcome == N.HELD else PROSPECT
	if sla["state"] in ("counted", "kept", "already"):
		stage = STAGE_SLA
	if portal["state"] in ("counted", "kept", "already"):
		stage = PORTAL_ACTIVE
	advance_stage(lead, stage)
	result["warnings"] = p.warnings
	return result


def save_report_row(report, row, day, result: dict | None, status: str, messages: list[str]):
	"""The report's row for this company: added, or updated on a second send."""
	result = result or {}
	values = {
		"status": status,
		"messages": "\n".join(messages) or None,
		"row_date": getdate(day),
		"staff": row.staff,
		"company": result.get("company") or row.company,
		"partner": result.get("partner"),
		"meeting_log": result.get("meeting_log"),
		"sla_win": result.get("sla_win"),
		"portal_win": result.get("portal_win"),
		"todo": result.get("todo"),
		"raw_json": json.dumps({k: row.get(k) for k in ("company", "contact", "outcome", "type", "sla", "portal",
			"new_date", "staff")}, default=str, ensure_ascii=False),
	}
	name = frappe.db.get_value(importer.IMPORT_ROW, {"report_import": report.name, "row_key": row.key}, "name")
	if name:
		frappe.db.set_value(importer.IMPORT_ROW, name, values)
	else:
		count = frappe.db.count(importer.IMPORT_ROW, {"report_import": report.name})
		name = frappe.get_doc({"doctype": importer.IMPORT_ROW, "report_import": report.name, "template": TEMPLATE,
			"row_number": count + 1, "row_key": row.key, **values}).insert(ignore_permissions=True).name
	if result.get("meeting_log"):
		current = frappe.db.get_value(MEETING_LOG, result["meeting_log"], "source_import_row")
		if not current or frappe.db.get_value(importer.IMPORT_ROW, current, "report_import") == report.name:
			frappe.db.set_value(MEETING_LOG, result["meeting_log"], "source_import_row", name, update_modified=False)
	for link in ("sla_win", "portal_win"):
		if result.get(link):
			frappe.db.set_value(PARTNER_WIN, result[link], "source_import_row", name, update_modified=False)
	return name


def take_out(report, keep: set[str]) -> int:
	"""Rows sent before and missing now: they stop counting (nothing is deleted)."""
	gone = frappe.get_all(importer.IMPORT_ROW, filters={"report_import": report.name,
		"status": ["in", importer.COUNTED_ROW_STATUSES], "row_key": ["not in", list(keep) or [""]]},
		fields=["name", "row_key", "todo", "meeting_log"])
	for r in gone:
		frappe.db.set_value(importer.IMPORT_ROW, r.name, {"status": importer.REMOVED,
			"messages": _("Taken out of the report")}, update_modified=False)
		for name in frappe.get_all(MEETING_LOG, filters={"import_row_key": r.row_key}, pluck="name"):
			frappe.db.set_value(MEETING_LOG, name, "removed_from_source", 1)
		for name in frappe.get_all(PARTNER_WIN, filters={"import_row_key": r.row_key}, pluck="name"):
			remove_win(name)
		if r.todo and frappe.db.get_value("ToDo", r.todo, "status") == "Open":
			frappe.db.set_value("ToDo", r.todo, "status", "Cancelled")
	return len(gone)


def report_file(team: str, day, rows: list, names: dict) -> str:
	"""The report as sent, as a CSV in the daily report layout (kept with the Report Import)."""
	buf = io.StringIO()
	writer = csv.writer(buf)
	writer.writerow([header for header, _others in importer.TARGETS.values()])
	for r in rows:
		writer.writerow([
			getdate(day).strftime("%d/%m/%Y"), names.get(r.staff, r.staff), r.company,
			r.contact if "@" in (r.contact or "") else "", "" if "@" in (r.contact or "") else r.contact,
			r.type, r.outcome, "", "Yes" if r.sla else "No", "Yes" if r.portal else "No",
			_("Rescheduled meeting") if r.new_date else "", r.new_date.strftime("%d/%m/%Y") if r.new_date else "", "",
		])
	file_doc = frappe.get_doc({
		"doctype": "File",
		"file_name": f"daily-report-{frappe.scrub(team)}-{day}.csv",
		"is_private": 1,
		"content": buf.getvalue().encode("utf-8"),
	}).insert(ignore_permissions=True)
	return file_doc.file_url


def ensure_report(team: str, day, file_url: str):
	report = sent_report(team, day)
	if report:
		frappe.db.set_value(importer.REPORT_IMPORT, report.name, "file", file_url)  # the latest send
		return frappe.get_doc(importer.REPORT_IMPORT, report.name)
	doc = frappe.get_doc({"doctype": importer.REPORT_IMPORT, "template": TEMPLATE, "file": file_url,
		"source_fingerprint": fingerprint(team, day)})
	doc.flags.sent_from_my_work = True
	doc.insert(ignore_permissions=True)
	return doc


def summary_text(c: dict) -> str:
	"""'16 meetings: 9 new, 4 second, 3 follow-up · 2 no-shows · 1 rescheduled · 3 SLAs signed ·
	1 portal given' (the screen builds the same line as rows change)."""
	held = _("1 meeting") if c["held"] == 1 else _("{0} meetings").format(c["held"])
	parts = [_("{0}: {1} new, {2} second, {3} follow-up").format(held, c["new"], c["second"], c["follow_up"])]
	if c["no_shows"]:
		parts.append(_("1 no-show") if c["no_shows"] == 1 else _("{0} no-shows").format(c["no_shows"]))
	if c["rescheduled"]:
		parts.append(_("{0} rescheduled").format(c["rescheduled"]))
	parts.append(_("1 SLA signed") if c["slas"] == 1 else _("{0} SLAs signed").format(c["slas"]))
	parts.append(_("{0} portal given").format(c["portal"]))
	return " · ".join(parts)


def counts_of(rows) -> dict:
	held = [r for r in rows if r.outcome == N.HELD]
	return {
		"held": len(held),
		"new": sum(1 for r in held if r.type == N.NEW),
		"second": sum(1 for r in held if r.type == N.SECOND),
		"follow_up": sum(1 for r in held if r.type == N.FOLLOW_UP),
		"no_shows": sum(1 for r in rows if r.outcome == N.NO_SHOW),
		"rescheduled": sum(1 for r in rows if r.outcome == N.RESCHEDULED),
		"slas": sum(1 for r in rows if r.sla),
		"portal": sum(1 for r in rows if r.portal),
	}


def _commit():
	if not frappe.flags.in_test:
		frappe.db.commit()


@frappe.whitelist(methods=["POST"])
def send_report(rows, date: str | None = None, team: str | None = None) -> dict:
	"""Send (or change) the team's report for the date, one row at a time."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	report = sent_report(team, day)
	if not editable(report):
		frappe.throw(_("This report was sent on {0}. Ask Operations to change it.").format(
			wins.london_date(report.creation).strftime("%d/%m/%Y")), frappe.PermissionError)
	raw_rows = frappe.parse_json(rows) if isinstance(rows, str) else (rows or [])
	if len(raw_rows) > MAX_ROWS:
		frappe.throw(_("A report can have up to {0} companies.").format(MAX_ROWS))
	members = set(goals.members(team))
	staff = reporter(team)

	checked, problems = [], []
	seen = set()
	for raw in raw_rows:
		try:
			row = check_row(raw, team, day, members, staff)
		except frappe.ValidationError as e:
			frappe.clear_messages()
			problems.append({"company": raw.get("company") or "", "reason": error_text(e)})
			continue
		if row.key in seen:  # the same company twice: once is enough
			continue
		seen.add(row.key)
		checked.append(row)

	names = {u: frappe.db.get_value("User", u, "full_name") or u for u in {r.staff for r in checked} | {staff}}
	report = ensure_report(team, day, report_file(team, day, checked, names))
	_commit()
	sent, failed, review, already = [], set(), 0, 0
	for row in checked:
		frappe.db.savepoint(SAVEPOINT)
		try:
			result = send_row(row, day, report, team, members)
		except Exception as e:  # one row's problem never stops the others
			frappe.db.rollback(save_point=SAVEPOINT)
			frappe.clear_messages()
			failed.add(row.key)  # what was sent before for it stays as it was
			problems.append({"company": row.company or "", "reason": error_text(e)
				if isinstance(e, frappe.ValidationError) else _("This row couldn't be saved. Try again or ask Operations.")})
			if not isinstance(e, frappe.ValidationError):
				frappe.log_error(title="Daily report row")
			continue
		review += [result["sla_state"], result["portal_state"]].count("review")
		already += [result["sla_state"], result["portal_state"]].count("already")
		status = importer.WARNING if result["warnings"] else (importer.UPDATED if result["updated"] else importer.IMPORTED)
		save_report_row(report, row, day, result, status, result["warnings"])
		sent.append(row)
		_commit()

	keep = {r.key for r in sent} | failed
	if not sent and not problems:
		# a day without meetings is still a report: one row says so, so "Report in" counts it
		nothing = frappe._dict(key=row_key(team, day, "nothing"), staff=staff, company=None)
		save_report_row(report, nothing, day, None, importer.IMPORTED, [_("No meetings today")])
		keep.add(nothing.key)
	removed = take_out(report, keep)
	counts = counts_of(sent)
	report.db_set({
		"status": importer.DONE_WITH_ERRORS if problems else importer.DONE,
		"rows_total": len(raw_rows),
		"imported": len(sent),
		"errors": len(problems),
		"removed": removed,
		"date_from": getdate(day),
		"date_to": getdate(day),
	})
	_commit()
	metrics.clear_cache()
	frappe.publish_realtime("vo_operations_refresh", {"report_import": report.name})
	text = summary_text(counts)
	extra = []
	if review:
		extra.append(_("1 sent to Operations to check") if review == 1 else _("{0} sent to Operations to check").format(review))
	if problems:
		extra.append(_("1 company needs fixing") if len(problems) == 1 else _("{0} companies need fixing").format(len(problems)))
	return {
		"ok": not problems,
		"message": _("Report sent for {0}").format(getdate(day).strftime("%d/%m/%Y")),
		"summary": text,
		"notes": extra,
		"problems": problems,
		"counts": {**counts, "review": review, "already": already, "removed": removed},
		"sent_at": quick.london_time(frappe.db.get_value(importer.REPORT_IMPORT, report.name, "modified")),
	}
