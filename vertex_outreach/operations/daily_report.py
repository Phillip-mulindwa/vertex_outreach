# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Send today's report: the team's day on one screen of My Work, sent in one go.

The screen has two separate sections:

- Today's meetings: the team's meetings already booked for the report date, and more companies
  from a pasted list. One row per Meeting Log (two meetings with one company, or two companies
  with the same name, are two rows, never merged): what happened (Held, No-show, Rescheduled), the meeting
  type (set from the company's history) and the day's tasks. Only this section makes Meeting Logs
  and counts toward meetings held, new, second, follow-up and no-shows.
- SLAs signed and portals given: its own pasted list (and the wins recorded during the day). Each
  row has only SLA signed and Portal given. It makes Partner Wins (source Daily report) credited to
  the row's person and the team, dated the report date, and never a Meeting Log: a company met days
  or weeks earlier can sign today without counting as a meeting today. A row with neither tick
  can't be sent. A company may be in both sections (met today and signed today: 1 meeting, 1 SLA).

Pasted lists are matched exactly like My Work's paste list: by email or WhatsApp, a name only as a
choice to pick from.

Sending saves each row in its own transaction, idempotently by the row's key (team, date,
company, and the section: a company's row in each section has its own key), with the same rules as
a daily report upload (distribute.py): the Meeting Log is updated or added, never twice; a ticked
SLA or portal becomes a Partner Win unless it is already counted (org-wide); a company counted for
another team goes to the review list; portal only after an SLA; only Held meetings count. The send
is kept as a Report Import of its own template, with a row per company and section, so "Report in"
and every number come from metrics.py as for an upload. Sending the same date again changes what
was sent: rows taken out stop counting, nothing is added twice, and every change is in the
records' version history.

A meeting row can be moved to SLAs signed and portals given (the company was only there for its
SLA) or removed. Its meeting stops counting, also a meeting first added by an uploaded report; it is
kept (never deleted), with a comment saying who took it out, when and why (a reason is needed).

Correcting a report: a team lead may change their team's report until 12:00 UK time on the next
working day (a report sent late can still be changed on the day it was sent); after that it is
read-only for them, with "Ask Operations to correct it", which puts a request (team, date, what's
wrong) under Needs attention. The Operations Director, Outreach Managers and System Managers may
correct any team's report for any day from the Reports page, with a reason; the correction (who,
why and what changed) is kept as a Report Correction, and it closes the team's open requests for
that day.

Daily tasks: each meeting row also has "WhatsApp group created" and "Email and draft SLA sent" (kept on
the company's Meeting Log), and the report asks once for the day "All partner WhatsApp chats
answered?" (Yes, or No with how many are still open; kept on the report, for the team's lead).
metrics.py counts them.

Drafts: while the report is open the page saves it as a Report Draft (per team and date) every few
seconds and on each change; opening it again restores the draft over the day's rows (the user's
choices on top of what is recorded now, companies added in the draft, and meetings booked or wins
recorded since, in both sections). Sending it removes the draft in the same call, once the Report
Import is saved with no problems (a send with problems keeps it, so the rows can be fixed). A draft
is never saved or restored for a day whose report is Done: after sending, the screen shows "Today's
report sent at <time> by <name>" instead of the rows, and the team's other open screens are told
(realtime "vo_report_sent") to stop saving and show the same.

Excel upload stays as the other way to report."""

import csv
import hashlib
import io
import json
from datetime import datetime, time, timedelta

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime

from vertex_outreach.contacts import CONTACT, find_partner_records
from vertex_outreach.meetings import DONE, MEETING_LOG, clean_email, clean_number, error_text, match_lead, only_for
from vertex_outreach.operations import goals, importer, metrics, paste, quick, wins
from vertex_outreach.operations import normalize as N
from vertex_outreach.operations.distribute import (
	MEETING_HELD,
	MEETING_LOG_STATUS,
	PARTNER_WIN,
	PORTAL_ACTIVE,
	PORTAL_GIVEN,
	PROSPECT,
	NOT_COUNTED,
	CANCELLED,
	SLA_SIGNED,
	STAGE_SLA,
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
CORRECTION = "Report Correction"
DRAFT = "Report Draft"
SENT_EVENT = "vo_report_sent"
# the report's two sections: Today's meetings (Meeting Logs) and SLAs signed and portals given
# (Partner Wins only, never a Meeting Log)
MEETINGS, WINS = "meetings", "wins"
SECTIONS = (MEETINGS, WINS)
# what the user chose on a row, kept by a draft (the rest is read again when it is restored)
DRAFT_FIELDS = {MEETINGS: ("outcome", "new_date", "type", "wa_group", "email_sla"), WINS: ("sla", "portal")}
MAX_DRAFT = 2_000_000  # characters
REQUESTED, CORRECTED = "Requested", "Corrected"
# a team lead may change a report until this hour (UK) on the next working day
CUTOFF_HOUR = 12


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
	"""The report date: the default, or (team leads) a day up to 7 days back, never ahead.
	Managers may open any past day (to correct it)."""
	default = default_day()
	if not date:
		return default
	day = getdate(date)
	if day == default:
		return day
	today = goals.london_today()
	if day > today:
		frappe.throw(_("The report can't be for a day that hasn't happened yet."), title=_("Date in the future"))
	if day < today - timedelta(days=MAX_DAYS_BACK) and not sees_everyone():
		frappe.throw(_("You can send a report up to {0} days back. Ask Operations about an older one.").format(
			MAX_DAYS_BACK), title=_("Too far back"))
	if not can_pick_date():
		frappe.throw(_("Only team leads can send a report for another day."), frappe.PermissionError)
	return day


def row_key(team: str, day, company_key: str) -> str:
	return hashlib.sha256(f"my-work|{team}|{day}|{company_key}".encode()).hexdigest()[:32]


def meeting_key(team: str, day, meeting: str) -> str:
	"""The key of a meeting row for a company that already has a row in Today's meetings (another
	Meeting Log with it that day, e.g. a second person's meeting): one row per Meeting Log."""
	return row_key(team, day, f"meeting|{meeting}")


def win_key(team: str, day, company_key: str) -> str:
	"""The key of a company's row in SLAs signed and portals given (its Partner Wins carry it).
	Never the meeting row's key, so a company may be in both sections."""
	return row_key(team, day, f"wins|{company_key}")


def fingerprint(team: str, day) -> str:
	"""Marks the one Report Import holding a team's report sent from My Work for a day."""
	return f"my-work|{team}|{day}"


def sent_report(team: str, day):
	return frappe.db.get_value(
		importer.REPORT_IMPORT,
		{"template": TEMPLATE, "source_fingerprint": fingerprint(team, day)},
		["name", "creation", "uploaded_by", "modified", "whatsapp_cleared", "whatsapp_open", "status"],
		as_dict=True,
	)


def sent_late_on(report, day):
	"""The UK date a report was first sent, when that was after the team lead's cutoff for its day (12:00 the next
	working day); None when it was sent on time."""
	if not report:
		return None
	from zoneinfo import ZoneInfo

	from frappe.utils import get_datetime, get_system_timezone

	first = get_datetime(report.creation).replace(tzinfo=ZoneInfo(get_system_timezone()))
	return first.astimezone(wins.LONDON).date() if first > lead_deadline(day) else None


def is_done(report) -> bool:
	"""Sent with no problems: the day's draft is finished with."""
	return bool(report) and report.status == importer.DONE


def london_now() -> datetime:
	"""The time now in the UK (one place, so the tests can set the clock)."""
	return datetime.now(wins.LONDON)


def next_working_day(day):
	day = getdate(day) + timedelta(days=1)
	while not metrics.is_working_day(day):
		day += timedelta(days=1)
	return day


def lead_deadline(day) -> datetime:
	"""Until when a team lead may change the report for `day`: 12:00 UK on the next working day."""
	return datetime.combine(next_working_day(day), time(CUTOFF_HOUR), tzinfo=wins.LONDON)


def lead_can_change(report, day) -> bool:
	"""Not sent yet, before the cutoff, or sent today (a report sent late can still be fixed on
	the day it was sent)."""
	if not report:
		return True
	now = london_now()
	return now < lead_deadline(day) or wins.london_date(report.creation) == now.date()


def editable(report, day) -> bool:
	"""Team leads: until the cutoff (lead_can_change). Managers: any day."""
	return sees_everyone() or lead_can_change(report, day)


def is_correction(report, day, team: str) -> bool:
	"""A manager changing a report its lead no longer could, or another team's: it needs a
	reason, and it is kept as a Report Correction."""
	user = frappe.session.user
	if not sees_everyone(user):
		return False
	return user not in goals.members(team) or not lead_can_change(report, day)


def deadline_text(day) -> str:
	"""'You can change it until 12:00 on Monday 30/11/2026.'"""
	deadline = lead_deadline(day)
	return _("You can change it until {0} on {1} {2}.").format(
		deadline.strftime("%H:%M"), _(deadline.strftime("%A")), deadline.strftime("%d/%m/%Y"))


def open_requests(team: str, day) -> list[dict]:
	"""Open requests about the team's report of that day (not those about one win)."""
	return frappe.get_all(CORRECTION, filters={"team": team, "report_date": getdate(day), "status": REQUESTED,
		"partner_win": ["is", "not set"]},
		fields=["name", "request", "requested_by", "creation"], order_by="creation")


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
		theirs = win.get("team") or teams.get(win.credited_to)  # the team it was counted for
		if theirs == team:
			out[(lead, win_type)] = {"state": "done", "text": _("Already counted")}
		else:
			out[(lead, win_type)] = {"state": "other", "text": _("Counted for {0}").format(
				display_team(theirs) if theirs else _("another team"))}
	return out


def blank_row(company: str, contact: str, staff: str, earlier: int, **values) -> dict:
	"""A row of Today's meetings: what happened, the type and the day's tasks."""
	kind = auto_type(earlier)
	return {
		"section": MEETINGS,
		"key": None,
		"lead": None,
		"signed_partner": None,
		"new": None,
		"company": company,
		"contact": contact,
		"staff": staff,
		# who had the meeting (shown when a company has more than one row)
		"person": "",
		"meeting": None,
		"outcome": N.HELD,
		"new_date": None,
		"type": kind,
		"auto_type": kind,
		# the day's tasks for the company
		"wa_group": False,
		"email_sla": False,
		**values,
	}


def blank_win_row(company: str, contact: str, staff: str, **values) -> dict:
	"""A row of SLAs signed and portals given: only the two ticks, never a meeting."""
	return {
		"section": WINS,
		"key": None,
		"lead": None,
		"signed_partner": None,
		"new": None,
		"company": company,
		"contact": contact,
		"staff": staff,
		"sla": False,
		"portal": False,
		"sla_state": None,
		"portal_state": None,
		"sla_locked": False,
		"portal_locked": False,
		**values,
	}


def fill_win_states(rows: list[dict], team: str, day) -> list[dict]:
	"""What each SLA / Portal box shows: recorded today (ticked; locked when it was recorded
	during the day), with Operations, cancelled by Operations, already counted, or counted for
	another team."""
	leads = [r["lead"] for r in rows if r.get("lead")]
	if not leads:
		return rows
	today_wins = {}
	for w in frappe.get_all(
		PARTNER_WIN,
		filters={"team": team, "win_date": getdate(day), "removed_from_source": 0, "is_imported": 0, "partner": ["in", leads],
			"review_status": ["not in", list(NOT_COUNTED)]},
		fields=["name", "partner", "win_type", "source", "review_status"],
		order_by="creation",
	):
		today_wins.setdefault((w.partner, w.win_type), w)
	# cancelled by Operations: shown, and sending the report again never brings it back
	cancelled = {
		(c.partner, c.win_type)
		for c in frappe.get_all(PARTNER_WIN, filters={"team": team, "win_date": getdate(day), "review_status": CANCELLED,
			"partner": ["in", leads]}, fields=["partner", "win_type"])
	}
	states = credit_states(leads, team, today_wins)
	for row in rows:
		lead = row.get("lead")
		if not lead:
			continue
		for win_type, box in ((SLA_SIGNED, "sla"), (PORTAL_GIVEN, "portal")):
			w = today_wins.get((lead, win_type))
			if (lead, win_type) in cancelled and not w:
				row[box] = False
				row[f"{box}_locked"] = True
				row[f"{box}_state"] = {"state": "other", "text": _("Cancelled by Operations")}
				continue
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
	return rows


def team_rows(team: str, day) -> tuple[list[dict], list[dict]]:
	"""The team's day: one row per Meeting Log on `day` (booked, logged, uploaded or sent before)
	for Today's meetings, never merged, so two meetings with one company (two people, or two
	records with the same name) are two rows; and one row per company with SLAs and portals that
	day for SLAs signed and portals given. A company may be in both (met today and signed today)."""
	meetings = frappe.get_all(
		MEETING_LOG,
		filters={"team": team, "meeting_date": getdate(day), "removed_from_source": 0, "is_imported": 0,
			"status": ["!=", N.CANCELLED], "lead": ["is", "set"]},
		fields=["name", "lead", "company", "email", "number", "staff", "status", "meeting_type", "import_row_key",
			"whatsapp_group_created", "follow_up_email_sent"],
		order_by="time_slot, creation",
	)
	day_wins = frappe.get_all(
		PARTNER_WIN,
		filters={"team": team, "win_date": getdate(day), "removed_from_source": 0, "is_imported": 0,
			"review_status": ["not in", list(NOT_COUNTED)], "partner": ["is", "set"]},
		fields=["name", "partner", "company", "credited_to"],
		order_by="creation",
	)
	leads = sorted({m.lead for m in meetings} | {w.partner for w in day_wins})
	contacts = {
		c.name: c
		for c in frappe.get_all(CONTACT, filters={"name": ["in", leads or [""]]},
			fields=["name", "organization", "email", "whatsapp"])
	}
	earlier = history_counts(sorted({m.lead for m in meetings}), day)
	sent = sent_rows(team, day)
	from vertex_outreach.operations.setup import full_names_of

	people = full_names_of({m.staff for m in meetings if m.staff})
	# keys already sent stay with their meeting; a company's first other meeting takes the
	# company's key, any further one its own (meeting_key)
	reserved = {m.import_row_key for m in meetings if m.import_row_key in sent}
	used: set[str] = set()
	rows = []
	for m in meetings:
		if m.import_row_key in sent and m.import_row_key not in used:
			key = m.import_row_key
		elif (lead_key := row_key(team, day, m.lead)) not in reserved and lead_key not in used:
			key = lead_key
		else:
			key = meeting_key(team, day, m.name)
		used.add(key)
		c = contacts.get(m.lead) or frappe._dict()
		raw = sent.get(m.import_row_key) or {}
		rows.append(blank_row(
			c.organization or m.company or "",
			c.email or c.whatsapp or m.email or m.number or "",
			m.staff,
			earlier.get(m.lead, 0),
			key=key,
			person=people.get(m.staff) or m.staff or "",
			lead=m.lead,
			meeting=m.name,
			outcome=STATUS_OF.get(m.status, N.HELD),
			type=m.meeting_type or auto_type(earlier.get(m.lead, 0)),
			new_date=raw.get("new_date"),
			wa_group=bool(m.whatsapp_group_created),
			email_sla=bool(m.follow_up_email_sent),
		))
	won: dict[str, dict] = {}
	for w in day_wins:
		if w.partner in won:
			continue
		c = contacts.get(w.partner) or frappe._dict()
		won[w.partner] = blank_win_row(c.organization or w.company or "", c.email or c.whatsapp or "", w.credited_to,
			key=win_key(team, day, w.partner), lead=w.partner)
	return rows, fill_win_states(list(won.values()), team, day)


def sent_rows(team: str, day) -> dict[str, dict]:
	"""{row key: the row as last sent (with "_meeting": its Meeting Log)} for the team's report of
	`day`."""
	report = sent_report(team, day)
	if not report:
		return {}
	out = {}
	for r in frappe.get_all(importer.IMPORT_ROW, filters={"report_import": report.name,
		"status": ["in", importer.COUNTED_ROW_STATUSES]}, fields=["row_key", "raw_json", "meeting_log"]):
		try:
			raw = json.loads(r.raw_json or "{}")
		except ValueError:
			raw = {}
		out[r.row_key] = {**(raw if isinstance(raw, dict) else {}), "_meeting": r.meeting_log}
	return out


def lead_row(lead: str, team: str, day, staff: str, section: str = MEETINGS) -> dict:
	"""A row for a company picked or matched outside the team's day."""
	c = frappe.db.get_value(CONTACT, lead, ["name", "organization", "email", "whatsapp"], as_dict=True)
	company, contact = c.organization or c.email or c.whatsapp or "", c.email or c.whatsapp or ""
	if section == WINS:
		return fill_win_states([blank_win_row(company, contact, staff, key=win_key(team, day, lead), lead=lead)],
			team, day)[0]
	earlier = history_counts([lead], day).get(lead, 0)
	return blank_row(company, contact, staff, earlier, key=row_key(team, day, lead), lead=lead)


def partner_row(partner, team: str, day, staff: str, section: str = MEETINGS) -> dict:
	"""A signed partner with no lead yet: the lead is made when the report is sent."""
	company = partner.organization or partner.email or partner.whatsapp or ""
	contact = partner.email or partner.whatsapp or ""
	company_key = f"sp:{partner.name}"
	if section == WINS:
		return blank_win_row(company, contact, staff, key=win_key(team, day, company_key),
			signed_partner=partner.name)
	return blank_row(company, contact, staff, 0, key=row_key(team, day, company_key), signed_partner=partner.name)


def new_row(company: str, contact: str, email, number, team: str, day, staff: str, section: str = MEETINGS) -> dict:
	"""A company not in the system yet: it is added when the report is sent."""
	company_key = f"new:{email or number}"
	new = {"company": company, "email": email, "whatsapp": number}
	if section == WINS:
		return blank_win_row(company, contact, staff, key=win_key(team, day, company_key), new=new)
	return blank_row(company, contact, staff, 0, key=row_key(team, day, company_key), new=new)


def first_name_of(user: str | None) -> str:
	from vertex_outreach.operations.setup import first_name

	return first_name(frappe.db.get_value("User", user, "full_name") or user) if user else ""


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
	"""The report screen: the date, whether it was sent, and the rows of its two sections (rows:
	Today's meetings; win_rows: SLAs signed and portals given)."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	report = sent_report(team, day)
	today = goals.london_today()
	from vertex_outreach.operations.setup import display_team

	can_change = editable(report, day)
	requests = open_requests(team, day)
	rows, win_rows = team_rows(team, day)
	# a draft only for a day not sent yet (or sent with problems to fix); never a finished day's
	draft = read_draft(team, day) if can_change and not is_done(report) else None
	if draft:
		data = draft["data"]
		rows = restore(rows, data.get("rows"), data.get("removed"), MEETINGS)
		win_rows = restore(win_rows, data.get("win_rows"), data.get("removed_wins"), WINS)
	whatsapp = {"cleared": report.whatsapp_cleared or None, "open": report.whatsapp_open or 0} if report \
		else {"cleared": None, "open": 0}
	if draft and (draft["data"].get("whatsapp") or {}).get("cleared"):
		whatsapp = {"cleared": draft["data"]["whatsapp"]["cleared"], "open": cint(draft["data"]["whatsapp"].get("open"))}
	return {
		"date": str(day),
		"default_date": str(default_day()),
		"today": str(today),
		# managers may open any past day
		"earliest": None if sees_everyone() else str(today - timedelta(days=MAX_DAYS_BACK)),
		"can_pick_date": can_pick_date(),
		"weekday": _(day.strftime("%A")),
		"is_today": day == today,
		"team": team,
		"team_label": display_team(team),
		"sent": sent_info(report, team, day) if report else None,
		"editable": can_change,
		# a manager's change needs a reason (Correct report)
		"correction": is_correction(report, day, team),
		# for a team lead: until when the sent report can still be changed
		"deadline": deadline_text(day) if report and can_change and not sees_everyone() else None,
		# read-only for the lead: they may ask Operations instead
		"can_ask": bool(report) and not can_change,
		"asked": [{"at": str(r.creation), "request": r.request} for r in requests],
		# "All partner WhatsApp chats answered?" as last sent or drafted (None: not answered yet)
		"whatsapp": whatsapp,
		# restored from the draft: when it was saved, by whom, the pasted lines still open, the rows
		# taken out and the meetings taken out or moved
		"draft": {"saved_at": draft["saved_at"], "by": draft["by"], "lines": draft["data"].get("lines") or [],
			"win_lines": draft["data"].get("win_lines") or [], "removed": draft["data"].get("removed") or [],
			"removed_wins": draft["data"].get("removed_wins") or [],
			"taken_out": draft["data"].get("taken_out") or []} if draft else None,
		"rows": rows,
		"win_rows": win_rows,
	}


def sent_info(report, team: str, day) -> dict:
	"""When and by whom the report was last sent, and its two summary lines."""
	from vertex_outreach.operations.setup import full_names_of

	by_user = frappe.db.get_value(importer.REPORT_IMPORT, report.name, "modified_by")
	by = full_names_of({by_user}).get(by_user) or first_name_of(by_user)
	rows = [frappe._dict(r) for r in sent_rows(team, day).values()]
	counts = counts_of([r for r in rows if r.get("section", MEETINGS) == MEETINGS and r.get("company")],
		[r for r in rows if r.get("section") == WINS])
	is_today = getdate(day) == goals.london_today()
	late = sent_late_on(report, day)
	return {"at": quick.london_time(report.modified), "first_at": quick.london_time(report.creation), "by": by,
		"late_on": str(late) if late else None,
		"done": is_done(report), "summary": meetings_text(counts, is_today), "wins_summary": wins_text(counts)}


def section_of(section: str | None) -> str:
	return WINS if section == WINS else MEETINGS


@frappe.whitelist(methods=["POST"])
def match_lines(text: str | None = None, lines=None, date: str | None = None, team: str | None = None,
	section: str | None = None) -> dict:
	"""Pasted companies for one section (Today's meetings, or with section "wins" SLAs signed and
	portals given), read like My Work's paste list (paste.py: a name, emails and phone numbers in
	any order on each line, spreadsheet columns too; duplicate lines merged) and matched by email,
	then WhatsApp/phone (in the team's country), then exact name: Ready (with the row to add), Not
	found (with the details found, to add it), or More than one match (with the choices). Lines for
	the same company are merged."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	section = section_of(section)
	items, merged = paste.read(text, lines)
	country = paste.team_country(team)
	staff = reporter(team)
	seen: set[str] = set()
	out = []
	for item in items:
		matches = paste.lookup(item, country)
		result = {**paste.described(item, country), "status": None, "text": "", "choices": [], "row": None}
		if not matches:
			result.update(status=quick.NOT_FOUND, text=_("Not found"))
		elif len(matches) > 1:
			result.update(status=quick.MANY, text=_("More than one match"), choices=[paste.choice(m) for m in matches])
		else:
			m = matches[0]
			company_key = m["lead"] or f"sp:{m['signed_partner']}"
			if company_key in seen:
				merged += 1
				continue
			seen.add(company_key)
			if m["lead"]:
				row = lead_row(m["lead"], team, day, staff, section)
			else:
				row = partner_row(frappe._dict(name=m["signed_partner"], organization=m["organization"],
					email=m["email"], whatsapp=m["whatsapp"]), team, day, staff, section)
			result.update(status=quick.READY, text=_("Ready"), row=row)
		out.append(result)
	return {"lines": out, "merged": merged, "merged_text": paste.merged_text(merged)}


@frappe.whitelist(methods=["POST"])
def add_company(company: str | None = None, email: str | None = None, whatsapp: str | None = None,
	date: str | None = None, team: str | None = None, country: str | None = None, section: str | None = None) -> dict:
	"""A company that wasn't found, added from its email or WhatsApp number (never twice: an
	existing company with either is used). `country`: the partner's, for a number without a
	country code."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	return company_row(company, email, whatsapp, team, day, country, section_of(section))


@frappe.whitelist(methods=["POST"])
def add_companies(items, date: str | None = None, team: str | None = None, section: str | None = None) -> dict:
	"""Add all not found: each line's company from the name and email or phone found on it (or
	typed in), in one go. A line with neither email nor phone stays, asking for one."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	section = section_of(section)
	items = (frappe.parse_json(items) if isinstance(items, str) else items or [])[: paste.MAX_LINES]
	results = [{"line": item.get("line"), **company_row(item.get("company"), item.get("email"), item.get("whatsapp"),
		team, day, item.get("country"), section)} for item in items]
	return {"results": results, "added": sum(1 for r in results if r["ok"])}


@frappe.whitelist(methods=["POST"])
def move_row(row, date: str | None = None, team: str | None = None) -> dict:
	"""A company of Today's meetings as a row of SLAs signed and portals given (Move to SLAs and
	portals): the same company, with what its SLA and portal boxes show."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	row = frappe._dict(frappe.parse_json(row) if isinstance(row, str) else row or {})
	staff = row.staff if row.staff in goals.members(team) else reporter(team)
	if row.meeting:
		meeting_of_team(row.meeting, team, day, set(goals.members(team)))
		row.lead = frappe.db.get_value(MEETING_LOG, row.meeting, "lead") or row.lead
	if row.lead and frappe.db.exists(CONTACT, row.lead):
		return {"row": lead_row(row.lead, team, day, staff, WINS)}
	if row.signed_partner and (partner := frappe.db.get_value("Signed Partner", row.signed_partner,
		["name", "organization", "email", "whatsapp"], as_dict=True)):
		return {"row": partner_row(partner, team, day, staff, WINS)}
	new = row.new or {}
	if new.get("email") or new.get("whatsapp"):
		return {"row": new_row(new.get("company") or row.company or "", row.contact or "", new.get("email"),
			new.get("whatsapp"), team, day, staff, WINS)}
	frappe.throw(_("That company is no longer in the system. Add it again."))


def company_row(company, email, whatsapp, team: str, day, country: str | None = None, section: str = MEETINGS) -> dict:
	"""{"ok", "row"} for a company added by its email or WhatsApp number (an existing company with
	either is used), or {"ok": False, "message"}. A number without a country code is read in the
	partner's `country`, else the team's default country; with neither, the country is asked for
	({"needs_country": True}) instead of guessing."""
	company = (company or "").strip()
	country = paste.country_of(country) or paste.team_country(team)
	try:
		email = clean_email(email)
		if (whatsapp or "").strip() and not paste.has_country_code(str(whatsapp)) and not country:
			return {"ok": False, "needs_country": True,
				"message": _("Pick the partner's country: {0} has no country code.").format(str(whatsapp).strip())}
		stored, number = clean_number(whatsapp, country)
	except frappe.ValidationError as e:
		frappe.clear_messages()
		return {"ok": False, "message": error_text(e)}
	if not email and not number:
		return {"ok": False, "message": _("Add an email or a WhatsApp number (with the country code).")}
	staff = reporter(team)
	lead = match_lead(email, number)
	if lead:
		return {"ok": True, "row": lead_row(lead.name, team, day, staff, section)}
	by_email, by_whatsapp = find_partner_records([email], [number])
	if partner := (by_email.get(email) or by_whatsapp.get(number)):
		return {"ok": True, "row": partner_row(partner, team, day, staff, section)}
	if not company:
		return {"ok": False, "message": _("Add the company name.")}
	return {"ok": True, "row": new_row(company, email or stored, email, number, team, day, staff, section)}


# Sending
# -------


def meeting_of_team(name: str, team: str, day, members: set[str]) -> frappe._dict:
	"""The team's Meeting Log of that day, or PermissionError."""
	m = frappe.db.get_value(MEETING_LOG, name, ["name", "staff", "meeting_date", "lead", "team", "company",
		"removed_from_source"], as_dict=True)
	if not m or (m.team or (team if m.staff in members else None)) != team or getdate(m.meeting_date) != getdate(day):
		raise frappe.PermissionError(_("That meeting isn't one of your team's on this day."))
	return m


def company_key_of(row) -> str:
	"""lead, sp:<signed partner> or new:<email or number>: the company a row is about."""
	company_key = row.lead or (f"sp:{row.signed_partner}" if row.signed_partner else None)
	if not company_key and row.new:
		company_key = f"new:{(row.new.get('email') or row.new.get('whatsapp') or '').strip().lower()}"
	if not company_key or company_key == "new:":
		frappe.throw(_("A company needs an email or WhatsApp number."))
	return company_key


def check_row(raw: dict, team: str, day, members: set[str], staff: str) -> frappe._dict:
	"""A sent row of Today's meetings, checked: only known outcomes and types, a team member's
	meeting of that day."""
	row = frappe._dict(raw)
	row.section = MEETINGS
	row.outcome = row.outcome if row.outcome in OUTCOMES else N.HELD
	if row.type not in TYPES:
		row.type = row.auto_type if row.auto_type in TYPES else N.NEW
	row.wa_group, row.email_sla = bool(row.wa_group), bool(row.email_sla)
	if row.meeting:
		m = meeting_of_team(row.meeting, team, day, members)
		row.lead, row.staff = m.lead, m.staff
	elif row.staff not in members:
		row.staff = staff
	if row.lead and not frappe.db.exists(CONTACT, row.lead):
		frappe.throw(_("That company is no longer in the system. Add it again."))
	expected = row_key(team, day, company_key_of(row))
	# a row sent before keeps its key (a signed partner's or new company's is kept on its meeting);
	# a company's second meeting of the day has its own (meeting_key, see team_rows)
	sent_key = row.meeting and frappe.db.get_value(MEETING_LOG, row.meeting, "import_row_key")
	allowed = {sent_key, meeting_key(team, day, row.meeting)} if row.meeting else set()
	row.key = row.key if row.key and row.key in allowed else expected
	if row.outcome == N.RESCHEDULED:
		row.new_date = getdate(row.new_date) if row.new_date else None
		if not row.new_date:
			frappe.throw(_("{0}: pick the new date.").format(row.company or _("A rescheduled meeting")))
		if row.new_date <= getdate(day):
			frappe.throw(_("{0}: the new date must be after the meeting's day.").format(row.company))
	else:
		row.new_date = None
	return row


def check_win_row(raw: dict, team: str, day, members: set[str], staff: str) -> frappe._dict:
	"""A sent row of SLAs signed and portals given, checked. Credited to the team member it names,
	else to the sender (or the team's lead)."""
	row = frappe._dict(raw)
	row.section = WINS
	row.sla, row.portal = bool(row.sla), bool(row.portal)
	if row.staff not in members:
		row.staff = staff
	if row.lead and not frappe.db.exists(CONTACT, row.lead):
		frappe.throw(_("That company is no longer in the system. Add it again."))
	row.key = win_key(team, day, company_key_of(row))
	return row


def legacy_win_rows(raw_rows: list) -> list[dict]:
	"""A report sent from a page opened before the two sections (SLA and Portal on the meeting
	rows): its ticks as rows of SLAs signed and portals given, so nothing it sent is lost."""
	keep = ("lead", "signed_partner", "new", "company", "contact", "staff", "sla", "portal")
	return [{k: r.get(k) for k in keep} for r in raw_rows if isinstance(r, dict) and (r.get("sla") or r.get("portal"))]


def resolve(row, day) -> tuple[str, str]:
	if row.lead:
		c = frappe.db.get_value(CONTACT, row.lead, ["organization"], as_dict=True)
		return row.lead, c.organization or row.company or row.lead
	if row.signed_partner:
		return wins.resolve_company({"signed_partner": row.signed_partner}, day)
	return wins.resolve_company(dict(row.new or {}), day)


def adopt_win(p, lead: str, win_type: str, team: str) -> str | None:
	"""The team's win of that day sent from the report before the two sections (keyed by the
	company's meeting row): it now belongs to the company's row of SLAs signed and portals given."""
	name = frappe.db.get_value(PARTNER_WIN, {"partner": lead, "win_type": win_type, "win_date": p.date, "team": team,
		"source": wins.DAILY_REPORT, "import_row_key": ["!=", p.row_key]}, "name",
		order_by="removed_from_source asc, creation asc")
	if name:
		frappe.db.set_value(PARTNER_WIN, name, "import_row_key", p.row_key, update_modified=False)
	return name


def report_win(p, lead: str, company: str, win_type: str, claimed: bool, team: str) -> dict:
	"""One ticked (or unticked) box. Returns {"name", "state"}: counted, review, already, kept."""
	ours = frappe.db.get_value(PARTNER_WIN, {"import_row_key": p.row_key, "win_type": win_type}, "name") \
		or adopt_win(p, lead, win_type, team)
	day_win = any(
		w.import_row_key != p.row_key
		for w in frappe.get_all(
			PARTNER_WIN,
			filters={"partner": lead, "win_type": win_type, "win_date": p.date, "team": team,
				"removed_from_source": 0, "is_imported": 0, "review_status": ["not in", list(NOT_COUNTED)]},
			fields=["name", "import_row_key"],
		)
	)
	if not claimed:
		if ours:
			upsert_win(p, lead, company, win_type, False)
		return {"name": None, "state": None}
	if day_win and not ours:  # recorded during the day: it stays as it is
		return {"name": None, "state": "kept"}
	if not ours and frappe.db.exists(PARTNER_WIN, {"partner": lead, "win_type": win_type, "win_date": p.date,
		"team": team, "review_status": CANCELLED}):
		return {"name": None, "state": "cancelled"}  # Operations cancelled it that day: not again from here
	if not ours:
		original = credited_win(lead, win_type)
		if original and (original.team or quick.team_of([original.credited_to]).get(original.credited_to)) == team:
			return {"name": None, "state": "already"}
		if win_type == PORTAL_GIVEN and not credited_win(lead, SLA_SIGNED):
			frappe.throw(_("{0}: portal access comes after the SLA. Tick SLA signed too.").format(company))
	name = upsert_win(p, lead, company, win_type, True, source=wins.DAILY_REPORT)
	doc = frappe.db.get_value(PARTNER_WIN, name, ["review_status", "claim_reason"], as_dict=True)
	if doc.review_status == CANCELLED:  # Operations cancelled it: it stays cancelled
		return {"name": name, "state": "cancelled"}
	if doc.review_status == wins.PENDING_REVIEW:
		if not doc.claim_reason:
			frappe.db.set_value(PARTNER_WIN, name, "claim_reason", _(CLAIM_REASON), update_modified=False)
		return {"name": name, "state": "review"}
	return {"name": name, "state": "counted"}


def send_row(row, day, report) -> dict:
	"""A row of Today's meetings: its Meeting Log, updated or added (never a Partner Win)."""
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
		sla_signed=False,
		portal_given=False,
		next_action=_("Rescheduled meeting with {0}").format(company) if row.new_date else None,
		next_action_date=row.new_date,
		time=None,
		warnings=[],
	)
	tasks = {"whatsapp_group_created": int(row.wa_group), "follow_up_email_sent": int(row.email_sla)}
	name = row.meeting or frappe.db.get_value(MEETING_LOG, {"import_row_key": row.key}, "name")
	if name:
		doc = frappe.get_doc(MEETING_LOG, name)
		doc.update({
			"status": MEETING_LOG_STATUS[row.outcome],
			"meeting_type": row.type,
			"removed_from_source": 0,
			"import_row_key": doc.import_row_key or row.key,
			**tasks,
		})
		doc.flags.ignore_mandatory = not doc.time_slot
		doc.save(ignore_permissions=True, ignore_version=False)  # kept in the version history
		updated = True
	else:
		doc, updated = upsert_meeting_log(p, lead, company)
		if any(doc.get(k) != v for k, v in tasks.items()):
			doc.update(tasks)
			doc.flags.ignore_mandatory = not doc.time_slot
			doc.save(ignore_permissions=True, ignore_version=False)
	result = {"partner": lead, "company": company, "meeting_log": doc.name, "updated": updated,
		"sla_state": None, "portal_state": None}
	result["todo"] = upsert_todo(p, lead, company, report)
	advance_stage(lead, MEETING_HELD if row.outcome == N.HELD else PROSPECT)
	result["warnings"] = p.warnings
	return result


def send_win_row(row, day, team: str, before: dict) -> dict:
	"""A row of SLAs signed and portals given: Partner Wins only, credited to the row's person and
	the team, dated the report date. Never a Meeting Log."""
	lead, company = resolve(row, day)
	p = frappe._dict(row_key=row.key, date=getdate(day), staff=row.staff, company=company, warnings=[])
	sla = report_win(p, lead, company, SLA_SIGNED, row.sla, team)
	portal = report_win(p, lead, company, PORTAL_GIVEN, row.portal, team)
	stage = None
	if sla["state"] in ("counted", "kept", "already"):
		stage = STAGE_SLA
	if portal["state"] in ("counted", "kept", "already"):
		stage = PORTAL_ACTIVE
	if stage:
		advance_stage(lead, stage)
	return {"partner": lead, "company": company, "meeting_log": None, "updated": row.key in before, "todo": None,
		"sla_win": sla["name"], "portal_win": portal["name"], "sla_state": sla["state"], "portal_state": portal["state"],
		"warnings": p.warnings}


ROW_FIELDS = {
	MEETINGS: ("section", "company", "contact", "outcome", "type", "wa_group", "email_sla", "new_date", "staff"),
	WINS: ("section", "company", "contact", "sla", "portal", "staff"),
}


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
		"raw_json": json.dumps({k: row.get(k) for k in ROW_FIELDS[row.section or MEETINGS]}, default=str,
			ensure_ascii=False),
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


def take_out(report, keep: set[str], keep_meetings: set[str]) -> int:
	"""Rows sent before and missing now: they stop counting (nothing is deleted). Their meeting
	stops counting too, also one first added by an uploaded report (found by the row's link)."""
	gone = frappe.get_all(importer.IMPORT_ROW, filters={"report_import": report.name,
		"status": ["in", importer.COUNTED_ROW_STATUSES], "row_key": ["not in", list(keep) or [""]]},
		fields=["name", "row_key", "todo", "meeting_log"])
	for r in gone:
		frappe.db.set_value(importer.IMPORT_ROW, r.name, {"status": importer.REMOVED,
			"messages": _("Taken out of the report")}, update_modified=False)
		meetings = set(frappe.get_all(MEETING_LOG, filters={"import_row_key": r.row_key}, pluck="name"))
		if r.meeting_log:
			meetings.add(r.meeting_log)
		for name in meetings - keep_meetings:
			frappe.db.set_value(MEETING_LOG, name, "removed_from_source", 1)
		for name in frappe.get_all(PARTNER_WIN, filters={"import_row_key": r.row_key}, pluck="name"):
			remove_win(name)
		if r.todo and frappe.db.get_value("ToDo", r.todo, "status") == "Open":
			frappe.db.set_value("ToDo", r.todo, "status", "Cancelled")
	return len(gone)


def drop_unlisted_wins(team: str, day, keep: set[str], failed_leads: set[str]) -> int:
	"""The team's SLAs and portals of the day sent from the report but no longer in its SLAs
	signed and portals given: they stop counting (kept, never deleted). Recorded during the day or
	uploaded ones aren't the report's to take away."""
	gone = [
		w.name
		for w in frappe.get_all(PARTNER_WIN, filters={"team": team, "win_date": getdate(day), "source": wins.DAILY_REPORT,
			"removed_from_source": 0, "is_imported": 0, "review_status": ["not in", [CANCELLED]]},
			fields=["name", "import_row_key", "partner"])
		if w.import_row_key not in keep and w.partner not in failed_leads
	]
	for name in gone:
		remove_win(name)
	return len(gone)


def take_out_meetings(outs: list, day, reason: str) -> None:
	"""Meetings taken out of Today's meetings, or moved to SLAs signed and portals given: they stop
	counting (also one added by an uploaded report; never deleted), with who, when and why kept
	on the meeting."""
	date = getdate(day).strftime("%d/%m/%Y")
	for m in outs:
		frappe.db.set_value(MEETING_LOG, m.name, "removed_from_source", 1)
		text = (_("Moved to SLAs signed and portals given in the report for {0}: not counted as a meeting. Reason: {1}")
			if m.moved else _("Taken out of the report for {0}: not counted as a meeting. Reason: {1}")).format(date, reason)
		frappe.get_doc(MEETING_LOG, m.name).add_comment("Info", text)


def report_file(team: str, day, rows: list, names: dict) -> str:
	"""The report as sent, as a CSV in the daily report layout (kept with the Report Import)."""
	buf = io.StringIO()
	writer = csv.writer(buf)
	writer.writerow([header for header, _others in importer.TARGETS.values()])
	for r in rows:
		meeting = r.section != WINS
		writer.writerow([
			getdate(day).strftime("%d/%m/%Y"), names.get(r.staff, r.staff), r.company,
			r.contact if "@" in (r.contact or "") else "", "" if "@" in (r.contact or "") else r.contact,
			r.type if meeting else "", r.outcome if meeting else "", "", "Yes" if r.get("sla") else "No",
			"Yes" if r.get("portal") else "No",
			_("Rescheduled meeting") if r.get("new_date") else "", r.new_date.strftime("%d/%m/%Y") if r.get("new_date")
			else "", "",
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


def meetings_text(c: dict, today: bool = True) -> str:
	"""'Meetings today: 14 (10 new, 4 second, 0 follow-up) · 2 no-shows · 1 rescheduled' (the
	screen builds the same line as rows change)."""
	label = _("Meetings today") if today else _("Meetings")
	parts = [_("{0}: {1} ({2} new, {3} second, {4} follow-up)").format(label, c["held"], c["new"], c["second"],
		c["follow_up"])]
	if c["no_shows"]:
		parts.append(_("1 no-show") if c["no_shows"] == 1 else _("{0} no-shows").format(c["no_shows"]))
	if c["rescheduled"]:
		parts.append(_("{0} rescheduled").format(c["rescheduled"]))
	return " · ".join(parts)


def wins_text(c: dict) -> str:
	"""'SLAs signed: 3 · Portals given: 2'"""
	return _("SLAs signed: {0} · Portals given: {1}").format(c["slas"], c["portal"])


def counts_of(rows, win_rows=()) -> dict:
	"""Meetings from Today's meetings only; SLAs and portals from SLAs signed and portals given."""
	held = [r for r in rows if r.outcome == N.HELD]
	return {
		"held": len(held),
		"new": sum(1 for r in held if r.type == N.NEW),
		"second": sum(1 for r in held if r.type == N.SECOND),
		"follow_up": sum(1 for r in held if r.type == N.FOLLOW_UP),
		"no_shows": sum(1 for r in rows if r.outcome == N.NO_SHOW),
		"rescheduled": sum(1 for r in rows if r.outcome == N.RESCHEDULED),
		"slas": sum(1 for r in win_rows if r.sla),
		"portal": sum(1 for r in win_rows if r.portal),
	}


def _commit():
	if not frappe.flags.in_test:
		frappe.db.commit()


def parse_list(value) -> list:
	value = frappe.parse_json(value) if isinstance(value, str) else value
	return value if isinstance(value, list) else []


def check_rows(raw_rows: list, raw_wins: list, team: str, day, members: set[str], staff: str):
	"""Every sent row checked, the same for sending and for the preview: (meeting rows, win rows,
	problems, leads of win rows that failed, rows listed twice). The same company twice in a section counts
	once."""
	checked, checked_wins, problems, twice = [], [], [], []
	failed_leads: set[str] = set()
	seen, seen_meetings = set(), set()
	for section, raws, check, out in ((MEETINGS, raw_rows, check_row, checked), (WINS, raw_wins, check_win_row,
		checked_wins)):
		for raw in raws:
			if not isinstance(raw, dict):
				continue
			try:
				row = check(raw, team, day, members, staff)
			except frappe.ValidationError as e:
				frappe.clear_messages()
				problems.append({"company": raw.get("company") or "", "reason": error_text(e)})
				if section == WINS and raw.get("lead"):
					failed_leads.add(raw["lead"])
				continue
			if row.meeting:
				if row.meeting in seen_meetings:  # the same meeting twice: once is enough
					twice.append(row)
					continue
				seen_meetings.add(row.meeting)
				if row.key in seen:  # another meeting with the same company: a row of its own
					row.key = meeting_key(team, day, row.meeting)
			if row.key in seen:  # the same company twice in a section: once is enough
				twice.append(row)
				continue
			seen.add(row.key)
			out.append(row)
	return checked, checked_wins, problems, failed_leads, twice


# Check before sending (G1, P6): the same checks as sending, nothing written
# -------------------------------------------------------------------------

NEW_COMPANY, FORWARD, BLOCKED, OTHER_OWNER, TWICE, UNMATCHED = (
	"new", "forward", "blocked", "other_owner", "twice", "unmatched")
PREVIEW_GROUPS = (UNMATCHED, OTHER_OWNER, TWICE, BLOCKED, NEW_COMPANY, FORWARD)


def _preview_row(row, heads: dict, team: str, labels: dict) -> list[tuple[str, dict]]:
	"""[(group, item)] for one checked row."""
	from vertex_outreach import lifecycle as L
	from vertex_outreach import matcher
	from vertex_outreach.central import take
	from vertex_outreach.operations.distribute import credited_win
	from vertex_outreach.operations.panel import owner_text

	item = {"company": row.company or "", "lead": row.lead, "section": row.section, "key": row.key}
	out = []
	if not row.lead and not row.signed_partner:
		new = row.new or {}
		found = matcher.match(email=new.get("email"), phone=new.get("whatsapp"), name=row.company)
		if found["main"]:
			name = frappe.db.get_value(CONTACT, found["main"], "organization") or found["main"]
			return [(TWICE, {**item, "reason": _("Already in the system as {0}").format(name), "fix": "use",
				"use": found["main"], "use_name": name})]
		reason = _("A new company")
		if found["possible"]:
			reason = _("A new company; possibly the same as {0}").format(", ".join(
				frappe.db.get_value(CONTACT, m, "organization") or m for m in found["possible"][:3]))
		return [(NEW_COMPANY, {**item, "reason": reason, "fix": "create"})]
	head = heads.get(row.lead)
	if not head:
		return out
	if not (head.owner_type == "Team" and head.owner_team == team):
		item_o = {**item, "reason": _("Owned by {0}").format(owner_text(head)), "fix": "take" if take.can_take(head)
			else "ask"}
		out.append((OTHER_OWNER, item_o))
	stage = head.lifecycle_stage or L.NEW
	if row.section == MEETINGS:
		goes_to = L.MET if row.outcome == N.HELD else None
		if goes_to and L.rank(goes_to) > L.rank(stage):
			out.append((FORWARD, {**item, "reason": _("{0} → {1}").format(_(stage), _(goes_to))}))
		elif row.outcome != N.HELD and L.rank(stage) >= L.rank(L.MET):
			out.append((BLOCKED, {**item, "reason": _("Reported {0}, but already {1}: it stays {1}").format(
				_(row.outcome).lower(), _(stage))}))
	else:
		for ticked, win_type, goes_to in ((row.sla, wins.SLA_SIGNED, L.SLA_SIGNED),
			(row.portal, wins.PORTAL_GIVEN, L.PORTAL_ACTIVE)):
			if not ticked:
				continue
			won = credited_win(row.lead, win_type)
			if won:
				whose = labels.get(won.team, won.team) if won.team else ""
				out.append((TWICE, {**item, "reason": _("{0} already counted on {1}{2}").format(_(win_type),
					frappe.utils.formatdate(won.win_date, "d MMM"), f" ({whose})" if whose else ""), "fix": "skip"}))
			elif L.rank(goes_to) > L.rank(stage):
				out.append((FORWARD, {**item, "reason": _("{0} → {1}").format(_(stage), _(goes_to))}))
	return out


@frappe.whitelist(methods=["POST"])
def preview_report(rows, date: str | None = None, team: str | None = None, win_rows=None) -> dict:
	"""What sending would do, row by row, in groups: rows that can't be matched, other owners' companies,
	duplicates or already counted, blocked downgrades, new companies and moves forward. Writes nothing."""
	from vertex_outreach.operations.setup import team_labels

	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	raw_rows = parse_list(rows)
	raw_wins = parse_list(win_rows) if win_rows is not None else legacy_win_rows(raw_rows)
	members = set(goals.members(team))
	checked, checked_wins, problems, _failed, twice = check_rows(raw_rows[:MAX_ROWS], raw_wins[:MAX_ROWS], team,
		day, members, reporter(team))
	leads = list({r.lead for r in checked + checked_wins if r.lead})
	heads = {h.name: h for h in frappe.get_all(CONTACT, filters={"name": ["in", leads or [""]]},
		fields=["name", "organization", "owner_type", "owner_team", "lifecycle_stage", "owner_basis"])}
	labels = team_labels()
	groups = {g: [] for g in PREVIEW_GROUPS}
	for p in problems:
		groups[UNMATCHED].append({"company": p["company"], "reason": p["reason"], "fix": "skip"})
	for r in twice:
		groups[TWICE].append({"company": r.company or "", "lead": r.lead, "section": r.section,
			"reason": _("Listed twice: counted once"), "fix": "skip"})
	for row in checked + checked_wins:
		for group, item in _preview_row(row, heads, team, labels):
			groups[group].append(item)
	needs_look = sum(len(groups[g]) for g in (UNMATCHED, OTHER_OWNER, TWICE, BLOCKED))
	return {"groups": groups, "counts": {g: len(v) for g, v in groups.items()}, "needs_look": needs_look,
		"rows": len(checked) + len(checked_wins)}


@frappe.whitelist(methods=["POST"])
def send_report(rows, date: str | None = None, team: str | None = None, reason: str | None = None,
	whatsapp_cleared: str | None = None, whatsapp_open: int | str | None = None, win_rows=None,
	taken_out=None) -> dict:
	"""Send (or change) the team's report for the date, one row at a time: `rows` (Today's
	meetings) and `win_rows` (SLAs signed and portals given). `taken_out`: [{"meeting", "moved"}],
	the team's meetings of the day taken out of Today's meetings or moved to SLAs signed and
	portals given; they need `reason`, as a manager's correction does. whatsapp_cleared ("Yes" /
	"No", with whatsapp_open: how many chats are still open) answers the day's question; left out,
	the earlier answer stays."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	report = sent_report(team, day)
	if not editable(report, day):
		frappe.throw(_("This report can no longer be changed here. Ask Operations to correct it."),
			frappe.PermissionError, title=_("Report closed"))
	correction = is_correction(report, day, team)
	reason = (reason or "").strip()
	if correction and not reason:
		frappe.throw(_("Say why you're correcting this report."), title=_("Reason needed"))
	answer = whatsapp_answer(whatsapp_cleared, whatsapp_open, report)
	before = sent_rows(team, day) if report else {}
	before_answer = (report.whatsapp_cleared or None, cint(report.whatsapp_open)) if report else (None, 0)
	raw_rows = parse_list(rows)
	# sent from a page opened before the two sections: its SLA and Portal ticks become win rows
	raw_wins = parse_list(win_rows) if win_rows is not None else legacy_win_rows(raw_rows)
	if len(raw_rows) > MAX_ROWS or len(raw_wins) > MAX_ROWS:
		frappe.throw(_("A report can have up to {0} companies.").format(MAX_ROWS))
	empty = [str(r.get("company") or _("A company")) for r in raw_wins
		if isinstance(r, dict) and not (r.get("sla") or r.get("portal"))]
	if empty:
		frappe.throw(_("Tick SLA signed or Portal given, or remove this company: {0}").format(", ".join(empty)),
			title=_("Nothing ticked"))
	members = set(goals.members(team))
	staff = reporter(team)
	checked, checked_wins, problems, failed_leads, _twice = check_rows(raw_rows, raw_wins, team, day, members, staff)

	listed = {r.meeting for r in checked if r.meeting}
	outs = []
	for item in parse_list(taken_out)[:MAX_ROWS]:
		name = item.get("meeting") if isinstance(item, dict) else item
		if not name or name in listed:
			continue
		m = meeting_of_team(name, team, day, members)
		if not m.removed_from_source and name not in {o.name for o in outs}:
			outs.append(frappe._dict(m, moved=bool(isinstance(item, dict) and item.get("moved"))))
	if outs and not reason:
		frappe.throw(_("Say why you're taking these meetings out of the report: {0}").format(
			", ".join(o.company or o.lead or o.name for o in outs)), title=_("Reason needed"))

	names = {u: frappe.db.get_value("User", u, "full_name") or u
		for u in {r.staff for r in checked + checked_wins} | {staff}}
	# everything recorded from the report is for this team, whoever of the pair sends it
	frappe.flags.vo_record_team = team
	try:
		return _send(frappe._dict(team=team, day=day, report=report, checked=checked, checked_wins=checked_wins,
			problems=problems, failed_leads=failed_leads, outs=outs, raw_total=len(raw_rows) + len(raw_wins),
			staff=staff, names=names, correction=correction, reason=reason, answer=answer, before=before,
			before_answer=before_answer))
	finally:
		frappe.flags.vo_record_team = None


def _send(s) -> dict:
	team, day, problems = s.team, s.day, s.problems
	report = ensure_report(team, day, report_file(team, day, s.checked + s.checked_wins, s.names))
	take_out_meetings(s.outs, day, s.reason)
	_commit()
	sent, sent_wins, failed, review, already = [], [], set(), 0, 0
	failed_leads = set(s.failed_leads)
	meetings_kept = set()
	for row in s.checked + s.checked_wins:
		frappe.db.savepoint(SAVEPOINT)
		try:
			if row.section == WINS:
				result = send_win_row(row, day, team, s.before)
			else:
				result = send_row(row, day, report)
		except Exception as e:  # one row's problem never stops the others
			frappe.db.rollback(save_point=SAVEPOINT)
			frappe.clear_messages()
			failed.add(row.key)  # what was sent before for it stays as it was
			if row.section == WINS and row.lead:
				failed_leads.add(row.lead)
			if row.meeting:
				meetings_kept.add(row.meeting)
			problems.append({"company": row.company or "", "reason": error_text(e)
				if isinstance(e, frappe.ValidationError) else _("This row couldn't be saved. Try again or ask Operations.")})
			if not isinstance(e, frappe.ValidationError):
				frappe.log_error(title="Daily report row")
			continue
		review += [result["sla_state"], result["portal_state"]].count("review")
		already += [result["sla_state"], result["portal_state"]].count("already")
		status = importer.WARNING if result["warnings"] else (importer.UPDATED if result["updated"] else importer.IMPORTED)
		save_report_row(report, row, day, result, status, result["warnings"])
		if result.get("meeting_log"):
			meetings_kept.add(result["meeting_log"])
		(sent_wins if row.section == WINS else sent).append(row)
		_commit()

	keep = {r.key for r in sent + sent_wins} | failed
	if not sent and not sent_wins and not problems:
		# a day without meetings is still a report: one row says so, so "Report in" counts it
		nothing = frappe._dict(key=row_key(team, day, "nothing"), staff=s.staff, company=None, section=MEETINGS)
		save_report_row(report, nothing, day, None, importer.IMPORTED, [_("No meetings today")])
		keep.add(nothing.key)
	removed = take_out(report, keep, meetings_kept)
	removed += drop_unlisted_wins(team, day, {r.key for r in sent_wins} | failed, failed_leads)
	counts = counts_of(sent, sent_wins)
	report.db_set({
		"status": importer.DONE_WITH_ERRORS if problems else importer.DONE,
		"rows_total": s.raw_total,
		"imported": len(sent) + len(sent_wins),
		"errors": len(problems),
		"removed": removed,
		"date_from": getdate(day),
		"date_to": getdate(day),
		"report_date": getdate(day),
		"reported_for": s.staff,
		"whatsapp_cleared": s.answer[0],
		"whatsapp_open": s.answer[1],
	})
	if not problems:
		# sent, and the Report Import is saved: the draft is done (kept when rows still need fixing)
		frappe.db.delete(DRAFT, {"name": draft_name(team, day)})
	if s.correction:
		changes = describe_changes(s.before, sent + sent_wins, s.outs)
		if s.answer != s.before_answer:
			line = _("All partner WhatsApp chats answered: {0}").format(answer_text(s.answer))
			changes = line if changes == _("Sent again with no changes") else f"{changes}\n{line}"
		record_correction(team, day, report.name, s.reason, changes)
	_commit()
	metrics.clear_cache()
	frappe.publish_realtime("vo_operations_refresh", {"report_import": report.name})
	sent_at = quick.london_time(frappe.db.get_value(importer.REPORT_IMPORT, report.name, "modified"))
	from vertex_outreach.central.changes import REALTIME_EVENT
	from vertex_outreach.operations.setup import full_names_of

	by = full_names_of({frappe.session.user}).get(frappe.session.user) or frappe.session.user
	# every number on every open page (reports in, held, SLAs, portals, goals)
	frappe.publish_realtime(REALTIME_EVENT, {"teams": [team], "what": ["report"]})
	# the team's other open report screens stop saving their draft and show it was sent
	frappe.publish_realtime(SENT_EVENT, {"team": team, "date": str(getdate(day)), "done": not problems,
		"at": sent_at, "by": by})
	extra = []
	if review:
		extra.append(_("1 sent to Operations to check") if review == 1 else _("{0} sent to Operations to check").format(review))
	if problems:
		extra.append(_("1 company needs fixing") if len(problems) == 1 else _("{0} companies need fixing").format(len(problems)))
	is_today = getdate(day) == goals.london_today()
	return {
		"ok": not problems,
		"message": (_("Report corrected for {0}") if s.correction else _("Report sent for {0}")).format(
			getdate(day).strftime("%d/%m/%Y")),
		"summary": meetings_text(counts, is_today),
		"wins_summary": wins_text(counts),
		"notes": extra,
		"problems": problems,
		"counts": {**counts, "review": review, "already": already, "removed": removed, "taken_out": len(s.outs)},
		"sent_at": sent_at,
		"sent_by": by,
		"is_today": is_today,
	}


# Drafts
# ------


def draft_name(team: str, day) -> str:
	return f"{team} {getdate(day)}"


def read_draft(team: str, day) -> dict | None:
	d = frappe.db.get_value(DRAFT, draft_name(team, day), ["data", "saved_by", "modified"], as_dict=True)
	if not d:
		return None
	try:
		data = json.loads(d.data or "{}")
	except ValueError:
		return None
	from vertex_outreach.operations.setup import full_names_of

	by = full_names_of({d.saved_by}).get(d.saved_by) or d.saved_by
	return {"data": data if isinstance(data, dict) else {}, "saved_at": quick.london_time(d.modified), "by": by}


def sent_drafts() -> tuple[list[str], list[str]]:
	"""(drafts whose team and date have a Done report, drafts never sent), by name."""
	done, unsent = [], []
	for d in frappe.get_all(DRAFT, fields=["name", "team", "report_date"], order_by="report_date, name"):
		report = sent_report(d.team, d.report_date) if d.team and d.report_date else None
		(done if is_done(report) else unsent).append(d.name)
	return done, unsent


def clear_sent_drafts(dry_run: bool = False) -> dict:
	"""Delete the drafts of reports already sent with no problems. Safe to run again: a second run
	finds nothing to delete. Drafts never sent are kept and listed."""
	done, unsent = sent_drafts()
	if not dry_run:
		for name in done:
			frappe.delete_doc(DRAFT, name, ignore_permissions=True, force=True)
	return {"deleted": done, "kept": unsent}


def restore(fresh: list[dict], rows, removed, section: str = MEETINGS) -> list[dict]:
	"""One section's rows of the day with the draft on top: on a row still there, what the user
	chose (a box recorded during the day stays as it is); companies added in the draft; and
	meetings booked or wins recorded since, unless the user had taken that row out."""
	by_key = {r["key"]: r for r in fresh}
	removed = set(removed or [])
	fields = DRAFT_FIELDS[section]
	out = []
	for d in rows or []:
		if not isinstance(d, dict) or d.get("section", section) != section:
			continue
		row = by_key.pop(d.get("key"), None)
		if row is None:
			if section == MEETINGS:  # a draft kept before the two sections had the ticks on its rows
				d = {k: v for k, v in d.items() if k not in ("sla", "portal", "sla_state", "portal_state", "sla_locked",
					"portal_locked")}
			out.append({**d, "section": section})  # added in the draft: checked again when it is sent
			continue
		for field in fields:
			if field in d and not row.get(f"{field}_locked"):
				row[field] = d[field]
		out.append(row)
	out += [r for key, r in by_key.items() if key not in removed]
	return out


@frappe.whitelist(methods=["POST"])
def save_draft(rows, date: str | None = None, team: str | None = None, lines=None, removed=None,
	whatsapp_cleared: str | None = None, whatsapp_open: int | str | None = None, win_rows=None, win_lines=None,
	removed_wins=None, taken_out=None) -> dict:
	"""Keep the report as it is on the page (autosave), both sections: restored when it is opened
	again."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = report_day(date)
	report = sent_report(team, day)
	if not editable(report, day):
		frappe.throw(_("This report can no longer be changed here. Ask Operations to correct it."),
			frappe.PermissionError, title=_("Report closed"))
	if is_done(report):
		# sent meanwhile (from another laptop, or a save that left before the send): no draft
		return {"saved_at": None, "sent": True}
	rows, lines, removed = parse_list(rows), parse_list(lines), parse_list(removed)
	win_rows, win_lines, removed_wins = parse_list(win_rows), parse_list(win_lines), parse_list(removed_wins)
	taken_out = [t for t in parse_list(taken_out) if isinstance(t, dict) and t.get("meeting")]
	if len(rows) > MAX_ROWS or len(win_rows) > MAX_ROWS:
		frappe.throw(_("A report can have up to {0} companies.").format(MAX_ROWS))
	cleared = whatsapp_cleared if whatsapp_cleared in ("Yes", "No") else None
	data = json.dumps({"rows": rows, "win_rows": win_rows, "lines": lines[: paste.MAX_LINES],
		"win_lines": win_lines[: paste.MAX_LINES], "removed": [str(k) for k in removed][:MAX_ROWS],
		"removed_wins": [str(k) for k in removed_wins][:MAX_ROWS],
		"taken_out": [{"meeting": str(t["meeting"]), "moved": bool(t.get("moved")), "company": str(t.get("company") or "")}
			for t in taken_out][:MAX_ROWS],
		"whatsapp": {"cleared": cleared, "open": cint(whatsapp_open) if cleared == "No" else 0}},
		default=str, ensure_ascii=False)
	if len(data) > MAX_DRAFT:
		frappe.throw(_("This report is too big to keep as a draft. Send it instead."))
	name = draft_name(team, day)
	values = {"data": data, "saved_by": frappe.session.user}
	if frappe.db.exists(DRAFT, name):
		frappe.db.set_value(DRAFT, name, values)
	else:
		try:
			frappe.get_doc({"doctype": DRAFT, "name": name, "team": team, "report_date": getdate(day), **values}).insert(
				ignore_permissions=True)
		except frappe.DuplicateEntryError:  # saved from another tab a moment ago
			frappe.clear_messages()
			frappe.db.set_value(DRAFT, name, values)
	return {"saved_at": quick.london_time(frappe.db.get_value(DRAFT, name, "modified"))}


# The day's question
# ------------------


def whatsapp_answer(cleared, still_open, report) -> tuple[str | None, int]:
	"""("Yes", 0), ("No", how many still open), or the answer sent before when left out."""
	cleared = (cleared or "").strip()
	if not cleared:
		return (report.whatsapp_cleared or None, cint(report.whatsapp_open)) if report else (None, 0)
	if cleared not in ("Yes", "No"):
		frappe.throw(_("Answer Yes or No: were all partner WhatsApp chats answered?"))
	if cleared == "Yes":
		return "Yes", 0
	still_open = cint(still_open)
	if still_open < 1:
		frappe.throw(_("Say how many WhatsApp chats are still open."), title=_("How many still open?"))
	return "No", still_open


def answer_text(answer) -> str:
	if answer[0] == "Yes":
		return _("Yes")
	if answer[0] == "No":
		return _("No, {0} still open").format(answer[1])
	return _("not answered")


# Corrections
# -----------

CHANGE_FIELDS = (("outcome", "What happened"), ("type", "Type"))
BOX_FIELDS = {
	MEETINGS: (("wa_group", "WhatsApp group created"), ("email_sla", "Email and draft SLA sent")),
	WINS: (("sla", "SLA signed"), ("portal", "Portal given")),
}


def describe_changes(before: dict[str, dict], after: list, outs: list | None = None) -> str:
	"""What a correction changed, one line each: meetings taken out or moved to SLAs signed and
	portals given, companies added and removed in each section, and for the others the outcome,
	type and ticks that changed."""
	lines = []
	for m in outs or []:
		company = m.company or m.lead or m.name
		lines.append((_("Moved {0} from the meetings to SLAs signed and portals given") if m.moved
			else _("Took out the meeting with {0}")).format(company))
	taken = {m.name for m in outs or []}
	now = {r.key: r for r in after}
	for key, r in now.items():
		section = r.section or MEETINGS
		old = before.get(key)
		if old is None:
			lines.append((_("Added {0} to SLAs signed and portals given") if section == WINS else _("Added {0}")).format(
				r.company or _("a company")))
			continue
		if section == MEETINGS:
			for field, label in CHANGE_FIELDS:
				if (old.get(field) or "") != (r.get(field) or "") and not (field == "type" and r.outcome == N.NO_SHOW):
					lines.append(_("{0}: {1} changed from {2} to {3}").format(r.company, _(label), _(old.get(field) or "—"),
						_(r.get(field) or "—")))
		for field, label in BOX_FIELDS[section]:
			if bool(old.get(field)) != bool(r.get(field)):
				lines.append((_("{0}: {1} ticked") if r.get(field) else _("{0}: {1} unticked")).format(r.company, _(label)))
	for key, old in before.items():
		if key in now or not old.get("company") or (old.get("_meeting") and old["_meeting"] in taken):
			continue
		lines.append((_("Removed {0} from SLAs signed and portals given") if old.get("section") == WINS
			else _("Removed {0}")).format(old["company"]))
	return "\n".join(lines) or _("Sent again with no changes")


def record_correction(team: str, day, report: str, reason: str, changes: str) -> str:
	"""Close the team's open requests for the day with this correction, or keep it on its own."""
	values = {"status": CORRECTED, "report_import": report, "corrected_by": frappe.session.user,
		"corrected_on": now_datetime(), "reason": reason, "changes": changes}
	requests = open_requests(team, day)
	for r in requests:
		doc = frappe.get_doc(CORRECTION, r.name)
		doc.update(values)
		doc.save(ignore_permissions=True, ignore_version=False)
	if requests:
		return requests[0].name
	return frappe.get_doc({"doctype": CORRECTION, "team": team, "report_date": getdate(day), **values}).insert(
		ignore_permissions=True).name


@frappe.whitelist(methods=["POST"])
def request_correction(date: str | None = None, details: str | None = None, team: str | None = None) -> dict:
	"""Ask Operations to correct it: the team, the date and what's wrong go to Needs attention."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	day = getdate(date) if date else default_day()
	if day > goals.london_today():
		frappe.throw(_("The report can't be for a day that hasn't happened yet."))
	details = (details or "").strip()
	if not details:
		frappe.throw(_("Say what's wrong with the report."), title=_("What's wrong?"))
	open_ = open_requests(team, day)
	if open_:  # one open request per team and day: a second ask adds to it
		doc = frappe.get_doc(CORRECTION, open_[0].name)
		doc.request = f"{doc.request}\n{details}"
		doc.save(ignore_permissions=True, ignore_version=False)
	else:
		doc = frappe.get_doc({"doctype": CORRECTION, "team": team, "report_date": day, "status": REQUESTED,
			"requested_by": frappe.session.user, "request": details,
			"report_import": (sent_report(team, day) or {}).get("name")}).insert(ignore_permissions=True)
	metrics.clear_cache()
	return {"name": doc.name, "message": _("Sent to Operations. They'll correct the report and it will update.")}


def correction_requests(teams: list[str] | None = None) -> list[dict]:
	"""Open requests, oldest first (teams None: every team), for Needs attention and Reports."""
	filters = {"status": REQUESTED}
	if teams is not None:
		filters["team"] = ["in", teams or [""]]
	rows = frappe.get_all(CORRECTION, filters=filters, fields=["name", "team", "report_date", "request", "requested_by",
		"creation", "partner_win"], order_by="creation", limit=50)
	from vertex_outreach.operations.setup import display_team, full_names_of

	names = full_names_of({r.requested_by for r in rows})
	won = {
		w.name: w
		for w in frappe.get_all(PARTNER_WIN, filters={"name": ["in", [r.partner_win for r in rows if r.partner_win] or [""]]},
			fields=["name", "company", "win_type"])
	}
	return [
		{"id": r.name, "team": r.team, "label": display_team(r.team), "date": str(r.report_date),
			"request": r.request or "", "by": names.get(r.requested_by) or r.requested_by or "", "at": str(r.creation),
			# about one win (asked from Recently added): opened on the Partner wins page
			"win": r.partner_win or None,
			"win_text": f"{won[r.partner_win].company or ''}, {_(won[r.partner_win].win_type)}" if r.partner_win in won
			else ""}
		for r in rows
	]


# Added only for an SLA?
# ----------------------
# Before the two sections, a company reported only to record its SLA or portal had to be given a
# meeting too. These are the likely cases, for a manager to fix with Correct report (move the
# company to SLAs signed and portals given). Nothing is changed by itself.

REVIEW_DAYS = 30


def sla_only_meetings(teams: list[str] | None = None, days: int = REVIEW_DAYS) -> list[dict]:
	"""Companies with a counted SLA or portal win and a counted meeting on the same day, that had
	a held meeting before that day, over the last `days` days (teams None: every team), newest
	first: {"team", "label", "date", "company", "partner", "meeting", "status", "type", "wins",
	"earlier"}."""
	since = goals.london_today() - timedelta(days=days)
	values = {"since": since, "done": DONE, "cancelled": N.CANCELLED, "not_counted": tuple(NOT_COUNTED)}
	team_filter = ""
	if teams is not None:
		team_filter = "and m.`team` in %(teams)s"
		values["teams"] = tuple(teams) or ("",)
	rows = frappe.db.sql(
		f"""select m.`name` as meeting, m.`team`, m.`meeting_date` as day, m.`lead` as partner, m.`company`,
			m.`status`, m.`meeting_type`,
			group_concat(distinct w.`win_type` order by w.`win_type` desc separator '|') as win_types,
			(select max(e.`meeting_date`) from `tab{MEETING_LOG}` e where e.`lead` = m.`lead` and e.`status` = %(done)s
				and e.`removed_from_source` = 0 and e.`meeting_date` < m.`meeting_date`) as earlier
		from `tab{MEETING_LOG}` m
		join `tab{PARTNER_WIN}` w on w.`partner` = m.`lead` and w.`win_date` = m.`meeting_date`
			and w.`removed_from_source` = 0 and ifnull(w.`duplicate_of`, '') = ''
			and ifnull(w.`review_status`, '') not in %(not_counted)s
		where m.`removed_from_source` = 0 and m.`is_imported` = 0 and m.`status` != %(cancelled)s
			and m.`meeting_date` >= %(since)s and ifnull(m.`team`, '') != '' {team_filter}
		group by m.`name`
		having earlier is not null
		order by m.`meeting_date` desc, m.`team`, m.`company`
		limit 200""",  # noqa: S608 - fixed table names only
		values,
		as_dict=True,
	)
	from vertex_outreach.operations.setup import display_team

	contacts = {
		c.name: c.organization
		for c in frappe.get_all(CONTACT, filters={"name": ["in", [r.partner for r in rows] or [""]]},
			fields=["name", "organization"])
	}
	from vertex_outreach.central.ids import company_ids

	cids = company_ids([r.partner for r in rows])
	return [
		{"team": r.team, "label": display_team(r.team), "date": str(r.day), "partner": r.partner, "meeting": r.meeting,
			"company_vertex_id": cids.get(r.partner) or "",
			"company": contacts.get(r.partner) or r.company or "", "status": _(STATUS_OF.get(r.status, r.status)),
			"type": _(r.meeting_type) if r.meeting_type else "",
			"wins": ", ".join(_("Portal given") if t == PORTAL_GIVEN else _(t) for t in (r.win_types or "").split("|") if t),
			"earlier": str(r.earlier)}
		for r in rows
	]


# Past reports (My Work and the Ops Dashboard)
# --------------------------------------------

PAST_DAYS = 14
ON_TIME, LATE, MISSING, ASKED = "on_time", "late", "missing", "asked"


def _days_back(days: int) -> list:
	"""The working days of the last `days` days, newest first, today included."""
	today = goals.london_today()
	return [d for d in (today - timedelta(days=i) for i in range(days)) if metrics.is_working_day(d)]


def report_states(teams: list[str], days: list) -> dict:
	"""{team: {day: {"state", "at", "by", "late_on"}}}: two queries for every team and day."""
	from vertex_outreach.operations.setup import full_names_of

	prints = {fingerprint(t, d): (t, d) for t in teams for d in days}
	reports = frappe.get_all(importer.REPORT_IMPORT, filters={"template": TEMPLATE,
		"source_fingerprint": ["in", list(prints) or [""]]},
		fields=["name", "source_fingerprint", "creation", "modified", "modified_by"])
	names = full_names_of({r.modified_by for r in reports})
	asked = {(r.team, str(r.report_date)) for r in frappe.get_all(CORRECTION, filters={"team": ["in", teams or [""]],
		"status": REQUESTED, "partner_win": ["is", "not set"], "report_date": [">=", min(days) if days else getdate()]},
		fields=["team", "report_date"])}
	out = {t: {str(d): {"state": MISSING} for d in days} for t in teams}
	for r in reports:
		team, day = prints[r.source_fingerprint]
		late = sent_late_on(r, day)
		out[team][str(day)] = {"state": LATE if late else ON_TIME, "at": quick.london_time(r.modified),
			"by": names.get(r.modified_by) or first_name_of(r.modified_by), "late_on": str(late) if late else None}
	for team, day in asked:
		if day in out.get(team, {}):
			out[team][day]["asked"] = True
	return out


@frappe.whitelist()
def past_reports(team: str | None = None) -> dict:
	"""My Work's "Past reports": the team's last 14 days (working days), newest first, one row a day: sent (when,
	by whom, late), not sent, or a correction asked. Only a day up to 7 days back can still be sent."""
	only_for(REPORT_ROLES)
	team = report_team(team)
	days = _days_back(PAST_DAYS)
	states = report_states([team], days)[team]
	today = goals.london_today()
	return {"team": team, "can_pick_date": can_pick_date(), "days": [
		{"date": str(d), **states[str(d)], "can_send": states[str(d)]["state"] == MISSING
			and (sees_everyone() or (today - d).days <= MAX_DAYS_BACK)} for d in days]}


@frappe.whitelist()
def report_calendar() -> dict:
	"""The Ops Dashboard's report calendar: each active team's last 14 days, on time, late or missing."""
	from vertex_outreach.central.owner import only_managers
	from vertex_outreach.operations.setup import display_team

	only_managers()
	teams = frappe.get_all("Team", filters={"active": 1}, pluck="name", order_by="name")
	days = list(reversed(_days_back(PAST_DAYS)))
	states = report_states(teams, days)
	return {"days": [str(d) for d in days], "teams": [{"team": t, "label": display_team(t),
		"days": [states[t][str(d)] for d in days]} for t in teams]}
