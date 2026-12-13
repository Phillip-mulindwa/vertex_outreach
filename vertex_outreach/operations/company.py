# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Company search and the company page (/app/vertex-company?id=...).

Search finds a company by its name, any email, its WhatsApp number (the last 9 digits, the same
rule as matching) or its email domain (not a free provider). The company page shows everything the
company has been through: its meetings, SLA and portal wins, report corrections, notes and
comments, newest first, with what didn't count greyed out and why, and warnings that need action.

A company can be on several Outreach Contact records (one per email); a manager links them as
the same company (vertex_outreach.company_groups) and the page then shows them together.

Who sees what is decided here, on the server: Operations Director, Outreach Manager and System
Manager see every company. Team leads and IT partners (and the rest of their team) see the
companies their team has touched: a meeting or a win recorded by or for the team, on any record
of the company. Nothing outside that comes back from search or the page.
"""

import re
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, getdate

from vertex_outreach import company_groups
from vertex_outreach.central.constants import OPERATIONS, UNASSIGNED
from vertex_outreach.central.owner import owner_info
from vertex_outreach.contacts import CONTACT, full_names
from vertex_outreach.identifiers import organization_key
from vertex_outreach.meetings import DONE, MEETING_LOG, only_for
from vertex_outreach.operations import goals, metrics, wins
from vertex_outreach.operations.distribute import (
	MEETING_HELD,
	NOT_COUNTED,
	PARTNER_WIN,
	PENDING_REVIEW,
	PORTAL_ACTIVE,
	PORTAL_GIVEN,
	PROSPECT,
	SLA_SIGNED,
	STAGE_SLA,
	STAGES,
)
from vertex_outreach.operations.scope import (
	DAILY_REPORTER,
	REVIEW_ROLES,
	SEE_ALL_ROLES,
	TEAM_LEAD,
	allowed_teams,
	allowed_users,
	paired_teams,
	sees_everyone,
)
from vertex_outreach.operations.setup import team_labels
from vertex_outreach.vertex_outreach.doctype.team.team import members as team_members
from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

COMPANY_ROLES = (*SEE_ALL_ROLES, TEAM_LEAD, DAILY_REPORTER)
CORRECTION = "Report Correction"
MIN_QUERY = 2
MAX_RESULTS = 20
CANDIDATES = 200
LAST_DIGITS = company_groups.LAST_DIGITS
JOURNEY = (PROSPECT, MEETING_HELD, STAGE_SLA, PORTAL_ACTIVE)
# warnings
PORTAL_WAIT_DAYS = 3  # working days
QUIET_DAYS = 14
NO_SHOWS_IN_A_ROW = 2
STATUS_TEXT = {DONE: "Held", "No-show": "No-show", "Rescheduled": "Rescheduled", "Cancelled": "Cancelled",
	"Upcoming": "Upcoming", "Not recorded": "Not recorded"}
WIN_STATUS_TEXT = {
	wins.COUNTED: "Counted",
	wins.UNDER_REVIEW: "Waiting for review",
	wins.REJECTED_LABEL: "Rejected",
	wins.REPLACED: "Replaced by another claim",
	wins.REMOVED: "Taken out of the report",
	wins.CANCELLED_LABEL: "Cancelled",
}
REASON_TEXT = {"name": "Same name", "domain": "Same email domain", "whatsapp": "Same WhatsApp number"}
EVENT = "Company Event"
COMPANY_FIELDS = ["vertex_id", "owner_type", "owner_team", "owner_basis", "owner_evidence", "owner_since",
	"company_status", "export_status", "alternative_names", "partner_type", "excluded_country", "main_contact",
	"legacy_cc_no", "whatsapp_group_note", "first_contact_date", "last_activity_date", "sla_status", "sla_sub_status",
	"sla_record_id", "sla_sent_by", "sla_first_sent", "sla_last_sent", "sla_source", "portal_status",
	"portal_record_id", "portal_evidence", "portal_source", "is_imported", "import_source", "name_source",
	"verification_status", "previous_vertex_ids", "ownership_check", "ownership_check_reason", "pool_assigned_on",
	"returned_to_pool_on", "pool_reason", "owner", "sla_ref", "sla_confirmation", "mcl_no", "also_met_by",
	"team_sheet_source", "sheet_meetings", "sheet_no_shows", "sheet_first_meeting", "sheet_last_meeting",
	"sheet_last_meeting_type", "sheet_next_meeting", "latest_note"]


def can_manage(user: str | None = None) -> bool:
	user = user or frappe.session.user
	return user == "Administrator" or not set(REVIEW_ROLES).isdisjoint(frappe.get_roles(user))


# Who sees which companies
# ------------------------


def may_search(user: str | None = None) -> bool:
	"""Managers, and team leads, IT partners and staff who are in a team."""
	user = user or frappe.session.user
	if user == "Administrator" or sees_everyone(user):
		return True
	if set(COMPANY_ROLES).isdisjoint(frappe.get_roles(user)):
		return False
	return bool(team_of_user(user) or paired_teams(user))


def scope(user: str | None = None) -> dict | None:
	"""None when `user` sees every company, else {"teams", "users"}: the teams they are in (as
	lead, IT partner or member) or lead, and everyone in them."""
	user = user or frappe.session.user
	if sees_everyone(user):
		return None
	teams = set(paired_teams(user))
	if team := team_of_user(user):
		teams.add(team)
	users = {user}
	if TEAM_LEAD in frappe.get_roles(user):
		teams.update(allowed_teams(user) or [])
		users.update(allowed_users(user) or [])
	for t in teams:
		users.update(team_members(t, include_left=True))
	return {"teams": sorted(teams) or [""], "users": sorted(users)}


def _touched_sql(sc: dict, lead_filter: str = "") -> str:
	"""The records the scope's teams have a meeting or a win with (`lead_filter` narrows them)."""
	return f"""select ml.`lead` from `tab{MEETING_LOG}` ml
		where ifnull(ml.`lead`, '') != '' {lead_filter.format(col="ml.`lead`")}
			and (ml.`team` in %(sc_teams)s or ml.`staff` in %(sc_users)s)
		union
		select pw.`partner` from `tab{PARTNER_WIN}` pw
		where ifnull(pw.`partner`, '') != '' {lead_filter.format(col="pw.`partner`")}
			and (pw.`team` in %(sc_teams)s or pw.`credited_to` in %(sc_users)s)
		union
		select oc.`name` from `tab{CONTACT}` oc
		where oc.`owner_team` in %(sc_teams)s {lead_filter.format(col="oc.`name`")}"""


def touched(sc: dict, leads=None) -> set[str]:
	"""Of `leads` (every record when None), those the scope's teams have touched."""
	values = {"sc_teams": sc["teams"], "sc_users": sc["users"]}
	lead_filter = ""
	if leads is not None:
		leads = [x for x in leads if x]
		if not leads:
			return set()
		lead_filter = "and {col} in %(leads)s"
		values["leads"] = leads
	return set(frappe.db.sql(_touched_sql(sc, lead_filter), values, pluck=True))  # noqa: S608


def visible(sc: dict | None, leads) -> set[str]:
	"""Of `leads`, the records whose company the scope may open (any linked record touched)."""
	leads = [x for x in dict.fromkeys(leads or []) if x]
	if sc is None:
		return set(leads)
	groups = company_groups.groups_of(leads)
	every = {m for g in groups.values() for m in g}
	hit = touched(sc, every)
	return {lead for lead in leads if hit.intersection(groups.get(lead, [lead]))}


def allowed_join(sc: dict) -> str:
	"""A join onto the search's `tabOutreach Contact` (as c) that keeps the records whose company
	(the group's main record, or the record itself) has a record the scope's teams touched. A
	derived table, worked out once per search: as an IN subquery the database re-ran it per row."""
	return f"""join (
		select distinct ifnull(t.`company_group`, t.`name`) as `company`
		from ({_touched_sql(sc)}) touched_by_team
		join `tab{CONTACT}` t on t.`name` = touched_by_team.`lead`
	) allowed on allowed.`company` = ifnull(c.`company_group`, c.`name`)"""


def check_can_open(lead: str):
	if not visible(scope(), [lead]):
		raise frappe.PermissionError(_("This company isn't one your team has worked with."))


# Search
# ------


def like(text: str) -> str:
	"""`text` with LIKE's wildcards taken literally."""
	return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _digits(text: str) -> str:
	return re.sub(r"\D", "", text or "")


def search_conditions(query: str) -> tuple[list[str], dict, list[str]]:
	"""(OR conditions, values, exact-match conditions) for a search text."""
	q = query.strip()
	low = q.lower()
	conditions, values, exact = [], {}, []
	key = organization_key(q)
	if key:
		words = key.split()
		conditions.append(" and ".join(f"`organization_key` like %(w{i})s" for i in range(len(words))))
		values.update({f"w{i}": f"%{like(w)}%" for i, w in enumerate(words)})
		values["key"] = key
		exact.append("`organization_key` = %(key)s")
	if " " not in q and len(q) >= 3:
		conditions.append("`email` like %(email)s")
		values["email"] = f"%{like(low)}%"
		values["email_exact"] = low
		exact.append("`email` = %(email_exact)s")
	digits = _digits(q)
	if len(digits) >= 6 and len(digits) >= 0.7 * len(re.sub(r"[\s+().-]", "", q)):
		tail = digits[-LAST_DIGITS:]
		conditions.append("`whatsapp` like %(phone)s")
		values["phone"] = f"%{tail}%"
		if len(tail) == LAST_DIGITS:
			values["phone_end"] = f"%{tail}"
			exact.append("`whatsapp` like %(phone_end)s")
	domain = low.split("@")[-1] if "@" in low else low
	if "." in domain and " " not in domain and not company_groups.is_free_domain(domain):
		conditions.append("`domain` like %(domain)s")
		values["domain"] = f"{like(domain)}%"
		values["domain_exact"] = domain
		exact.append("`domain` = %(domain_exact)s")
	return conditions, values, exact


@frappe.whitelist()
def search(query: str | None = None, limit: int = MAX_RESULTS) -> dict:
	"""Companies matching `query`, one per company (linked records together), best first."""
	only_for(COMPANY_ROLES)
	query = (query or "").strip()[:100]
	limit = min(max(cint(limit) or MAX_RESULTS, 1), MAX_RESULTS)
	if len(query) < MIN_QUERY:
		return {"query": query, "results": []}
	conditions, values, exact = search_conditions(query)
	from vertex_outreach.central.ids import find_by_vertex_id

	if by_id := find_by_vertex_id(query):
		# a company, meeting, win, event or check ID finds its company
		conditions.append("c.`name` = %(by_id)s")
		exact.insert(0, "c.`name` = %(by_id)s")
		values["by_id"] = by_id
	if not conditions:
		return {"query": query, "results": []}
	sc = scope()
	where = f"({' or '.join(f'({c})' for c in conditions)})"
	join = ""
	if sc is not None:
		join = allowed_join(sc)
		values.update({"sc_teams": sc["teams"], "sc_users": sc["users"]})
	rank = f"case when {' or '.join(exact)} then 0 else 1 end" if exact else "1"
	values["candidates"] = CANDIDATES
	# hidden as "Not a company": only Operations still find it (to bring it back)
	from vertex_outreach.central.owner import is_manager

	if not is_manager():
		where = f"{where} and ifnull(c.`not_a_company`, 0) = 0"
	def find(join: str) -> list[str]:
		rows = frappe.db.sql(
			f"""select c.`name`, c.`company_group`, {rank} as `rank` from `tab{CONTACT}` c
			{join}
			where {where}
			order by `rank`, char_length(ifnull(`organization_key`, '')), `organization_key`, `creation` desc
			limit %(candidates)s""",  # noqa: S608 - fixed column names only
			values,
			as_dict=True,
		)
		return list(dict.fromkeys(r.company_group or r.name for r in rows))

	mains = find(join)[:limit]
	info = summaries(mains)
	# F1: every other company that matches, as its safe status only (central/status.py), never its contacts
	others = [m for m in find("") if m not in info][:limit] if sc is not None else []
	from vertex_outreach.central import status

	results = group_similar([info[m] for m in mains if m in info])
	out = {"query": query, "results": results, "others": status.rows(others)}
	status.log_search(query, len(out["results"]) + len(out["others"]))
	return out


def group_similar(results: list[dict]) -> list[dict]:
	"""Likely duplicates (not linked yet) as one result: records sharing a normalised name, a company email
	domain or a WhatsApp number fold under the best match, as "+2 similar records" (live, 13 Dec)."""
	if len(results) < 2:
		return results
	ids = [r["id"] for r in results]
	keys = {r.name: r for r in frappe.get_all(CONTACT, filters={"name": ["in", ids]},
		fields=["name", "organization_key", "domain", "whatsapp"])}

	def marks(lead):
		k = keys.get(lead) or {}
		domain = (k.get("domain") or "").lower()
		return {("name", k.get("organization_key")), ("phone", k.get("whatsapp")),
			("domain", "" if company_groups.is_free_domain(domain) else domain)} - {
			("name", None), ("name", ""), ("phone", None), ("phone", ""), ("domain", "")}

	out, seen = [], {}
	for r in results:
		mine = marks(r["id"])
		head = next((seen[m] for m in mine if m in seen), None)
		if head is None:
			r = {**r, "similar": []}
			out.append(r)
			head = r
		else:
			head["similar"].append({"id": r["id"], "vertex_id": r.get("vertex_id") or "", "company": r.get("company")
				or "", "email": r.get("email") or ""})
		for m in mine:
			seen.setdefault(m, head)
	return out


# One line per company: name, main email, country, stage, owning team, last activity
# -------------------------------------------------------------------------------------


def _counts(win) -> bool:
	return (not win.removed_from_source and not win.duplicate_of
		and (win.review_status or "") not in NOT_COUNTED)


def _owning_team(meetings: list, counted: list, user_teams: dict) -> str:
	"""The team of the first held meeting, else of the counted SLA, else of the first meeting."""
	held = [m for m in meetings if m.status == DONE and not m.removed_from_source]
	for pool in (held, [w for w in counted if w.win_type == SLA_SIGNED],
		[m for m in meetings if not m.removed_from_source]):
		if pool:
			first = pool[0]
			return first.team or user_teams.get(first.get("staff") or first.get("credited_to")) or ""
	return ""


def _load(mains) -> tuple[dict, dict, dict, dict]:
	"""({main: its records}, {record: contact}, {main: meetings}, {main: wins}) in four queries."""
	groups = company_groups.groups_of(mains)
	every = sorted({m for g in groups.values() for m in g})
	contacts = {
		c.name: c
		for c in frappe.get_all(CONTACT, filters={"name": ["in", every or [""]]},
			fields=["name", "organization", "email", "whatsapp", "country", "whatsapp_country", "partner_stage", "lifecycle_stage", "whatsapp_group",
				"company_group", "claimed_on", "last_contacted_on", "domain", "creation", *COMPANY_FIELDS])
	}
	main_of = {m: main for main in mains for m in groups.get(main, [main])}
	meetings: dict[str, list] = {m: [] for m in mains}
	for r in frappe.get_all(MEETING_LOG, filters={"lead": ["in", every or [""]]},
		fields=["name", "lead", "meeting_date", "team", "staff", "contacted_by", "meeting_type", "status",
			"removed_from_source", "notes", "company", "creation", "vertex_id", "is_imported", "operations_meeting",
			"held_by_va", "booked_by", "meeting_time_uk", "slot_text", "time_slot", "original_outcome", "import_source",
			"meeting_number", "outcome_confirmed_by", "outcome_confirmed_on", "owner"],
		order_by="meeting_date asc, creation asc"):
		meetings[main_of[r.lead]].append(r)
	won: dict[str, list] = {m: [] for m in mains}
	for r in frappe.get_all(PARTNER_WIN, filters={"partner": ["in", every or [""]]},
		fields=["name", "partner", "company", "win_type", "win_date", "credited_to", "team", "review_status",
			"duplicate_of", "removed_from_source", "decided_by", "decided_on", "decision_reason", "cancelled_by",
			"cancelled_on", "cancel_reason", "claim_reason", "source", "creation", "vertex_id", "is_imported",
			"import_source", "note", "owner"],
		order_by="win_date asc, creation asc"):
		won[main_of[r.partner]].append(r)
	return {m: groups.get(m, [m]) for m in mains}, contacts, meetings, won


def _dates(meetings: list, won: list, records: list) -> list:
	out = [getdate(m.meeting_date) for m in meetings if not m.removed_from_source and m.status != "Cancelled"]
	out += [getdate(w.win_date) for w in won if not w.removed_from_source]
	out += [getdate(r.last_contacted_on) for r in records if r.last_contacted_on]
	out += [getdate(r.last_activity_date) for r in records if r.get("last_activity_date")]
	return out


def is_placeholder(name: str | None) -> bool:
	"""A name the imports stored for "no name": "(no name recorded)", "(no name or email - check)"."""
	name = (name or "").strip()
	return name.startswith("(") and name.endswith(")")


def best_name(organization=None, email=None, whatsapp=None, main_contact=None, vertex_id=None) -> tuple[str, bool]:
	"""(name to show, nameless): the company's name, else its email domain, its contact, its email or number,
	else "Company CMP-…" (E6). Nameless ones get an "Add company name" fix."""
	if (organization or "").strip() and not is_placeholder(organization):
		return organization.strip(), False
	from vertex_outreach.matcher import domain_of

	domain = domain_of(email) if email else None
	for value in (domain, main_contact, email, whatsapp):
		if (value or "").strip():
			return value.strip(), True
	return (_("Company {0}").format(vertex_id) if vertex_id else _("(no company name)")), True


def _summary(main: str, records: list, meetings: list, won: list, labels: dict, user_teams: dict) -> dict:
	counted = [w for w in won if _counts(w)]
	first = records[0]
	# the company's owner (Team, Operations, Unassigned); records from before owners: the old rule
	team = first.owner_team or ("" if first.owner_type in (OPERATIONS, UNASSIGNED) and first.vertex_id else
		_owning_team(meetings, counted, user_teams))
	dates = _dates(meetings, won, records)
	return {
		"id": main,
		"vertex_id": first.vertex_id or "",
		"company_status": first.company_status or "",
		**owner_info(first, labels),
		**dict(zip(("company", "nameless"), best_name(
			first.organization or next((r.organization for r in records if r.organization), ""),
			first.email or next((r.email for r in records if r.email), ""),
			first.whatsapp or next((r.whatsapp for r in records if r.whatsapp), ""), None, first.vertex_id))),
		"email": first.email or next((r.email for r in records if r.email), "") or "",
		"country": next((r.country or r.whatsapp_country for r in records if r.country or r.whatsapp_country), "") or "",
		# the one lifecycle (vertex_outreach/lifecycle.py), worked out by central/recompute.py
		"stage": first.lifecycle_stage or "New",
		"whatsapp_group": bool(first.get("whatsapp_group")),
		"team": team,
		"team_label": labels.get(team, team) if team else "",
		"last_activity": str(max(dates)) if dates else None,
		"records": len(records),
	}


def summaries(mains) -> dict[str, dict]:
	mains = [m for m in dict.fromkeys(mains or []) if m]
	if not mains:
		return {}
	groups, contacts, meetings, won = _load(mains)
	labels, user_teams = team_labels(), metrics.user_teams()
	out = {}
	for main in mains:
		records = [contacts[n] for n in groups[main] if n in contacts]
		if records:
			out[main] = _summary(main, records, meetings[main], won[main], labels, user_teams)
	# Take this company (central/take.py) where the viewer's team doesn't own it
	from vertex_outreach.central.take import _team_of_taker, can_take

	mine = _team_of_taker()
	for row in out.values():
		row["can_take"] = bool(mine) and can_take(row, team=mine)
	return out


# The company page
# ----------------


@frappe.whitelist()
def get_company(id: str | None = None) -> dict:  # noqa: A002 - the page's ?id=
	"""Everything for the company page: header, timeline (newest first), warnings, the records
	linked as this company and those possibly the same, and what the viewer may do."""
	only_for(COMPANY_ROLES)
	if not id or not frappe.db.exists(CONTACT, id):
		raise frappe.DoesNotExistError(_("This company isn't in the system."))
	check_can_open(id)
	from vertex_outreach.central import journey, take
	from vertex_outreach.operations import panel

	out = company_payload(id)
	# the same header and quick actions as the company panel
	head = frappe.db.get_value(CONTACT, out["id"], panel.HEAD_FIELDS, as_dict=True)
	out["quick"] = {
		"actions": panel.actions_for(head),
		"take": take.can_take(head),
		"journey": journey.journey(out["id"]),
		"owner": panel.owner_text(head),
		"sla_status": head.sla_status or "",
		"portal_status": head.portal_status or "",
		"sla_ref": head.sla_ref or "",
		"mcl_no": head.mcl_no or "",
		"for_log_meeting": {"email": head.email or "", "number": head.whatsapp or "", "company": out["company"],
			"country": head.country},
	}
	return out


def company_payload(id: str) -> dict:  # noqa: A002
	"""get_company's answer, after its permission checks (also read by the company panel)."""
	main = company_groups.main_of(id)
	groups, contacts, meetings_by, won_by = _load([main])
	records = [contacts[n] for n in groups[main] if n in contacts]
	meetings, won = meetings_by[main], won_by[main]
	labels, user_teams = team_labels(), metrics.user_teams()
	names = full_names({m.staff for m in meetings} | {w.credited_to for w in won}
		| {w.cancelled_by for w in won} | {w.decided_by for w in won} | {m.booked_by for m in meetings}
		| {m.owner for m in meetings} | {w.owner for w in won} | {m.outcome_confirmed_by for m in meetings})
	summary = _summary(main, records, meetings, won, labels, user_teams)
	manage = can_manage()
	likely = possibly_same(main)
	dates = _dates(meetings, won, records)
	counted = [w for w in won if _counts(w)]
	from vertex_outreach.central import actions, lists
	from vertex_outreach.central.constants import SIDE_STATUSES, STATUS_PATH
	from vertex_outreach.central.owner import is_manager

	head = records[0]
	checks = actions.company_items(groups[main])
	if frappe.db.get_value(CONTACT, main, "next_step"):
		checks = actions.without_covered(checks)  # beside a journey step, never a question it already asks
	return {
		"id": main,
		"asked": id,
		"vertex_id": summary["vertex_id"],
		"company_status": summary["company_status"],
		"status_path": list(STATUS_PATH),
		"side_statuses": list(SIDE_STATUSES),
		**{k: summary[k] for k in ("owner_type", "owner_team", "owner_label", "owner_basis", "owner_kind",
			"owner_line", "also_met_by")},
		"profile": profile(head, records),
		"contact_points": contact_points(records),
		# open items as plain questions with the buttons that answer them (central/actions.py)
		"checks": checks,
		"attention": [m for m in lists.needing_attention() if m.get("lead") in groups[main]],
		"teams": [{"team": t, "label": labels.get(t, t)} for t in labels],
		"company": summary["company"],
		"nameless": summary.get("nameless", False),
		"emails": [r.email for r in records if r.email],
		"whatsapps": [r.whatsapp for r in records if r.whatsapp],
		"country": summary["country"],
		"stage": summary["stage"],
		"journey": list(JOURNEY),
		"team": summary["team"],
		"team_label": summary["team_label"],
		"first_contact": str(min(dates)) if dates else None,
		"last_contact": str(max(dates)) if dates else None,
		"records": [
			{"id": r.name, "company": r.organization or "", "email": r.email or "", "whatsapp": r.whatsapp or "",
				"main": r.name == main}
			for r in records
		],
		"timeline": timeline(records, meetings, won, names, labels, user_teams, manage),
		"warnings": warnings(meetings, won, counted, summary, likely, labels, user_teams, names),
		"likely": likely,
		"can": {"manage": manage, "link": manage, "cancel": manage, "change_owner": is_manager(),
			"add_sla_ref": can_add_sla_ref(records[0]),
			"record_contact": True},
	}


def profile(head, records) -> dict:
	"""The company's own facts and where they came from."""
	names = full_names({head.owner})
	return {
		"alternative_names": [x for x in (head.alternative_names or "").splitlines() if x.strip()],
		"partner_type": head.partner_type or "",
		"excluded_country": bool(head.excluded_country),
		"main_contact": head.main_contact or "",
		"legacy_cc_no": head.legacy_cc_no or "",
		"whatsapp_group": head.whatsapp_group_note or "",
		"export_status": head.export_status or "",
		"sla": {"status": head.sla_status or "", "detail": head.sla_sub_status or "", "id": head.sla_record_id or "",
			"sent_by": head.sla_sent_by or "", "first_sent": str(head.sla_first_sent or "") or None,
			"last_sent": str(head.sla_last_sent or "") or None, "source": head.sla_source or "",
			"ref": head.sla_ref or "", "confirmation": head.sla_confirmation or ""},
		"portal": {"status": head.portal_status or "", "id": head.portal_record_id or "",
			"evidence": head.portal_evidence or "", "source": head.portal_source or ""},
		"provenance": {
			"imported": bool(head.is_imported),
			"sources": head.import_source or "",
			"name_source": head.name_source or "",
			"evidence": head.verification_status or "",
			"entered_by": names.get(head.owner, head.owner) if not head.is_imported else "",
			"entered_on": str(head.creation) if not head.is_imported else "",
			"previous_ids": [x for x in (head.previous_vertex_ids or "").splitlines() if x.strip()],
		},
		"pool": {"assigned_on": str(head.pool_assigned_on or "") or None,
			"returned_on": str(head.returned_to_pool_on or "") or None, "reason": head.pool_reason or ""},
		"ownership_check": head.ownership_check_reason if head.ownership_check else "",
		"team_sheet": {
			"source": head.team_sheet_source or "",
			"sla_ref": head.sla_ref or "",
			"sla_confirmation": head.sla_confirmation or "",
			"mcl_no": head.mcl_no or "",
			"also_met_by": [team_labels().get(t.strip(), t.strip()) for t in (head.also_met_by or "").split(",")
				if t.strip()],
			"meetings": head.sheet_meetings or 0,
			"no_shows": head.sheet_no_shows or 0,
			"first_meeting": str(head.sheet_first_meeting or "") or None,
			"last_meeting": str(head.sheet_last_meeting or "") or None,
			"last_meeting_type": head.sheet_last_meeting_type or "",
			"next_meeting": str(head.sheet_next_meeting or "") or None,
			"latest_note": head.latest_note or "",
		},
	}


def contact_points(records) -> list[dict]:
	"""Every email, phone and person kept on the company's records."""
	rows = frappe.get_all("Company Contact Point", filters={"parenttype": CONTACT,
		"parent": ["in", [r.name for r in records] or [""]]},
		fields=["contact_type", "value", "normalized", "is_primary", "vertex_id", "source"], order_by="idx asc")
	return [dict(r) for r in rows]


def check_row(c) -> dict:
	return {"name": c.name, "vertex_id": c.vertex_id or c.name, "kind": c.kind, "category": c.category or "",
		"severity": c.severity, "problem": c.problem, "evidence": c.evidence or "",
		"recommended": c.recommended_resolution or "", "for_whom": c.for_whom or "", "source": c.source or ""}


def possibly_same(main: str) -> list[dict]:
	"""Records that may be the same company, those the viewer may open only."""
	likely = company_groups.likely_duplicates(main)
	if not likely:
		return []
	allowed = visible(scope(), [x["id"] for x in likely])
	likely = [x for x in likely if x["id"] in allowed]
	info = summaries([x["id"] for x in likely])
	return [
		{**info[x["id"]], "reasons": [_(REASON_TEXT[k]) for k in x["reasons"]]}
		for x in likely
		if x["id"] in info
	]


def _person(names: dict, user: str | None, fallback: str | None = None) -> str:
	return names.get(user) or fallback or user or ""


def _taken_out_reasons(meetings: list) -> dict[str, str]:
	"""{meeting: why it was taken out of its report}, from the note kept on the meeting."""
	out_ = [m.name for m in meetings if m.removed_from_source]
	if not out_:
		return {}
	reasons = {}
	for c in frappe.get_all("Comment", filters={"reference_doctype": MEETING_LOG, "reference_name": ["in", out_],
		"comment_type": "Info"}, fields=["reference_name", "content"], order_by="creation asc"):
		reasons[c.reference_name] = frappe.utils.strip_html(c.content or "")
	return reasons


def _win_reason(w, status: str, names: dict) -> str:
	if status == wins.CANCELLED_LABEL:
		return _("Cancelled by {0}: {1}").format(_person(names, w.cancelled_by), w.cancel_reason or "")
	if status in (wins.REJECTED_LABEL, wins.REPLACED):
		who = _person(names, w.decided_by)
		return _("{0}: {1}").format(who, w.decision_reason) if w.decision_reason else who
	if status == wins.UNDER_REVIEW:
		return _("Claimed again: {0}").format(w.claim_reason) if w.claim_reason else _("Claimed again")
	if status == wins.REMOVED:
		return _("Unticked when the report was sent again")
	return ""


def timeline(records, meetings, won, names, labels, user_teams, manage: bool) -> list[dict]:
	"""One line per event, newest first. What didn't count stays, greyed (muted) with why."""
	events = []
	taken_out = _taken_out_reasons(meetings)
	label = lambda team, user: labels.get(team or user_teams.get(user), team or user_teams.get(user) or "")  # noqa: E731
	for m in meetings:
		status = _(STATUS_TEXT.get(m.status, m.status or ""))
		muted = bool(m.removed_from_source) or m.status == "Cancelled"
		team = label(m.team, m.staff)
		person = _person(names, m.staff, m.contacted_by)
		who = f"{team} ({person})" if team and person else team or person
		if m.operations_meeting:
			who = _("Operations")
		at = str(m.meeting_time_uk)[:5] if m.meeting_time_uk else (m.slot_text or m.time_slot or "")
		booked = _person(names, m.booked_by) if m.booked_by else _("Not recorded")
		events.append({
			"kind": "meeting",
			"id": m.vertex_id or m.name,
			"date": str(m.meeting_date),
			"sort": f"{m.meeting_date} {m.creation}",
			"text": " · ".join(x for x in (who, _(m.meeting_type) if m.meeting_type else "", status) if x),
			"facts": [x for x in (
				_("{0} UK").format(at) if at else "",
				_("Meeting {0}").format(m.meeting_number) if m.meeting_number else "",
				_("Booked by: {0}").format(booked),
				_("Held by: {0}").format(m.held_by_va) if m.held_by_va else "",
				_("Outcome in the export: {0}").format(m.original_outcome) if m.is_imported and m.original_outcome
					and m.original_outcome != STATUS_TEXT.get(m.status) else "",
				_("Outcome confirmed by {0}").format(_person(names, m.outcome_confirmed_by)) if m.outcome_confirmed_by
					else "",
			) if x],
			"provenance": _("From the export: {0}").format(m.import_source or "") if m.is_imported else
				_("Entered by {0} on {1}").format(_person(names, m.owner), getdate(m.creation).strftime("%d/%m/%Y")),
			"imported": bool(m.is_imported),
			"detail": (m.notes or "").strip(),
			"muted": muted,
			"reason": (taken_out.get(m.name) or _("Taken out of the report")) if m.removed_from_source else
				_("Cancelled") if m.status == "Cancelled" else "",
			"record": m.lead,
		})
	for w in won:
		status = wins.win_status(w)
		counted = _counts(w)
		team = label(w.team, w.credited_to)
		person = _person(names, w.credited_to)
		events.append({
			"kind": "win",
			"id": w.vertex_id or w.name,
			"imported": bool(w.is_imported),
			"provenance": _("From the export: {0}").format(w.import_source or "") if w.is_imported else
				_("Entered by {0} on {1}").format(_person(names, w.owner), getdate(w.creation).strftime("%d/%m/%Y")),
			"detail": (w.note or "") if w.is_imported else "",
			"date": str(w.win_date),
			"sort": f"{w.win_date} {w.creation}",
			"text": _("{0} · credited to {1}").format(_("SLA signed") if w.win_type == SLA_SIGNED else _("Portal given"),
				f"{person} ({team})" if team else person) if person else
				" · ".join(x for x in (_("SLA signed") if w.win_type == SLA_SIGNED else _("Portal given"), team) if x),
			"status": _(WIN_STATUS_TEXT.get(status, status)),
			"muted": not counted and status != wins.UNDER_REVIEW,
			"review": status == wins.UNDER_REVIEW,
			"reason": _win_reason(w, status, names),
			"win": w.name,
			"can_cancel": manage and counted,
			"record": w.partner,
		})
	events += corrections(records, meetings, won, names, labels)
	events += comments(records)
	events += company_events(records)
	events.sort(key=lambda e: e["sort"], reverse=True)
	for e in events:
		e.pop("sort", None)
	return events


def company_events(records) -> list[dict]:
	"""The company's own events: its history from the export, and what the system logged (owner
	changes, pool, outcome confirmations, contacts recorded) with who and why."""
	rows = frappe.get_all(EVENT, filters={"lead": ["in", [r.name for r in records] or [""]]},
		fields=["name", "event_date", "event_type", "channel", "direction", "team_text", "person_text",
			"meeting_vertex_id", "description", "outcome", "reason", "entered_by", "is_imported", "date_basis",
			"source", "creation"],
		order_by="event_date desc, creation desc", limit=500)
	people = full_names({r.entered_by for r in rows})
	out = []
	for r in rows:
		day = r.event_date or getdate(r.creation)
		facts = [x for x in (r.channel, r.direction, r.team_text, r.person_text, r.outcome) if x]
		out.append({
			"kind": "event" if r.is_imported else "log",
			"id": r.name,
			"date": str(day) if r.event_date or not r.is_imported else None,
			"sort": f"{day} {r.creation}",
			"text": " · ".join(x for x in (_(r.event_type), r.meeting_vertex_id) if x),
			"facts": facts,
			"detail": r.description or "",
			"reason": _("Why: {0}").format(r.reason) if r.reason else "",
			"provenance": (_("From the export: {0}").format(r.source or "") + (
				_(" (date: {0})").format(r.date_basis) if r.date_basis else "")) if r.is_imported else
				_("Entered by {0} on {1}").format(people.get(r.entered_by, r.entered_by or ""),
					getdate(r.creation).strftime("%d/%m/%Y")),
			"imported": bool(r.is_imported),
			"muted": False,
		})
	return out


def corrections(records, meetings, won, names, labels) -> list[dict]:
	"""Report corrections that touched this company: a team's report for a day the company was
	in, with the lines about the company, who corrected it, when and why."""
	pairs = {(m.team, str(m.meeting_date)) for m in meetings if m.team}
	pairs |= {(w.team, str(w.win_date)) for w in won if w.team}
	win_names = {w.name for w in won}
	if not pairs and not win_names:
		return []
	fields = ["name", "team", "report_date", "status", "partner_win", "requested_by", "request", "corrected_by",
		"corrected_on", "reason", "changes", "creation"]
	rows = []
	if pairs:
		rows += frappe.get_all(CORRECTION, filters={"report_date": ["in", sorted({d for _t, d in pairs})],
			"team": ["in", sorted({t for t, _d in pairs})]}, fields=fields)
	if win_names:
		rows += frappe.get_all(CORRECTION, filters={"partner_win": ["in", sorted(win_names)]}, fields=fields)
	companies = {(r.organization or "").lower() for r in records if r.organization}
	companies |= {(m.company or "").lower() for m in meetings if m.company}
	companies |= {(w.company or "").lower() for w in won if w.company}
	companies.discard("")
	people = full_names({r.corrected_by for r in rows} | {r.requested_by for r in rows})
	out, seen = [], set()
	for r in rows:
		if r.name in seen:
			continue
		ours = r.partner_win in win_names
		if not ours and (r.team, str(r.report_date)) not in pairs:
			continue
		text = r.changes if r.status == "Corrected" else r.request
		lines = [x for x in (text or "").splitlines() if any(c in x.lower() for c in companies)]
		if not lines and not ours:
			continue
		seen.add(r.name)
		corrected = r.status == "Corrected"
		when = r.corrected_on if corrected and r.corrected_on else r.creation
		out.append({
			"kind": "correction",
			"date": str(getdate(when)),
			"sort": f"{getdate(when)} {when}",
			"text": (_("Report of {0} for {1} corrected by {2}") if corrected else
				_("Correction asked for the report of {0} for {1} by {2}")).format(
				labels.get(r.team, r.team or ""), getdate(r.report_date).strftime("%d/%m/%Y"),
				_person(people, r.corrected_by if corrected else r.requested_by)),
			"detail": "\n".join(lines),
			"reason": (r.reason or "") if corrected else "",
			"muted": False,
			"correction": {"team": r.team, "date": str(r.report_date)} if r.team else None,
		})
	return out


def comments(records) -> list[dict]:
	"""Comments on the company's records, and the notes kept when records were linked."""
	rows = frappe.get_all("Comment", filters={"reference_doctype": CONTACT,
		"reference_name": ["in", [r.name for r in records] or [""]], "comment_type": ["in", ["Comment", "Info"]]},
		fields=["name", "comment_type", "content", "comment_email", "owner", "creation", "reference_name"],
		order_by="creation desc", limit=200)
	people = full_names({r.owner for r in rows})
	return [
		{
			"kind": "comment" if r.comment_type == "Comment" else "note",
			"date": str(getdate(r.creation)),
			"sort": f"{getdate(r.creation)} {r.creation}",
			"text": (_("Comment by {0}").format(_person(people, r.owner)) if r.comment_type == "Comment"
				else frappe.utils.strip_html(r.content or "")),
			"detail": frappe.utils.strip_html(r.content or "") if r.comment_type == "Comment" else "",
			"muted": False,
			"record": r.reference_name,
		}
		for r in rows
	]


# Warnings
# --------


def working_days_between(start, end) -> int:
	"""Working days after `start`, up to and including `end`."""
	start, end = getdate(start), getdate(end)
	return sum(1 for i in range(1, (end - start).days + 1) if metrics.is_working_day(start + timedelta(days=i)))


def warnings(meetings, won, counted, summary, likely, labels, user_teams, names) -> list[dict]:
	"""Only what is true now, each with a short plain-English text."""
	out = []
	today = goals.london_today()
	sla = next((w for w in counted if w.win_type == SLA_SIGNED), None)
	portal = next((w for w in counted if w.win_type == PORTAL_GIVEN), None)
	if sla and not portal and (days := working_days_between(sla.win_date, today)) >= PORTAL_WAIT_DAYS:
		out.append({"kind": "no_portal", "text": _("SLA signed on {0}, no portal access after {1} working days.").format(
			getdate(sla.win_date).strftime("%d/%m/%Y"), days)})

	streak = 0
	for m in sorted((m for m in meetings if not m.removed_from_source and m.status in (DONE, "No-show")),
		key=lambda m: (m.meeting_date, m.creation), reverse=True):
		if m.status != "No-show":
			break
		streak += 1
	if streak >= NO_SHOWS_IN_A_ROW:
		out.append({"kind": "no_shows", "text": _("{0} no-shows in a row.").format(streak)})

	if not sla and summary.get("last_activity"):
		quiet = (today - getdate(summary["last_activity"])).days
		if quiet >= QUIET_DAYS:
			out.append({"kind": "quiet", "text": _("No contact for {0} days and not signed yet.").format(quiet)})

	teams = []
	for m in meetings:
		team = m.team or user_teams.get(m.staff)
		if m.status == DONE and not m.removed_from_source and team and team not in teams:
			teams.append(team)
	if len(teams) > 1:
		out.append({"kind": "teams", "text": _("Met by more than one team: {0}.").format(
			", ".join(labels.get(t, t) for t in teams)), "teams": teams})

	for win_type, ws in company_groups.counted_twice({w.partner for w in counted}).items():
		what = _("SLAs") if win_type == SLA_SIGNED else _("portal wins")
		out.append({"kind": "counted_twice", "text": _(
			"{0} counted {1} for this company: {2}. They were counted before the records were linked; cancel one if "
			"it is the same signing.").format(len(ws), what, "; ".join(
				f"{getdate(w.win_date).strftime('%d/%m/%Y')} ({_person(names, w.credited_to)})" for w in ws)),
			"wins": [w.name for w in ws]})

	if likely:
		out.append({"kind": "likely", "text": (_("1 other record may be the same company.") if len(likely) == 1 else
			_("{0} other records may be the same company.").format(len(likely)))})
	return out


# Linking records as the same company (managers)
# -----------------------------------------------


def _link_conflicts(target: str, moving: list[str]) -> list[dict]:
	"""Win types the linked company would have counted more than once (from before the link)."""
	group = [*company_groups.members(target), *moving]
	names = None
	out = []
	for win_type, ws in company_groups.counted_twice(group).items():
		names = names or full_names({w.credited_to for w in ws})
		out.append({
			"what": _("SLA signed") if win_type == SLA_SIGNED else _("Portal given"),
			"wins": [{"id": w.name, "company": w.company or "", "date": str(w.win_date),
				"by": names.get(w.credited_to, w.credited_to)} for w in ws],
		})
	return out


def merged(target: str, linked: list[str]):
	"""After a merge (P4): the merged records stay, as aliases of the surviving company, so their IDs and
	links keep working; their meetings, wins and events now count for it. A Company Event says what was
	merged and by whom, and the company is worked out again."""
	from vertex_outreach.central.owner import log_event
	from vertex_outreach.central.recompute import recompute_company

	if not linked:
		return
	for name in linked:
		frappe.db.set_value(CONTACT, name, "lifecycle_stage", "Merged", update_modified=False)
	names = frappe.get_all(CONTACT, filters={"name": ["in", linked]}, fields=["name", "organization", "vertex_id"])
	log_event(target, "Merged", _("Merged into this company: {0}").format(
		", ".join(f"{n.organization or n.name} ({n.vertex_id or n.name})" for n in names)))
	recompute_company(target)
	metrics.clear_cache()
	from vertex_outreach.central.health import clear_duplicates

	clear_duplicates()


@frappe.whitelist(methods=["POST"])
def link_records(id: str, others=None, confirm: int | str = 0) -> dict:  # noqa: A002
	"""Link `others` to company `id` (managers). When the linked company would have more than one
	counted SLA (or portal win), nothing is linked until the manager confirms: the totals don't
	change either way, the extra win is reported for them to cancel if it is the same signing."""
	only_for(REVIEW_ROLES)
	others = frappe.parse_json(others) if isinstance(others, str) else (others or [])
	others = [o for o in others if o and frappe.db.exists(CONTACT, o)]
	if not frappe.db.exists(CONTACT, id) or not others:
		frappe.throw(_("Choose the records to link."), title=_("Nothing to link"))
	target, moving = company_groups.planned_group(id, others)
	if not moving:
		return {"linked": [], "message": _("These records are already linked as one company.")}
	conflicts = _link_conflicts(target, moving)
	if conflicts and not cint(confirm):
		return {"needs_confirm": True, "conflicts": conflicts}
	linked = company_groups.link(target, moving)
	merged(target, linked)
	return {
		"linked": linked,
		"id": target,
		"conflicts": conflicts,
		"message": (_("Linked 1 record as the same company.") if len(linked) == 1 else
			_("Linked {0} records as the same company.").format(len(linked))),
	}


@frappe.whitelist(methods=["POST"])
def unlink_record(id: str) -> dict:  # noqa: A002
	"""Put one record back on its own (managers). Nothing else changes."""
	only_for(REVIEW_ROLES)
	if not frappe.db.exists(CONTACT, id):
		raise frappe.DoesNotExistError
	main = company_groups.unlink(id)
	if main is None:
		return {"message": _("This record isn't linked to another one.")}
	from vertex_outreach.central.owner import log_event
	from vertex_outreach.central.recompute import recompute_many

	frappe.db.set_value(CONTACT, id, "lifecycle_stage", None, update_modified=False)  # worked out again below
	log_event(main, "Unmerged", _("{0} is a company on its own again").format(
		frappe.db.get_value(CONTACT, id, "organization") or id))
	recompute_many([main, id])
	metrics.clear_cache()
	from vertex_outreach.central.health import clear_duplicates

	clear_duplicates()
	return {"id": main, "message": _("Unlinked. It is a company on its own again.")}


# SLA ref: information only
# -------------------------


def can_add_sla_ref(head) -> bool:
	"""The owning team and the managers may record a missing SLA ref."""
	from vertex_outreach.central.constants import OWNER_TEAM
	from vertex_outreach.central.owner import is_manager

	if head.get("sla_ref"):
		return False
	if is_manager():
		return True
	return head.get("owner_type") == OWNER_TEAM and bool(head.get("owner_team")) and team_of_user(
		frappe.session.user) == head.get("owner_team")


@frappe.whitelist(methods=["POST"])
def add_sla_ref(id: str, ref: str) -> dict:  # noqa: A002 - the page's ?id=
	"""Record the SLA ref of a company whose SLA the team confirmed without one. Information only:
	a missing ref never blocks anything and is on no checking list."""
	from vertex_outreach.central.owner import log_event

	only_for(COMPANY_ROLES)
	main = company_groups.main_of(id) or id
	head = frappe.db.get_value(CONTACT, main, ["name", "organization", "sla_ref", "owner_type", "owner_team"],
		as_dict=True)
	if not head:
		raise frappe.DoesNotExistError(_("This company isn't in the system."))
	if head.sla_ref:
		frappe.throw(_("This company has an SLA ref already: {0}.").format(head.sla_ref), title=_("SLA ref recorded"))
	if not can_add_sla_ref(head):
		raise frappe.PermissionError(_("Only the owning team or a manager can add the SLA ref."))
	ref = re.sub(r"\s+", " ", (ref or "")).strip().upper()
	if not ref:
		frappe.throw(_("Enter the SLA ref."), title=_("SLA ref needed"))
	if len(ref) > 60:
		frappe.throw(_("An SLA ref is at most 60 characters."), title=_("SLA ref too long"))
	group = company_groups.members(main) or [main]
	other = frappe.db.get_value(CONTACT, {"sla_ref": ref, "name": ["not in", group]}, ["organization", "vertex_id"],
		as_dict=True)
	if other:
		frappe.throw(_("This SLA ref is already on {0} ({1}). If they are the same company, link them first.").format(
			other.organization, other.vertex_id or "?"), title=_("SLA ref on another company"))
	frappe.db.set_value(CONTACT, main, "sla_ref", ref)
	log_event(main, "SLA ref added", _("SLA ref: {0}").format(ref), source=_("Added by {0}").format(
		full_names({frappe.session.user}).get(frappe.session.user, frappe.session.user)))
	return {"message": _("SLA ref saved."), "sla_ref": ref}

