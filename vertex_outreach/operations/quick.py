# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""My Work for staff: today's report status, the team's main goal, what they added today and
yesterday, uploading today's report, and marking SLAs and portal access quickly (from the team's
companies, a pasted list, or a single new company).

Every path saves the same Partner Win through wins.save_win, so the same rules apply everywhere:
one counted win per company per type across the whole organisation, portal only after a counted
SLA (a manager may override), the same-day change rule and the version history. Sources: Quick
(the companies list), Bulk (a pasted list), Manual (the single form) and Import (daily reports).

Everything here is the current user's own and is worded for staff: no record names, no
"duplicate claim" or "validation", no desk links."""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint

from vertex_outreach import company_groups
from vertex_outreach.contacts import CONTACT
from vertex_outreach.meetings import only_for
from vertex_outreach.operations import company, goals, metrics, paste, portfolio, targets, wins
from vertex_outreach.operations.distribute import NOT_COUNTED, STAGES

QUICK, BULK = "Quick", "Bulk"
PAGE_LENGTH = 25
MAX_LINES = paste.MAX_LINES
WIN_LABEL = {wins.SLA_SIGNED: "SLA signed", wins.PORTAL_GIVEN: "Portal given"}
SHORT_METRIC = {
	"slas_signed": "SLAs",
	"portal_given": "Portal",
	"meetings_held": "Meetings",
	"new": "New meetings",
	"second": "Second meetings",
	"follow_up": "Follow-ups",
}
# bulk list statuses
READY, ALREADY, OTHER_TEAM, NOT_FOUND, MANY, NEEDS_SLA, TWICE, UNREADABLE = (
	"ready",
	"already",
	"other_team",
	"not_found",
	"many",
	"needs_sla",
	"twice",
	"unreadable",
)


def roles():
	from vertex_outreach.operations.my_work import MY_WORK_ROLES

	return MY_WORK_ROLES


def win_label(win_type: str) -> str:
	return _(WIN_LABEL.get(win_type, win_type))


def my_team(user: str | None = None) -> str | None:
	"""The team in whose pair the user is (lead or IT partner), else their Staff Profile's."""
	from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

	return team_of_user(user or frappe.session.user)


def team_users(user: str) -> list[str]:
	"""Whose meetings make up "my team's companies": the team's members, or just me."""
	team = my_team(user)
	users = goals.members(team) if team else []
	return sorted({*users, user})


def team_of(users) -> dict[str, str]:
	return dict(frappe.get_all("Staff Profile", filters={"name": ["in", list(users) or [""]]}, fields=["name", "team"],
		as_list=True))


def london_time(value) -> str:
	from vertex_outreach.operations.dashboard import london_clock

	return london_clock(value)


# The home screen
# ---------------


def _devices_line(user: str) -> dict | None:
	if "Team Lead" not in frappe.get_roles(user) and "Inventory Team Lead" not in frappe.get_roles(user):
		return None
	from vertex_outreach.operations import inventory

	return inventory.team_line()


@frappe.whitelist()
def get_home() -> dict:
	only_for(roles())
	# one read of each shared figure (team names, goals, totals) for the whole page (P11)
	with metrics.shared_reads():
		return _home()


def _home() -> dict:
	user = frappe.session.user
	day = goals.london_today()
	from vertex_outreach.operations.dashboard import first_report_times, sent_by

	full_name = frappe.db.get_value("User", user, "full_name") or user
	# on a weekend, the last working day's report (weekends never count as missing)
	report_day = metrics.last_working_day(day)
	team = my_team(user)
	# the team's report, once a day whoever of the pair sent it: "Sent by Gilbert at 17:05"
	if team:
		first = frappe.db.sql(
			"""select `owner` as `by`, `creation` as `at` from `tabReport Import Row` where `team` = %s
			and `row_date` = %s and `status` in ('Imported', 'Updated', 'Warning', 'Duplicate')
			order by `creation` limit 1""",
			(team, report_day),
			as_dict=True,
		)
		sent = sent_by(first[0] if first else None)
	else:
		times = first_report_times(report_day, [user])
		sent = {"sent_at": min(times.values()) if times else None, "sent_by": None}
	return {
		"date": str(day),
		"first_name": full_name.split()[0],
		"report_at": sent["sent_at"],
		"report_by": sent["sent_by"],
		"report_day": str(report_day),
		# on a weekend the line reads "Friday's report: ..." (None on a working day: "Today's report")
		"report_weekday": None if report_day == day else _(report_day.strftime("%A")),
		"team": team,
		"goal": main_goal(user, day),
		# Today's targets: the team's daily checklist (the last working day's on a weekend)
		"targets": targets.my_team_targets(user, report_day),
		"recent": recently_added(user, day),
		# follow-up work for the team: meetings needing an outcome, companies from the pool, checks
		"work": team_work(user),
		# Our portfolio (team leads and IT partners): their own team's cards and to-do list
		"portfolio": portfolio.my_portfolio(),
		# a team lead's "Your team's devices" line, when vertex_inventory is installed (else None)
		"devices": _devices_line(user),
		"can": {
			"upload": bool(frappe.has_permission("Report Import", "create")),
			# Send today's report: the team's day on one screen (operations.daily_report)
			"report": bool(team) and bool(frappe.has_permission("Report Import", "create")),
			"mark": user == "Administrator" or not set(wins.WIN_ROLES).isdisjoint(frappe.get_roles(user)),
			"log_meeting": user == "Administrator" or not set(_meeting_roles()).isdisjoint(frappe.get_roles(user)),
			# the Team standings card (standings.my_work_standings): team leads
			"standings": "Team Lead" in frappe.get_roles(user),
			# company search (operations.company): managers, and anyone in a team for its companies
			"search": company.may_search(user),
		},
	}


def team_work(user: str) -> dict | None:
	"""For a team lead, IT partner or team member: their team's follow-up work. Operations see
	theirs on the Company lists page instead."""
	from vertex_outreach.central import lists, pool
	from vertex_outreach.operations.scope import paired_teams, sees_everyone

	if sees_everyone(user):
		return None
	teams = sorted(set(paired_teams(user)) | ({my_team(user)} - {None}))
	if not teams:
		return None
	from vertex_outreach.central import actions

	# the questions themselves are on the To do (central/todo.py, its own call): here only how many, cheaply
	return {
		"attention": lists.needing_attention(teams),
		"from_pool": pool.assigned_to_teams(teams),
		"checks_count": actions.answer_count(user),
	}


def _meeting_roles():
	from vertex_outreach.meetings import MEETING_ROLES

	return MEETING_ROLES


def _goal_line(p: dict) -> dict:
	return {
		"label": _(SHORT_METRIC.get(p["metric"], p["metric_label"])),
		"period": _(p["period"]).lower(),
		"actual": p["actual"],
		"target": p["target_value"],
		"percent": min(100, p["percent"]),
		"met": p["status"] == goals.MET,
	}


def main_goal(user: str, day) -> dict | None:
	"""The team's main goal this week (SLAs first), its other goals, and the team's place."""
	team = my_team(user)
	if not team:
		return None
	actuals = goals.Actuals(day)
	team_goals = goals.resolve(day).team_goals(team)
	if not team_goals:
		from vertex_outreach.operations.setup import display_team

		return {"team": team, "label": display_team(team), "main": None, "others": [], "place": None}

	def rank(g):
		return (g.metric != "slas_signed", g.period != "Week", g.metric)

	ordered = sorted(team_goals, key=rank)
	progress = [goals.progress(g, day, actuals) for g in ordered]
	from vertex_outreach.operations import standings

	row = next((r for r in standings.build(day, "Week", user)["rows"] if r["team"] == team), None)
	place = _("{0} place").format(row["position_label"]) if row and row["position"] else None
	from vertex_outreach.operations.setup import display_team

	return {
		"team": team,
		"label": display_team(team),
		"main": _goal_line(progress[0]),
		"others": [_goal_line(p) for p in progress[1:]],
		"place": place,
	}


def recently_added(user: str, day) -> list[dict]:
	"""What `user` added today and yesterday (UK time), newest first: plain lines with Undo for
	their own hand-made entries of today and View for daily reports."""
	since = day - timedelta(days=2)  # creation is system time; filtered to UK days below
	keep = {day, day - timedelta(days=1)}
	entries = []
	recent_wins = frappe.get_all(
		wins.PARTNER_WIN,
		filters={"creation": [">=", since]},
		or_filters={"credited_to": user, "owner": user},  # theirs, or entered by them (the pair)
		fields=["name", "company", "win_type", "creation", "source", "credited_to", "review_status",
			"removed_from_source", "duplicate_of", "company_vertex_id"],
	)
	asked = set(frappe.get_all("Report Correction", filters={"partner_win": ["in", [w.name for w in recent_wins] or [""]],
		"status": "Requested"}, pluck="partner_win"))
	for w in recent_wins:
		if wins.london_date(w.creation) not in keep:
			continue
		status = wins.win_status(w)
		undo = wins.can_change(w)
		entries.append(
			{
				"kind": "win",
				"id": w.name,
				"text": ", ".join(filter(None, [w.company_vertex_id, w.company, win_label(w.win_type),
					london_time(w.creation)])),
				"note": _("Asked Operations to correct it") if w.name in asked else plain_win_status(status),
				"undo": undo,
				# past the undo window (or from a report): Operations corrects it
				"ask": not undo and w.name not in asked and status in (wins.COUNTED, wins.UNDER_REVIEW),
				"view": False,
				"at": str(w.creation),
			}
		)
	for m in frappe.get_all(
		wins.MEETING_LOG,
		filters={"owner": user, "creation": [">=", since], "source_import_row": ["is", "not set"]},
		fields=["name", "company", "meeting_type", "creation", "vertex_id"],
	):
		if wins.london_date(m.creation) not in keep:
			continue
		today = wins.london_date(m.creation) == day
		entries.append(
			{
				"kind": "meeting",
				"id": m.name,
				"text": ", ".join(filter(None, [m.vertex_id, m.company, _("meeting") if not m.meeting_type else
					_("{0} meeting").format(_(m.meeting_type)), london_time(m.creation)])),
				"note": "",
				"undo": today and bool(frappe.has_permission(wins.MEETING_LOG, "delete", m.name)),
				"view": False,
				"at": str(m.creation),
			}
		)
	for r in frappe.get_all(
		"Report Import",
		filters={"uploaded_by": user, "creation": [">=", since]},
		fields=["name", "creation", "status"],
	):
		if wins.london_date(r.creation) not in keep:
			continue
		entries.append(
			{
				"kind": "upload",
				"id": r.name,
				"text": _("Daily report, {0}").format(london_time(r.creation)),
				"note": upload_note(r.status),
				"undo": False,
				"view": True,
				"at": str(r.creation),
			}
		)
	entries.sort(key=lambda e: e["at"], reverse=True)
	return entries


def plain_win_status(status: str) -> str:
	return {
		wins.COUNTED: "",
		wins.UNDER_REVIEW: _("Operations is checking it"),
		wins.REJECTED_LABEL: _("Not counted"),
		wins.REPLACED: _("Counted for someone else"),
		wins.REMOVED: _("Taken out of the report"),
		wins.CANCELLED_LABEL: _("Cancelled by Operations"),
	}.get(status, "")


@frappe.whitelist(methods=["POST"])
def undo(kind: str, id: str) -> dict:
	"""Take back something the user added today (kept in the deleted documents history)."""
	only_for(roles())
	user = frappe.session.user
	if kind == "win":
		win = frappe.get_doc(wins.PARTNER_WIN, id)
		if not wins.can_change(win):
			frappe.throw(_("You can undo only what you added today."), frappe.PermissionError)
		text = f"{win.company}, {win_label(win.win_type)}"
		frappe.delete_doc(wins.PARTNER_WIN, id)
	elif kind == "meeting":
		meeting = frappe.get_doc(wins.MEETING_LOG, id)
		if meeting.owner != user or wins.london_date(meeting.creation) != goals.london_today() or meeting.source_import_row:
			frappe.throw(_("You can undo only what you added today."), frappe.PermissionError)
		text = _("{0}, meeting").format(meeting.company or "")
		frappe.delete_doc(wins.MEETING_LOG, id, ignore_permissions=True)
	else:
		frappe.throw(_("That can't be undone here."))
	metrics.clear_cache()
	return {"message": _("Removed: {0}").format(text)}


# Upload today's report
# ---------------------


def upload_note(status: str) -> str:
	from vertex_outreach.operations import importer

	return {
		importer.QUEUED: _("Reading your file"),
		importer.PROCESSING: _("Reading your file"),
		importer.DONE: "",
		importer.DONE_WITH_ERRORS: _("Some rows need fixing"),
		importer.FAILED: _("The file could not be read"),
		importer.SKIPPED: _("Already uploaded"),
	}.get(status, "")


@frappe.whitelist(methods=["POST"])
def upload_report(file_url: str) -> dict:
	"""Start reading an uploaded file as today's report (the Report Import is made here, so staff
	never see its form)."""
	only_for(roles())
	from vertex_outreach.operations.importer import DEFAULT_TEMPLATE

	if not frappe.has_permission("Report Import", "create"):
		frappe.throw(_("You can't upload reports. Ask Operations."), frappe.PermissionError)
	file_url = (file_url or "").strip()
	owner = frappe.db.get_value("File", {"file_url": file_url}, "owner")
	if not owner or (owner != frappe.session.user and frappe.session.user != "Administrator"):
		frappe.throw(_("Pick the file again."))
	doc = frappe.get_doc({"doctype": "Report Import", "template": DEFAULT_TEMPLATE, "file": file_url})
	doc.insert()
	return {"upload": doc.name}


@frappe.whitelist()
def upload_result(upload: str) -> dict:
	"""Where the upload is, then a plain summary: what was counted and which rows need fixing."""
	only_for(roles())
	from vertex_outreach.operations import importer

	doc = frappe.get_doc("Report Import", upload)
	if doc.uploaded_by != frappe.session.user and not wins.is_win_admin():
		raise frappe.PermissionError(_("That is not your upload."))
	if doc.status in (importer.QUEUED, importer.PROCESSING):
		return {"done": False, "text": _("Reading your file…")}
	if doc.status == importer.SKIPPED:
		return {"done": True, "ok": False, "text": _("This file was already uploaded, so nothing changed."), "fix": []}
	if doc.status == importer.FAILED:
		return {
			"done": True,
			"ok": False,
			"text": _("We couldn't read this file. Download the template, copy your rows into it and upload it again."),
			"fix": [],
		}
	rows = frappe.get_all(
		"Report Import Row",
		filters={"report_import": doc.name},
		fields=["row_number", "status", "meeting_log", "sla_win", "portal_win", "messages"],
		order_by="row_number",
	)
	counted = [r for r in rows if r.status in (importer.IMPORTED, importer.UPDATED, importer.WARNING)]
	meetings = sum(1 for r in counted if r.meeting_log)
	slas = sum(1 for r in counted if r.sla_win)
	portal = sum(1 for r in counted if r.portal_win)
	fix = [
		{"row": r.row_number, "reason": plain_reason((r.messages or "").split("\n")[0])}
		for r in rows
		if r.status == importer.ERROR
	]
	done = _("Done: {0} meetings, {1} SLAs, {2} portal").format(meetings, slas, portal)
	if fix:
		need = _("1 row needs fixing") if len(fix) == 1 else _("{0} rows need fixing").format(len(fix))
		text = f"{done}. {need}"
	else:
		text = done
	return {"done": True, "ok": not fix, "text": text, "fix": fix,
		"counts": {"meetings": meetings, "slas": slas, "portal": portal}}


PLAIN_REASONS = (
	# (start of the importer's message, plain words)
	("Date is missing", "the date is missing"),
	("No valid email or WhatsApp number", "there is no valid email or WhatsApp number for the company"),
	("Meeting type is missing", "the meeting type is missing (New, Second or Follow-up)"),
	("Status is missing", "the status is missing (Held, No-show, Rescheduled or Cancelled)"),
)


def plain_reason(message: str) -> str:
	"""The importer's reason for a row, in plain words."""
	import re

	message = (message or "").strip()
	for start, plain in PLAIN_REASONS:
		if message.startswith(start):
			return _(plain)
	if m := re.match(r"Date (.+) is in the future", message):
		return _("the date {0} is in the future").format(m.group(1))
	if m := re.match(r"Unknown staff '(.*)'", message):
		return _("the name “{0}” isn't one we know. Ask Operations to add it").format(m.group(1))
	if m := re.match(r"Meeting type '(.*)' is not", message):
		return _("the meeting type “{0}” should be New, Second or Follow-up").format(m.group(1))
	if m := re.match(r"Status '(.*)' is not", message):
		return _("the status “{0}” should be Held, No-show, Rescheduled or Cancelled").format(m.group(1))
	return _("this row couldn't be read. Check it or ask Operations")


# Mark SLAs and portal: the team's companies
# ------------------------------------------


def credits_for(leads: list[str]) -> dict[tuple[str, str], dict]:
	"""{(lead, win type): the counted win} for many companies in one query (the same rule as
	distribute.credited_win: the earliest that isn't a duplicate, rejected, replaced or removed)."""
	if not leads:
		return {}
	groups = company_groups.groups_of(leads)  # a company linked on several records counts once
	rows = frappe.get_all(
		wins.PARTNER_WIN,
		filters={
			"partner": ["in", sorted({m for g in groups.values() for m in g} | set(leads))],
			"duplicate_of": ["is", "not set"],
			"removed_from_source": 0,
			"review_status": ["not in", list(NOT_COUNTED)],
		},
		fields=["partner", "win_type", "credited_to", "win_date", "creation", "team"],
		order_by="win_date asc, creation asc",
	)
	first = {}
	for r in rows:
		first.setdefault((r.partner, r.win_type), r)
	out = {}
	for lead in leads:
		for win_type in wins.WIN_TYPES:
			found = [first[(m, win_type)] for m in groups.get(lead, [lead]) if (m, win_type) in first]
			if found:
				out[(lead, win_type)] = min(found, key=lambda r: (r.win_date, r.creation))
	return out


def credit_state(win, me: str, team: str | None, teams: dict) -> dict | None:
	"""Counted by me or my team (a tick), or for another team."""
	if not win:
		return None
	theirs = win.get("team") or teams.get(win.credited_to)  # the team it was counted for
	if win.credited_to == me or (team and theirs == team):
		return {"state": "done", "text": _("Counted")}
	from vertex_outreach.operations.setup import display_team

	return {"state": "other", "team": theirs or "", "text": _("Counted for {0}").format(display_team(theirs)) if theirs
		else _("Counted for another team")}


@frappe.whitelist()
def team_companies(search: str | None = None, stage: str | None = None, start: int = 0,
	page_length: int = PAGE_LENGTH) -> dict:
	"""Every company the team has a meeting with, newest meeting first, with what is counted."""
	only_for(roles())
	user = frappe.session.user
	users = team_users(user)
	start, page_length = max(cint(start), 0), min(max(cint(page_length), 1), 100)
	conditions = ["ml.`staff` in %(users)s", "ml.`removed_from_source` = 0", "ifnull(ml.`lead`, '') != ''"]
	values = {"users": users, "start": start, "length": page_length}
	if search := (search or "").strip():
		conditions.append("(c.`organization` like %(search)s or c.`email` like %(search)s or c.`whatsapp` like %(search)s)")
		values["search"] = f"%{search}%"
	if stage is not None and stage != "all":
		conditions.append("ifnull(c.`partner_stage`, '') = %(stage)s")
		values["stage"] = stage
	where = " and ".join(conditions)
	join = "from `tabMeeting Log` ml join `tabOutreach Contact` c on c.`name` = ml.`lead`"
	total = frappe.db.sql(f"select count(distinct ml.`lead`) {join} where {where}", values)[0][0]  # noqa: S608
	rows = frappe.db.sql(
		f"""select ml.`lead`, max(ml.`meeting_date`) as last_meeting, c.`organization`, c.`email`,
			c.`whatsapp`, ifnull(c.`partner_stage`, '') as stage, c.`also_met_by`, c.`owner_type`, c.`owner_team`
		{join} where {where}
		group by ml.`lead`, c.`organization`, c.`email`, c.`whatsapp`, c.`partner_stage`, c.`also_met_by`,
			c.`owner_type`, c.`owner_team`
		order by last_meeting desc, c.`organization`
		limit %(length)s offset %(start)s""",  # noqa: S608 - fixed column names only
		values,
		as_dict=True,
	)
	credits = credits_for([r.lead for r in rows])
	team = my_team(user)
	from vertex_outreach.central.owner import also_met_by
	from vertex_outreach.operations.setup import team_labels

	labels = team_labels()
	teams = team_of({c.credited_to for c in credits.values()})
	companies = []
	for r in rows:
		sla = credit_state(credits.get((r.lead, wins.SLA_SIGNED)), user, team, teams)
		portal = credit_state(credits.get((r.lead, wins.PORTAL_GIVEN)), user, team, teams)
		companies.append(
			{
				"lead": r.lead,
				"company": r.organization or r.email or r.whatsapp or _("No name"),
				"contact": r.email or r.whatsapp or "",
				"last_meeting": str(r.last_meeting) if r.last_meeting else None,
				"stage": _(r.stage) if r.stage else _("Meeting booked"),
				# the other teams that met it (team sheet): information only
				"also_met_by": [t for t in also_met_by(r, labels) if t != labels.get(team, team)],
				"sla": sla,
				"portal": portal or ({"state": "needs_sla", "text": _("SLA first")} if not sla else None),
			}
		)
	return {
		"companies": companies,
		"total": total,
		"start": start,
		"page_length": page_length,
		"stages": [{"value": s, "label": _(s) if s else _("Meeting booked")} for s in STAGES],
		"today": str(goals.london_today()),
		"earliest": str(goals.london_today() - timedelta(days=wins.MAX_BACKDATE_DAYS)),
	}


def plain_result(result: dict, win_type: str, company: str | None = None) -> dict:
	"""record a win's answer, worded for staff."""
	company = result.get("company") or company or _("this company")
	label = win_label(win_type)
	if result.get("status") == wins.COUNTED:
		return {"ok": True, "state": "done", "message": _("{0} recorded for {1}").format(label, company)}
	if result.get("status") == wins.UNDER_REVIEW:
		return {"ok": True, "state": "sent", "message": _("Sent to Operations to check: {0}").format(company)}
	if already := result.get("already"):
		teams = team_of([already["credited_to"]])
		theirs = teams.get(already["credited_to"])
		mine = already["mine"] or (theirs and theirs == my_team())
		if mine:
			return {"ok": False, "state": "done", "message": _("{0} is already counted for {1}").format(label, company)}
		from vertex_outreach.operations.setup import display_team

		return {
			"ok": False,
			"state": "other",
			"team": theirs or "",
			"message": _("{0} is already counted for {1}").format(company, display_team(theirs) or _("another team")),
		}
	if result.get("needs_sla"):
		return {"ok": False, "state": "needs_sla", "can_override": result.get("can_override"),
			"message": _("{0} needs its SLA first").format(company)}
	if result.get("similar") is not None:
		return {"ok": False, "state": "similar", "similar": [
			{"lead": m["lead"], "signed_partner": m["signed_partner"], "company": m["organization"],
				"contact": m["email"] or m["whatsapp"]} for m in result["similar"]
		], "message": _("Is it one of these?")}
	return {"ok": False, "state": "error", "message": result.get("error") or _("That didn't work. Try again.")}


@frappe.whitelist(methods=["POST"])
def mark(lead: str, win_type: str, win_date: str | None = None) -> dict:
	"""SLA signed or Portal given for a company in the list (source Quick)."""
	only_for(wins.WIN_ROLES)
	result = wins.save_win(win_type, {"lead": lead, "win_date": win_date}, source=QUICK)
	return plain_result(result, win_type)


@frappe.whitelist(methods=["POST"])
def ask_operations(lead: str, win_type: str, win_date: str | None = None, reason: str | None = None) -> dict:
	"""Counted for another team: send it to Operations' review list."""
	only_for(wins.WIN_ROLES)
	reason = (reason or "").strip() or _("Asked Operations to check from My Work")
	result = wins.save_win(win_type, {"lead": lead, "win_date": win_date, "claim_reason": reason}, source=QUICK)
	return plain_result(result, win_type)


@frappe.whitelist(methods=["POST"])
def add_company(win_type: str, values) -> dict:
	"""Company not in the list: the single form (email or WhatsApp needed, similar names first)."""
	only_for(wins.WIN_ROLES)
	values = frappe._dict(frappe.parse_json(values))
	result = wins.save_win(win_type, values, source=wins.MANUAL)
	return plain_result(result, win_type, values.get("company"))


# Mark SLAs and portal: a pasted list
# -----------------------------------


def line_status(match: dict, win_type: str, me: str, team: str | None) -> dict:
	credits = match["credits"]
	win = credits.get(win_type)
	if win:
		state = credit_state(frappe._dict(win), me, team, team_of([win["credited_to"]]))
		if state["state"] == "done":
			return {"status": ALREADY, "text": _("Already counted")}
		return {"status": OTHER_TEAM, "text": state["text"], "team": state.get("team")}
	if win_type == wins.PORTAL_GIVEN and not credits.get(wins.SLA_SIGNED):
		return {"status": NEEDS_SLA, "text": _("Needs SLA first")}
	return {"status": READY, "text": _("Ready")}


def _choice(m: dict) -> dict:
	return {"lead": m["lead"], "signed_partner": m["signed_partner"], "company": m["organization"] or m["email"] or m["whatsapp"],
		"contact": m["email"] or m["whatsapp"]}


def picked(pick: dict) -> list[dict]:
	"""The company the user chose for a line with more than one match."""
	if pick.get("lead"):
		lead = frappe.db.get_value(CONTACT, pick["lead"], wins.LEAD_FIELDS, as_dict=True)
		return [wins._match(lead=lead)] if lead else []
	partner = frappe.db.get_value("Signed Partner", pick["signed_partner"], ["name", "organization", "email", "whatsapp"],
		as_dict=True)
	return wins.merge_matches([], [partner]) if partner else []


def check_lines(items: list[dict], win_type: str) -> list[dict]:
	"""Each line read by paste.read ({"line", "parsed", and "pick" once the user chose among
	several}) with its company, what was understood and a plain status."""
	me, team = frappe.session.user, my_team()
	country = paste.team_country(team)
	seen = set()
	out = []
	for item in items:
		matches = paste.lookup(item, country)
		row = {**paste.described(item, country), "company": None, "choices": []}
		if not matches:
			row.update(status=NOT_FOUND, text=_("Not found"))
		elif len(matches) > 1:
			row.update(status=MANY, text=_("More than one match"), choices=[paste.choice(m) for m in matches])
		else:
			m = matches[0]
			key = m["lead"] or m["signed_partner"]
			row.update(_choice(m))
			if key in seen:
				row.update(status=TWICE, text=_("Listed twice"))
			else:
				seen.add(key)
				row.update(line_status(m, win_type, me, team))
		out.append(row)
	return out


@frappe.whitelist(methods=["POST"])
def bulk_check(text: str | None = None, win_type: str = wins.SLA_SIGNED, lines=None) -> dict:
	"""Preview a pasted list: each line can hold a company name, emails and phone numbers in any
	order (columns copied from a spreadsheet too); duplicate lines are merged."""
	only_for(wins.WIN_ROLES)
	if win_type not in wins.WIN_TYPES:
		frappe.throw(_("Choose SLA signed or Portal given."))
	items, merged = paste.read(text, lines)
	rows = check_lines(items, win_type)
	return {"rows": rows, "ready": sum(1 for r in rows if r["status"] == READY), "merged": merged,
		"merged_text": paste.merged_text(merged)}


@frappe.whitelist(methods=["POST"])
def bulk_save(lines, win_type: str, win_date: str | None = None) -> dict:
	"""Save the Ready rows only (source Bulk), checked again here. A Not found row comes with the
	details the user added ({"line", "add": {"company", "email", "whatsapp"}})."""
	only_for(wins.WIN_ROLES)
	items, _merged = paste.read(lines=lines)
	by_line = {}
	for item in items:
		by_line.setdefault(item["line"], item)
	saved = needs_details = skipped = 0
	results = []
	for row in check_lines(items, win_type):
		# "Add all not found": the details found on the line, or the ones the user typed
		add = by_line.get(row["line"], {}).get("add") or row["understood"]["add"]
		# a number without a country code is read in the partner's country, never guessed
		country = paste.country_of(add.get("country")) or paste.team_country(my_team())
		if (row["status"] == NOT_FOUND and add.get("whatsapp") and not paste.has_country_code(str(add["whatsapp"]))
			and not country):
			needs_details += 1
			results.append({"line": row["line"], "ok": False, "state": "error", "needs_country": True,
				"message": _("Pick the partner's country: {0} has no country code.").format(add["whatsapp"])})
			continue
		if row["status"] == NOT_FOUND and (add.get("email") or add.get("whatsapp")):
			company = (add.get("company") or row["understood"]["name"] or row["line"]).strip()
			values = {"company": company, "email": add.get("email"), "whatsapp": add.get("whatsapp"),
				"country": country, "win_date": win_date, "not_similar_to": company}
		elif row["status"] == READY:
			company = row["company"]
			values = {"lead": row["lead"], "signed_partner": row["signed_partner"], "win_date": win_date}
		else:
			if row["status"] in (NOT_FOUND, MANY):
				needs_details += 1
			else:
				skipped += 1
			continue
		result = plain_result(wins.save_win(win_type, values, source=BULK), win_type, company)
		if result["ok"]:
			saved += 1
		elif result["state"] in ("error", "similar"):
			needs_details += 1
		else:
			skipped += 1
		results.append({"line": row["line"], **result})
	return {"saved": saved, "needs_details": needs_details, "skipped": skipped, "results": results,
		"message": summary(saved, 0, needs_details)}


@frappe.whitelist(methods=["POST"])
def bulk_send(lines, win_type: str, win_date: str | None = None, reason: str | None = None) -> dict:
	"""Send every row counted for another team to Operations to check, in one go."""
	only_for(wins.WIN_ROLES)
	items, _merged = paste.read(lines=lines)
	sent = 0
	reason = (reason or "").strip() or _("Asked Operations to check from My Work")
	for row in check_lines(items, win_type):
		if row["status"] != OTHER_TEAM:
			continue
		result = wins.save_win(win_type, {"lead": row["lead"], "win_date": win_date, "claim_reason": reason}, source=BULK)
		if result.get("status") == wins.UNDER_REVIEW:
			sent += 1
	return {"sent": sent, "message": summary(0, sent, 0)}


def summary(saved: int, sent: int, needs_details: int) -> str:
	"""'Saved 12, 2 sent to Operations, 1 needs details'."""
	parts = [_("Saved {0}").format(saved)]
	if sent:
		parts.append(_("{0} sent to Operations").format(sent))
	if needs_details:
		parts.append(_("1 needs details") if needs_details == 1 else _("{0} need details").format(needs_details))
	return ", ".join(parts)

