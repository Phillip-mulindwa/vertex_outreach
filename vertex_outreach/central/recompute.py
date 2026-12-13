# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""recompute_company: the one place that works out a company's derived fields (P3).

From the records of a company (its main record and every record grouped with it: Meeting Log,
Partner Win, Company Event, Do Not Contact) it works out, with the rules in vertex_outreach/lifecycle.py:

- lifecycle_stage, next_step, next_step_due, todo_group (company_status is left as recorded: it is one
  piece of evidence, and the pool and the import keep markers such as "Needs follow-up" in it)
- whatsapp_group, responding, met_on
- last_contacted_on and replied_on (only ever moved later)

then closes the open Needs Checking items the records now answer (central/recheck.py, each with a
Company Event giving the reason) and clears the cached totals; the shared after-change hook
(central/changes.py) sends one realtime event after the commit.

It is called from that hook for every source doctype, from imports and report applies (recompute_many),
from resolve/undo and from Take. It reads everything for many companies in a handful of queries, writes
only the fields that changed (db.set_value, so no doc_events fire again) and is safe to run any number of
times: a second run changes nothing.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime

import frappe
from frappe import _
from frappe.utils import getdate, now_datetime

from vertex_outreach import lifecycle as L
from vertex_outreach.central.constants import CONTACT

BATCH = 500
STAGE_EVENT = "Stage changed"
UNSUBSCRIBED = ("Unsubscribed", "Bounced")
FROM_PARTNER = "Partner to Vertex"
# Partner Wins that count (the same rule as operations/metrics.NOT_COUNTED_WIN)
COUNTED_WIN = ("`removed_from_source` = 0 and ifnull(`duplicate_of`, '') = '' "
	"and ifnull(`review_status`, '') not in ('Rejected', 'Superseded', 'Cancelled')")
DERIVED = ("lifecycle_stage", "next_step", "next_step_due", "todo_group", "whatsapp_group", "responding", "met_on")
HEAD_FIELDS = ("name", "company_group", "company_status", "sla_status", "portal_status", "not_a_company", "status",
	"partner_ended",
	"email", "replied_on", "last_contacted_on", "sla_first_sent", "sla_last_sent", "snoozed_until", "owner_type",
	"owner_team", *DERIVED)


def today() -> date:
	"""The business day (P10): one definition for every page and report."""
	from vertex_outreach.operations.goals import london_today

	return london_today()


def _d(value) -> date | None:
	return getdate(value) if value else None


def _later(*values) -> date | None:
	found = [_d(v) for v in values if v]
	return max(found) if found else None


def _sql_in(values) -> tuple:
	return tuple(values) or ("",)


# Reading the facts
# -----------------


def gather(mains: list[str], day: date | None = None) -> dict[str, tuple[L.Facts, frappe._dict]]:
	"""{main: (Facts, its stored row)} for these main records, in a handful of queries."""
	day = day or today()
	mains = sorted({m for m in mains if m})
	if not mains:
		return {}
	cols = ", ".join(f"`{c}`" for c in HEAD_FIELDS)
	heads = {r.name: r for r in frappe.db.sql(
		f"select {cols} from `tabOutreach Contact` where `name` in %(m)s",  # noqa: S608 - fixed columns
		{"m": _sql_in(mains)}, as_dict=True)}
	main_of = {name: name for name in heads}
	member_rows = frappe.db.sql(
		"""select `name`, `company_group`, `email`, `status`, `replied_on`, `last_contacted_on`
		from `tabOutreach Contact` where `company_group` in %(m)s""", {"m": _sql_in(heads)}, as_dict=True)
	for m in member_rows:
		main_of[m.name] = m.company_group
	records = _sql_in(main_of)
	f = {name: L.Facts(company_status=h.company_status, merged=bool(h.company_group),
		not_a_company=bool(h.not_a_company), partner_ended=bool(h.get("partner_ended")),
		snoozed_until=_d(h.snoozed_until)) for name, h in heads.items()}

	emails = defaultdict(set)
	for row in [*heads.values(), *member_rows]:
		main = main_of[row.name]
		x = f[main]
		if row.email:
			emails[main].add(row.email.lower())
		if row.status in UNSUBSCRIBED:
			x.do_not_contact = True
		x.contacted_on = _later(x.contacted_on, row.last_contacted_on)
		x.replied_on = _later(x.replied_on, row.replied_on)
	for main, h in heads.items():
		x = f[main]
		if h.sla_status == "Signed":
			x.sla_signed = True
		if h.portal_status == "Account activated":
			x.portal = True
		if h.sla_status == "Sent" or h.sla_first_sent or h.sla_last_sent:
			x.sla_sent_on = _later(h.sla_first_sent, h.sla_last_sent) or (day if h.sla_status == "Sent" else None)

	wanted = sorted({e for es in emails.values() for e in es})
	if wanted:
		dnc = set(frappe.get_all("Do Not Contact", filters={"email": ["in", wanted]}, pluck="email"))
		for main, es in emails.items():
			if es & {e.lower() for e in dnc}:
				f[main].do_not_contact = True

	for m in frappe.db.sql(
		"""select `lead`,
			max(case when `status` = 'Done' then `meeting_date` end) as last_held,
			min(case when `status` = 'Done' then `meeting_date` end) as first_held,
			sum(case when `status` = 'Done' then 1 else 0 end) as held,
			max(case when `status` = 'Upcoming' and `meeting_date` >= %(day)s then 1 else 0 end) as booked,
			max(case when `status` = 'Done' and (`follow_up_email_sent` = 1 or `follow_up` in ('Sent', 'Replied'))
				then `meeting_date` end) as follow_up_on,
			max(case when `whatsapp_group_created` = 1 then 1 else 0 end) as whatsapp
		from `tabMeeting Log` where `lead` in %(r)s and `removed_from_source` = 0 group by `lead`""",
		{"r": records, "day": day}, as_dict=True):
		x = f[main_of[m.lead]]
		x.met_on = _later(x.met_on, m.last_held)
		if m.first_held:
			x.first_met_on = min(filter(None, [x.first_met_on, _d(m.first_held)]))
		x.held_meetings += int(m.held or 0)
		x.meeting_booked = x.meeting_booked or bool(m.booked)
		x.follow_up_email_on = _later(x.follow_up_email_on, m.follow_up_on)
		x.whatsapp_group = x.whatsapp_group or bool(m.whatsapp)

	for w in frappe.db.sql(
		f"""select `partner`, `win_type` from `tabPartner Win` where `partner` in %(r)s and {COUNTED_WIN}
		group by `partner`, `win_type`""", {"r": records}, as_dict=True):  # noqa: S608 - fixed condition
		x = f[main_of[w.partner]]
		if w.win_type == "SLA signed":
			x.sla_signed = True
		elif w.win_type == "Portal access given":
			x.portal = True

	for e in frappe.db.sql(
		"""select `lead`,
			max(case when `direction` = %(inbound)s then `event_date` end) as heard,
			max(case when ifnull(`direction`, '') not in ('', %(inbound)s) then `event_date` end) as reached,
			max(case when `event_type` = 'SLA sent' then `event_date` end) as sla_sent,
			max(case when `event_type` = 'WhatsApp group created' then 1 else 0 end) as whatsapp
		from `tabCompany Event` where `lead` in %(r)s group by `lead`""",
		{"r": records, "inbound": FROM_PARTNER}, as_dict=True):
		x = f[main_of[e.lead]]
		x.replied_on = _later(x.replied_on, e.heard)
		x.contacted_on = _later(x.contacted_on, e.reached)
		x.sla_sent_on = _later(x.sla_sent_on, e.sla_sent)
		x.whatsapp_group = x.whatsapp_group or bool(e.whatsapp)

	return {main: (f[main], heads[main]) for main in heads}


# Working it out
# --------------


def derive(x: L.Facts, h: frappe._dict, day: date) -> dict:
	"""The derived fields for one company, from its facts and its stored row."""
	from vertex_outreach.operations.metrics import responding_days

	stage = L.stage(x, h.lifecycle_stage)
	step = L.next_step(x, stage)
	due = L.due_date(x, step, day)
	heard = _later(x.replied_on, x.met_on)
	responding = stage not in L.SIDE_STATES and (x.meeting_booked or bool(
		heard and (day - heard).days < responding_days()))
	return {
		"lifecycle_stage": stage,
		"next_step": L.NEXT_LABELS.get(step) if step else None,
		"next_step_due": due,
		"todo_group": L.group_of(x, stage, step, due, day),
		"whatsapp_group": int(x.whatsapp_group),
		"responding": int(responding),
		"met_on": x.met_on,
	}


def _same(a, b) -> bool:
	if isinstance(a, datetime | date) or isinstance(b, datetime | date):
		return _d(a) == _d(b)
	return (a or None) == (b or None) or (a in (0, None, "") and b in (0, None, ""))


def changes(main: str, x: L.Facts, h: frappe._dict, day: date) -> dict:
	"""{field: new value} for what differs from what is stored."""
	new = derive(x, h, day)
	out = {k: v for k, v in new.items() if not _same(h.get(k), v)}
	# dates the evidence moved later (never earlier)
	if x.replied_on and (not h.replied_on or _d(h.replied_on) < x.replied_on):
		out["replied_on"] = x.replied_on
	if x.contacted_on and (not h.last_contacted_on or _d(h.last_contacted_on) < x.contacted_on):
		out["last_contacted_on"] = x.contacted_on
	return out


def _in_progress() -> set:
	busy = getattr(frappe.local, "vo_recomputing", None)
	if busy is None:
		busy = frappe.local.vo_recomputing = set()
	return busy


def recompute_many(leads, day: date | None = None, dry_run: bool = False, close_items: bool = True,
	log: bool = True) -> dict[str, dict]:
	"""Recompute these companies (any of their records); {main: {field: new}} of what changed.

	dry_run only says what would change. close_items closes the Needs Checking items the records now
	answer. log writes a "Stage changed" Company Event when a stage moves (not when it is first filled)."""
	from vertex_outreach import company_groups

	day = day or today()
	mains = sorted(set(company_groups.mains_of([x for x in leads or [] if x]).values()))
	busy = _in_progress()
	mains = [m for m in mains if m not in busy]
	changed: dict[str, dict] = {}
	for start in range(0, len(mains), BATCH):
		chunk = mains[start:start + BATCH]
		busy.update(chunk)
		try:
			for main, (x, h) in gather(chunk, day).items():
				diff = changes(main, x, h, day)
				if diff:
					changed[main] = diff
				if dry_run or not diff:
					continue
				values = {**diff, "recomputed_on": now_datetime()}
				frappe.db.set_value(CONTACT, main, values, update_modified=False)
				if log and "lifecycle_stage" in diff and h.lifecycle_stage:
					_log_stage(main, h.lifecycle_stage, diff["lifecycle_stage"])
			if close_items and not dry_run:
				close_answered_items(chunk)
		finally:
			busy.difference_update(chunk)
	if changed and not dry_run:
		from vertex_outreach.operations import metrics

		metrics.clear_cache()
	return changed


def recompute_company(lead: str, **kwargs) -> dict:
	"""Recompute one company; {field: new value} of what changed."""
	from vertex_outreach import company_groups

	main = company_groups.main_of(lead) or lead
	return recompute_many([main], **kwargs).get(main, {})


def _log_stage(main: str, before: str, after: str):
	from vertex_outreach.central.owner import log_event

	log_event(main, STAGE_EVENT, f"{_(before)} → {_(after)}", _("Worked out from the company's records"))


def close_answered_items(mains: list[str]) -> list[str]:
	"""Close the open Needs Checking items of these companies that the records now answer."""
	from vertex_outreach.central import recheck

	# an answer being saved (it closes what it answers itself, and remembers them for Undo) or a
	# re-check already closing items: leave the items to them
	if frappe.flags.vo_resolving or frappe.flags.vo_closing_items:
		return []
	# most companies have no open item: one indexed query decides, before the re-check's heavier reads
	with_items = sorted({r[0] for r in frappe.db.sql(
		"""select coalesce(nullif(c.`company_group`, ''), c.`name`) from `tabNeeds Checking` nc
		join `tabOutreach Contact` c on c.`name` = nc.`lead`
		where nc.`status` = 'Open' and (c.`name` in %(m)s or c.`company_group` in %(m)s)""",
		{"m": _sql_in(mains)})})
	if not with_items:
		return []
	return recheck.close(recheck.find(leads=with_items))


# Everything, in batches (the numbers check, the backfill)
# --------------------------------------------------------


def all_mains() -> list[str]:
	return frappe.get_all(CONTACT, filters={"company_group": ["in", ["", None]]}, pluck="name", order_by="name")


def recompute_all(dry_run: bool = False, log: bool = False, close_items: bool | None = None,
	commit_every: int = BATCH) -> dict:
	"""Every company, in batches; {"companies": n, "changed": n, "by_field": {field: n}, "sample": [...]}.
	close_items (default: when not a dry run) closes the Needs Checking items the records answer."""
	close_items = (not dry_run) if close_items is None else (close_items and not dry_run)
	mains = all_mains()
	by_field: dict[str, int] = defaultdict(int)
	sample, total = [], 0
	for start in range(0, len(mains), commit_every):
		changed = recompute_many(mains[start:start + commit_every], dry_run=dry_run, close_items=close_items, log=log)
		total += len(changed)
		for main, diff in changed.items():
			for k in diff:
				by_field[k] += 1
			if len(sample) < 50:
				sample.append({"company": main, "changes": {k: str(v) for k, v in diff.items()}})
		if not dry_run and not frappe.flags.in_test:
			frappe.db.commit()  # noqa: nosemgrep - batches keep the server light
	return {"companies": len(mains), "changed": total, "by_field": dict(by_field), "sample": sample}
