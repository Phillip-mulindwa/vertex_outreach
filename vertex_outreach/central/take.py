# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Take this company (workstream B): teams claim companies themselves; Operations don't assign.

A team user (Team Lead or Daily Reporter) can take any company their team doesn't own: one held by
Operations, Unassigned, or another team's. One quick question says why (Mercy gave it / We already met
them / They contacted us / Other + a note). There is no approval step:

- the owner fields move to the team at once (central/owner.set_owner, which keeps the ownership history
  and writes the Company Event),
- the company's open Needs Checking items move to the team,
- the company is worked out again (central/recompute.py), which clears both owners' cached numbers,
- if another team had activity with it in the last 30 days, the person is warned by name first
  ("Cornelius's team met them on 3 Dec — take anyway?"), and taking it anyway raises an Ownership item
  for Operations, who can give it back or move it from the Ops Dashboard's "Recently taken".

Wins already recorded stay credited to whoever owned the company when they were won (P5)."""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime

from vertex_outreach import company_groups
from vertex_outreach import lifecycle as L
from vertex_outreach.central.constants import CHECK, CHECK_OPEN, CONTACT, OPERATIONS, OWNER_TEAM, UNASSIGNED

BASIS_TAKEN = "Taken"
RECENT_DAYS = 30
REASONS = ("Mercy gave it", "We already met them", "They contacted us", "Other")
OWNER_CHANGE = "Company Owner Change"


def _team_of_taker(user: str | None = None) -> str | None:
	"""The team a person takes for: their Staff Profile team, else the one team they pair."""
	from vertex_outreach.operations.scope import is_team_user, record_teams
	from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

	user = user or frappe.session.user
	if not is_team_user(user):
		return None
	team = team_of_user(user)
	if team:
		return team
	teams = record_teams(user)
	return teams[0] if len(teams) == 1 else None


def can_take(head, user: str | None = None, team: str | None = None) -> bool:
	"""A team user whose team doesn't own the company (a merged record is taken through its company).
	`team`: the taker's team when the caller already knows it."""
	team = team or _team_of_taker(user)
	return bool(team) and not (head.get("owner_type") == OWNER_TEAM and head.get("owner_team") == team)


def mark_takeable(rows: list[dict], key: str = "lead"):
	"""Set row["can_take"] on rows naming a company (Check Leads), in one query."""
	team = _team_of_taker()
	leads = [r[key] for r in rows if r.get(key)]
	if not team or not leads:
		for r in rows:
			r["can_take"] = False
		return
	groups = dict(frappe.get_all(CONTACT, filters={"name": ["in", leads]}, fields=["name", "company_group"],
		as_list=True))
	mains = {n: (g or n) for n, g in groups.items()}
	owners = {r.name: r for r in frappe.get_all(CONTACT, filters={"name": ["in", list(set(mains.values()))]},
		fields=["name", "owner_type", "owner_team"])}
	for r in rows:
		head = owners.get(mains.get(r.get(key)))
		r["can_take"] = bool(head) and can_take(head, team=team)


def recent_activity(main: str, team: str, days: int = RECENT_DAYS) -> list[dict]:
	"""Other teams' meetings and Company Events with the company in the last `days` days, newest first:
	[{"team", "label", "what", "date"}]."""
	from vertex_outreach.operations.setup import team_labels

	from vertex_outreach.central.recompute import today

	since = today() - timedelta(days=days)  # the one business day (P10)
	records = company_groups.members(main) or [main]
	labels = team_labels()
	found = []
	for m in frappe.get_all("Meeting Log", filters={"lead": ["in", records], "meeting_date": [">=", since],
		"removed_from_source": 0, "team": ["not in", [team, ""]]}, fields=["team", "meeting_date", "status"]):
		what = _("met them") if m.status == "Done" else _("booked a meeting with them")
		found.append({"team": m.team, "date": getdate(m.meeting_date), "what": what})
	for e in frappe.get_all("Company Event", filters={"lead": ["in", records], "event_date": [">=", since],
		"team": ["not in", [team, ""]]}, fields=["team", "event_date", "event_type"]):
		found.append({"team": e.team, "date": getdate(e.event_date), "what": _("recorded \"{0}\"").format(_(e.event_type))})
	head = frappe.db.get_value(CONTACT, main, ["owner_type", "owner_team", "owner_since"], as_dict=True)
	if head.owner_type == OWNER_TEAM and head.owner_team and head.owner_team != team and head.owner_since \
		and getdate(head.owner_since) >= since:
		found.append({"team": head.owner_team, "date": getdate(head.owner_since), "what": _("took it on"),
			"owning": True})
	found = [x for x in found if x["team"]]
	# per team, what they did with the company says more than when they came to own it
	found.sort(key=lambda x: (bool(x.get("owning")), -x["date"].toordinal()))
	for x in found:
		x["label"] = labels.get(x["team"], x["team"])
	return found


def warning_text(found: list[dict]) -> str:
	""""Cornelius's team met them on 3 Dec — take anyway?" (the latest activity of each other team)."""
	from vertex_outreach.central.recompute import today

	seen, parts = set(), []
	for x in found:
		if x["team"] in seen:
			continue
		seen.add(x["team"])
		when = L.day_words(x["date"], today())
		when = _(when) if when in ("today", "yesterday") else _("on {0}").format(when)
		parts.append(_("{0} {1} {2}").format(x["label"], x["what"], when))
	return _("{0} — take anyway?").format("; ".join(parts)) if parts else ""


@frappe.whitelist()
def take_preview(lead: str) -> dict:
	"""What Take would do: {"can_take", "team", "team_label", "owner_text", "warning", "reasons"}."""
	main = company_groups.main_of(lead) or lead
	if not frappe.db.exists(CONTACT, main):
		raise frappe.DoesNotExistError(_("This company isn't in the system."))
	head = frappe.db.get_value(CONTACT, main, ["name", "organization", "owner_type", "owner_team"], as_dict=True)
	team = _team_of_taker()
	from vertex_outreach.operations.panel import owner_text
	from vertex_outreach.operations.setup import display_team

	out = {"id": main, "company": head.organization or main, "can_take": can_take(head), "team": team,
		"team_label": display_team(team) if team else "", "owner_text": owner_text(head),
		"reasons": [{"value": r, "label": _(r)} for r in REASONS], "warning": ""}
	if out["can_take"]:
		out["warning"] = warning_text(recent_activity(main, team))
	elif not team:
		out["message"] = _("Only a team's lead or reporter can take a company. Ask Operations to move it.")
	else:
		out["message"] = _("Your team already owns this company.")
	return out


@frappe.whitelist(methods=["POST"])
def take_company(lead: str, reason: str, note: str | None = None, confirm: int | str = 0) -> dict:
	"""Take the company for the caller's team now. Returns {"needs_confirm", "warning"} first when another
	team had activity in the last 30 days, else {"taken": True, "message", ...}."""
	from vertex_outreach.central.owner import set_owner
	from vertex_outreach.central.recompute import recompute_company
	from vertex_outreach.operations.setup import display_team

	reason = (reason or "").strip()
	note = (note or "").strip()
	if reason not in REASONS:
		frappe.throw(_("Pick why you are taking it."), title=_("Why?"))
	if reason == "Other" and not note:
		frappe.throw(_("Say in a few words why you are taking it."), title=_("Why?"))
	main = company_groups.main_of(lead) or lead
	head = frappe.db.get_value(CONTACT, main, ["name", "organization", "owner_type", "owner_team", "not_a_company"],
		as_dict=True)
	if not head:
		raise frappe.DoesNotExistError(_("This company isn't in the system."))
	team = _team_of_taker()
	if not team:
		frappe.throw(_("Only a team's lead or reporter can take a company. Ask Operations to move it."),
			frappe.PermissionError)
	if not can_take(head):
		return {"taken": False, "message": _("Your team already owns this company.")}
	if head.not_a_company:
		frappe.throw(_("This was marked as not a company. Ask Operations to bring it back first."))
	found = recent_activity(main, team)
	warning = warning_text(found)
	if warning and not cint(confirm):
		return {"needs_confirm": True, "warning": warning}

	label = display_team(team)
	who = frappe.utils.get_fullname(frappe.session.user)
	why = _(reason) + (f": {note}" if note else "")
	before_team = head.owner_team if head.owner_type == OWNER_TEAM else None
	set_owner(main, OWNER_TEAM, team, BASIS_TAKEN, _("taken by {0} ({1}): {2}").format(who, label, why),
		event="Taken", reason=why, warned=warning or None)
	moved = move_open_items(main, team)
	if warning:
		raise_ownership_item(main, head, team, label, warning, why)
	recompute_company(main)
	if before_team:
		from vertex_outreach.operations import metrics

		metrics.clear_cache()
	return {"taken": True, "id": main, "team": team, "items_moved": moved,
		"message": _("{0} is now {1}'s.").format(head.organization or main, label)}


def move_open_items(main: str, team: str) -> int:
	"""The company's open Needs Checking items go with it (Ownership items stay with Operations)."""
	from vertex_outreach.central import actions as A

	records = company_groups.members(main) or [main]
	moved = 0
	for r in frappe.get_all(CHECK, filters={"lead": ["in", records], "status": CHECK_OPEN},
		fields=["name", "kind", "category", "problem", "owner_team", "owner_type"]):
		if A.item_type(r) == A.OWNERSHIP or (r.owner_type == OWNER_TEAM and r.owner_team == team):
			continue
		frappe.db.set_value(CHECK, r.name, {"owner_type": OWNER_TEAM, "owner_team": team}, update_modified=False)
		moved += 1
	return moved


def raise_ownership_item(main: str, head, team: str, label: str, warning: str, why: str):
	"""An Ownership item for Operations: taken while another team was active."""
	from vertex_outreach.central.ids import next_ids

	frappe.get_doc({
		"doctype": CHECK, "vertex_id": next_ids("OWN-")[0], "lead": main,
		"company": head.organization, "kind": "Ownership", "category": "Taken while another team was active",
		"severity": "Medium", "owner_type": OPERATIONS, "status": CHECK_OPEN,
		"problem": _("{0} took it ({1}). {2}").format(label, why, warning.replace(_(" — take anyway?"), "")),
		"recommended_resolution": _("Keep it with {0}, or give it back from Recently taken.").format(label),
	}).insert(ignore_permissions=True)


# Recently taken (Ops Dashboard, B5)
# ----------------------------------


@frappe.whitelist()
def recently_taken(days: int = 14) -> dict:
	"""Takes of the last `days` days, newest first, for Operations."""
	from vertex_outreach.central.owner import only_managers
	from vertex_outreach.operations.setup import team_labels

	only_managers()
	since = now_datetime() - timedelta(days=cint(days) or 14)
	labels = team_labels()
	rows = frappe.get_all(OWNER_CHANGE, filters={"basis": BASIS_TAKEN, "changed_on": [">=", since]},
		fields=["name", "lead", "changed_on", "changed_by", "from_type", "from_team", "to_team", "reason", "note",
			"warned", "undone_on"], order_by="changed_on desc", limit=100)
	names = dict(frappe.get_all(CONTACT, filters={"name": ["in", [r.lead for r in rows] or [""]]},
		fields=["name", "organization"], as_list=True))
	people = dict(frappe.get_all("User", filters={"name": ["in", [r.changed_by for r in rows] or [""]]},
		fields=["name", "full_name"], as_list=True))

	def side(kind, t):
		return labels.get(t, t) if kind == OWNER_TEAM and t else _(kind or UNASSIGNED)

	teams = frappe.get_all("Team", filters={"active": 1}, pluck="name", order_by="name")
	return {"rows": [{"id": r.name, "lead": r.lead, "company": names.get(r.lead) or r.lead, "when": str(r.changed_on),
		"by": people.get(r.changed_by, r.changed_by), "from": side(r.from_type, r.from_team),
		"to": side(OWNER_TEAM, r.to_team), "to_team": r.to_team, "why": r.reason or "", "warned": r.warned or "",
		"given_back": bool(r.undone_on)} for r in rows],
		"teams": [{"value": t, "label": labels.get(t, t)} for t in teams]}


@frappe.whitelist(methods=["POST"])
def give_back(change: str) -> dict:
	"""Operations: return a taken company to whoever had it before (once)."""
	from vertex_outreach.central.owner import only_managers, set_owner
	from vertex_outreach.central.recompute import recompute_company

	only_managers()
	c = frappe.get_doc(OWNER_CHANGE, change)
	if c.undone_on:
		return {"message": _("It was already given back.")}
	current = frappe.db.get_value(CONTACT, c.lead, ["owner_type", "owner_team"], as_dict=True)
	if (current.owner_type, current.owner_team) != (OWNER_TEAM, c.to_team):
		frappe.throw(_("Its owner has changed again since; use Change owner instead."))
	basis = {OPERATIONS: "Operations", UNASSIGNED: "Unassigned"}.get(c.from_type, "Changed by manager")
	who = frappe.utils.get_fullname(frappe.session.user)
	set_owner(c.lead, c.from_type or UNASSIGNED, c.from_team, basis, _("given back by {0}").format(who),
		event="Given back", reason=_("Given back by Operations"))
	frappe.db.set_value(OWNER_CHANGE, c.name, "undone_on", now_datetime(), update_modified=False)
	move_open_items(c.lead, c.from_team) if c.from_type == OWNER_TEAM and c.from_team else None
	recompute_company(c.lead)
	return {"message": _("Given back.")}
