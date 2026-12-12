# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Data health and follow-up health for the Ops Dashboard (workstream H).

Data health: the share of companies with nothing to fix, and the short list of what to fix, each opening
the exact companies behind it: likely duplicates (biggest groups first, each with the Merge tool), companies
with no name, with no way to contact them, with no owner, and numbers that don't match (the numbers check
and Reports vs system). Nothing here changes a record; merging stays a person's decision (P4).

Follow-up health: per team, the companies Due today, Overdue, Waiting on partner and Cold (the To do groups
recompute keeps) and the journey steps done today."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint

from vertex_outreach import lifecycle as L
from vertex_outreach.central.constants import CONTACT

PAGE = 50
MAX_GROUPS = 1000
# a company counts once, by its main record; hidden and merged ones are not companies to fix
MAINS = ("ifnull(`company_group`, '') in ('', `name`) and ifnull(`not_a_company`, 0) = 0 "
	"and ifnull(`lifecycle_stage`, '') != 'Merged'")
# worked companies only: a lead still New in the pool has no owner and often no name, as it should
WORKED = "ifnull(`lifecycle_stage`, 'New') not in ('New', '')"
# "(no name recorded)", "(no name or email - check)": placeholders the imports stored as the name
NAMELESS = f"(trim(ifnull(`organization`, '')) = '' or trim(`organization`) like '(%%)') and {WORKED}"
NO_CONTACT = ("ifnull(`email`, '') = '' and ifnull(`whatsapp`, '') = '' and not exists (select 1 from "
	"`tabCompany Contact Point` p where p.`parent` = c.`name` and ifnull(p.`value`, '') != '')")
NO_OWNER = ("(ifnull(`owner_type`, '') not in ('Team', 'Operations') or (`owner_type` = 'Team' and "
	f"ifnull(`owner_team`, '') = '')) and {WORKED}")
KINDS = {"nameless": NAMELESS, "no_contact": NO_CONTACT, "no_owner": NO_OWNER}
LABELS = {
	"duplicates": ("Likely duplicates", "Companies that share an email, number, website or name. Merge or leave them."),
	"nameless": ("No company name", "Companies being worked, shown by their domain or contact. Add the name."),
	"no_contact": ("No way to contact them", "No email or WhatsApp number on the company."),
	"no_owner": ("No owner", "Companies being worked that no team or Operations owns. Give them an owner."),
	"numbers": ("Numbers that don't match", "The numbers check and Reports vs system."),
}
STEP_EVENTS = ("Follow-up email sent", "WhatsApp group created", "SLA sent", "SLA signed marked", "Portal given marked",
	"Meeting held")
TODO_GROUPS = (L.DUE_TODAY, L.OVERDUE, L.WAITING, L.COLD)


def _count(where: str) -> int:
	return frappe.db.sql(f"select count(*) from `tab{CONTACT}` c where {MAINS} and {where}")[0][0]  # noqa: S608


DUP_KEY, DUP_SECONDS = "vo_health_duplicates", 300


def clear_duplicates(*args, **kwargs):
	"""After a merge or link (operations/company.merged)."""
	frappe.cache.delete_value(DUP_KEY)


def _duplicates() -> dict:
	"""The likely-duplicate groups, biggest first. Kept 5 minutes (they change only when companies are added or
	merged, and a merge clears them): reading every company takes about half a second."""
	if not frappe.flags.in_test:
		hit = frappe.cache.get_value(DUP_KEY, expires=True)
		if hit is not None:
			return hit
	out = _find_duplicates()
	if not frappe.flags.in_test:
		frappe.cache.set_value(DUP_KEY, out, expires_in_sec=DUP_SECONDS)
	return out


def _find_duplicates() -> dict:
	from vertex_outreach.central import identity

	r = identity.likely_duplicates(limit=MAX_GROUPS)
	groups = sorted(r["groups"], key=lambda g: (-len(g["companies"]), identity.KINDS.index(g["by"]), str(g["value"])))
	return {"groups": groups, "companies": r["companies"], "total_groups": r["total_groups"]}


def summary() -> dict:
	"""{"percent", "total", "items": [{key, label, hint, count, unit}]} (cached 30 s like every heavy total)."""
	from vertex_outreach.operations import metrics

	def compute():
		# one pass: every main company with a flag per problem
		rows = frappe.db.sql(f"""select c.`name`, {', '.join(f'({w}) as `{k}`' for k, w in KINDS.items())}
			from `tab{CONTACT}` c where {MAINS}""", as_dict=True)  # noqa: S608 - fixed SQL
		total = len(rows)
		counts = {k: sum(1 for r in rows if r[k]) for k in KINDS}
		dup = _duplicates()
		dup_ids = {c["id"] for g in dup["groups"] for c in g["companies"]}
		flagged = sum(1 for r in rows if r.name in dup_ids or any(r[k] for k in KINDS))
		items = [{"key": "duplicates", "count": dup["total_groups"], "unit": "groups", "companies": dup["companies"]}]
		items += [{"key": k, "count": counts[k], "unit": "companies"} for k in KINDS]
		items.append({"key": "numbers", "count": _numbers_off(), "unit": "differences"})
		for i in items:
			i["label"], i["hint"] = (_(x) for x in LABELS[i["key"]])
		return {"percent": round(100 * (total - flagged) / total) if total else 100, "total": total,
			"healthy": total - flagged, "items": items}

	return metrics.cached(f"{metrics.CACHE_PREFIX}health", compute) if not frappe.flags.in_test else compute()


def _numbers_off() -> int:
	from vertex_outreach.central import numbers
	from vertex_outreach.operations import metrics

	off = (numbers.last() or {}).get("differences") or 0
	return cint(off) + metrics.reports_vs_system()["differences"]


@frappe.whitelist()
def get_data_health() -> dict:
	from vertex_outreach.central.owner import only_managers

	only_managers()
	return summary()


@frappe.whitelist()
def health_list(kind: str, start: int = 0, limit: int = PAGE) -> dict:
	"""The companies behind one Data health line, PAGE at a time: [{id, company, owner, stage}]."""
	from vertex_outreach.central.owner import only_managers

	only_managers()
	start, limit = max(cint(start), 0), min(max(cint(limit) or PAGE, 1), PAGE)
	if kind == "duplicates":
		dup = _duplicates()
		return {"kind": kind, "groups": dup["groups"][start:start + limit], "total": dup["total_groups"],
			"more": start + limit < dup["total_groups"]}
	if kind not in KINDS:
		frappe.throw(_("Unknown list."))
	return _company_rows(KINDS[kind], {}, start, limit) | {"kind": kind}


def _company_rows(where: str, values: dict, start: int, limit: int) -> dict:
	from vertex_outreach.operations.company import best_name
	from vertex_outreach.operations.panel import owner_text

	total = frappe.db.sql(f"select count(*) from `tab{CONTACT}` c where {MAINS} and {where}", values)[0][0]  # noqa: S608
	rows = frappe.db.sql(f"""select c.`name`, c.`vertex_id`, c.`organization`, c.`email`, c.`whatsapp`, c.`owner_type`,
		c.`owner_team`, c.`lifecycle_stage`, c.`next_step`, c.`next_step_due` from `tab{CONTACT}` c
		where {MAINS} and {where} order by c.`next_step_due` is null, c.`next_step_due`, c.`organization_key`, c.`name`
		limit %(limit)s offset %(start)s""", {**values, "limit": limit, "start": start}, as_dict=True)  # noqa: S608
	out = [{"id": r.name, "company": best_name(r.organization, r.email, r.whatsapp, None, r.vertex_id)[0],
		"vertex_id": r.vertex_id or "", "owner": owner_text(r), "stage": r.lifecycle_stage or L.NEW,
		"next_step": r.next_step or "", "due": str(r.next_step_due) if r.next_step_due else None} for r in rows]
	return {"rows": out, "total": total, "more": start + limit < total}


# Follow-up health per team
# -------------------------


def followup_by_team(day=None) -> dict[str, dict]:
	"""{team: {"due_today", "overdue", "waiting", "cold", "steps_today"}} in two grouped queries."""
	from vertex_outreach.central.recompute import today

	day = day or today()
	keys = dict(zip(TODO_GROUPS, ("due_today", "overdue", "waiting", "cold"), strict=True))
	out: dict[str, dict] = {}
	for team, group, n in frappe.db.sql(f"""select `owner_team`, `todo_group`, count(*) from `tab{CONTACT}` c
		where {MAINS} and `owner_type` = 'Team' and ifnull(`owner_team`, '') != '' and `todo_group` in %(groups)s
		group by `owner_team`, `todo_group`""", {"groups": list(TODO_GROUPS)}):  # noqa: S608
		out.setdefault(team, dict.fromkeys(("due_today", "overdue", "waiting", "cold", "steps_today"), 0))[keys[group]] = n
	for team, n in frappe.db.sql("""select `team`, count(*) from `tabCompany Event` where `event_date` = %(day)s
		and `event_type` in %(types)s and ifnull(`team`, '') != '' group by `team`""",
		{"day": day, "types": list(STEP_EVENTS)}):
		out.setdefault(team, dict.fromkeys(("due_today", "overdue", "waiting", "cold", "steps_today"), 0))["steps_today"] = n
	return out


FOLLOWUP_KINDS = {"due_today": L.DUE_TODAY, "overdue": L.OVERDUE, "waiting": L.WAITING, "cold": L.COLD}


def _team_in_view(team: str | None) -> str | None:
	"""Operations: the team asked for (None: every team). Anyone else (a team lead opening the Ops Dashboard):
	their own team only."""
	from vertex_outreach.central.owner import is_manager
	from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

	if is_manager():
		return team or None
	own = team_of_user(frappe.session.user)
	if not own or (team and team != own):
		frappe.throw(_("You can only see your own team's companies here."), frappe.PermissionError)
	return own


@frappe.whitelist()
def followup_list(team: str, kind: str, start: int = 0, limit: int = PAGE) -> dict:
	"""The companies behind one follow-up number on a team card, or the steps done today."""
	team = _team_in_view(team)
	start, limit = max(cint(start), 0), min(max(cint(limit) or PAGE, 1), PAGE)
	if kind == "steps_today":
		return _steps_today(team, start, limit)
	if kind not in FOLLOWUP_KINDS:
		frappe.throw(_("Unknown list."))
	return _company_rows("`owner_type` = 'Team' and `owner_team` = %(team)s and `todo_group` = %(group)s",
		{"team": team, "group": FOLLOWUP_KINDS[kind]}, start, limit) | {"kind": kind}


def _steps_today(team: str, start: int, limit: int) -> dict:
	from vertex_outreach.central.recompute import today

	filters = {"event_date": today(), "event_type": ["in", list(STEP_EVENTS)], "team": team}
	total = frappe.db.count("Company Event", filters)
	events = frappe.get_all("Company Event", filters=filters, fields=["lead", "event_type", "entered_by", "creation"],
		order_by="creation desc", start=start, page_length=limit)
	names = dict(frappe.get_all(CONTACT, filters={"name": ["in", [e.lead for e in events] or [""]]},
		fields=["name", "organization"], as_list=True))
	rows = [{"id": e.lead, "company": names.get(e.lead) or e.lead, "step": _(e.event_type),
		"by": frappe.utils.get_fullname(e.entered_by) if e.entered_by else ""} for e in events]
	return {"kind": "steps_today", "rows": rows, "total": total, "more": start + limit < total}


@frappe.whitelist()
def signed_no_portal_list(team: str | None = None, start: int = 0, limit: int = PAGE) -> dict:
	"""The Ops Dashboard's "signed but no portal access yet" (dashboard.signed_without_portal), as companies."""
	team = _team_in_view(team)
	start, limit = max(cint(start), 0), min(max(cint(limit) or PAGE, 1), PAGE)
	where = "`lifecycle_stage` = 'SLA signed' and `owner_type` in ('Team', 'Operations')"
	values = {}
	if team:
		where += " and `owner_type` = 'Team' and `owner_team` = %(team)s"
		values["team"] = team
	return _company_rows(where, values, start, limit) | {"kind": "signed_no_portal"}
