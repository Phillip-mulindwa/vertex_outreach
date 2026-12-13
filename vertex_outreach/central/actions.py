# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Needs checking, answered with one click.

Every open item is asked as a plain question ("Has STRATÉGIE RH signed the SLA?") with the buttons
that answer it, worked out from its kind and category:

- SLA unclear: Signed / Sent, not signed yet / Not sent / Not a problem.
- Follow-up: Follow-up sent / Book second meeting (Log Meeting, prefilled) / Not needed, with the
  button that does the actual work first when there is one (Portal given, SLA sent, Add email or
  phone).
- Data problem: Use suggested fix (when the suggestion names a field and a value we can set) /
  Keep what's there / Edit (opens the company panel) / Not a problem; plain Resolve when the
  suggestion can't be read.
- Ownership, duplicates and conflicts (Operations only): Keep with <team> / Move to <team> /
  Give to Operations / Not a problem.
- "This doesn't look like a partner company": Not a company, hide it / It is a real partner.

resolve_needs_checking(name, action, note) checks the user may answer (the owning team, or
Operations), applies the change without ever moving a status back, closes the item (who, when,
why), keeps what was there before for Undo (10 minutes) and logs "Resolved: ..." on the company's
timeline. The shared after-change hook (central/changes.py) then moves every number and closes any
other open item the change has answered."""

import json
import re
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import get_datetime, getdate, now_datetime

from vertex_outreach import company_groups
from vertex_outreach.central import changes
from vertex_outreach.central.constants import CHECK, CHECK_NOT_A_PROBLEM, CHECK_OPEN, CHECK_RESOLVED, CONTACT
from vertex_outreach.central.owner import advance_status, is_manager, log_event

UNDO_MINUTES = 10

# item types
SLA_UNCLEAR = "sla_unclear"
FOLLOW_UP = "follow_up"
DATA = "data"
OWNERSHIP = "ownership"
JUNK = "junk"
OPERATIONS_TYPES = (OWNERSHIP,)

# follow-up flavours: the button that does the work goes first
PORTAL_PENDING, SEND_SLA, CONTACT_MISSING = "portal_pending", "send_sla", "contact_missing"

# answers
A = frappe._dict(
	SIGNED="signed", SENT="sent", NOT_SENT="not_sent", NOT_A_PROBLEM="not_a_problem",
	FOLLOW_UP_SENT="follow_up_sent", BOOK="book_meeting", NOT_NEEDED="not_needed",
	PORTAL_GIVEN="portal_given", ADD_CONTACT="add_contact",
	USE_FIX="use_fix", KEEP="keep", EDIT="edit", RESOLVE="resolve",
	KEEP_OWNER="keep_owner", MOVE="move", TO_OPERATIONS="to_operations",
	NOT_COMPANY="not_company", REAL_PARTNER="real_partner",
)
LABELS = {
	A.SIGNED: "Signed", A.SENT: "Sent, not signed yet", A.NOT_SENT: "Not sent", A.NOT_A_PROBLEM: "Not a problem",
	A.FOLLOW_UP_SENT: "Follow-up sent", A.BOOK: "Book second meeting", A.NOT_NEEDED: "Not needed",
	A.PORTAL_GIVEN: "Portal given", A.ADD_CONTACT: "Add email or phone",
	A.USE_FIX: "Use suggested fix", A.KEEP: "Keep what's there", A.EDIT: "Edit", A.RESOLVE: "Resolve",
	A.KEEP_OWNER: "Keep with {0}", A.MOVE: "Move to {0}", A.TO_OPERATIONS: "Give to Operations",
	A.NOT_COMPANY: "Not a company, hide it", A.REAL_PARTNER: "It is a real partner",
}
# answers that need a note
NOTE_NEEDED = (A.RESOLVE,)
# answers done in the browser only (the item stays open until the work is recorded)
CLIENT_ONLY = (A.BOOK, A.EDIT)

OWNERSHIP_WORDS = ("ownership", "owner team", "duplicate", "alias", "conflicting", "conflict", "matched by phone only",
	"duplicated outreach")
JUNK_CATEGORY = "Not a company"
SEVERITY_ORDER = {"High": 0, "Medium": 1, "Low": 2}
ITEM_FIELDS = ["name", "vertex_id", "lead", "company", "company_vertex_id", "kind", "category", "severity", "problem",
	"evidence", "recommended_resolution", "owner_type", "owner_team", "for_whom", "status", "creation"]


def _today():
	from vertex_outreach.operations import goals

	return goals.london_today()


def _uk(day) -> str:
	return getdate(day).strftime("%d/%m/%Y") if day else ""


# What an item is
# ---------------


def _text(c) -> str:
	return " ".join(str(c.get(k) or "") for k in ("category", "problem", "evidence", "recommended_resolution")).lower()


def item_type(c) -> str:
	category = (c.get("category") or "").strip().lower()
	if category == JUNK_CATEGORY.lower():
		return JUNK
	if c.get("kind") == "Ownership" or any(w in category for w in OWNERSHIP_WORDS):
		return OWNERSHIP
	if c.get("kind") == "SLA unclear":
		return SLA_UNCLEAR
	if c.get("kind") == "Follow-up":
		return FOLLOW_UP
	return DATA


def flavour(c, f) -> str | None:
	"""For a follow-up: the work it asks for, when we can do it in one click."""
	text = _text(c)
	if f.get("signed") and not f.get("portal") and "portal" in text:
		return PORTAL_PENDING
	if "contact details" in text and not (f.get("email") and f.get("whatsapp")):
		return CONTACT_MISSING
	if "send the sla" in text or "send sla" in text:
		return SEND_SLA
	return None


# Use suggested fix: "Set country to Kenya", "Country: Kenya", "Country should be Kenya"
FIELD_WORDS = {
	"country": "country", "company name": "organization", "name": "organization", "organisation": "organization",
	"organization": "organization", "sla ref": "sla_ref", "sla reference": "sla_ref", "mcl no": "mcl_no",
	"mcl number": "mcl_no", "mcl": "mcl_no", "email": "email", "whatsapp": "whatsapp", "whatsapp number": "whatsapp",
	"sla status": "sla_status", "portal status": "portal_status", "status": "company_status",
	"company status": "company_status", "partner type": "partner_type",
}
_FIELDS = "|".join(sorted((re.escape(k) for k in FIELD_WORDS), key=len, reverse=True))
FIX_PATTERNS = (
	re.compile(rf"^(?:please\s+)?(?:set|change|update|correct|make)\s+(?:the\s+)?(?P<f>{_FIELDS})\s+(?:to|=|as)\s+(?P<v>.+)$", re.I),
	re.compile(rf"^(?:the\s+)?(?P<f>{_FIELDS})\s+should\s+be\s+(?P<v>.+)$", re.I),
	re.compile(rf"^(?P<f>{_FIELDS})\s*[:=]\s*(?P<v>.+)$", re.I),
	re.compile(rf"^use\s+(?P<v>.+?)\s+as\s+(?:the\s+)?(?P<f>{_FIELDS})$", re.I),
)
FORWARD_FIELDS = {"sla_status": ("", "Not started", "Sent", "Signed"),
	"portal_status": ("", "Not invited", "Invitation sent", "Account activated")}


def parse_fix(text: str | None) -> tuple[str, str] | None:
	"""(fieldname, value) when the recommended resolution is a field and a value we can set."""
	text = (text or "").strip().rstrip(".").strip()
	if not text or "\n" in text or len(text) > 200:
		return None
	for pattern in FIX_PATTERNS:
		m = pattern.match(text)
		if not m:
			continue
		field = FIELD_WORDS[m.group("f").lower()]
		value = m.group("v").strip().strip("\"'“”‘’").strip()
		if not value:
			return None
		if field == "country":
			match = frappe.db.get_value("Country", {"name": value}, "name") or frappe.db.get_value(
				"Country", {"name": ["like", value]}, "name")
			return (field, match) if match else None
		if field == "company_status":
			from vertex_outreach.central.constants import SIDE_STATUSES, STATUS_PATH

			match = next((s for s in (*STATUS_PATH, *SIDE_STATUSES) if s.lower() == value.lower()), None)
			return (field, match) if match else None
		if field in FORWARD_FIELDS:
			match = next((s for s in FORWARD_FIELDS[field] if s and s.lower() == value.lower()), None)
			return (field, match) if match else None
		if field == "partner_type":
			match = next((s for s in ("Agency", "Individual", "Unidentified") if s.lower() == value.lower()), None)
			return (field, match) if match else None
		return field, value
	return None


# Facts about the companies behind the items, read once for all of them
# ---------------------------------------------------------------------


def facts(mains: list[str]) -> dict[str, frappe._dict]:
	if not mains:
		return {}
	out = {}
	for c in frappe.get_all(CONTACT, filters={"name": ["in", sorted(set(mains))]},
		fields=["name", "organization", "email", "whatsapp", "vertex_id", "sla_status", "portal_status",
			"company_status", "owner_type", "owner_team", "country", "sla_ref", "mcl_no", "partner_type",
			"last_activity_date"]):
		out[c.name] = frappe._dict(c, signed=c.sla_status == "Signed" or c.company_status in (
			"SLA signed", "Portal active", "Active partner"),
			portal=c.portal_status == "Account activated" or c.company_status in ("Portal active", "Active partner"))
	return out


def _labels():
	from vertex_outreach.operations.setup import team_labels

	return team_labels()


# The question and its buttons
# ----------------------------


def question(kind: str, c, f, flav=None) -> str:
	name = (f.get("organization") if f else None) or c.get("company") or c.get("company_vertex_id") or _("this company")
	if kind == SLA_UNCLEAR:
		return _("Has {0} signed the SLA?").format(name)
	if kind == FOLLOW_UP:
		if flav == PORTAL_PENDING:
			return _("Has {0} been given portal access?").format(name)
		if flav == SEND_SLA:
			return _("Has the SLA been sent to {0}?").format(name)
		if flav == CONTACT_MISSING:
			missing = [x for x, k in ((_("an email"), "email"), (_("a WhatsApp number"), "whatsapp")) if not f.get(k)]
			return _("What is {0} for {1}?").format(_(" and ").join(missing), name)
		since = f.get("last_activity_date") if f else None
		if since:
			return _("Has {0} been followed up since {1}?").format(name, _uk(since))
		return _("Has {0} been followed up?").format(name)
	if kind == OWNERSHIP:
		return _("Who should own {0}?").format(name)
	if kind == JUNK:
		return _("Is {0} a partner company?").format(name)
	fix = parse_fix(c.get("recommended_resolution"))
	if fix:
		return _("Should the {0} of {1} be {2}?").format(field_label(fix[0]), name, fix[1])
	problem = (c.get("problem") or "").strip().rstrip(".?")
	return _("{0}: is this right for {1}?").format(problem, name) if problem else _("Is this right for {0}?").format(name)


FIELD_LABELS = {"organization": "company name", "sla_ref": "SLA ref", "mcl_no": "MCL number",
	"whatsapp": "WhatsApp number", "sla_status": "SLA status", "portal_status": "portal status",
	"company_status": "status", "partner_type": "partner type"}


def field_label(field: str) -> str:
	return _(FIELD_LABELS.get(field, field.replace("_", " ")))


def buttons(kind: str, c, f, labels: dict, manager: bool, flav=None) -> list[dict]:
	"""[{action, label, value?}] in the order shown."""
	b = lambda action, label=None, value=None: {"action": action, "label": _(label or LABELS[action]), "value": value}  # noqa: E731
	# only what still makes sense (E5): a signed company is never asked to send its SLA
	if kind == SLA_UNCLEAR:
		if f.get("signed"):
			return [b(A.SIGNED), b(A.NOT_A_PROBLEM)]
		return [b(A.SIGNED), b(A.SENT), b(A.NOT_SENT), b(A.NOT_A_PROBLEM)]
	if kind == FOLLOW_UP:
		first = {PORTAL_PENDING: [] if f.get("portal") else [b(A.PORTAL_GIVEN)],
			SEND_SLA: [] if f.get("signed") else [b(A.SENT, "SLA sent")],
			CONTACT_MISSING: [b(A.ADD_CONTACT)]}.get(flav, [])
		return [*first, b(A.FOLLOW_UP_SENT), b(A.BOOK), b(A.NOT_NEEDED)]
	if kind == OWNERSHIP:
		if not manager:
			return []
		out = []
		current = f.get("owner_team") if f.get("owner_type") == "Team" else None
		current_label = labels.get(current, current) if current else _("Operations") if f.get("owner_type") == "Operations" else None
		if current_label:
			out.append(b(A.KEEP_OWNER, _(LABELS[A.KEEP_OWNER]).format(current_label)))
		for team in candidate_teams(c, f):
			if team != current:
				out.append(b(A.MOVE, _(LABELS[A.MOVE]).format(labels.get(team, team)), team))
		if f.get("owner_type") != "Operations":
			out.append(b(A.TO_OPERATIONS))
		out.append(b(A.NOT_A_PROBLEM))
		return out
	if kind == JUNK:
		return [b(A.NOT_COMPANY), b(A.REAL_PARTNER)]
	fix = parse_fix(c.get("recommended_resolution"))
	if fix:
		return [b(A.USE_FIX, value=fix[1]), b(A.KEEP), b(A.EDIT), b(A.NOT_A_PROBLEM)]
	return [b(A.RESOLVE), b(A.KEEP), b(A.EDIT), b(A.NOT_A_PROBLEM)]


def candidate_teams(c, f) -> list[str]:
	"""The teams an ownership item is about: those named on the item or that met the company."""
	from vertex_outreach.operations.setup import teams

	all_teams = teams()
	text = _text(c)
	labels = _labels()
	named = [t for t in all_teams if t.lower() in text or (labels.get(t) or "").lower() in text]
	if c.get("owner_team"):
		named.append(c.owner_team)
	met = frappe.get_all("Meeting Log", filters={"lead": ["in", company_groups.members(f.name) or [f.name]],
		"team": ["is", "set"], "removed_from_source": 0}, pluck="team", distinct=True) if f.get("name") else []
	return list(dict.fromkeys([*named, *met]))[:4]


def can_answer(c, user: str | None = None) -> bool:
	if is_manager(user):
		return True
	if item_type(c) in OPERATIONS_TYPES:
		return False
	from vertex_outreach.operations.panel import is_va_reader, my_teams

	if is_va_reader(user):
		return False
	return bool(c.get("owner_team") and c.owner_team in my_teams(user))


# One question per thing: the journey's next step (follow-up email, WhatsApp group, SLA sent, chased, signed)
# already asks what these items ask, so a company with a journey step shows the step only, and doing the step
# closes them (close_covered).
COVERED_CATEGORIES = ("no follow-up after meeting",)


def covered_by_journey(r, f) -> bool:
	kind = item_type(r)
	if kind == SLA_UNCLEAR:
		return True
	if kind == FOLLOW_UP:
		return flavour(r, f) in (None, SEND_SLA)
	return kind == DATA and (r.get("category") or "").strip().lower() in COVERED_CATEGORIES


def close_covered(main: str, what: str) -> list[str]:
	"""A journey step was done: close the company's open items it answers, each with a Company Event."""
	rows = open_rows(leads=company_groups.members(main) or [main], limit=200)
	f = facts([main]).get(main) or frappe._dict()
	closed = []
	for r in rows:
		if not covered_by_journey(r, f):
			continue
		doc = frappe.get_doc(CHECK, r.name)
		why = _("Answered by the journey step: {0}").format(what)
		_close(doc, CHECK_RESOLVED, "Closed automatically", why, "", None)
		log_event(main, "Needs checking closed automatically", f"{doc.vertex_id or doc.name}: {doc.problem or ''}"[:500],
			why)
		closed.append(doc.name)
	return closed


def without_covered(questions: list[dict]) -> list[dict]:
	"""The questions to show beside a journey step: never one the step already asks."""
	return [q for q in questions if not q.get("covered")]


def describe(rows: list, user: str | None = None) -> list[dict]:
	"""Each open item as a question with its buttons, highest severity first, then oldest."""
	if not rows:
		return []
	mains = {r.name: company_groups.main_of(r.lead) or r.lead for r in rows if r.get("lead")}
	known = facts(list(mains.values()))
	labels = _labels()
	manager = is_manager(user)
	out = []
	for r in rows:
		f = known.get(mains.get(r.name)) or frappe._dict()
		kind = item_type(r)
		flav = flavour(r, f) if kind == FOLLOW_UP else None
		mine = can_answer(r, user)
		out.append({
			"name": r.name,
			"type": kind,
			"covered": covered_by_journey(r, f),
			"kind": r.kind,
			"category": r.category or "",
			"severity": r.severity or "Low",
			"question": question(kind, r, f, flav),
			"problem": (r.problem or "").strip(),
			"evidence": (r.evidence or "").strip(),
			"recommended": (r.recommended_resolution or "").strip(),
			"buttons": buttons(kind, r, f, labels, manager, flav) if mine else [],
			"id": mains.get(r.name) or "",
			"company": f.get("organization") or r.company or "",
			"vertex_id": r.vertex_id or r.name,
			"company_vertex_id": f.get("vertex_id") or r.company_vertex_id or "",
			"owner_team": r.owner_team or "",
			"owner_label": labels.get(r.owner_team, r.owner_team or "") if r.owner_team else _(r.owner_type or ""),
			"date": str(getdate(r.creation)) if r.get("creation") else "",
			"missing": [x for x in ("email", "whatsapp") if not f.get(x)] if flav == CONTACT_MISSING else [],
			"for_log_meeting": {"email": f.get("email") or "", "number": f.get("whatsapp") or "",
				"company": f.get("organization") or r.company or "", "country": f.get("country"), "meeting_type": "Second"},
		})
	out.sort(key=lambda i: (SEVERITY_ORDER.get(i["severity"], 9), i["date"], i["company"]))
	return out


def open_rows(leads=None, teams=None, filters=None, limit: int = 5000) -> list:
	f = {"status": CHECK_OPEN, **(filters or {})}
	if leads is not None:
		f["lead"] = ["in", leads or [""]]
	if teams is not None:
		f["owner_team"] = ["in", teams or [""]]
	rows = frappe.get_all(CHECK, filters=f, fields=ITEM_FIELDS, limit=limit, order_by="creation asc")
	# a company hidden as "Not a company" asks nothing more
	hidden = set(frappe.get_all(CONTACT, filters={"not_a_company": 1, "name": ["in", list({r.lead for r in rows if r.lead}) or [""]]},
		pluck="name"))
	return [r for r in rows if r.lead not in hidden] if hidden else rows


def team_items(teams: list[str], user: str | None = None) -> list[dict]:
	"""My Work's "Needs your answer": the team's items, never an Operations-only one."""
	return [i for i in describe(open_rows(teams=teams), user) if i["type"] not in OPERATIONS_TYPES]


def company_items(leads: list[str], user: str | None = None) -> list[dict]:
	"""The company panel and page: every open item of the company, with buttons for who may answer."""
	from vertex_outreach.operations.panel import is_va_reader

	items = describe(open_rows(leads=leads), user)
	if is_va_reader(user):
		return [{**i, "buttons": []} for i in items]
	if is_manager(user):
		return items
	return [i for i in items if i["type"] not in OPERATIONS_TYPES]


# Answering
# ---------


class Answer:
	"""What one answer changed, kept on the item for Undo."""

	def __init__(self, check, main: str):
		self.check, self.main = check, main
		self.fields: dict[str, dict] = {}  # {doctype/name: {field: before}}
		self.wins: list[str] = []
		self.events: list[str] = []
		self.already: str | None = None  # "already recorded ..." when the answer needed no new win

	def set(self, doctype: str, name: str, values: dict):
		before = frappe.db.get_value(doctype, name, list(values), as_dict=True) or {}
		changed = {k: v for k, v in values.items() if before.get(k) != v}
		if not changed:
			return
		key = f"{doctype}/{name}"
		kept = self.fields.setdefault(key, {})
		for k in changed:
			kept.setdefault(k, before.get(k))
		frappe.db.set_value(doctype, name, changed, update_modified=False)

	def event(self, event_type: str, description: str, reason: str = "", **extra):
		before = set(frappe.get_all("Company Event", filters={"lead": self.main}, pluck="name"))
		log_event(self.main, event_type, description, reason, **extra)
		self.events += [n for n in frappe.get_all("Company Event", filters={"lead": self.main}, pluck="name")
			if n not in before]

	def status_forward(self, status: str, reason: str):
		before = frappe.db.get_value(CONTACT, self.main, "company_status")
		names = set(frappe.get_all("Company Event", filters={"lead": self.main}, pluck="name"))
		advance_status(self.main, status, reason)
		after = frappe.db.get_value(CONTACT, self.main, "company_status")
		if after != before:
			self.fields.setdefault(f"{CONTACT}/{self.main}", {}).setdefault("company_status", before)
			self.events += [n for n in frappe.get_all("Company Event", filters={"lead": self.main}, pluck="name")
				if n not in names]

	def as_json(self) -> str:
		return json.dumps({"fields": self.fields, "wins": self.wins, "events": self.events,
			"at": str(now_datetime()), "by": frappe.session.user}, default=str)


def _fullname():
	return frappe.utils.get_fullname(frappe.session.user)


def _team():
	from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

	return team_of_user(frappe.session.user)


def _forward_ok(field: str, current, value) -> bool:
	"""Never downgrade: Signed never back to Sent, an activated portal never back."""
	order = FORWARD_FIELDS.get(field)
	if not order:
		return True
	cur = order.index(current) if current in order else 0
	return value in order and order.index(value) >= cur


def _win(ans: Answer, win_type: str, note: str) -> dict:
	from vertex_outreach.operations import quick, wins
	from vertex_outreach.operations.distribute import credited_win

	# already won (E2): confirm and close with no new win; another team's win is a question for Operations
	existing = credited_win(ans.main, win_type)
	if existing:
		field, value = ("sla_status", "Signed") if win_type == wins.SLA_SIGNED else ("portal_status", "Account activated")
		if frappe.db.get_value(CONTACT, ans.main, field) != value:
			ans.set(CONTACT, ans.main, {field: value})
		mine = _team()
		if existing.team and mine and existing.team != mine:
			_ownership_question(ans.main, existing, win_type)
			ans.already = _("already recorded for another team; Operations will check who it counts for")
		else:
			ans.already = _("already recorded on {0}, no new win").format(_uk(existing.win_date))
		return {"ok": True, "state": "already"}
	result = quick.mark(ans.main, win_type, None)
	if result.get("ok"):
		latest = frappe.get_all("Partner Win", filters={"partner": ans.main, "win_type": win_type,
			"credited_to": frappe.session.user}, order_by="creation desc", limit=1, pluck="name")
		ans.wins += latest
		if result["state"] == "done":
			field, value = ("sla_status", "Signed") if win_type == wins.SLA_SIGNED else ("portal_status", "Account activated")
			ans.set(CONTACT, ans.main, {field: value})
	elif result.get("state") == "done":
		pass  # already counted for this team: the answer still stands
	else:
		frappe.throw(result.get("message") or _("That didn't work."))
	return result


def _ownership_question(main: str, win, win_type: str):
	"""Another team's win answered as ours: one Ownership item for Operations (never twice)."""
	from vertex_outreach.operations.setup import team_labels

	vid = f"WIN-{win.name}-{_team() or ''}"
	if frappe.db.exists(CHECK, {"vertex_id": vid}):
		return
	labels = team_labels()
	frappe.get_doc({"doctype": CHECK, "vertex_id": vid, "lead": main,
		"company": frappe.db.get_value(CONTACT, main, "organization"), "kind": "Ownership",
		"category": "Win claimed by two teams", "severity": "Medium", "owner_type": "Operations", "status": CHECK_OPEN,
		"problem": _("{0} answered \"{1}\", but it is recorded for {2}.").format(labels.get(_team(), _team()),
			_(win_type), labels.get(win.team, win.team)),
		"recommended_resolution": _("Decide which team it counts for.")}).insert(ignore_permissions=True)


def apply(ans: Answer, kind: str, action: str, note: str, value: str | None) -> str:
	"""Do what the answer says; returns the plain "what" for the timeline."""
	from vertex_outreach.operations import wins

	main = ans.main
	head = frappe.db.get_value(CONTACT, main, ["sla_status", "portal_status", "company_status", "owner_type",
		"owner_team", "email", "whatsapp", "whatsapp_country"], as_dict=True)
	today = getdate(now_datetime())

	if action == A.NOT_A_PROBLEM:
		return _("Not a problem")
	if action in (A.KEEP, A.NOT_NEEDED):
		return _(LABELS[action])
	if action == A.RESOLVE:
		return note

	if action == A.SIGNED:
		_win(ans, wins.SLA_SIGNED, note)
		return _("SLA signed ({0})").format(ans.already) if ans.already else _("SLA signed")
	if action == A.SENT:
		if head.sla_status == "Signed":
			return _("SLA sent (it is already signed, so it stays signed)")
		values = {"sla_last_sent": today, "sla_sent_by": _fullname()}
		if head.sla_status != "Sent":
			values["sla_status"] = "Sent"
		if not frappe.db.get_value(CONTACT, main, "sla_first_sent"):
			values["sla_first_sent"] = today
		ans.set(CONTACT, main, values)
		ans.event("SLA sent", _("{0}: the SLA was sent").format(_fullname()), note, team=_team())
		ans.status_forward("SLA sent", _("SLA sent"))
		return _("SLA sent, not signed yet")
	if action == A.NOT_SENT:
		if head.sla_status in ("Signed", "Sent"):
			return _("Not sent (kept as {0}: statuses never go back)").format(_(head.sla_status))
		ans.set(CONTACT, main, {"sla_status": "Not started"})
		return _("SLA not sent yet")

	if action == A.FOLLOW_UP_SENT:
		ans.event("Follow-up sent", note or _("Follow-up sent"), "", team=_team())
		ans.set(CONTACT, main, {"last_contacted_on": now_datetime(), "last_activity_date": today})
		return _("Follow-up sent")
	if action == A.PORTAL_GIVEN:
		_win(ans, wins.PORTAL_GIVEN, note)
		return _("Portal given ({0})").format(ans.already) if ans.already else _("Portal given")
	if action == A.ADD_CONTACT:
		return add_contact(ans, head, value or "")

	if action == A.USE_FIX:
		fix = parse_fix(ans.check.recommended_resolution)
		if not fix:
			frappe.throw(_("The suggested fix can't be applied automatically. Use Resolve instead."))
		field, fix_value = fix
		current = frappe.db.get_value(CONTACT, main, field)
		if field == "company_status":
			ans.status_forward(fix_value, _("Suggested fix"))
		elif field in FORWARD_FIELDS and not _forward_ok(field, current, fix_value):
			return _("Kept {0} as {1}: statuses never go back").format(field.replace("_", " "), current)
		elif field in ("email", "whatsapp"):
			return add_contact(ans, head, fix_value)
		else:
			ans.set(CONTACT, main, {field: fix_value})
		return _("Suggested fix used: {0} → {1}").format(field.replace("_", " "), fix_value)

	if action in (A.KEEP_OWNER, A.MOVE, A.TO_OPERATIONS):
		return ownership(ans, head, action, value, note)

	if action == A.NOT_COMPANY:
		ans.set(CONTACT, main, {"not_a_company": 1})
		return _("Not a company: hidden and left out of every count")
	if action == A.REAL_PARTNER:
		ans.set(CONTACT, main, {"not_a_company": 0})
		return _("It is a real partner")
	frappe.throw(_("Unknown answer."))


def add_contact(ans: Answer, head, text: str) -> str:
	from vertex_outreach.identifiers import normalize_email, normalize_phone

	text = (text or "").strip()
	if not text:
		frappe.throw(_("Type an email or a WhatsApp number."))
	if "@" in text:
		clean = normalize_email(text)
		if not clean:
			frappe.throw(_("That email doesn't look right."))
		field = "email"
	else:
		phone = normalize_phone(text, head.whatsapp_country or None)
		if not phone.e164:
			frappe.throw(_("Type the WhatsApp number with its country code, like +256 772 123456."))
		clean, field = phone.e164, "whatsapp"
	other = frappe.db.get_value(CONTACT, {field: clean, "name": ["!=", ans.main]}, "name")
	if other and company_groups.main_of(other) != ans.main:
		frappe.throw(_("Another company already has this {0}.").format(_("email") if field == "email" else _("number")))
	if head.get(field):
		frappe.throw(_("This company already has a {0}; edit it on the company if it is wrong.").format(
			_("email") if field == "email" else _("WhatsApp number")))
	ans.set(CONTACT, ans.main, {field: clean})
	return _("Added {0}").format(clean)


def ownership(ans: Answer, head, action: str, team: str | None, note: str) -> str:
	from vertex_outreach.central.constants import BASIS_MANAGER, OPERATIONS, OWNER_TEAM
	from vertex_outreach.central.owner import owner_line

	if not is_manager():
		raise frappe.PermissionError(_("Only Operations decide who owns a company."))
	labels = _labels()
	ans.set(CONTACT, ans.main, {"ownership_check": 0})
	if action == A.KEEP_OWNER:
		return _("Kept with {0}").format(owner_line(head, labels))
	if action == A.MOVE and not (team and frappe.db.exists("Team", team)):
		frappe.throw(_("Choose the team."))
	new_type, new_team = (OWNER_TEAM, team) if action == A.MOVE else (OPERATIONS, None)
	before = frappe.db.get_value(CONTACT, ans.main, ["owner_type", "owner_team", "owner_basis", "owner_evidence",
		"owner_since"], as_dict=True)
	evidence = _("changed by {0} on {1}: {2}").format(_fullname(), _uk(now_datetime()), note or _("Needs checking"))
	ans.set(CONTACT, ans.main, {"owner_type": new_type, "owner_team": new_team, "owner_basis": BASIS_MANAGER,
		"owner_evidence": evidence, "owner_since": getdate(now_datetime())})
	after = frappe._dict(before, owner_type=new_type, owner_team=new_team)
	ans.event("Owner changed", _("{0} → {1}").format(owner_line(before, labels), owner_line(after, labels)), note)
	return _("Moved to {0}").format(labels.get(team, team)) if action == A.MOVE else _("Given to Operations")


def _close(check, status: str, action: str, what: str, note: str, undo: str | None):
	check.status = status
	check.resolved_by = frappe.session.user
	check.resolved_on = now_datetime()
	check.resolution_reason = (what + (f" ({note})" if note and note != what else ""))[:1000]
	check.action_taken = action
	check.undo_data = undo
	check.flags.vo_resolving = True
	check.save(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def resolve_needs_checking(name: str, action: str, note: str | None = None, value: str | None = None) -> dict:
	"""Answer one item. Returns {ok, message, undo_until}."""
	check = frappe.get_doc(CHECK, name)
	if not can_answer(check):
		raise frappe.PermissionError(_("This item belongs to another team."))
	if check.status != CHECK_OPEN:
		frappe.throw(_("This item is already answered."), title=_("Already answered"))
	note = (note or "").strip()
	if action in NOTE_NEEDED and not note:
		frappe.throw(_("Say how it was resolved."), title=_("Note needed"))
	if action in CLIENT_ONLY:
		frappe.throw(_("That button opens a form; the item closes when the work is recorded."))
	kind = item_type(check)
	main = company_groups.main_of(check.lead) or check.lead if check.lead else None
	if not main and action not in (A.NOT_A_PROBLEM, A.KEEP, A.RESOLVE, A.NOT_NEEDED):
		frappe.throw(_("This item has no company."))
	allowed = {b["action"] for b in describe([frappe._dict(check.as_dict())])[0]["buttons"]} | {A.NOT_A_PROBLEM}
	if action not in allowed:
		frappe.throw(_("That answer doesn't fit this item."))
	frappe.flags.vo_resolving = name
	try:
		ans = Answer(check, main)
		what = apply(ans, kind, action, note, value) if main else (note or _(LABELS.get(action, action)))
		status = CHECK_NOT_A_PROBLEM if action in (A.NOT_A_PROBLEM, A.REAL_PARTNER) else CHECK_RESOLVED
		if main:
			ans.event("Needs checking resolved", _("Resolved: {0} ({1})").format(what, check.vertex_id or check.name),
				note)
		_close(check, status, action, what, note, ans.as_json())
		if main:
			changes.touch(main, "check")
			close_answered(main, check.name)
	finally:
		frappe.flags.vo_resolving = None
	return {"ok": True, "message": _("Saved: {0}").format(what),
		"undo_until": str(now_datetime() + timedelta(minutes=UNDO_MINUTES))}


@frappe.whitelist(methods=["POST"])
def resolve_many(names=None, action: str | None = None, note: str | None = None) -> dict:
	"""Operations' "same answer for all selected" on the Fix list."""
	if not is_manager():
		raise frappe.PermissionError
	names = frappe.parse_json(names) if isinstance(names, str) else (names or [])
	done, skipped = 0, []
	for name in names[:500]:
		frappe.db.savepoint("vo_many")
		try:
			resolve_needs_checking(name, action, note)
			done += 1
		except Exception as e:  # one item that doesn't fit never stops the rest
			frappe.db.rollback(save_point="vo_many")
			frappe.clear_messages()
			skipped.append({"name": name, "why": str(e) or e.__class__.__name__})
	return {"ok": True, "done": done, "skipped": skipped,
		"message": _("{0} answered, {1} skipped").format(done, len(skipped))}


@frappe.whitelist(methods=["POST"])
def undo_needs_checking(name: str) -> dict:
	"""Put back what an answer changed, within 10 minutes, and reopen the item."""
	check = frappe.get_doc(CHECK, name)
	if check.status == CHECK_OPEN or not check.undo_data:
		frappe.throw(_("There is nothing to undo."))
	data = json.loads(check.undo_data)
	if data.get("by") != frappe.session.user and not is_manager():
		raise frappe.PermissionError(_("Only who answered it, or Operations, can undo it."))
	if now_datetime() - get_datetime(data["at"]) > timedelta(minutes=UNDO_MINUTES):
		frappe.throw(_("Undo is only possible for {0} minutes.").format(UNDO_MINUTES), title=_("Too late"))
	main = company_groups.main_of(check.lead) or check.lead if check.lead else None
	frappe.flags.vo_resolving = name
	try:
		for win in data.get("wins") or []:
			if frappe.db.exists("Partner Win", win):
				doc = frappe.get_doc("Partner Win", win)
				doc.flags.vo_undo = True
				doc.delete(ignore_permissions=True)
		for key, values in (data.get("fields") or {}).items():
			doctype, docname = key.split("/", 1)
			if frappe.db.exists(doctype, docname):
				frappe.db.set_value(doctype, docname, values, update_modified=False)
		for event in data.get("events") or []:
			if frappe.db.exists("Company Event", event):
				frappe.delete_doc("Company Event", event, ignore_permissions=True)
		for closed in data.get("auto_closed") or []:
			if frappe.db.get_value(CHECK, closed, "status") != CHECK_OPEN:
				frappe.db.set_value(CHECK, closed, {"status": CHECK_OPEN, "resolved_by": None, "resolved_on": None,
					"resolution_reason": None, "action_taken": None}, update_modified=False)
		what = check.resolution_reason
		check.update({"status": CHECK_OPEN, "resolved_by": None, "resolved_on": None, "resolution_reason": None,
			"action_taken": None, "undo_data": None})
		check.save(ignore_permissions=True)
		if main:
			log_event(main, "Needs checking undone", _("Undone: {0} ({1})").format(what, check.vertex_id or check.name))
			changes.touch(main, "check")
	finally:
		frappe.flags.vo_resolving = None
	return {"ok": True, "message": _("Undone.")}


# Closing by itself
# -----------------
# evidence -> the item types (and follow-up flavours) it answers

CLOSES = {
	"meeting": {FOLLOW_UP: (None, SEND_SLA)},
	"contact": {FOLLOW_UP: (None,)},
	"sla_sent": {FOLLOW_UP: (SEND_SLA,)},
	"sla": {SLA_UNCLEAR: "*", FOLLOW_UP: (None, SEND_SLA)},
	"portal": {FOLLOW_UP: (PORTAL_PENDING,)},
	"details": {FOLLOW_UP: (CONTACT_MISSING,)},
}
EVIDENCE_WORDS = {"meeting": "a meeting", "contact": "a contact", "sla_sent": "the SLA was sent",
	"sla": "the SLA is signed", "portal": "portal access", "details": "the contact details"}


def close_by_evidence(lead: str | None, evidence: str, day=None, what: str = "", keep: str | None = None,
	any_date: bool = False) -> list[str]:
	"""Close the company's open items this evidence answers (dated on or after the item), each
	with a Company Event saying it was closed automatically and why."""
	if not lead or frappe.flags.vo_central_import or frappe.flags.in_import:
		return []
	main = company_groups.main_of(lead) or lead
	rows = open_rows(leads=company_groups.members(main) or [main], limit=200)
	if not rows:
		return []
	day = getdate(day) if day else _today()
	f = facts([main]).get(main) or frappe._dict()
	wanted = CLOSES.get(evidence, {})
	closed = []
	for r in rows:
		if r.name in (keep, frappe.flags.vo_resolving):
			continue
		kind = item_type(r)
		flavours = wanted.get(kind)
		if not flavours:
			continue
		flav = flavour(r, f) if kind == FOLLOW_UP else None
		if flavours != "*" and flav not in flavours:
			continue
		if kind == FOLLOW_UP and flav == CONTACT_MISSING and not (f.get("email") and f.get("whatsapp")):
			continue
		if not any_date and day < getdate(r.creation):
			continue
		doc = frappe.get_doc(CHECK, r.name)
		why = _("Closed automatically: {0} on {1}").format(_(EVIDENCE_WORDS[evidence]), _uk(day)) + (
			f" ({what})" if what else "")
		_close(doc, CHECK_RESOLVED, "Closed automatically", why, "", None)
		log_event(main, "Needs checking closed automatically", f"{doc.vertex_id or doc.name}: {doc.problem or ''}"[:500],
			why)
		closed.append(doc.name)
	return closed


def close_answered(main: str, answered: str):
	"""After an answer: close the other items the change answered, remembered for Undo."""
	head = facts([main]).get(main) or {}
	closed = []
	data_events = frappe.get_all("Company Event", filters={"lead": main, "creation": [">=", now_datetime() - timedelta(
		seconds=30)]}, pluck="event_type")
	if head.get("signed"):
		closed += close_by_evidence(main, "sla", keep=answered, any_date=True)
	if head.get("portal"):
		closed += close_by_evidence(main, "portal", keep=answered, any_date=True)
	if "SLA sent" in data_events:
		closed += close_by_evidence(main, "sla_sent", keep=answered, any_date=True)
	if "Follow-up sent" in data_events:
		closed += close_by_evidence(main, "contact", keep=answered, any_date=True)
	if head.get("email") and head.get("whatsapp"):
		closed += close_by_evidence(main, "details", keep=answered, any_date=True)
	if closed:
		raw = frappe.db.get_value(CHECK, answered, "undo_data")
		if raw:
			data = json.loads(raw)
			data["auto_closed"] = closed
			frappe.db.set_value(CHECK, answered, "undo_data", json.dumps(data, default=str), update_modified=False)
	return closed


# from the shared after-change hook (central/changes.py)
def on_change(doctype: str, doc):
	if frappe.flags.vo_central_import or frappe.flags.in_import or doc.get("is_imported"):
		return
	if not frappe.db.sql("select 1 from `tabNeeds Checking` where `status` = %s limit 1", CHECK_OPEN):
		return  # nothing open anywhere
	if doctype == "Meeting Log":
		if doc.get("removed_from_source") or doc.get("status") not in ("Done", "Upcoming"):
			return
		if not (doc.is_new() or doc.has_value_changed("status") or doc.flags.get("vo_new")):
			return
		close_by_evidence(doc.lead, "meeting", doc.meeting_date if doc.status == "Done" else _today(), _(doc.status))
	elif doctype == "Partner Win":
		from vertex_outreach.operations import wins

		if doc.get("removed_from_source") or doc.get("duplicate_of") or wins.win_status(doc) != wins.COUNTED:
			return
		close_by_evidence(doc.partner, "sla" if doc.win_type == wins.SLA_SIGNED else "portal", doc.win_date,
			_(doc.win_type))
	elif doctype == "Company Event":
		if doc.get("event_type") == "SLA sent":
			close_by_evidence(doc.lead, "sla_sent", doc.event_date, _("SLA sent"))
		elif doc.get("event_type") in ("Contact recorded", "Follow-up sent") or doc.get("direction"):
			close_by_evidence(doc.lead, "contact", doc.event_date, _(doc.event_type))
	elif doctype == "Outreach Contact":
		if doc.flags.in_insert:
			return
		if doc.has_value_changed("sla_status") and doc.sla_status == "Signed":
			close_by_evidence(doc.name, "sla", _today(), _("SLA signed"))
		if doc.has_value_changed("portal_status") and doc.portal_status == "Account activated":
			close_by_evidence(doc.name, "portal", _today(), _("Portal given"))
		if doc.has_value_changed("email") or doc.has_value_changed("whatsapp"):
			close_by_evidence(doc.name, "details", _today())


# Lists
# -----


def _scope_teams(user=None) -> list[str] | None:
	"""None for Operations (every team), else the viewer's teams."""
	if is_manager(user):
		return None
	from vertex_outreach.operations.panel import my_teams

	return sorted(my_teams(user))


def answer_count(user: str | None = None) -> int:
	"""How many items wait for this person's team (the sidebar and My Work's header); 0 for
	Operations, who use the Fix list."""
	teams = _scope_teams(user)
	if not teams:
		return 0
	return sum(1 for r in open_rows(teams=teams) if item_type(r) not in OPERATIONS_TYPES)


@frappe.whitelist()
def get_my_answers() -> dict:
	"""My Work's "Needs your answer"."""
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.company import COMPANY_ROLES

	only_for(COMPANY_ROLES)
	teams = _scope_teams()
	if teams is None:
		return {"items": [], "count": 0, "operations": True}
	items = team_items(teams)
	return {"items": items[:100], "count": len(items)}


@frappe.whitelist()
def get_fix_list(kind: str | None = None, team: str | None = None, severity: str | None = None,
	limit: int = 300) -> dict:
	"""Operations' Fix list, with filters and counts."""
	if not is_manager():
		raise frappe.PermissionError
	filters = {}
	if kind:
		filters["kind"] = kind
	if severity:
		filters["severity"] = severity
	if team == "Operations":
		filters["owner_type"] = "Operations"
	elif team == "Unassigned":
		filters["owner_type"] = ["in", ["Unassigned", ""]]
	elif team:
		filters["owner_team"] = team
	rows = open_rows(filters=filters, limit=5000)
	counts = frappe.db.sql("""select `kind`, count(*) as n from `tabNeeds Checking` where `status` = %s
		group by `kind`""", CHECK_OPEN, as_dict=True)
	items = describe(rows)
	from vertex_outreach.operations.setup import teams

	labels = _labels()
	return {
		"items": items[: int(limit)],
		"total": len(items),
		"counts": {r.kind or "": r.n for r in counts},
		"teams": [{"team": t, "label": labels.get(t, t)} for t in teams()],
		"kinds": ["Data problem", "Follow-up", "SLA unclear", "Ownership"],
	}
