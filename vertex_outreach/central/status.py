# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Anyone can look up any company's status (workstream F): a safe view that needs no record permission.

It shows who owns the company, where it is on the journey, SLA, portal, WhatsApp group, the last contact
(date and who), the next meeting, who else met it and the Declined / Do Not Contact flags, opened by one
sentence ("Signed and on the portal — owned by Jude's team, last contact 8 Dec"). Never a contact value or a
timeline note: those stay with the owning team and Operations (and VAs when "Share contacts with VAs" is
on). Actions follow ownership: the owner and Operations work it; other teams can only take it."""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import getdate

from vertex_outreach import company_groups
from vertex_outreach import lifecycle as L
from vertex_outreach.central.constants import CONTACT

QUIET_DAYS = 30
STATUS_ROLES = ("System Manager", "Operations Director", "Outreach Manager", "Team Lead", "Daily Reporter",
	"VA Manager", "Outreach User", "Meeting Logger")


def _last_contact(records: list[str]) -> dict | None:
	"""The latest contact with the company: a meeting held, or an event with a direction. {"date", "by"}"""
	m = frappe.get_all("Meeting Log", filters={"lead": ["in", records], "status": "Done", "removed_from_source": 0},
		fields=["meeting_date", "staff"], order_by="meeting_date desc", limit=1)
	e = frappe.get_all("Company Event", filters={"lead": ["in", records], "direction": ["is", "set"]},
		fields=["event_date", "entered_by", "person_text"], order_by="event_date desc, creation desc", limit=1)
	options = []
	if m:
		options.append((getdate(m[0].meeting_date), m[0].staff, None))
	if e and e[0].event_date:
		options.append((getdate(e[0].event_date), e[0].entered_by, e[0].person_text))
	if not options:
		return None
	day, user, text = max(options, key=lambda x: x[0])
	who = text or (frappe.utils.get_fullname(user) if user and user not in ("Administrator", "Guest") else "")
	return {"date": str(day), "by": who or ""}


def _next_meeting(records: list[str], day) -> str | None:
	m = frappe.get_all("Meeting Log", filters={"lead": ["in", records], "status": "Upcoming", "removed_from_source": 0,
		"meeting_date": [">=", day]}, fields=["meeting_date"], order_by="meeting_date asc", limit=1)
	return str(m[0].meeting_date) if m else None


def sentence(stage: str, owner: str, last: dict | None, can_take: bool, day) -> str:
	"""The one line at the top."""
	what = {
		L.NEW: _("Not contacted yet"), L.CONTACTED: _("Contacted"), L.RESPONDING: _("Talking to us"),
		L.MET: _("Met"), L.FOLLOWING_UP: _("Being followed up"), L.SLA_SENT: _("SLA sent, waiting for the signature"),
		L.SLA_SIGNED: _("Signed, portal not given yet"), L.PORTAL_ACTIVE: _("Signed and on the portal"),
		L.DECLINED: _("Declined"), L.DO_NOT_CONTACT: _("Do not contact"), L.NOT_A_COMPANY: _("Not a company"),
		L.MERGED: _("Merged into another company"),
	}.get(stage, _(stage or L.NEW))
	where = _("with Operations") if owner == _("Operations") else _("not owned by any team") \
		if owner == _("Unassigned") else _("owned by {0}").format(owner)
	if last:
		days = (day - getdate(last["date"])).days
		when = _("not contacted in {0} days").format(days) if days >= QUIET_DAYS else \
			_("last contact {0}").format(_(L.day_words(getdate(last["date"]), day)))
	else:
		when = _("no contact recorded")
	text = _("{0} — {1}, {2}").format(what, where, when)
	return text + (_(" — you can take it.") if can_take else ".")


def status_of(main: str) -> dict:
	from vertex_outreach.central import take
	from vertex_outreach.central.journey import journey
	from vertex_outreach.central.recompute import today
	from vertex_outreach.operations.company import best_name
	from vertex_outreach.operations.panel import owner_text

	head = frappe.db.get_value(CONTACT, main, ["name", "vertex_id", "organization", "country", "owner_type",
		"owner_team", "lifecycle_stage", "sla_status", "portal_status", "whatsapp_group", "also_met_by", "email",
		"not_a_company", "company_status", "owner_basis"], as_dict=True)
	records = company_groups.members(main) or [main]
	day = today()
	from vertex_outreach.matcher import domain_of

	name, nameless = best_name(head.organization, None, None, None, head.vertex_id)
	if nameless and head.email:
		name = domain_of(head.email) or name  # a domain is safe to show; the address is not
	stage = head.lifecycle_stage or L.NEW
	owner = owner_text(head)
	last = _last_contact(records)
	can_take = take.can_take(head)
	j = journey(main) or {}
	return {
		"id": main, "company": name, "vertex_id": head.vertex_id or "", "country": head.country or "",
		"owner": owner, "stage": stage, "sla_status": head.sla_status or "", "portal_status": head.portal_status or "",
		"whatsapp_group": bool(head.whatsapp_group), "steps": j.get("steps") or [],
		"last_contact": last, "next_meeting": _next_meeting(records, day),
		"also_met_by": [x.strip() for x in (head.also_met_by or "").split(",") if x.strip()],
		"declined": stage == L.DECLINED, "do_not_contact": stage == L.DO_NOT_CONTACT,
		"sentence": sentence(stage, owner, last, can_take, day), "can_take": can_take,
	}


def rows(mains: list[str]) -> list[dict]:
	"""Search rows for companies the user can't open: name, ID, country, stage and owner, in one query."""
	if not mains:
		return []
	from vertex_outreach.central import take
	from vertex_outreach.matcher import domain_of
	from vertex_outreach.operations.company import best_name
	from vertex_outreach.operations.panel import owner_text

	heads = {h.name: h for h in frappe.get_all(CONTACT, filters={"name": ["in", mains]}, fields=["name", "vertex_id",
		"organization", "country", "owner_type", "owner_team", "lifecycle_stage", "email", "owner_basis"])}
	out = []
	for m in mains:
		h = heads.get(m)
		if not h:
			continue
		name, nameless = best_name(h.organization, None, None, None, h.vertex_id)
		if nameless and h.email:
			name = domain_of(h.email) or name
		out.append({"id": m, "company": name, "vertex_id": h.vertex_id or "", "country": h.country or "",
			"stage": h.lifecycle_stage or L.NEW, "owner": owner_text(h), "can_take": take.can_take(h)})
	return out


@frappe.whitelist()
def company_status(lead: str) -> dict:
	"""The safe status view of any company, for anyone with a Vertex role."""
	from vertex_outreach.meetings import only_for

	only_for(STATUS_ROLES)
	main = company_groups.main_of(lead) or lead
	if not main or not frappe.db.exists(CONTACT, main):
		raise frappe.DoesNotExistError(_("This company isn't in the system."))
	if frappe.db.get_value(CONTACT, main, "not_a_company"):
		from vertex_outreach.central.owner import is_manager

		if not is_manager():
			raise frappe.DoesNotExistError(_("This company isn't in the system."))
	return status_of(main)


# Search log (F4): who looked for what, kept 30 days
# --------------------------------------------------

SEARCH_LOG = "Company Search Log"
KEEP_DAYS = 30


TYPING_SECONDS = 20


def log_search(query: str, results: int):
	"""One light row per search (never fails the search). The box searches as you type: a query that
	carries on the same person's last one within 20 s updates that row instead of adding another."""
	query = (query or "")[:140]
	key = f"vo_last_search:{frappe.session.user}"
	try:
		last = frappe.cache.get_value(key, expires=True)
		if last and frappe.db.exists(SEARCH_LOG, last["name"]) and (
			query.lower().startswith(last["query"].lower()) or last["query"].lower().startswith(query.lower())):
			frappe.db.set_value(SEARCH_LOG, last["name"], {"query": query, "results": results}, update_modified=False)
			name = last["name"]
		else:
			name = frappe.get_doc({"doctype": SEARCH_LOG, "user": frappe.session.user, "query": query,
				"results": results}).insert(ignore_permissions=True).name
		frappe.cache.set_value(key, {"name": name, "query": query}, expires_in_sec=TYPING_SECONDS)
		# the search is a GET, whose writes Frappe rolls back: the log row is the only write, kept here
		if not frappe.flags.in_test:
			frappe.db.commit()  # noqa: nosemgrep
	except Exception:
		frappe.log_error(title="vertex_outreach search log")


def clean_search_log():
	"""Daily: forget searches older than 30 days, in one statement."""
	frappe.db.delete(SEARCH_LOG, {"creation": ["<", frappe.utils.add_days(frappe.utils.now_datetime(), -KEEP_DAYS)]})
	if not frappe.flags.in_test:
		frappe.db.commit()  # noqa: nosemgrep
