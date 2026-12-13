# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Team portfolio page (/app/vertex-portfolio): every company each team owns, in one bucket
each, what each team did on a day or over a date range, and a meeting search. The numbers come from
operations.metrics (the single source); this module only scopes and shapes them.

Operations Director and Outreach Managers see every team, Operations and the total; a team lead or
IT partner sees only their own team. Numbers are read live on every call, so a report sent, a
meeting logged, an SLA or portal marked, a correction or an owner or status change shows at once."""

import frappe
from frappe import _
from frappe.utils import add_days, getdate, now_datetime
from frappe.utils.xlsxutils import make_xlsx

from vertex_outreach.meetings import only_for
from vertex_outreach.operations import metrics
from vertex_outreach.operations import goals
from vertex_outreach.operations.scope import DASHBOARD_ROLES, TEAM_LEAD, allowed_teams, sees_everyone

TOTAL = "total"
OPS = metrics.OPERATIONS_OWNER
CARDS = (metrics.OWNED, *metrics.BUCKETS)
MESSAGE_CARDS = (metrics.SIGNED_PORTAL, metrics.SIGNED_PENDING, metrics.RESPONDING, metrics.NOT_RESPONDING)
MAX_RANGE_DAYS = 366
MEETING_OUTCOMES = ("Done", "No-show", "Rescheduled", "Cancelled", "Upcoming", "Not recorded")


# Who sees what
# -------------


def visible_owners(user: str | None = None) -> list[str]:
	"""The portfolio columns `user` may see: every active team and Operations for managers, the
	user's own team(s) for a team lead or IT partner."""
	only_for(DASHBOARD_ROLES)
	allowed = allowed_teams(user)
	if allowed is None:
		# every active team, and any other team that still owns companies
		teams = set(frappe.get_all("Team", filters={"active": 1}, pluck="name"))
		teams.update(t for t in frappe.db.sql_list("""select distinct `owner_team` from `tabOutreach Contact`
			where `owner_type` = 'Team' and ifnull(`owner_team`, '') != ''""") if frappe.db.exists("Team", t))
		return [*sorted(teams), OPS]
	return list(allowed)


def check_owner(owner: str | None) -> list[str] | None:
	"""The owners behind `owner` (one column, or every visible one for the total). PermissionError
	for a column the user may not see."""
	owners = visible_owners()
	if not owner or owner == TOTAL:
		return owners
	if owner not in owners:
		raise frappe.PermissionError(_("You can only see your own team."))
	return [owner]


def labels(owners) -> dict[str, str]:
	from vertex_outreach.operations.setup import team_labels

	names = team_labels()
	out = {o: names.get(o, o) for o in owners if o not in (OPS, TOTAL)}
	out[OPS] = _("Operations")
	out[TOTAL] = _("Total")
	return out


def updated_text() -> str:
	from vertex_outreach.operations.dashboard import london_clock

	return london_clock(now_datetime())


def date_range(from_date, to_date) -> tuple:
	start = getdate(from_date) if from_date else goals.london_today()
	end = getdate(to_date) if to_date else start
	if end < start:
		start, end = end, start
	if (end - start).days > MAX_RANGE_DAYS:
		frappe.throw(_("Choose at most a year."))
	return start, end


def truthy(value) -> bool:
	return str(value).lower() in ("1", "true", "yes", "on")


# Portfolio
# ---------


def _cards(owners: list[str], day) -> dict:
	"""{owner: {card: n, today: {card: n}}} for the visible owners, plus the total when the user sees
	more than one column."""
	counts = metrics.portfolio(owners, day)
	out = {o: counts[o] for o in owners}
	if len(owners) > 1:
		out[TOTAL] = counts[metrics.TOTAL_KEY]
	return out


@frappe.whitelist()
def get_portfolio(date: str | None = None) -> dict:
	day = getdate(date) if date else goals.london_today()
	owners = visible_owners()
	cards = _cards(owners, day)
	columns = [*owners, TOTAL] if TOTAL in cards else owners
	return {
		"date": str(day),
		"updated": updated_text(),
		"owners": columns,
		"labels": labels(columns),
		"cards": cards,
		"card_order": list(CARDS),
		"card_labels": {k: _(v) for k, v in metrics.CARD_LABELS.items()},
		"definitions": {k: _(v) for k, v in metrics.card_definitions().items()},
		"responding_days": metrics.responding_days(),
		"portal_wait_days": metrics.PORTAL_WAIT_DAYS,
		"sees_everyone": sees_everyone(),
		"messages": {o: message_text(o, cards[o], labels(columns)[o]) for o in columns},
	}


def message_text(owner: str, card: dict, label: str) -> str:
	"""The Copy as message text for WhatsApp or Teams."""
	lines = [label, _("Total reviewed: {0}").format(card[metrics.OWNED])]
	for k in MESSAGE_CARDS:
		lines.append(f"{_(metrics.CARD_LABELS[k])}: {card[k]}")
	return "\n".join(lines)


def company_rows(owner: str | None, bucket: str, date: str | None = None) -> list[dict]:
	if bucket not in CARDS:
		frappe.throw(_("Choose a card."))
	owners = check_owner(owner)
	day = getdate(date) if date else goals.london_today()
	rows = metrics.portfolio_companies(owners, day)
	if bucket != metrics.OWNED:
		rows = [r for r in rows if r["bucket"] == bucket]
	team_names = labels({r["owner"] for r in rows})
	out = []
	for r in rows:
		out.append({
			"id": r["id"],
			"vertex_id": r["vertex_id"],
			"company": r["company"],
			"country": r["country"],
			"team": team_names.get(r["owner"], r["owner"]),
			"status": _(r["status"]),
			"bucket": _(metrics.CARD_LABELS[r["bucket"]]),
			"last_activity": str(r["last_activity"]) if r["last_activity"] else "",
			"last_heard": str(r["last_heard"]) if r["last_heard"] else "",
			"signed_on": str(r["signed_on"]) if r["signed_on"] else "",
			"days_since_signed": r["days_since_signed"],
			"over_wait": r["over_wait"],
			"portal": r["portal"],
			"next_action": r["next_action"],
			"today": bool(r["today"].get(bucket)),
		})
	out.sort(key=lambda r: (r["company"] or "").lower())
	return out


@frappe.whitelist()
def portfolio_list(bucket: str, owner: str | None = None, date: str | None = None) -> dict:
	rows = company_rows(owner, bucket, date)
	return {"rows": rows, "title": list_title(owner, metrics.CARD_LABELS[bucket]), "updated": updated_text()}


def list_title(owner: str | None, what: str) -> str:
	name = labels([owner or TOTAL]).get(owner or TOTAL, owner)
	return f"{name}: {_(what)}"


# Activity
# --------


@frappe.whitelist()
def get_activity(from_date: str | None = None, to_date: str | None = None, include_imported=0) -> dict:
	start, end = date_range(from_date, to_date)
	owners = visible_owners()
	counts = metrics.activity(start, end, owners, truthy(include_imported))
	out = {o: counts[o] for o in owners}
	columns = list(owners)
	if len(owners) > 1:
		out[TOTAL] = {m: sum(out[o][m] for o in owners) for m in metrics.ACTIVITY_METRICS}
		columns.append(TOTAL)
	names = {**metrics.METRIC_LABELS, **metrics.ACTIVITY_EVENTS}
	return {
		"from_date": str(start),
		"to_date": str(end),
		"include_imported": truthy(include_imported),
		"owners": columns,
		"labels": labels(columns),
		"metrics": list(metrics.ACTIVITY_METRICS),
		"metric_labels": {m: _(names[m]) for m in metrics.ACTIVITY_METRICS},
		"activity": out,
		"updated": updated_text(),
	}


def activity_rows(owner: str | None, metric: str, from_date=None, to_date=None, include_imported=0) -> list[dict]:
	if metric not in metrics.ACTIVITY_METRICS:
		frappe.throw(_("Choose a number."))
	owners = check_owner(owner)
	start, end = date_range(from_date, to_date)
	imported = truthy(include_imported)
	from vertex_outreach.operations.setup import full_names_of

	if metric in metrics.ACTIVITY_EVENTS:
		rows = metrics.activity_events(metric, start, end, owners, imported)
		names = labels({r.team for r in rows})
		return [{"id": r.lead, "vertex_id": r.vertex_id or "", "company": r.company or "", "date": str(r.day),
			"team": names.get(r.team, r.team), "what": f"{_(r.event_type)}: {r.description or ''}".strip(": "),
			"by": "", "imported": bool(r.is_imported)} for r in rows]
	if owners is not None and OPS in owners:
		owners = [o for o in owners if o != OPS] or [""]
	rows = metrics.records(metric, start, end, teams=owners, include_imported=imported)
	people = full_names_of({r.user for r in rows})
	leads = {r.partner for r in rows if r.partner}
	info = {c.name: c for c in frappe.get_all("Outreach Contact", filters={"name": ["in", list(leads) or [""]]},
		fields=["name", "vertex_id", "organization"])}
	out = []
	for r in rows:
		c = info.get(r.partner) or {}
		what = " · ".join(x for x in (_(r.status or ""), _(r.meeting_type or ""), _(r.outcome or "")) if x)
		out.append({"id": r.partner or "", "vertex_id": c.get("vertex_id") or "",
			"company": r.company or c.get("organization") or "", "date": str(r.day), "team": "",
			"what": what, "by": people.get(r.user, r.user or ""), "imported": False})
	return out


@frappe.whitelist()
def activity_list(metric: str, owner: str | None = None, from_date: str | None = None, to_date: str | None = None,
	include_imported=0) -> dict:
	rows = activity_rows(owner, metric, from_date, to_date, include_imported)
	names = {**metrics.METRIC_LABELS, **metrics.ACTIVITY_EVENTS}
	return {"rows": rows, "title": list_title(owner, names[metric]), "updated": updated_text()}


# Meeting search
# --------------


@frappe.whitelist()
def search_meetings(from_date: str | None = None, to_date: str | None = None, team: str | None = None,
	outcome: str | None = None, company: str | None = None, include_imported=0) -> dict:
	"""Meetings by date or range, team, outcome and company: who booked it, the VA pair that held it,
	the time and the outcome."""
	start, end = date_range(from_date, to_date)
	owners = visible_owners()
	teams = [o for o in owners if o != OPS]
	if team:
		if team not in teams:
			raise frappe.PermissionError(_("You can only see your own team."))
		teams = [team]
	conditions = ["m.`meeting_date` between %(from)s and %(to)s", "m.`removed_from_source` = 0"]
	values = {"from": start, "to": end}
	if sees_everyone() and not team:
		pass
	else:
		conditions.append("m.`team` in %(teams)s")
		values["teams"] = tuple(teams or [""])
	if not truthy(include_imported):
		conditions.append("m.`is_imported` = 0")
	if outcome:
		if outcome not in MEETING_OUTCOMES:
			frappe.throw(_("Choose an outcome."))
		conditions.append("m.`status` = %(outcome)s")
		values["outcome"] = outcome
	if company and company.strip():
		conditions.append("(m.`company` like %(company)s or c.`organization` like %(company)s "
			"or m.`vertex_id` like %(company)s or c.`vertex_id` like %(company)s)")
		values["company"] = f"%{company.strip()}%"
	rows = frappe.db.sql(
		f"""select m.`name`, m.`meeting_date` as date, m.`meeting_time_uk`, m.`slot_text`, m.`time_slot`,
			m.`status`, m.`meeting_type`, m.`outcome`, m.`team`, m.`booked_by`, m.`staff`, m.`held_by_va`,
			m.`lead`, m.`is_imported`, coalesce(c.`organization`, m.`company`) as company,
			coalesce(c.`vertex_id`, m.`vertex_id`) as vertex_id
		from `tabMeeting Log` m left join `tabOutreach Contact` c on c.`name` = m.`lead`
		where {' and '.join(conditions)}
		order by m.`meeting_date` desc, m.`meeting_time_uk` desc, m.`creation` desc limit 1000""",  # noqa: S608
		values,
		as_dict=True,
	)
	from vertex_outreach.operations.setup import full_names_of, team_labels
	from vertex_outreach.vertex_outreach.doctype.team.team import pair

	people = full_names_of({r.booked_by for r in rows} | {r.staff for r in rows})
	names = team_labels()
	pairs = {}
	out = []
	for r in rows:
		if r.team and r.team not in pairs:
			pairs[r.team] = " & ".join(full_names_of(pair(r.team)).values())
		time = str(r.meeting_time_uk)[:5] if r.meeting_time_uk else (r.slot_text or r.time_slot or "")
		out.append({
			"meeting": r.name, "id": r.lead or "", "vertex_id": r.vertex_id or "", "company": r.company or "",
			"date": str(r.date), "time": time, "team": names.get(r.team, r.team or ""),
			"booked_by": people.get(r.booked_by, r.booked_by or "") or people.get(r.staff, r.staff or ""),
			"held_by": r.held_by_va or pairs.get(r.team, ""), "outcome": _(r.status or ""),
			"type": _(r.meeting_type or ""), "imported": bool(r.is_imported),
		})
	return {"rows": out, "from_date": str(start), "to_date": str(end), "outcomes": list(MEETING_OUTCOMES),
		"teams": [{"team": t, "label": names.get(t, t)} for t in owners if t != OPS], "updated": updated_text()}


# Export to Excel
# ---------------

EXPORT_COLUMNS = {
	"portfolio": (("vertex_id", "ID"), ("company", "Company"), ("country", "Country"), ("team", "Owner"),
		("status", "Status"), ("bucket", "Card"), ("last_activity", "Last activity"), ("last_heard", "Last heard from"),
		("signed_on", "SLA signed"), ("days_since_signed", "Days since signed"), ("next_action", "Next action")),
	"activity": (("vertex_id", "ID"), ("company", "Company"), ("date", "Date"), ("team", "Team"), ("what", "What"),
		("by", "By")),
	"meetings": (("vertex_id", "ID"), ("company", "Company"), ("date", "Date"), ("time", "Time (UK)"),
		("team", "Team"), ("booked_by", "Booked by"), ("held_by", "Held by"), ("type", "Type"), ("outcome", "Outcome")),
}


def export_rows(kind: str, args: dict) -> tuple[str, list[dict]]:
	if kind == "portfolio":
		rows = company_rows(args.get("owner"), args.get("bucket"), args.get("date"))
		return list_title(args.get("owner"), metrics.CARD_LABELS[args.get("bucket")]), rows
	if kind == "activity":
		names = {**metrics.METRIC_LABELS, **metrics.ACTIVITY_EVENTS}
		rows = activity_rows(args.get("owner"), args.get("metric"), args.get("from_date"), args.get("to_date"),
			args.get("include_imported"))
		return list_title(args.get("owner"), names.get(args.get("metric"), "")), rows
	if kind == "meetings":
		r = search_meetings(args.get("from_date"), args.get("to_date"), args.get("team"), args.get("outcome"),
			args.get("company"), args.get("include_imported"))
		return _("Meetings {0} to {1}").format(r["from_date"], r["to_date"]), r["rows"]
	frappe.throw(_("Nothing to export."))


def export_sheet(kind: str, rows: list[dict]) -> list[list]:
	columns = EXPORT_COLUMNS[kind]
	return [[_(label) for _key, label in columns], *[[r.get(key, "") for key, _label in columns] for r in rows]]


@frappe.whitelist()
def export_xlsx(kind: str, **args):
	title, rows = export_rows(kind, args)
	xlsx = make_xlsx(export_sheet(kind, rows), "Portfolio")
	safe = "".join(ch for ch in title if ch.isalnum() or ch in " -_'+,").strip() or "Portfolio"
	frappe.response["filename"] = f"{safe}.xlsx"
	frappe.response["filecontent"] = xlsx.getvalue()
	frappe.response["type"] = "binary"


# My Work: Our portfolio (team leads and IT partners, their own team only)
# --------------------------------------------------------------------------

SLA_CHASE_DAYS = 7


@frappe.whitelist()
def my_portfolio() -> dict | None:
	"""The lead's team cards with "+n today" and a to-do list. None for a manager (they use the
	page) and for anyone without a team. A team lead's IT partner sees the same as the lead."""
	user = frappe.session.user
	if sees_everyone() or TEAM_LEAD not in frappe.get_roles(user):
		return None
	owners = visible_owners()
	if not owners:
		return None
	day = goals.london_today()
	if frappe.flags.in_test:  # the cache outlives a test's rollback
		return _my_portfolio(owners, day)
	# the same for everyone who sees these teams; kept 30 s and cleared by any change (metrics.clear_cache)
	key = f"{metrics.CACHE_PREFIX}|my_portfolio|{'|'.join(owners)}|{day}|{frappe.local.lang}"
	return metrics.cached(key, lambda: _my_portfolio(owners, day))


def _my_portfolio(owners: list[str], day) -> dict:
	rows = metrics.portfolio_companies(owners, day)
	counts = metrics.portfolio(owners, day, rows)
	card = counts[owners[0]] if len(owners) == 1 else counts[metrics.TOTAL_KEY]
	return {
		"owner": owners[0] if len(owners) == 1 else TOTAL,
		"label": labels(owners)[owners[0]] if len(owners) == 1 else _("Your teams"),
		"card": card,
		"card_order": list(CARDS),
		"card_labels": {k: _(v) for k, v in metrics.CARD_LABELS.items()},
		"definitions": {k: _(v) for k, v in metrics.card_definitions().items()},
		"todo": todo(owners, rows, day),
		"updated": updated_text(),
	}


def todo(owners: list[str], rows: list[dict], day) -> list[dict]:
	"""No-shows to rebook, signed with no portal over 3 days, SLA sent over 7 days ago with no reply,
	and companies assigned from the pool not contacted yet."""
	from vertex_outreach.central import pool

	def item(kind, c, text):
		return {"kind": kind, "id": c["id"], "vertex_id": c.get("vertex_id") or "", "company": c.get("company") or "",
			"text": text}

	out = []
	teams = [o for o in owners if o != OPS]
	# no-shows not rebooked: the latest meeting of the company is a no-show
	for m in frappe.db.sql(
		"""select m.`lead`, max(m.`meeting_date`) as day, c.`vertex_id`, c.`organization` as company
		from `tabMeeting Log` m join `tabOutreach Contact` c on c.`name` = m.`lead`
		where m.`team` in %(teams)s and m.`status` = 'No-show' and m.`removed_from_source` = 0
		and m.`meeting_date` >= %(since)s and not exists (select 1 from `tabMeeting Log` x where x.`lead` = m.`lead`
			and x.`removed_from_source` = 0 and x.`meeting_date` >= m.`meeting_date` and x.`name` != m.`name`
			and x.`status` in ('Upcoming', 'Done'))
		group by m.`lead`, c.`vertex_id`, c.`organization` order by day desc limit 100""",
		{"teams": tuple(teams or [""]), "since": add_days(day, -30)},
		as_dict=True,
	):
		out.append(item("rebook", {"id": m.lead, "vertex_id": m.vertex_id, "company": m.company},
			_("No-show on {0}: rebook").format(getdate(m.day).strftime("%d/%m/%Y"))))
	for c in rows:
		if c["bucket"] == metrics.SIGNED_PENDING and c["over_wait"]:
			out.append(item("portal", c, _("Signed {0} days ago, no portal yet").format(c["days_since_signed"])))
	for c in rows:
		sent = c.get("sla_sent_on")
		if (not c["signed"] and c["bucket"] != metrics.DECLINED and sent and (day - sent).days > SLA_CHASE_DAYS
				and not (c["last_heard"] and c["last_heard"] > sent)):
			out.append(item("chase", c, _("SLA sent {0} days ago, no reply").format((day - sent).days)))
	for c in pool.assigned_to_teams(teams):
		if not pool.had_contact(c.name, c.owner_team, c.pool_assigned_on):
			out.append(item("pool", {"id": c.name, "vertex_id": c.vertex_id, "company": c.organization},
				_("Assigned from the pool {0}, not contacted yet · {1} days left").format(
					getdate(c.pool_assigned_on).strftime("%d/%m/%Y"), c.days_left)))
	return out
