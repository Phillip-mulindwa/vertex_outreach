# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The single source of every Operations number.

Each metric is defined once in METRICS: the table it counts and the condition a record must meet.
The per-user totals (aggregate) and the records behind a number (records) are both built from
that one definition, so a dashboard cell always equals the list it opens. Meetings Removed from
source, duplicate or rejected Partner Wins, and Duplicate/Error import rows never count.

The team's daily tasks come from Send today's report: per held meeting, "WhatsApp group created"
and "Email and draft SLA sent" (on the Meeting Log), and per team and day "All partner WhatsApp
chats answered?" with how many are still open (on the team's report for the day, counted for the
person it is reported for, the team's lead).
"""

import hashlib
import json
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, timedelta

import frappe
from frappe.utils import cint, flt, getdate

from vertex_outreach.meetings import DONE

CACHE_PREFIX = "vo_ops_metrics"
CACHE_SECONDS = 30  # heavy totals; any change clears them at once (central/changes.py)

MEETING, WIN, REPORT, DAY = "meeting", "win", "report", "day"
MY_WORK_TEMPLATE = "My Work report"
SOURCES = {
	MEETING: {"table": "tabMeeting Log", "user": "staff", "date": "meeting_date", "doctype": "Meeting Log"},
	WIN: {"table": "tabPartner Win", "user": "credited_to", "date": "win_date", "doctype": "Partner Win"},
	REPORT: {
		"table": "tabReport Import Row",
		"user": "staff",
		"date": "row_date",
		"doctype": "Report Import Row",
	},
	# the team's answers for the day, on its report sent from My Work
	DAY: {"table": "tabReport Import", "user": "reported_for", "date": "report_date", "doctype": "Report Import"},
}
# Meetings and wins from the partner data export (is_imported) are history: they show on company
# pages but never count towards goals, standings, the race or Today's targets.
# Records hidden as "Not a company" (central/junk.py) count nowhere.
HIDDEN = "select `name` from `tabOutreach Contact` where `not_a_company` = 1"
BASE = {
	MEETING: f"`removed_from_source` = 0 and `is_imported` = 0 and ifnull(`lead`, '') not in ({HIDDEN})",
	WIN: f"`removed_from_source` = 0 and `is_imported` = 0 and ifnull(`partner`, '') not in ({HIDDEN}) "
	"and ifnull(`duplicate_of`, '') = '' "
	"and ifnull(`review_status`, '') not in ('Rejected', 'Superseded', 'Cancelled')",
	REPORT: "`status` in ('Imported', 'Updated', 'Warning', 'Duplicate')",
	DAY: f"`template` = '{MY_WORK_TEMPLATE}' and ifnull(`whatsapp_cleared`, '') != ''",
}
HELD = f"`status` = '{DONE}'"
# the same, with the export's history (Team portfolio's "include imported")
BASE_WITH_IMPORTED = {source: where.replace(" and `is_imported` = 0", "") for source, where in BASE.items()}

# metric -> (source, condition), in the dashboard's column order
METRICS = {
	"meetings_held": (MEETING, HELD),
	# "33 held of 43 booked": every meeting in the range but the cancelled ones
	"meetings_booked": (MEETING, "ifnull(`status`, '') != 'Cancelled'"),
	"new": (MEETING, f"{HELD} and `meeting_type` = 'New'"),
	"second": (MEETING, f"{HELD} and `meeting_type` = 'Second'"),
	"follow_up": (MEETING, f"{HELD} and `meeting_type` = 'Follow-up'"),
	"no_shows": (MEETING, "`status` = 'No-show'"),
	"rescheduled": (MEETING, "`status` = 'Rescheduled'"),
	"slas_signed": (WIN, "`win_type` = 'SLA signed'"),
	"portal_given": (WIN, "`win_type` = 'Portal access given'"),
	"report_in": (REPORT, "1 = 1"),
	"whatsapp_groups_created": (MEETING, f"{HELD} and `whatsapp_group_created` = 1"),
	"follow_up_emails_sent": (MEETING, f"{HELD} and `follow_up_email_sent` = 1"),
	# days the team answered "All partner WhatsApp chats answered?" with Yes
	"whatsapp_cleared": (DAY, "`whatsapp_cleared` = 'Yes'"),
	# chats still open, summed over the days answered No
	"whatsapp_open": (DAY, "`whatsapp_cleared` = 'No'"),
}
# a metric that adds up a column instead of counting records
METRIC_VALUES = {"whatsapp_open": "ifnull(`whatsapp_open`, 0)"}
METRIC_LABELS = {
	"meetings_held": "Meetings held",
	"meetings_booked": "Booked",
	"new": "New",
	"second": "Second",
	"follow_up": "Follow-up",
	"no_shows": "No-shows",
	"rescheduled": "Rescheduled",
	"slas_signed": "SLAs signed",
	"portal_given": "Portal given",
	"report_in": "Report in",
	"whatsapp_groups_created": "WhatsApp groups created",
	"follow_up_emails_sent": "Follow-up emails sent",
	"whatsapp_cleared": "WhatsApp chats cleared",
	"whatsapp_open": "WhatsApp chats open",
}


# What a Vertex Goal can measure: goal metric -> METRICS key. reports_submitted counts days with a
# daily report (report_in), per person, summed over a team.
GOAL_METRICS = {
	"meetings_held": "meetings_held",
	"new": "new",
	"second": "second",
	"follow_up": "follow_up",
	"slas_signed": "slas_signed",
	"portal_given": "portal_given",
	"reports_submitted": "report_in",
	"whatsapp_groups_created": "whatsapp_groups_created",
	"follow_up_emails_sent": "follow_up_emails_sent",
	"whatsapp_cleared": "whatsapp_cleared",
}
GOAL_METRIC_LABELS = {
	**{m: METRIC_LABELS[k] for m, k in GOAL_METRICS.items()},
	"new": "New meetings",
	"second": "Second meetings",
	"follow_up": "Follow-up meetings",
	"reports_submitted": "Reports submitted",
	"whatsapp_cleared": "Days with WhatsApp chats cleared",
}


def empty() -> dict:
	return {m: 0 for m in METRICS}


def _where(source: str, from_date, to_date, users: list[str] | None, teams: list[str] | None = None,
	include_imported: bool = False) -> tuple[str, dict]:
	s = SOURCES[source]
	where = [
		(BASE_WITH_IMPORTED if include_imported else BASE)[source],
		# the export's history names no person: with it, records count by their team
		"1 = 1" if include_imported else f"`{s['user']}` is not null",
		f"`{s['date']}` between %(from_date)s and %(to_date)s",
	]
	values = {"from_date": getdate(from_date), "to_date": getdate(to_date)}
	if users is not None:
		where.append(f"`{s['user']}` in %(users)s")
		values["users"] = tuple(users) or ("",)
	if teams is not None:
		where.append("`team` in %(teams)s")
		values["teams"] = tuple(teams) or ("",)
	return " and ".join(f"({w})" for w in where), values


@contextmanager
def shared_reads():
	"""Within one API call, each per_user_date range is read once and shared (the dashboard needs
	the same week for its rows, goals, chart and sparklines). Nothing is kept after the call."""
	outer = getattr(frappe.local, "vo_metrics_reads", None)
	if outer is None:
		frappe.local.vo_metrics_reads = {}
	try:
		yield
	finally:
		if outer is None:
			frappe.local.vo_metrics_reads = None


def shared(key, compute):
	"""compute() once per key within shared_reads(); every time outside it."""
	reads = getattr(frappe.local, "vo_metrics_reads", None)
	if reads is None:
		return compute()
	if key not in reads:
		reads[key] = compute()
	return reads[key]


def per_user_date(from_date, to_date, users: list[str] | None = None) -> dict[tuple[str, date], dict]:
	"""{(user, date): metrics} for every user and day with any activity. Three grouped queries
	(meetings, wins, report rows), whatever the number of users."""
	reads = getattr(frappe.local, "vo_metrics_reads", None)
	key = (getdate(from_date), getdate(to_date), None if users is None else tuple(sorted(users)))
	if reads is not None and key in reads:
		return reads[key]
	out = _per_user_date(from_date, to_date, users)
	if reads is not None:
		reads[key] = out
	return out


def _per_user_date(from_date, to_date, users: list[str] | None = None, teams: list[str] | None = None,
	by_team: bool = False, include_imported: bool = False) -> dict[tuple[str, date], dict]:
	"""by_team: keyed by the team each record was recorded for instead of its person ('' for a
	record without one), so a team's report counts once a day whoever of the pair sent it."""
	out: dict[tuple[str, date], dict] = defaultdict(empty)
	for source in (MEETING, WIN, REPORT, DAY):
		s = SOURCES[source]
		key = "ifnull(`team`, '')" if by_team else f"`{s['user']}`"
		metrics = [m for m, (src, _c) in METRICS.items() if src == source]
		if source == REPORT:
			selects = "1 as `report_in`"
		else:
			selects = ", ".join(
				f"sum(case when {METRICS[m][1]} then {METRIC_VALUES.get(m, 1)} else 0 end) as `{m}`" for m in metrics
			)
		where, values = _where(source, from_date, to_date, users, teams, include_imported)
		rows = frappe.db.sql(
			f"""select {key} as user, `{s['date']}` as day, {selects}
			from `{s['table']}` where {where}
			group by {key}, `{s['date']}`""",  # noqa: S608 - fixed column names only
			values,
			as_dict=True,
		)
		for r in rows:
			bucket = out[(r.user, getdate(r.day))]
			for m in metrics:
				bucket[m] += int(r[m] or 0)
	return dict(out)


def per_user(from_date, to_date, users: list[str] | None = None) -> dict[str, dict]:
	"""{user: metrics} summed over the dates; report_in is the number of days with a report."""
	out: dict[str, dict] = defaultdict(empty)
	for (user, _day), metrics in per_user_date(from_date, to_date, users).items():
		for m, v in metrics.items():
			out[user][m] += v
	return dict(out)


def per_team_date(from_date, to_date, teams: list[str] | None = None, users: list[str] | None = None,
	include_imported: bool = False) -> dict:
	"""{(team, date): metrics} by the team each record was recorded for (records without a team
	under ''). Moving a person to another team never moves what they recorded before.
	include_imported: with the export's history too (the Team portfolio only)."""
	reads = getattr(frappe.local, "vo_metrics_reads", None)
	key = ("team", getdate(from_date), getdate(to_date), None if teams is None else tuple(sorted(teams)),
		None if users is None else tuple(sorted(users)), bool(include_imported))
	if reads is not None and key in reads:
		return reads[key]
	out = _per_user_date(from_date, to_date, users, teams, by_team=True, include_imported=include_imported)
	if reads is not None:
		reads[key] = out
	return out


def per_team(from_date, to_date, users: list[str] | None = None, teams: list[str] | None = None,
	include_imported: bool = False) -> dict[str, dict]:
	"""{team: metrics} summed over the dates, by the team each record was recorded for; report_in
	is the number of days the team reported (once a day, whoever sent it). Records without a team
	are under ''."""
	out: dict[str, dict] = defaultdict(empty)
	for (team, _day), metrics in per_team_date(from_date, to_date, teams, users, include_imported).items():
		for m, v in metrics.items():
			out[team][m] += v
	return dict(out)


def team_total(by_team: dict, team: str, metric_key: str) -> int:
	return by_team.get(team, {}).get(metric_key, 0)


def total(rows) -> dict:
	out = empty()
	for metrics in rows:
		for m in METRICS:
			out[m] += metrics.get(m, 0)
	return out


def user_teams() -> dict[str, str]:
	"""{user: the team they work for now}: their Staff Profile's, the pair of an active team first."""
	out = {p.user: p.team or "" for p in frappe.get_all("Staff Profile", fields=["user", "team"])}
	for t in frappe.get_all("Team", filters={"active": 1}, fields=["name", "team_lead", "it_partner"]):
		for user in (t.team_lead, t.it_partner):
			if user:
				out[user] = t.name
	return out


def period_range(day, period: str = "Day") -> tuple[date, date]:
	"""Day: that day; Week: Monday to Sunday; Month: the calendar month."""
	day = getdate(day)
	if period == "Week":
		start = day - timedelta(days=day.weekday())
		return start, start + timedelta(days=6)
	if period == "Month":
		start = day.replace(day=1)
		following = (start + timedelta(days=32)).replace(day=1)
		return start, following - timedelta(days=1)
	return day, day


# Working days and team reports
# -----------------------------
# Saturdays and Sundays (UK) never count as missing reports. Each team lead reports for the whole
# team, so a report is counted per team: a team has reported on a day when any of its members has
# a counted report row for that day.


def is_working_day(day) -> bool:
	return getdate(day).weekday() < 5


def last_working_day(day) -> date:
	"""`day` itself on a weekday, else the Friday before."""
	day = getdate(day)
	while not is_working_day(day):
		day -= timedelta(days=1)
	return day


def report_dates(day, period: str = "Day") -> list[date]:
	"""The working days whose reports are due by `day` in its period. A Day on a weekend is the
	last working day before it (the weekend shows Friday's reports)."""
	day = getdate(day)
	if period == "Day":
		return [last_working_day(day)]
	start, end = period_range(day, period)
	end = min(end, day)
	return [start + timedelta(days=i) for i in range((end - start).days + 1) if is_working_day(start + timedelta(days=i))]


def reporting_teams(users: list[str] | None = None) -> dict[str, list[str]]:
	"""{team: members} for the active teams with an Active member among `users` (None: everyone).
	A team whose members are all on leave isn't expected to report; staff without a team never are."""
	profiles = frappe.get_all(
		"Staff Profile",
		filters={"team": ["is", "set"], "status": ["!=", "Left"]},
		fields=["user", "team", "status"],
	)
	active_teams = set(frappe.get_all("Team", filters={"active": 1}, pluck="name"))
	wanted = None if users is None else set(users)
	out: dict[str, list[str]] = {}
	expected = set()
	for p in profiles:
		if p.team not in active_teams or (wanted is not None and p.user not in wanted):
			continue
		out.setdefault(p.team, []).append(p.user)
		if p.status == "Active":
			expected.add(p.team)
	return {t: sorted(members) for t, members in sorted(out.items()) if t in expected}


def team_reports(day, period: str = "Day", users: list[str] | None = None) -> dict:
	"""Reports in, counted once per team and day over the working days due (report_dates), by the
	team each report row was recorded for, whoever of the pair sent it:
	{"dates", "teams": {team: {"in", "expected", "missing_dates", "sent": {date: {"by", "at"}}}},
	"in", "expected"}. "sent" is the first send of the day: who and when (UK time)."""
	dates = report_dates(day, period)
	teams = reporting_teams(users)
	sent: dict[tuple[str, date], dict] = {}
	if dates and teams:
		where, values = _where(REPORT, dates[0], dates[-1], None, list(teams))
		for team, row_date, owner, at in frappe.db.sql(
			f"""select r.`team`, r.`row_date`, r.`owner`, r.`creation` from `tabReport Import Row` r
			where {where} and r.`creation` = (select min(x.`creation`) from `tabReport Import Row` x
				where x.`team` = r.`team` and x.`row_date` = r.`row_date`
				and x.`status` in ('Imported', 'Updated', 'Warning', 'Duplicate'))""",  # noqa: S608
			values,
		):
			sent.setdefault((team, getdate(row_date)), {"by": owner, "at": at})
	per_team = {}
	for t in teams:
		missing = [d for d in dates if (t, d) not in sent]
		per_team[t] = {
			"in": len(dates) - len(missing),
			"expected": len(dates),
			"missing_dates": missing,
			"sent": {str(d): sent[(t, d)] for d in dates if (t, d) in sent},
		}
	return {
		"dates": dates,
		"teams": per_team,
		"in": sum(x["in"] for x in per_team.values()),
		"expected": sum(x["expected"] for x in per_team.values()),
	}


def records(metric: str, from_date, to_date, users: list[str] | None = None, teams: list[str] | None = None,
	include_imported: bool = False) -> list[dict]:
	"""The records behind one number, built from the same definition as the number (`teams`: the
	records recorded for those teams)."""
	source, condition = METRICS[metric]
	where, values = _where(source, from_date, to_date, users, teams, include_imported)
	where = f"{where} and ({condition})"
	if source == MEETING:
		sql = f"""select m.name, 'Meeting Log' as doctype, m.company, m.meeting_date as day,
				m.time_slot as time,
				m.status, m.meeting_type, m.outcome, m.notes, m.staff as user, m.lead as partner,
				r.row_number, r.report_import, ri.file
			from (select * from `tabMeeting Log` where {where}) m
			left join `tabReport Import Row` r on r.name = m.source_import_row
			left join `tabReport Import` ri on ri.name = r.report_import
			order by m.meeting_date, m.time_slot, m.creation"""
	elif source == WIN:
		sql = f"""select w.name, 'Partner Win' as doctype, w.company, w.win_date as day, '' as time,
				w.win_type as status, '' as meeting_type, '' as outcome, '' as notes, w.credited_to as user,
				w.partner, r.row_number, r.report_import, ri.file
			from (select * from `tabPartner Win` where {where}) w
			left join `tabReport Import Row` r on r.name = w.source_import_row
			left join `tabReport Import` ri on ri.name = r.report_import
			order by w.win_date, w.creation"""
	elif source == DAY:
		sql = f"""select d.name, 'Report Import' as doctype, '' as company, d.report_date as day, '' as time,
				d.whatsapp_cleared as status, '' as meeting_type, '' as outcome,
				d.whatsapp_open as notes, d.reported_for as user, '' as partner, null as row_number,
				d.name as report_import, d.file
			from (select * from `tabReport Import` where {where}) d
			order by d.report_date"""
	else:
		sql = f"""select r.name, 'Report Import Row' as doctype, r.company, r.row_date as day, '' as time,
				r.status, '' as meeting_type, '' as outcome, r.messages as notes, r.staff as user,
				r.partner, r.row_number, r.report_import, ri.file
			from (select * from `tabReport Import Row` where {where}) r
			left join `tabReport Import` ri on ri.name = r.report_import
			order by r.row_date, r.row_number"""
	return frappe.db.sql(sql, values, as_dict=True)  # noqa: S608 - fixed column names only


def count(metric: str, from_date, to_date, users: list[str] | None = None) -> int:
	"""How many records stand behind `metric` (report_in: days with a report)."""
	rows = records(metric, from_date, to_date, users)
	if metric == "report_in":
		return len({(r.user, getdate(r.day)) for r in rows})
	if metric == "whatsapp_open":
		return sum(int(r.notes or 0) for r in rows)
	return len(rows)


def follow_up_rate(values: dict) -> int | None:
	"""Follow-up emails sent as a share (%) of held meetings; None with no held meeting."""
	held = values.get("meetings_held", 0)
	return round(100 * values.get("follow_up_emails_sent", 0) / held) if held else None


# Cache
# -----


def cache_key(*parts) -> str:
	digest = hashlib.sha1(json.dumps(parts, default=str, sort_keys=True).encode()).hexdigest()
	return f"{CACHE_PREFIX}:{digest}"


def percent(part, whole) -> int:
	"""A share as a whole percentage, never over 100 (a period's portals can follow SLAs signed earlier)."""
	return 0 if not whole else max(0, min(100, round(100 * flt(part) / flt(whole))))


def journey_lines(totals: dict, signed_no_portal: int) -> dict:
	"""The Ops Dashboard's partner journey: counts, and percentages that are never over 100% (live, 13 Dec:
	"Portal active 6 — 120%"). The portal line is counts: "6 portals given · 24 signed without portal"."""
	held, signed, portal = (cint(totals.get(k)) for k in ("meetings_held", "slas_signed", "portal_given"))
	return {
		"sla_rate": percent(signed, held) if held else None,
		"portal_given": portal,
		"signed_no_portal": cint(signed_no_portal),
	}


def cached(key: str, compute):
	# expires=True: read redis each time. Without it a miss is remembered as None in
	# frappe.local for the rest of the request, so the stored value is never seen again.
	value = frappe.cache.get_value(key, expires=True)
	if value is None:
		value = compute()
		frappe.cache.set_value(key, value, expires_in_sec=CACHE_SECONDS)
	return value


def clear_cache(*args, **kwargs):
	"""After every import, and when a meeting or win is saved by hand."""
	frappe.cache.delete_keys(CACHE_PREFIX)


# Team portfolio: every company by its owner, in exactly one bucket
# -----------------------------------------------------------------
# Current state, so the export's history counts here (unlike the activity numbers above). Each
# company counts once, under its owner: records linked as the same company are read together.

SIGNED_PORTAL, SIGNED_PENDING, RESPONDING, NOT_RESPONDING, DECLINED = (
	"signed_portal", "signed_pending", "responding", "not_responding", "declined")
BUCKETS = (SIGNED_PORTAL, SIGNED_PENDING, RESPONDING, NOT_RESPONDING, DECLINED)
OWNED = "owned"
TOTAL_KEY = "total"
OPERATIONS_OWNER = "Operations"
RESPONDING_DAYS = 14  # Outreach Settings' "Responding: heard from within (days)" when it is blank
PORTAL_WAIT_DAYS = 3  # a signed SLA with no portal for longer than this is highlighted
SIGNED_STATUSES = ("SLA signed", "Portal active", "Active partner")
PORTAL_STATUSES = ("Portal active", "Active partner")
PORTAL_ACTIVATED = "Account activated"
FROM_PARTNER = "Partner to Vertex"
ASSIGN_EVENTS = ("Assigned from the pool", "Assigned from team sheet", "Owner changed", "Owner set")
STATUS_EVENT = "Status changed"
NOT_COUNTED_WIN = "ifnull(`review_status`, '') not in ('Rejected', 'Superseded', 'Cancelled')"
CARD_LABELS = {
	OWNED: "Companies owned",
	SIGNED_PORTAL: "Signed SLA + portal created",
	SIGNED_PENDING: "Signed SLA, portal pending",
	RESPONDING: "Responding, no signed SLA",
	NOT_RESPONDING: "Not responding",
	DECLINED: "Declined",
}
# activity metrics beyond METRICS: counted from the company timeline
ACTIVITY_EVENTS = {"assigned": "Companies assigned", "status_forward": "Statuses moved forward"}
ACTIVITY_METRICS = ("meetings_held", "no_shows", "rescheduled", "new", "second", "follow_up", "slas_signed",
	"portal_given", *ACTIVITY_EVENTS)


def responding_days() -> int:
	value = frappe.get_cached_doc("Outreach Settings").get("responding_days")
	return int(value) if value not in (None, "") else RESPONDING_DAYS


def card_definitions(days: int | None = None) -> dict[str, str]:
	"""One plain-English line per card, shown under it."""
	days = responding_days() if days is None else days
	return {
		OWNED: "Every company this team owns, counted once (linked records together).",
		SIGNED_PORTAL: "SLA signed and portal account activated.",
		SIGNED_PENDING: f"SLA signed, portal not activated yet. Over {PORTAL_WAIT_DAYS} days is highlighted.",
		RESPONDING: f"No signed SLA, and they replied, met us or contacted us in the last {days} days, "
		"or have a meeting booked.",
		NOT_RESPONDING: f"No signed SLA, and nothing heard from them in the last {days} days.",
		DECLINED: "They said no.",
	}


def owner_key(row) -> str | None:
	"""The portfolio column a company counts in: its team, Operations, or None (unassigned)."""
	if row.get("owner_type") == "Team" and row.get("owner_team"):
		return row.owner_team
	if row.get("owner_type") == OPERATIONS_OWNER:
		return OPERATIONS_OWNER
	return None


def bucket_of(c: dict, day, days: int) -> str:
	"""Which of the five buckets a company is in on `day` (a company row from portfolio_companies)."""
	if c["signed"]:
		return SIGNED_PORTAL if c["portal"] else SIGNED_PENDING
	if c["status"] == "Declined":
		return DECLINED
	heard = c["last_heard"]
	if (heard and heard > day - timedelta(days=days)) or c.get("next_meeting"):
		return RESPONDING
	return NOT_RESPONDING


def _max_date(*values):
	found = [getdate(v) for v in values if v]
	return max(found) if found else None


def portfolio_companies(owners: list[str] | None = None, day=None, mains: list[str] | None = None) -> list[dict]:
	"""One row per owned company (owners: team names and/or "Operations"; None for all), with its
	bucket, the dates behind it and what it moved into today. mains: only these companies."""
	from vertex_outreach.operations.goals import london_today

	day = getdate(day) if day else london_today()
	days = responding_days()
	filters = [["owner_type", "in", ["Team", OPERATIONS_OWNER]], ["ifnull(company_group, '')", "=", ""]]
	fields = ["name", "vertex_id", "organization", "email", "country", "whatsapp_country", "owner_type", "owner_team",
		"owner_since", "company_status", "sla_status", "portal_status", "replied_on", "last_contacted_on",
		"last_activity_date", "sla_first_sent", "sla_last_sent", "sheet_next_meeting", "pool_assigned_on", "creation"]
	heads = frappe.db.sql(
		f"""select {', '.join(f'`{f}`' for f in fields)} from `tabOutreach Contact`
		where `owner_type` in ('Team', %(ops)s) and ifnull(`company_group`, '') = ''
		and ifnull(`not_a_company`, 0) = 0
		{'and `name` in %(mains)s' if mains is not None else ''}""",  # noqa: S608 - fixed column names only
		{"ops": OPERATIONS_OWNER, "mains": tuple(mains or [""])},
		as_dict=True,
	)
	if owners is not None:
		wanted = set(owners)
		heads = [h for h in heads if owner_key(h) in wanted]
	if not heads:
		return []
	head_of = {h.name: h.name for h in heads}
	members = frappe.db.sql(
		"""select `name`, `company_group`, `replied_on`, `last_contacted_on`, `last_activity_date`
		from `tabOutreach Contact` where `company_group` in %(mains)s""",
		{"mains": tuple(head_of)},
		as_dict=True,
	)
	for m in members:
		head_of[m.name] = m.company_group
	records = list(head_of)
	extra_dates = defaultdict(list)
	for m in members:
		extra_dates[m.company_group].append(m)

	wins = defaultdict(lambda: {"sla": None, "portal": None, "sla_today": False, "portal_today": False})
	for w in frappe.db.sql(
		f"""select `partner`, `win_type`, min(`win_date`) as first_date, max(`win_date`) as last_date
		from `tabPartner Win` where `partner` in %(records)s and `removed_from_source` = 0
		and ifnull(`duplicate_of`, '') = '' and {NOT_COUNTED_WIN}
		group by `partner`, `win_type`""",  # noqa: S608 - fixed condition only
		{"records": tuple(records)},
		as_dict=True,
	):
		bucket = wins[head_of[w.partner]]
		key = "sla" if w.win_type == "SLA signed" else "portal" if w.win_type == "Portal access given" else None
		if key:
			first = getdate(w.first_date)
			bucket[key] = min(bucket[key], first) if bucket[key] else first
			bucket[f"{key}_today"] = bucket[f"{key}_today"] or getdate(w.last_date) == day

	meetings = defaultdict(dict)
	for m in frappe.db.sql(
		f"""select `lead`, max(`meeting_date`) as last_any,
			max(case when `status` = '{DONE}' then `meeting_date` end) as last_held,
			max(case when `status` = '{DONE}' and `follow_up_email_sent` = 1 then `meeting_date` end) as sla_sent,
			min(case when `status` = 'Upcoming' and `meeting_date` >= %(day)s then `meeting_date` end) as next_meeting
		from `tabMeeting Log` where `lead` in %(records)s and `removed_from_source` = 0
		group by `lead`""",  # noqa: S608 - fixed condition only
		{"records": tuple(records), "day": day},
		as_dict=True,
	):
		got = meetings[head_of[m.lead]]
		for k in ("last_any", "last_held", "sla_sent"):
			got[k] = _max_date(got.get(k), m[k])
		if m.next_meeting:
			got["next_meeting"] = min(filter(None, [got.get("next_meeting"), getdate(m.next_meeting)]))

	events = defaultdict(dict)
	for e in frappe.db.sql(
		f"""select `lead`, max(`event_date`) as last_any,
			max(case when `direction` = %(inbound)s then `event_date` end) as last_heard,
			max(case when `event_type` = %(status)s and `event_date` = %(day)s and `description` like %(declined)s
				then 1 else 0 end) as declined_today
		from `tabCompany Event` where `lead` in %(records)s group by `lead`""",  # noqa: S608
		{"records": tuple(records), "inbound": FROM_PARTNER, "status": STATUS_EVENT, "day": day,
			"declined": "%→ Declined"},
		as_dict=True,
	):
		got = events[head_of[e.lead]]
		got["last_any"] = _max_date(got.get("last_any"), e.last_any)
		got["last_heard"] = _max_date(got.get("last_heard"), e.last_heard)
		got["declined_today"] = got.get("declined_today") or bool(e.declined_today)

	out = []
	for h in heads:
		w, m, e, more = wins[h.name], meetings[h.name], events[h.name], extra_dates[h.name]
		signed = h.sla_status == "Signed" or h.company_status in SIGNED_STATUSES or bool(w["sla"])
		portal = h.portal_status == PORTAL_ACTIVATED or h.company_status in PORTAL_STATUSES or bool(w["portal"])
		last_heard = _max_date(e.get("last_heard"), m.get("last_held"), h.replied_on, *[x.replied_on for x in more])
		c = {
			"id": h.name,
			"vertex_id": h.vertex_id or "",
			"company": h.organization or h.email or "",
			"country": h.country or h.whatsapp_country or "",
			"owner": owner_key(h),
			"status": h.company_status or "New",
			"signed": signed,
			"portal": portal,
			"signed_on": w["sla"],
			"days_since_signed": (day - w["sla"]).days if w["sla"] else None,
			"last_heard": last_heard,
			"last_activity": _max_date(last_heard, e.get("last_any"), m.get("last_any"), w["sla"], w["portal"],
				h.last_contacted_on, h.last_activity_date, *[x.last_contacted_on for x in more],
				*[x.last_activity_date for x in more]),
			"sla_sent_on": _max_date(h.sla_last_sent, h.sla_first_sent, m.get("sla_sent")),
			"sla_status": h.sla_status or "",
			"next_meeting": _max_date(m.get("next_meeting")) or (getdate(h.sheet_next_meeting)
				if h.sheet_next_meeting and getdate(h.sheet_next_meeting) >= day else None),
			"pool_assigned_on": h.pool_assigned_on,
		}
		c["bucket"] = bucket_of(c, day, days)
		c["over_wait"] = c["bucket"] == SIGNED_PENDING and (c["days_since_signed"] or 0) > PORTAL_WAIT_DAYS
		c["next_action"] = next_action(c)
		# what moved into each card today: "+2 today"
		c["today"] = {
			OWNED: getdate(h.owner_since) == day if h.owner_since else getdate(h.creation) == day,
			SIGNED_PORTAL: c["bucket"] == SIGNED_PORTAL and (w["portal_today"] or w["sla_today"]),
			SIGNED_PENDING: c["bucket"] == SIGNED_PENDING and w["sla_today"],
			RESPONDING: c["bucket"] == RESPONDING and last_heard == day,
			NOT_RESPONDING: c["bucket"] == NOT_RESPONDING and last_heard == day - timedelta(days=days),
			DECLINED: c["bucket"] == DECLINED and bool(e.get("declined_today")),
		}
		out.append(c)
	return out


def next_action(c: dict) -> str:
	from frappe import _

	if c["bucket"] == SIGNED_PORTAL:
		return _("Keep in touch")
	if c["bucket"] == SIGNED_PENDING:
		return _("Give portal access")
	if c["bucket"] == DECLINED:
		return _("None: they declined")
	if c.get("next_meeting"):
		return _("Meeting on {0}").format(c["next_meeting"].strftime("%d/%m/%Y"))
	if c["sla_status"] == "Sent" or c["status"] == "SLA sent":
		return _("Chase the signed SLA")
	if c["bucket"] == RESPONDING:
		return _("Send the SLA")
	return _("Follow up")


def portfolio(owners: list[str] | None = None, day=None, rows: list[dict] | None = None) -> dict:
	"""{owner: {card: count, "today": {card: count}}} for every owner with a company (and the
	given owners even without one), plus "total". rows: portfolio_companies already read."""
	rows = portfolio_companies(owners, day) if rows is None else rows
	cards = (OWNED, *BUCKETS)

	def blank():
		return {**{k: 0 for k in cards}, "today": {k: 0 for k in cards}}

	out = defaultdict(blank)
	for o in owners or []:
		out[o]
	for c in rows:
		for target in (out[c["owner"]], out[TOTAL_KEY]):
			target[OWNED] += 1
			target[c["bucket"]] += 1
			for k, moved in c["today"].items():
				target["today"][k] += int(bool(moved))
	out[TOTAL_KEY]
	return dict(out)


def activity_events(kind: str, from_date, to_date, teams: list[str] | None = None,
	include_imported: bool = False) -> list[dict]:
	"""The timeline entries behind "Companies assigned" and "Statuses moved forward": one per
	company and day, by the team the event names (else the company's owner)."""
	types = ASSIGN_EVENTS if kind == "assigned" else (STATUS_EVENT,)
	rows = frappe.db.sql(
		f"""select e.`name`, e.`lead`, e.`event_date` as day, e.`event_type`, e.`description`, e.`is_imported`,
			case when ifnull(e.`team`, '') != '' then e.`team`
				when c.`owner_type` = 'Team' then c.`owner_team`
				when c.`owner_type` = %(ops)s then %(ops)s else '' end as team,
			c.`vertex_id`, c.`organization` as company
		from `tabCompany Event` e join `tabOutreach Contact` c on c.`name` = e.`lead`
		where e.`event_type` in %(types)s and e.`event_date` between %(from)s and %(to)s
		{'' if include_imported else 'and e.`is_imported` = 0'}
		order by e.`event_date`, e.`creation`""",  # noqa: S608 - fixed condition only
		{"types": types, "from": getdate(from_date), "to": getdate(to_date), "ops": OPERATIONS_OWNER},
		as_dict=True,
	)
	if kind == "assigned":
		# assigned to a team or to Operations, not returned to the pool
		rows = [r for r in rows if r.team]
	seen, out = set(), []
	for r in rows:
		if teams is not None and r.team not in teams:
			continue
		key = (r.lead, getdate(r.day), r.team)
		if key in seen:
			continue
		seen.add(key)
		out.append(r)
	return out


def activity(from_date, to_date, owners: list[str] | None = None, include_imported: bool = False) -> dict:
	"""{owner: {metric: count}} for the Team portfolio's Activity, from the same definitions as the
	dashboard (METRICS) and the company timeline (ACTIVITY_EVENTS)."""
	teams = None if owners is None else [o for o in owners if o != OPERATIONS_OWNER]
	by_team = per_team(from_date, to_date, teams=teams, include_imported=include_imported)
	out = defaultdict(lambda: {m: 0 for m in ACTIVITY_METRICS})
	for o in owners or []:
		out[o]
	for team, values in by_team.items():
		if not team:
			continue
		for m in ACTIVITY_METRICS:
			if m in values:
				out[team][m] += values[m]
	for kind in ACTIVITY_EVENTS:
		for r in activity_events(kind, from_date, to_date, owners, include_imported):
			out[r.team][kind] += 1
	return dict(out)


# Reports vs system (G4, P6): what each team's daily report said against what the records say
# -----------------------------------------------------------------------------------------------
# Per team and day: meetings held, WhatsApp groups, follow-up emails, SLAs and portals. A difference lists
# the companies behind it: reported but not recorded, and recorded but not reported.

RVS_METRICS = (("held", "Meetings held"), ("whatsapp", "WhatsApp groups"), ("email", "Follow-up emails"),
	("sla", "SLAs signed"), ("portal", "Portals given"))
RVS_DAYS = 7


def _reported(day_from, day_to) -> dict:
	"""{(team, day): {metric: {lead or company}}} from the counted rows of the teams' My Work reports."""
	from vertex_outreach.operations import importer

	rows = frappe.db.sql(
		f"""select r.`team`, r.`report_date` as `day`, x.`partner`, x.`company`, x.`raw_json`
		from `tabReport Import` r join `tabReport Import Row` x on x.`report_import` = r.`name`
		where {BASE[DAY].replace('`template`', 'r.`template`').replace('`whatsapp_cleared`', 'r.`whatsapp_cleared`')}
		and r.`report_date` between %(f)s and %(t)s and x.`status` in %(counted)s""",  # noqa: S608 - fixed SQL
		{"f": day_from, "t": day_to, "counted": list(importer.COUNTED_ROW_STATUSES)}, as_dict=True)
	out: dict = {}
	for r in rows:
		try:
			raw = json.loads(r.raw_json or "{}")
		except ValueError:
			continue
		who = r.partner or f"name:{r.company}"
		got = out.setdefault((r.team, r.day), {k: set() for k, _label in RVS_METRICS})
		if raw.get("section", "meetings") == "meetings":
			if raw.get("outcome") == "Held":
				got["held"].add(who)
			if raw.get("wa_group"):
				got["whatsapp"].add(who)
			if raw.get("email_sla"):
				got["email"].add(who)
		else:
			if raw.get("sla"):
				got["sla"].add(who)
			if raw.get("portal"):
				got["portal"].add(who)
	return out


def _recorded(day_from, day_to) -> dict:
	"""{(team, day): {metric: {lead}}} from Meeting Log and Partner Win, as every other number counts them."""
	out: dict = {}
	for m in frappe.db.sql(
		f"""select `team`, `meeting_date` as `day`, `lead`, `whatsapp_group_created` as wa,
		`follow_up_email_sent` as em, {HELD} as held from `tabMeeting Log`
		where {BASE[MEETING]} and ifnull(`team`, '') != ''
		and `meeting_date` between %(f)s and %(t)s""",  # noqa: S608 - fixed SQL
		{"f": day_from, "t": day_to}, as_dict=True):
		got = out.setdefault((m.team, m.day), {k: set() for k, _label in RVS_METRICS})
		# a day's WhatsApp group or email counts whatever the meeting's outcome, as the report ticks it
		if m.held:
			got["held"].add(m.lead)
		if m.wa:
			got["whatsapp"].add(m.lead)
		if m.em:
			got["email"].add(m.lead)
	for w in frappe.db.sql(
		f"""select `team`, `win_date` as `day`, `partner`, `win_type` from `tabPartner Win`
		where {BASE[WIN]} and ifnull(`team`, '') != '' and `win_date` between %(f)s and %(t)s""",  # noqa: S608
		{"f": day_from, "t": day_to}, as_dict=True):
		got = out.setdefault((w.team, w.day), {k: set() for k, _label in RVS_METRICS})
		got["sla" if w.win_type == "SLA signed" else "portal"].add(w.partner)
	return out


def _win_why(lead: str | None, win_type: str, day) -> str:
	"""Why a win the team reported doesn't count on that day, in plain words."""
	from frappe import _
	from frappe.utils import formatdate

	if not lead:
		return _("No company matched")
	w = frappe.get_all("Partner Win", filters={"partner": lead, "win_type": win_type, "win_date": day},
		fields=["review_status", "duplicate_of", "removed_from_source"], order_by="creation desc", limit=1)
	if not w or w[0].duplicate_of:
		from vertex_outreach.operations.distribute import credited_win

		counted = credited_win(lead, win_type)
		if counted and str(counted.win_date) != str(day):
			return _("Already counted on {0}").format(formatdate(counted.win_date, "d MMM")) + (
				_("; this one waits for Operations' review") if w else "")
		if not w:
			return _("No win recorded that day")
	w = w[0]
	if w.review_status:
		return _("{0}").format(_(w.review_status))
	return _("Taken out of the report") if w.removed_from_source else _("Not counted")


def reports_vs_system(days: int = RVS_DAYS, today=None) -> dict:
	"""{"days", "teams": [{team, label, rows: [{day, metric, label, reported, recorded, extra, missing}]}],
	"differences": n}. Only days a team sent a report are compared (a missing report is its own item)."""
	from frappe import _
	from frappe.utils import add_days

	from vertex_outreach import company_groups
	from vertex_outreach.central.constants import CONTACT
	from vertex_outreach.central.recompute import today as business_today
	from vertex_outreach.operations.setup import team_labels

	def compute():
		day_to = getdate(today or business_today())
		day_from = add_days(day_to, -(days - 1))
		reported, recorded = _reported(day_from, day_to), _recorded(day_from, day_to)
		mains = {x for d in list(reported.values()) + list(recorded.values()) for s in d.values() for x in s
			if x and not str(x).startswith("name:")}
		group = company_groups.mains_of(list(mains)) if mains else {}
		names = dict(frappe.get_all(CONTACT, filters={"name": ["in", list(set(group.values()) | mains) or [""]]},
			fields=["name", "organization"], as_list=True))
		main = lambda x: group.get(x, x)  # noqa: E731

		def as_list(items):
			return sorted(({"id": main(x), "company": names.get(main(x)) or main(x)} if not str(x).startswith("name:")
				else {"id": None, "company": x[5:]} for x in items), key=lambda r: r["company"].lower())

		labels = team_labels()
		teams = {}
		for (team, day), rep in sorted(reported.items(), key=lambda kv: (kv[0][0] or "", kv[0][1]), reverse=True):
			if not team:
				continue
			rec = recorded.get((team, day)) or {k: set() for k, _label in RVS_METRICS}
			for key, label in RVS_METRICS:
				r_set = {main(x) if not str(x).startswith("name:") else x for x in rep[key]}
				s_set = {main(x) for x in rec[key]}
				if len(r_set) == len(s_set) and r_set == s_set:
					continue
				extra = as_list(r_set - s_set)
				if key in ("sla", "portal"):
					for e in extra:
						e["why"] = _win_why(e["id"], "SLA signed" if key == "sla" else "Portal access given", day)
				teams.setdefault(team, []).append({"day": str(day), "metric": key, "label": _(label),
					"reported": len(r_set), "recorded": len(s_set), "extra": extra,
					"missing": as_list(s_set - r_set)})
		out = [{"team": t, "label": labels.get(t, t), "rows": rows} for t, rows in sorted(teams.items())]
		return {"days": days, "teams": out, "differences": sum(len(t["rows"]) for t in out)}

	return cached(f"{CACHE_PREFIX}rvs:{days}:{today or ''}", compute) if not frappe.flags.in_test else compute()
