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
from frappe.utils import getdate

from vertex_outreach.meetings import DONE

CACHE_PREFIX = "vo_ops_metrics"
CACHE_SECONDS = 60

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
BASE = {
	MEETING: "`removed_from_source` = 0 and `is_imported` = 0",
	WIN: "`removed_from_source` = 0 and `is_imported` = 0 and ifnull(`duplicate_of`, '') = '' "
	"and ifnull(`review_status`, '') not in ('Rejected', 'Superseded', 'Cancelled')",
	REPORT: "`status` in ('Imported', 'Updated', 'Warning', 'Duplicate')",
	DAY: f"`template` = '{MY_WORK_TEMPLATE}' and ifnull(`whatsapp_cleared`, '') != ''",
}
HELD = f"`status` = '{DONE}'"

# metric -> (source, condition), in the dashboard's column order
METRICS = {
	"meetings_held": (MEETING, HELD),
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


def _where(source: str, from_date, to_date, users: list[str] | None, teams: list[str] | None = None) -> tuple[str, dict]:
	s = SOURCES[source]
	where = [
		BASE[source],
		f"`{s['user']}` is not null",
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
	by_team: bool = False) -> dict[tuple[str, date], dict]:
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
		where, values = _where(source, from_date, to_date, users, teams)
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


def per_team_date(from_date, to_date, teams: list[str] | None = None, users: list[str] | None = None) -> dict:
	"""{(team, date): metrics} by the team each record was recorded for (records without a team
	under ''). Moving a person to another team never moves what they recorded before."""
	reads = getattr(frappe.local, "vo_metrics_reads", None)
	key = ("team", getdate(from_date), getdate(to_date), None if teams is None else tuple(sorted(teams)),
		None if users is None else tuple(sorted(users)))
	if reads is not None and key in reads:
		return reads[key]
	out = _per_user_date(from_date, to_date, users, teams, by_team=True)
	if reads is not None:
		reads[key] = out
	return out


def per_team(from_date, to_date, users: list[str] | None = None, teams: list[str] | None = None) -> dict[str, dict]:
	"""{team: metrics} summed over the dates, by the team each record was recorded for; report_in
	is the number of days the team reported (once a day, whoever sent it). Records without a team
	are under ''."""
	out: dict[str, dict] = defaultdict(empty)
	for (team, _day), metrics in per_team_date(from_date, to_date, teams, users).items():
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


def records(metric: str, from_date, to_date, users: list[str] | None = None, teams: list[str] | None = None) -> list[dict]:
	"""The records behind one number, built from the same definition as the number (`teams`: the
	records recorded for those teams)."""
	source, condition = METRICS[metric]
	where, values = _where(source, from_date, to_date, users, teams)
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
