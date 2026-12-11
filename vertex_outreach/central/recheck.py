# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The daily re-check: close the open Needs Checking items that are no longer true.

The shared after-change hook (central/changes.py -> actions.on_change) already closes an item when
a later change answers it. Items opened before that existed, or answered by a change it didn't see
(an import, a record edited before the item was raised), stay open. Once a day this goes through
every open item against the records as they are now and closes the ones the data has answered:

- SLA unclear: the company's SLA is now signed.
- Follow-up: the SLA is signed; portal access was given (a portal follow-up); the email and
  WhatsApp number are both filled in (a contact-details follow-up); the SLA was sent (an SLA
  follow-up); or, for a plain follow-up, a meeting (held or booked) or a contact or reply with the
  company is recorded on or after the day the item was raised.
- Data problem: the field it names now holds the suggested value, or a field it says is missing is
  now filled in.

Ownership questions and "is this a partner company?" are never closed automatically: Operations
decide them. Each close keeps who (the system), when and why on the item, like an answer, and
writes a Company Event "Closed automatically: <reason>". Nothing else changes: no status, owner or
count is touched except through the closed item itself.

It reads everything in a handful of queries (the open items, their companies, their latest
meetings and contacts) and commits every BATCH closes, so it stays light on the server. `bench
--site <site> vertex-recheck --dry-run` shows what it would close, by kind, without closing
anything."""

import re
from collections import Counter

import frappe
from frappe import _
from frappe.utils import getdate

from vertex_outreach.central import actions as A
from vertex_outreach.central.constants import CHECK, CHECK_RESOLVED, CONTACT
from vertex_outreach.central.owner import log_event

BATCH = 100
CLOSED_EVENT = "Needs checking closed automatically"
MEETING_STATUSES = ("Done", "Upcoming")
CONTACT_EVENTS = ("Contact recorded", "Follow-up sent")
# "Missing country", "No email", "Country is blank", "WhatsApp number not filled in"
MISSING = re.compile(rf"\b(?:missing|no|without|empty|blank)\s+(?P<f>{A._FIELDS})\b"
	rf"|\b(?P<g>{A._FIELDS})\s+(?:is\s+|are\s+)?(?:missing|empty|blank|not\s+(?:set|filled(?:\s+in)?|given))\b", re.I)
_label = A.field_label


def _latest(doctype: str, date_field: str, leads: list[str], filters: dict) -> dict[str, list]:
	"""{lead: [dates]} of the companies' records."""
	out: dict[str, list] = {}
	if not leads:
		return out
	for r in frappe.get_all(doctype, filters={"lead": ["in", leads], **filters}, fields=["lead", date_field]):
		if r.get(date_field):
			out.setdefault(r.lead, []).append(getdate(r[date_field]))
	return out


def _on_or_after(dates: list, day):
	later = [d for d in dates or [] if d >= day]
	return min(later) if later else None


def _data_reason(item, f) -> str | None:
	if not f:
		return None
	fix = A.parse_fix(item.recommended_resolution)
	if fix:
		field, value = fix
		current = f.get(field)
		if current is not None and str(current).strip().lower() == str(value).strip().lower():
			return _("{0} is now {1}").format(_label(field), value)
		return None
	m = MISSING.search(" ".join(str(item.get(k) or "") for k in ("category", "problem")))
	if not m:
		return None
	field = A.FIELD_WORDS.get((m.group("f") or m.group("g")).lower())
	if field and str(f.get(field) or "").strip():
		return _("{0} is now filled in").format(_label(field))
	return None


def reason_for(item, f, meetings: dict, contacts: dict, sla_sent: dict) -> str | None:
	"""Why an open item is no longer true, or None while it still is."""
	kind = A.item_type(item)
	if kind in (A.OWNERSHIP, A.JUNK) or not f:
		return None
	since = getdate(item.creation)
	main = f.name
	if kind == A.SLA_UNCLEAR:
		return _("the SLA is now signed") if f.signed else None
	if kind == A.DATA:
		return _data_reason(item, f)
	flav = A.flavour(item, f)
	if flav == A.PORTAL_PENDING:
		return _("portal access has been given") if f.portal else None
	if flav == A.CONTACT_MISSING:
		return _("the email and WhatsApp number are filled in") if f.get("email") and f.get("whatsapp") else None
	if f.signed:
		return _("the SLA is now signed")
	if flav == A.SEND_SLA:
		day = _on_or_after(sla_sent.get(main), since)
		if day:
			return _("the SLA was sent on {0}").format(A._uk(day))
	day = _on_or_after(meetings.get(main), since)
	if day:
		return _("a later meeting on {0}").format(A._uk(day))
	if flav is None:
		day = _on_or_after(contacts.get(main), since)
		if day:
			return _("a contact or reply on {0}").format(A._uk(day))
	return None


def find(limit: int | None = None, leads: list[str] | None = None) -> list[dict]:
	"""[{name, lead, main, kind, reason}] of the open items that are no longer true (leads: only these
	companies, given by their main records; recompute_company uses it)."""
	if leads is not None:
		leads = list(leads) + frappe.get_all(CONTACT, filters={"company_group": ["in", list(leads) or [""]]}, pluck="name")
	rows = A.open_rows(leads=leads, limit=limit or 100_000)
	if not rows:
		return []
	# the group's main record for each item, read in one query
	group_of = dict(frappe.get_all(CONTACT, filters={"name": ["in", list({r.lead for r in rows if r.lead}) or [""]]},
		fields=["name", "company_group"], as_list=True))
	mains = {r.name: group_of.get(r.lead) or r.lead for r in rows if r.get("lead")}
	known = A.facts(list(mains.values()))
	# every record of a group counts for its main company
	members = {main: main for main in set(mains.values())}
	for name, group in frappe.get_all(CONTACT, filters={"company_group": ["in", list(members) or [""]]},
		fields=["name", "company_group"], as_list=True):
		members[name] = group
	leads = sorted(members)

	def by_main(found: dict[str, list]) -> dict[str, list]:
		out: dict[str, list] = {}
		for lead, dates in found.items():
			out.setdefault(members.get(lead, lead), []).extend(dates)
		return out

	meetings = by_main(_latest("Meeting Log", "meeting_date", leads,
		{"status": ["in", MEETING_STATUSES], "removed_from_source": 0}))
	events = frappe.get_all("Company Event", filters={"lead": ["in", leads or [""]]},
		fields=["lead", "event_date", "event_type", "direction"]) if leads else []
	contacts, sla_sent = {}, {}
	for e in events:
		if not e.event_date:
			continue
		main = members.get(e.lead, e.lead)
		if e.event_type == "SLA sent":
			sla_sent.setdefault(main, []).append(getdate(e.event_date))
		if e.event_type in CONTACT_EVENTS or e.direction:
			contacts.setdefault(main, []).append(getdate(e.event_date))

	out = []
	for r in rows:
		main = mains.get(r.name)
		why = reason_for(r, known.get(main), meetings, contacts, sla_sent)
		if why:
			out.append({"name": r.name, "lead": r.lead, "main": main, "kind": r.kind or A.item_type(r),
				"company": (known.get(main) or {}).get("organization") or r.company or "", "reason": why,
				"team": r.get("owner_team") or r.get("owner_type") or ""})
	return out


CLOSE_ROLES = ("System Manager", "Operations Director")


@frappe.whitelist()
def preview_recheck() -> dict:
	"""Preview re-check (E4): what the re-check would close, by kind and by team, and the first 50 items with
	their reasons. Changes nothing."""
	from vertex_outreach.central.owner import only_managers
	from vertex_outreach.operations.setup import team_labels

	only_managers()
	found = find()
	labels = team_labels()
	by_team = Counter(labels.get(f["team"], f["team"]) or _("Unassigned") for f in found)
	return {"open": frappe.db.count(CHECK, {"status": "Open"}), "closing": len(found),
		"by_kind": dict(Counter(f["kind"] for f in found).most_common()), "by_team": dict(by_team.most_common()),
		"items": [{**f, "team": labels.get(f["team"], f["team"])} for f in found[:50]],
		"can_close": bool(set(frappe.get_roles()) & set(CLOSE_ROLES)) or frappe.session.user == "Administrator",
		"auto": auto_on()}


@frappe.whitelist(methods=["POST"])
def close_now() -> dict:
	"""Close these now (E4): System Manager or Operations Director only."""
	if frappe.session.user != "Administrator" and not set(frappe.get_roles()) & set(CLOSE_ROLES):
		raise frappe.PermissionError(_("Only the Operations Director or a System Manager can close these."))
	result = recheck()
	remember(result, preview=False)
	return {"closed": len(result["closed"]), "message": _("{0} items closed, each with its reason.").format(
		len(result["closed"]))}


def recheck(dry_run: bool = False, limit: int | None = None) -> dict:
	"""Close what is no longer true (or, with dry_run, only say what would be closed).
	{"open": n, "closing": n, "by_kind": {kind: n}, "by_reason": {...}, "closed": [names]}"""
	open_count = frappe.db.count(CHECK, {"status": "Open"})
	found = find(limit)
	by_kind = Counter(f["kind"] for f in found)
	by_reason = Counter(re.sub(r" on \d\d/\d\d/\d{4}$", "", f["reason"]) for f in found)
	closed = [] if dry_run else close(found, commit=True)
	return {"open": open_count, "closing": len(found), "by_kind": dict(by_kind.most_common()),
		"by_reason": dict(by_reason.most_common()), "closed": closed, "items": found}


def close(found: list[dict], commit: bool = False) -> list[str]:
	"""Close these items (from find), each with a Company Event giving the reason. This only changes
	Needs Checking items and writes Company Events: nothing else (a test proves it)."""
	closed = []
	frappe.flags.vo_closing_items = True
	try:
		_close_each(found, closed, commit)
	finally:
		frappe.flags.vo_closing_items = False
	if commit:
		_commit()
	return closed


def _close_each(found: list[dict], closed: list[str], commit: bool):
	for i, item in enumerate(found, 1):
		doc = frappe.get_doc(CHECK, item["name"])
		if doc.status != "Open":  # answered meanwhile
			continue
		why = _("Closed automatically: {0}").format(item["reason"])
		A._close(doc, CHECK_RESOLVED, "Closed automatically", why, "", None)
		log_event(item["main"] or item["lead"], CLOSED_EVENT,
			f"{doc.vertex_id or doc.name}: {doc.problem or ''}"[:500], why)
		closed.append(doc.name)
		if commit and i % BATCH == 0:
			_commit()


def _commit():
	if not frappe.flags.in_test:  # the tests roll back
		frappe.db.commit()  # noqa: nosemgrep


def auto_on() -> bool:
	return bool(frappe.db.get_single_value("Outreach Settings", "auto_recheck"))


def daily():
	"""scheduler: the daily re-check. Closes items only while Outreach Settings' "Auto re-check" is on;
	otherwise it previews (closes nothing) and records what it would have closed."""
	result = recheck(dry_run=not auto_on())
	remember(result, preview=not auto_on())


def remember(result: dict, preview: bool):
	"""Keep the last run's counts on Outreach Settings (System health shows them)."""
	what = _("Preview: would close {0} of {1} open items").format(result["closing"], result["open"]) if preview else \
		_("Closed {0} of {1} open items").format(len(result["closed"]), result["open"])
	kinds = ", ".join(f"{k}: {n}" for k, n in result["by_kind"].items())
	frappe.db.set_single_value("Outreach Settings", {"last_recheck_on": frappe.utils.now_datetime(),
		"last_recheck_result": f"{what}" + (f" ({kinds})" if kinds else "")})
	_commit()
