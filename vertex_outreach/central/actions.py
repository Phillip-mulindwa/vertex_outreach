# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Needs checking as clear actions. Each open item gets a type, read from what it is about; the type
gives it a plain title, buttons that do the work, and a severity. Items about duplicates, ownership,
policy and data conflicts are for Operations only (Company lists), never on a team lead's My Work.

A team item closes by itself when matching evidence arrives for its company after the item's date:
a meeting, a contact, an SLA, a portal or a report row (portal pending only on a portal; missing
contact details once the company has both an email and a WhatsApp number). Every action and every
automatic close is logged on the company's timeline with who, when and what."""

import frappe
from frappe import _
from frappe.utils import getdate, now_datetime

from vertex_outreach import company_groups
from vertex_outreach.central.constants import CHECK, CHECK_OPEN, CHECK_RESOLVED, CONTACT
from vertex_outreach.central.owner import log_event

# item types
FOLLOW_UP = "follow_up"  # no follow-up after a meeting
CONTACT_MISSING = "contact_missing"
PORTAL_PENDING = "portal_pending"
SEND_SLA = "send_sla"
CHASE_SLA = "chase_sla"
ANSWER = "answer"
WHATSAPP_GROUP = "whatsapp_group"
BOOK_MEETING = "book_meeting"
OTHER = "other"  # a team item of no other type: Done… with a note
OPERATIONS_ONLY = "operations"
TEAM_TYPES = (FOLLOW_UP, CONTACT_MISSING, PORTAL_PENDING, SEND_SLA, CHASE_SLA, ANSWER, WHATSAPP_GROUP, BOOK_MEETING,
	OTHER)
GROUP_LABELS = {
	FOLLOW_UP: "Follow-ups overdue",
	CONTACT_MISSING: "Contact details missing",
	PORTAL_PENDING: "Signed, portal pending",
	SEND_SLA: "SLAs to send",
	CHASE_SLA: "SLAs to chase",
	ANSWER: "Questions to answer",
	WHATSAPP_GROUP: "WhatsApp groups to create",
	BOOK_MEETING: "Meetings to book",
	OTHER: "Other things to do",
	OPERATIONS_ONLY: "For Operations",
}
# the buttons each type gets (the screen draws them; each calls the action of the same name)
ACTIONS = {
	FOLLOW_UP: ("followed_up", "book_meeting", "not_interested", "already_done"),
	CONTACT_MISSING: ("add_contact",),
	PORTAL_PENDING: ("portal_created", "portal_requested"),
	BOOK_MEETING: ("book_meeting", "done"),
	OPERATIONS_ONLY: ("done",),
}
ALREADY_DONE = ("Follow-up sent", "SLA sent", "Second meeting", "Other")
TOP = 5  # shown per group before "See all"
HIGH_PORTAL_DAYS = 7
HIGH_SILENCE_DAYS = 21
FOLLOW_UP_IN_WORKING_DAYS = 3

# what makes an item Operations' only: its category or its words
OPERATIONS_CATEGORIES = (
	"possible duplicate", "duplicate", "alias", "ownership", "policy", "conflicting information",
	"duplicated outreach", "meeting sequence", "wrong or uncertain date", "portal status inconsistent",
	"sla marked signed without supporting records", "matched by phone only", "portal with no signed sla",
	"sla unclear", "sla",
)
OPERATIONS_WORDS = ("duplicate", "ownership", "owner team", "legal", "confirm the signed sla", "conflict",
	"register says", "policy")
FOLLOW_UP_WORDS = ("no follow-up recorded after", "no follow-up after", "possibly abandoned", "nothing recorded since")
# evidence that closes a team item by itself
EVIDENCE_EVENTS = ("Contact recorded", "Follow-up sent", "SLA sent", "Second meeting")


def _today():
	from vertex_outreach.operations import goals

	return goals.london_today()


class acting:
	"""While a button does its work, what it logs doesn't also close the item by itself."""

	def __enter__(self):
		frappe.flags.vo_check_action = True

	def __exit__(self, *exc):
		frappe.flags.vo_check_action = False


def _text(check) -> str:
	return " ".join(str(check.get(k) or "") for k in ("problem", "evidence", "recommended_resolution")).lower()


def item_type(check, company=None) -> str:
	"""The type of an open item (a Needs Checking row; company: its main record's facts)."""
	if check.get("owner_type") == "Operations" and check.get("for_whom") == "Operations":
		return OPERATIONS_ONLY
	category = (check.get("category") or "").strip().lower()
	text = _text(check)
	if check.get("kind") == "Ownership":
		return OPERATIONS_ONLY
	if category in ("no follow-up after meeting", "possibly abandoned") or any(w in text for w in FOLLOW_UP_WORDS):
		return FOLLOW_UP
	if "contact details" in category:
		if company is not None and (not company.get("email") or not company.get("whatsapp")):
			return CONTACT_MISSING
		return OPERATIONS_ONLY  # both are there: the details conflict
	if company is not None and company.get("signed") and not company.get("portal") and "portal" in text \
			and "inconsistent" not in category and "register says" not in text:
		return PORTAL_PENDING
	if category in OPERATIONS_CATEGORIES or any(w in category for w in ("duplicate", "ownership", "policy", "conflict")):
		return OPERATIONS_ONLY
	if any(w in text for w in OPERATIONS_WORDS):
		return OPERATIONS_ONLY
	if text.startswith("send the sla") or "send the sla" in text:
		return SEND_SLA
	if "chase the unsigned sla" in text or "chase the sla" in text:
		return CHASE_SLA
	if "open question" in text:
		return ANSWER
	if "whatsapp group" in text:
		return WHATSAPP_GROUP
	if "book the next meeting" in text:
		return BOOK_MEETING
	if check.get("kind") == "Follow-up":
		return OTHER
	return OPERATIONS_ONLY  # any other data problem


# Facts about the companies behind the items
# ------------------------------------------


def _facts(mains: list[str]) -> dict[str, dict]:
	"""{main: facts} for titles, types and severity, read once for all the items."""
	if not mains:
		return {}
	mains = sorted(set(mains))
	out = {}
	for c in frappe.get_all(CONTACT, filters={"name": ["in", mains]},
		fields=["name", "organization", "email", "whatsapp", "vertex_id", "sla_status", "portal_status", "company_status",
			"sla_last_sent", "sla_first_sent"]):
		out[c.name] = frappe._dict(c, signed=c.sla_status == "Signed" or c.company_status in (
			"SLA signed", "Portal active", "Active partner"),
			portal=c.portal_status == "Account activated" or c.company_status in ("Portal active", "Active partner"))
	members = {m: m for m in mains}
	for m in frappe.get_all(CONTACT, filters={"company_group": ["in", mains]}, fields=["name", "company_group",
		"email", "whatsapp"]):
		members[m.name] = m.company_group
		head = out.get(m.company_group)
		if head:
			head.email = head.email or m.email
			head.whatsapp = head.whatsapp or m.whatsapp
	records = tuple(members)
	for r in frappe.db.sql(
		"""select `lead`, max(case when `status` = 'Done' then `meeting_date` end) as held
		from `tabMeeting Log` where `lead` in %(r)s and `removed_from_source` = 0 group by `lead`""",
		{"r": records}, as_dict=True):
		f = out.get(members[r.lead])
		if f and r.held:
			f.last_held = max(filter(None, [f.get("last_held"), getdate(r.held)]))
	for r in frappe.db.sql(
		"""select `lead`, max(`event_date`) as day from `tabCompany Event` where `lead` in %(r)s
		and (`event_type` in %(types)s or ifnull(`direction`, '') != '') group by `lead`""",
		{"r": records, "types": EVIDENCE_EVENTS}, as_dict=True):
		f = out.get(members[r.lead])
		if f and r.day:
			f.last_contact = max(filter(None, [f.get("last_contact"), getdate(r.day)]))
	for r in frappe.db.sql(
		"""select `partner`, `win_type`, min(`win_date`) as day from `tabPartner Win` where `partner` in %(r)s
		and `removed_from_source` = 0 and ifnull(`review_status`, '') not in ('Rejected', 'Superseded', 'Cancelled')
		group by `partner`, `win_type`""", {"r": records}, as_dict=True):
		f = out.get(members[r.partner])
		if not f:
			continue
		if r.win_type == "SLA signed":
			f.signed, f.signed_on = True, min(filter(None, [f.get("signed_on"), getdate(r.day)]))
		else:
			f.portal = True
	return out


def _days(day, today) -> int | None:
	return (today - getdate(day)).days if day else None


def severity(kind: str, f, today) -> str:
	"""High only for signed with no portal over 7 days, or no contact over 21 days after a held
	meeting; team follow-ups Medium; the rest Low."""
	if kind == PORTAL_PENDING:
		days = _days(f.get("signed_on"), today)
		return "High" if days is not None and days > HIGH_PORTAL_DAYS else "Medium"
	if kind == FOLLOW_UP:
		held = f.get("last_held")
		contact = f.get("last_contact")
		if held and not (contact and contact > held) and (today - held).days > HIGH_SILENCE_DAYS:
			return "High"
		return "Medium"
	if kind in (CONTACT_MISSING, OPERATIONS_ONLY, OTHER):
		return "Low"
	return "Medium"


def _uk(day) -> str:
	return getdate(day).strftime("%d/%m/%Y") if day else ""


def title(kind: str, check, f, today) -> str:
	name = (f.get("organization") if f else None) or check.get("company") or check.get("company_vertex_id") or _("this company")
	if kind == FOLLOW_UP:
		held = f.get("last_held") if f else None
		since = max(filter(None, [held, f.get("last_contact") if f else None]), default=None)
		if held:
			return _("Follow up with {0}: met {1}, nothing since ({2} days)").format(name, _uk(held), (today - since).days)
		day = since or getdate(check.get("creation"))
		return _("Follow up with {0}: nothing recorded since {1} ({2} days)").format(name, _uk(day), (today - day).days)
	if kind == CONTACT_MISSING:
		missing = [x for x, field in ((_("an email"), "email"), (_("a WhatsApp number"), "whatsapp")) if not f.get(field)]
		return _("Add {0} for {1}").format(_(" and ").join(missing) or _("contact details"), name)
	if kind == PORTAL_PENDING:
		if f.get("signed_on"):
			return _("Give {0} portal access: signed {1} ({2} days)").format(name, _uk(f.signed_on), _days(f.signed_on, today))
		return _("Give {0} portal access: SLA signed").format(name)
	if kind == SEND_SLA:
		return _("Send the SLA to {0}").format(name)
	if kind == CHASE_SLA:
		sent = f.get("sla_last_sent") or f.get("sla_first_sent")
		return _("Chase {0} for the signed SLA: sent {1}").format(name, _uk(sent)) if sent else _(
			"Chase {0} for the signed SLA").format(name)
	if kind == ANSWER:
		return _("Answer {0}'s open question").format(name)
	if kind == WHATSAPP_GROUP:
		return _("Create the WhatsApp group for {0}").format(name)
	if kind == BOOK_MEETING:
		return _("Book the next meeting with {0}").format(name)
	problem = (check.get("problem") or "").strip()
	return _("Check {0}: {1}").format(name, problem[:120] + ("…" if len(problem) > 120 else ""))


def describe(checks: list, today=None) -> list[dict]:
	"""Each item with its type, plain title, severity, buttons and date (oldest first)."""
	today = getdate(today) if today else _today()
	mains = {c.name: company_groups.main_of(c.lead) or c.lead for c in checks if c.get("lead")}
	facts = _facts(list(mains.values()))
	out = []
	for c in checks:
		f = facts.get(mains.get(c.name)) or frappe._dict()
		kind = item_type(c, f if f else None)
		out.append({
			"name": c.name,
			"type": kind,
			"group": _(GROUP_LABELS[kind]),
			"title": title(kind, c, f, today),
			"severity": severity(kind, f, today),
			"actions": list(ACTIONS.get(kind, ("done",))),
			"id": mains.get(c.name) or "",
			"company": f.get("organization") or c.get("company") or "",
			"vertex_id": f.get("vertex_id") or c.get("company_vertex_id") or "",
			"date": str(getdate(c.creation)) if c.get("creation") else "",
			"detail": (c.get("problem") or "").strip(),
			"category": (c.get("category") or c.get("kind") or "").strip(),
			"missing": [x for x in ("email", "whatsapp") if not f.get(x)] if kind == CONTACT_MISSING else [],
			"email": f.get("email") or "",
			"whatsapp": f.get("whatsapp") or "",
		})
	return out


def grouped(items: list[dict]) -> list[dict]:
	"""Groups by type with counts ("Follow-ups overdue (23)"), High first then oldest first within,
	the top 5 shown and the rest behind See all."""
	order = {k: i for i, k in enumerate((*TEAM_TYPES, OPERATIONS_ONLY))}
	rank = {"High": 0, "Medium": 1, "Low": 2}
	by_type = {}
	for i in items:
		# Operations' items, by their category ("Possible duplicate or alias (93)")
		key = (i["type"], i.get("category") or _("Other")) if i["type"] == OPERATIONS_ONLY else (i["type"], "")
		by_type.setdefault(key, []).append(i)
	out = []
	for kind, category in sorted(by_type, key=lambda k: (order.get(k[0], 99), -len(by_type[k]), k[1])):
		rows = sorted(by_type[(kind, category)], key=lambda i: (rank.get(i["severity"], 9), i["date"], i["company"]))
		label = _(category) if category else _(GROUP_LABELS[kind])
		out.append({"type": kind, "label": label, "count": len(rows), "items": rows, "top": TOP,
			"heading": f"{label} ({len(rows)})"})
	return out


# Who sees what
# -------------


def open_checks(leads=None, teams=None) -> list:
	from vertex_outreach.central.lists import checks_for

	return checks_for(leads=leads, teams=teams, limit=5000)


def team_items(teams: list[str]) -> list[dict]:
	"""For My Work: the team's open items, never an Operations-only one."""
	return [i for i in describe(open_checks(teams=teams)) if i["type"] != OPERATIONS_ONLY]


def operations_items() -> list[dict]:
	"""For Company lists (Operations): the Operations-only items, of every team."""
	return [i for i in describe(open_checks()) if i["type"] == OPERATIONS_ONLY]


def company_items(leads: list[str], manager: bool) -> list[dict]:
	"""For the company page: a manager sees every open item, anyone else the team items."""
	items = describe(open_checks(leads=leads))
	return items if manager else [i for i in items if i["type"] != OPERATIONS_ONLY]


@frappe.whitelist()
def get_operations_items() -> dict:
	from vertex_outreach.central.owner import only_managers

	only_managers()
	return {"groups": grouped(operations_items())}


# Doing the work
# --------------


def _open_item(name: str):
	from vertex_outreach.central.lists import can_resolve

	doc = frappe.get_doc(CHECK, name)
	if not can_resolve(doc):
		raise frappe.PermissionError(_("This item belongs to another team."))
	if doc.status != CHECK_OPEN:
		frappe.throw(_("This item is already closed."), title=_("Already closed"))
	return doc


def _main(doc) -> str:
	if not doc.lead:
		frappe.throw(_("This item has no company."))
	return company_groups.main_of(doc.lead) or doc.lead


def _close(doc, action: str, what: str, *, automatic: bool = False):
	"""Close the item and log who, when and what on the company's timeline."""
	doc.status = CHECK_RESOLVED
	doc.resolved_by = frappe.session.user
	doc.resolved_on = now_datetime()
	doc.resolution_reason = what
	doc.action_taken = action
	doc.save(ignore_permissions=True)
	if doc.lead:
		log_event(doc.lead, "Check closed by itself" if automatic else "Check done",
			f"{doc.vertex_id or doc.name}: {doc.problem}", what)


def _team():
	from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

	return team_of_user(frappe.session.user)


def add_working_days(day, n: int):
	from vertex_outreach.central.lists import next_working_day

	for _i in range(n):
		day = next_working_day(day)
	return day


def _acting(fn):
	import functools

	@functools.wraps(fn)
	def wrapper(*args, **kwargs):
		with acting():
			return fn(*args, **kwargs)

	return wrapper


def _result(message: str) -> dict:
	from vertex_outreach.operations import metrics

	metrics.clear_cache()
	return {"ok": True, "message": message}


@frappe.whitelist(methods=["POST"])
@_acting
def followed_up(name: str, note: str | None = None) -> dict:
	"""Followed up today: a contact on the timeline, the next follow-up in 3 working days, closed."""
	doc = _open_item(name)
	main = _main(doc)
	today = _today()
	log_event(main, "Contact recorded", (note or "").strip() or _("Followed up"), channel=_("Follow-up"), team=_team())
	next_day = add_working_days(today, FOLLOW_UP_IN_WORKING_DAYS)
	frappe.db.set_value(CONTACT, main, {"next_follow_up": next_day, "last_contacted_on": today})
	if frappe.db.get_value(CHECK, name, "status") == CHECK_OPEN:
		_close(frappe.get_doc(CHECK, name), "Followed up today",
			_("Followed up today; next follow-up {0}").format(_uk(next_day)))
	return _result(_("Follow-up recorded. Next follow-up {0}.").format(_uk(next_day)))


@frappe.whitelist(methods=["POST"])
@_acting
def not_interested(name: str, reason: str | None = None) -> dict:
	"""Not interested: the company is Declined (a short reason is required) and the item closed."""
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Say why they are not interested."), title=_("Reason needed"))
	doc = _open_item(name)
	main = _main(doc)
	current = frappe.db.get_value(CONTACT, main, "company_status") or "New"
	if current != "Declined":
		frappe.db.set_value(CONTACT, main, "company_status", "Declined")
		log_event(main, "Status changed", _("{0} → {1}").format(_(current), _("Declined")), reason)
	_close(doc, "Not interested", _("Not interested: {0}").format(reason))
	return _result(_("Marked as not interested."))


@frappe.whitelist(methods=["POST"])
@_acting
def already_done(name: str, what: str, date: str | None = None, note: str | None = None) -> dict:
	"""Already done…: what happened (follow-up sent, SLA sent, second meeting or other) and when,
	recorded on the timeline; the item closes."""
	if what not in ALREADY_DONE:
		frappe.throw(_("Choose what happened."))
	note = (note or "").strip()
	if what == "Other" and not note:
		frappe.throw(_("Say what happened."), title=_("Note needed"))
	day = getdate(date) if date else _today()
	if day > _today():
		frappe.throw(_("The date can't be in the future."))
	doc = _open_item(name)
	main = _main(doc)
	event = {"Other": "Contact recorded"}.get(what, what)
	log_event(main, event, note or _(what), event_date=day, team=_team())
	if what == "SLA sent":
		last = frappe.db.get_value(CONTACT, main, "sla_last_sent")
		if not last or getdate(last) < day:
			frappe.db.set_value(CONTACT, main, "sla_last_sent", day)
	if frappe.db.get_value(CHECK, name, "status") == CHECK_OPEN:
		_close(frappe.get_doc(CHECK, name), "Already done",
			_("Already done: {0} on {1}").format(_(what), _uk(day)) + (f" ({note})" if note else ""))
	return _result(_("Recorded."))


@frappe.whitelist(methods=["POST"])
@_acting
def add_contact(name: str, email: str | None = None, whatsapp: str | None = None) -> dict:
	"""Add email/phone inline: saved on the company; the item closes once both are there."""
	from vertex_outreach.identifiers import normalize_email, normalize_phone

	doc = _open_item(name)
	main = _main(doc)
	company = frappe.get_doc(CONTACT, main)
	added = []
	if (email or "").strip():
		clean = normalize_email(email)
		if not clean:
			frappe.throw(_("That email doesn't look right."))
		other = frappe.db.get_value(CONTACT, {"email": clean, "name": ["!=", main]}, "name")
		if other and company_groups.main_of(other) != main:
			frappe.throw(_("Another company already has this email."), title=_("Already used"))
		company.email = clean
		added.append(clean)
	if (whatsapp or "").strip():
		phone = normalize_phone(whatsapp, company.get("whatsapp_country") or None)
		if not phone.e164:
			frappe.throw(_("Type the WhatsApp number with its country code, like +256 772 123456."))
		other = frappe.db.get_value(CONTACT, {"whatsapp": phone.e164, "name": ["!=", main]}, "name")
		if other and company_groups.main_of(other) != main:
			frappe.throw(_("Another company already has this number."), title=_("Already used"))
		company.whatsapp = phone.e164
		added.append(phone.e164)
	if not added:
		frappe.throw(_("Type an email or a WhatsApp number."))
	company.save(ignore_permissions=True)
	log_event(main, "Contact details added", ", ".join(added))
	doc.reload()
	if doc.status == CHECK_OPEN:
		facts = _facts([main]).get(main) or {}
		if facts.get("email") and facts.get("whatsapp"):
			_close(doc, "Contact details added", _("Added {0}").format(", ".join(added)))
		else:
			return _result(_("Saved. Add the other one to close this item."))
	return _result(_("Contact details saved."))


@frappe.whitelist(methods=["POST"])
@_acting
def portal_created(name: str) -> dict:
	"""Portal created: records the portal win (as Mark SLAs and portal does) and closes the item."""
	from vertex_outreach.operations import wins

	doc = _open_item(name)
	main = _main(doc)
	result = wins.save_win(wins.PORTAL_GIVEN, {"lead": main}, source="Quick")
	if result.get("error"):
		frappe.throw(result["error"])
	what = _("Portal created; portal win recorded")
	if result.get("needs_sla"):
		# signed by the team with no counted SLA win: the portal is kept on the company, with no win
		frappe.db.set_value(CONTACT, main, "portal_status", "Account activated")
		log_event(main, "Portal created", _("Portal account created (no counted SLA, so no portal win)"), team=_team())
		what = _("Portal created; recorded on the company (no counted SLA, so no portal win)")
	doc.reload()
	if doc.status == CHECK_OPEN:
		_close(doc, "Portal created", what)
	return _result(_("Portal recorded."))


@frappe.whitelist(methods=["POST"])
@_acting
def portal_requested(name: str) -> dict:
	"""Portal requested from Operations: logged, and the item moves to Operations."""
	doc = _open_item(name)
	main = _main(doc)
	log_event(main, "Portal requested from Operations", _("Asked Operations to create the portal account"),
		team=_team())
	_close(doc, "Portal requested from Operations", _("Portal requested from Operations"))
	frappe.get_doc({
		"doctype": CHECK,
		"vertex_id": f"{doc.vertex_id or doc.name}-OPS",
		"lead": doc.lead,
		"company": doc.company,
		"company_vertex_id": doc.company_vertex_id,
		"kind": "Follow-up",
		"category": "Portal requested",
		"severity": "Medium",
		"owner_type": "Operations",
		"for_whom": "Operations",
		"status": CHECK_OPEN,
		"problem": _("Create the partner portal account: requested by {0}").format(
			frappe.utils.get_fullname(frappe.session.user)),
		"source": _("My Work"),
	}).insert(ignore_permissions=True)
	return _result(_("Sent to Operations."))


@frappe.whitelist(methods=["POST"])
@_acting
def done(name: str, note: str | None = None) -> dict:
	"""Done…: any other item, with a required note."""
	note = (note or "").strip()
	if not note:
		frappe.throw(_("Say what was done."), title=_("Note needed"))
	doc = _open_item(name)
	_close(doc, "Done", note)
	return _result(_("Done."))


# Closing by itself
# -----------------

# evidence -> the item types it closes
CLOSES = {
	"meeting": (FOLLOW_UP, BOOK_MEETING, ANSWER, SEND_SLA, CHASE_SLA, WHATSAPP_GROUP, OTHER),
	"contact": (FOLLOW_UP, ANSWER, SEND_SLA, CHASE_SLA, WHATSAPP_GROUP, OTHER),
	"report": (FOLLOW_UP, ANSWER, OTHER),
	"sla": (FOLLOW_UP, SEND_SLA, CHASE_SLA, ANSWER, OTHER),
	# once the portal is in, a portal item no longer reads as portal pending: OTHER covers it
	"portal": (PORTAL_PENDING, FOLLOW_UP, OTHER),
	"details": (CONTACT_MISSING,),
}
EVIDENCE_WORDS = {"meeting": "a meeting", "contact": "a contact", "report": "a report row", "sla": "a signed SLA",
	"portal": "portal access", "details": "the contact details"}


def close_by_evidence(lead: str | None, evidence: str, day, what: str = "") -> list[str]:
	"""Close the company's open team items that this evidence answers, when it is dated on or
	after the item's date. Returns the items closed."""
	if not lead or frappe.flags.vo_central_import or frappe.flags.in_import or frappe.flags.vo_check_action:
		return []
	if not frappe.db.sql("select 1 from `tabNeeds Checking` where `status` = %s limit 1", CHECK_OPEN):
		return []  # nothing open anywhere: the common case on a fresh site and in bulk work
	main = company_groups.main_of(lead) or lead
	group = company_groups.members(main) or [main]
	checks = frappe.get_all(CHECK, filters={"lead": ["in", group], "status": CHECK_OPEN},
		fields=["name", "lead", "kind", "category", "problem", "evidence", "recommended_resolution", "owner_type",
			"owner_team", "for_whom", "company", "company_vertex_id", "vertex_id", "creation"])
	if not checks:
		return []
	day = getdate(day) if day else _today()
	closed = []
	for item in describe(checks):
		if item["type"] not in CLOSES.get(evidence, ()):
			continue
		if item["date"] and day < getdate(item["date"]):
			continue
		if evidence == "details":
			facts = _facts([main]).get(main) or {}
			if not (facts.get("email") and facts.get("whatsapp")):
				continue
		doc = frappe.get_doc(CHECK, item["name"])
		text = _("Closed by itself: {0} on {1}").format(_(EVIDENCE_WORDS[evidence]), _uk(day))
		if what:
			text += f" ({what})"
		_close(doc, "Closed by itself", text, automatic=True)
		closed.append(doc.name)
	return closed


def _skip(doc) -> bool:
	return bool(doc.get("is_imported")) or bool(frappe.flags.vo_central_import)


def on_meeting(doc, method=None):
	if _skip(doc) or doc.get("removed_from_source") or doc.status not in ("Done", "Upcoming"):
		return
	if method == "on_update" and not (doc.is_new() or doc.has_value_changed("status")):
		return
	close_by_evidence(doc.lead, "meeting", doc.meeting_date if doc.status == "Done" else _today(),
		_(doc.status))


def on_event(doc, method=None):
	if _skip(doc):
		return
	if doc.event_type in EVIDENCE_EVENTS or doc.get("direction"):
		close_by_evidence(doc.lead, "contact", doc.event_date, doc.event_type)


def on_win(doc, method=None):
	if _skip(doc) or doc.get("removed_from_source") or doc.get("duplicate_of"):
		return
	close_by_evidence(doc.partner, "sla" if doc.win_type == "SLA signed" else "portal", doc.win_date, _(doc.win_type))


def on_report_row(doc, method=None):
	if doc.get("partner") and doc.get("status") in ("Imported", "Updated", "Warning", "Duplicate"):
		close_by_evidence(doc.partner, "report", doc.get("row_date"), _("report"))


def on_company(doc, method=None):
	# a company just added can't have an item yet
	if doc.flags.in_insert or _skip(doc) or not (doc.has_value_changed("email") or doc.has_value_changed("whatsapp")):
		return
	close_by_evidence(company_groups.main_of(doc.name) or doc.name, "details", _today())


