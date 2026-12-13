# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""My Work's one To do (workstream D): one card per company, name first, with everything it needs from the
team: its open questions (Needs Checking), its next journey step, a no-show to rebook, an SLA waiting for a
signature. Filter chips (Overdue, Due today, No-shows, Follow-ups, SLAs, Data checks, Ownership), 10 cards at a time,
and a stable order: overdue, due today, no-shows, questions by severity, waiting, cold; then by due date and
name, so cards never swap places on a refresh.

Everything is read from the records in a handful of queries; the cards' buttons are the same whitelisted
actions the company panel uses (central/actions, central/journey), so answering here moves every number."""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, getdate

from vertex_outreach import lifecycle as L
from vertex_outreach.central.constants import CONTACT

PAGE = 10
NO_SHOW_DAYS = 30
CHIPS = ("overdue", "due_today", "no_shows", "follow_ups", "slas", "data", "ownership")
CHIP_LABELS = {
	"overdue": "Overdue",
	"due_today": "Due today",
	"no_shows": "No-shows",
	"follow_ups": "Follow-ups",
	"slas": "SLAs",
	"data": "Data checks",
	"ownership": "Ownership",
}
STEP_OF_LABEL = {label: step for step, label in L.NEXT_LABELS.items()}
FOLLOW_UP_STEPS = (L.STEP_EMAIL, L.STEP_WHATSAPP, L.STEP_SECOND)
SLA_STEPS = (L.STEP_SLA_SENT, L.STEP_SLA_SIGNED, L.STEP_PORTAL)
SEVERITY_RANK = {"High": 0, "Medium": 1, "Low": 2}
GONE = (L.DECLINED, L.DO_NOT_CONTACT, L.NOT_A_COMPANY, L.MERGED)


def _rank(card) -> tuple:
	group = card["group"]
	if group == L.OVERDUE:
		first = 0
	elif group == L.DUE_TODAY:
		first = 1
	elif card["no_show"]:
		first = 2
	elif card["questions"]:
		first = 3 + min(SEVERITY_RANK.get(q["severity"], 2) for q in card["questions"])
	elif group == L.WAITING:
		first = 6
	elif group == L.COLD:
		first = 7
	else:
		first = 8
	return (first, card["due"] or "9999-12-31", (card["company"] or "").lower(), card["id"])


def _chips(card) -> list[str]:
	types = {q["type"] for q in card["questions"]}
	out = []
	# "Due today" is due today only; overdue has its own chip (live, 13 Dec)
	if card["group"] == L.OVERDUE:
		out.append("overdue")
	if card["group"] == L.DUE_TODAY:
		out.append("due_today")
	if card["no_show"]:
		out.append("no_shows")
	if card["step"] in FOLLOW_UP_STEPS or "follow_up" in types:
		out.append("follow_ups")
	if card["step"] in SLA_STEPS or card["sla_waiting"] or "sla_unclear" in types:
		out.append("slas")
	if types & {"data", "junk"}:
		out.append("data")
	if "ownership" in types:
		out.append("ownership")
	return out


# What each chip shows on a card: only its own kind of question, and the journey step only where the chip is
# about the step ("Data checks" shows data problems only, never the follow-up beside them)
CHIP_TYPES = {"follow_ups": {"follow_up"}, "slas": {"sla_unclear"}, "data": {"data", "junk"},
	"ownership": {"ownership"}, "no_shows": set()}
CHIP_STEPS = {"follow_ups": FOLLOW_UP_STEPS, "slas": SLA_STEPS}


def as_chip(card: dict, chip: str | None) -> dict:
	if chip not in CHIP_TYPES:
		return card
	c = dict(card)
	c["questions"] = [q for q in card["questions"] if q["type"] in CHIP_TYPES[chip]]
	if card["step"] not in CHIP_STEPS.get(chip, ()):
		c.update(step=None, due=None, due_words="", overdue=False, hide_step=True)
	if chip != "no_shows":
		c["no_show"] = None
	if chip != "slas":
		c["sla_waiting"] = False
	return c


def cards_for(teams: list[str], day=None, user: str | None = None) -> list[dict]:
	"""Every card for these teams, in the stable order, without journeys (added per page)."""
	from vertex_outreach.central import actions as A
	from vertex_outreach.central.recompute import today

	day = day or today()
	cards: dict[str, dict] = {}
	heads = {}

	def card(main, head=None):
		if main not in cards:
			cards[main] = {"id": main, "company": "", "vertex_id": "", "stage": "", "whatsapp": False, "group": None,
				"step": None, "due": None, "questions": [], "no_show": None, "sla_waiting": False}
		return cards[main]

	# the journey: what recompute filed under a My Work group
	for h in frappe.get_all(CONTACT, filters={"owner_type": "Team", "owner_team": ["in", teams or [""]],
		"todo_group": ["in", [L.DUE_TODAY, L.OVERDUE, L.WAITING, L.COLD]]}, fields=["name", "company_group",
		"todo_group", "next_step", "next_step_due"]):
		if h.company_group and h.company_group != h.name:
			continue
		c = card(h.name)
		c["group"] = h.todo_group
		c["step"] = STEP_OF_LABEL.get(h.next_step)
		c["due"] = str(h.next_step_due) if h.next_step_due else None
		c["sla_waiting"] = c["step"] == L.STEP_SLA_SIGNED

	# the team's questions (never an Operations-only one)
	for q in A.team_items(teams, user):
		if q["id"]:
			card(q["id"])["questions"].append(q)

	# no-shows of the last 30 days with nothing booked or held since
	since = day - timedelta(days=NO_SHOW_DAYS)
	shows = frappe.get_all("Meeting Log", filters={"team": ["in", teams or [""]], "status": "No-show",
		"meeting_date": [">=", since], "removed_from_source": 0}, fields=["name", "lead", "meeting_date"],
		order_by="meeting_date desc")
	if shows:
		from vertex_outreach import company_groups

		groups = company_groups.mains_of([s.lead for s in shows if s.lead])
		main_of = {s.lead: groups.get(s.lead) or s.lead for s in shows if s.lead}
		later = frappe.db.sql("""select `lead`, max(`meeting_date`) from `tabMeeting Log`
			where `lead` in %(l)s and `status` in ('Done', 'Upcoming') and `removed_from_source` = 0
			group by `lead`""", {"l": tuple(main_of) or ("",)})
		latest = {}
		for lead, d in later:
			m = main_of.get(lead, lead)
			latest[m] = max(filter(None, [latest.get(m), getdate(d)]))
		for s in shows:
			m = main_of.get(s.lead)
			if not m or (latest.get(m) and latest[m] >= getdate(s.meeting_date)):
				continue
			c = card(m)
			if not c["no_show"]:
				c["no_show"] = {"meeting": s.name, "date": str(s.meeting_date)}

	if not cards:
		return []
	for h in frappe.get_all(CONTACT, filters={"name": ["in", list(cards)]}, fields=["name", "organization",
		"vertex_id", "lifecycle_stage", "whatsapp_group", "snoozed_until", "email", "whatsapp", "country",
		"owner_type", "owner_team"]):
		heads[h.name] = h
	out = []
	for main, c in cards.items():
		h = heads.get(main)
		if not h or h.lifecycle_stage in GONE and not c["questions"]:
			continue
		if c["no_show"] and h.snoozed_until and getdate(h.snoozed_until) > day:
			c["no_show"] = None  # Try again later
		c.update({"company": h.organization or main, "vertex_id": h.vertex_id or "", "stage": h.lifecycle_stage or L.NEW,
			"whatsapp": bool(h.whatsapp_group), "for_log_meeting": {"email": h.email or "", "number": h.whatsapp or "",
			"company": h.organization or "", "country": h.country}})
		if c["step"]:
			c["questions"] = A.without_covered(c["questions"])  # one question per thing
		if c["due"]:
			c["due_words"] = _(L.day_words(getdate(c["due"]), day))
			c["overdue"] = getdate(c["due"]) < day
		c["chips"] = _chips(c)
		if c["chips"] or c["group"]:
			out.append(c)
	out.sort(key=_rank)
	return out


CARDS_SECONDS = 30


def cached_cards(teams: list[str]) -> list[dict]:
	"""cards_for, kept 30 s per person (their buttons depend on who they are) and dropped the moment any company
	changes (changes.bump_todo): a To do of ~300 companies costs ~300 ms to work out (P11)."""
	from vertex_outreach.central.changes import todo_gen

	if frappe.flags.in_test:
		return cards_for(teams)
	key = f"vo_todo_cards|{todo_gen()}|{frappe.session.user}|{'|'.join(sorted(teams))}"
	hit = frappe.cache.get_value(key, expires=True)
	if hit is None:
		hit = cards_for(teams)
		frappe.cache.set_value(key, hit, expires_in_sec=CARDS_SECONDS)
	return [dict(c) for c in hit]


@frappe.whitelist()
def get_todo(chip: str | None = None, start: int | str = 0, limit: int | str = PAGE) -> dict:
	"""One page of the To do: {"cards", "total", "counts": {chip: n}, "chips": [...], "chip", "start", "more"}."""
	from vertex_outreach.central import actions as A
	from vertex_outreach.central.journey import journeys
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.company import COMPANY_ROLES

	only_for(COMPANY_ROLES)
	teams = A._scope_teams()
	if teams is None:
		return {"operations": True, "cards": [], "total": 0, "counts": {}, "chips": []}
	all_cards = cached_cards(teams)
	counts = {k: sum(1 for c in all_cards if k in c["chips"]) for k in CHIPS}
	chip = chip if chip in CHIPS else None
	shown = [c for c in all_cards if chip in c["chips"]] if chip else all_cards
	start, limit = max(cint(start), 0), min(max(cint(limit) or PAGE, 1), 50)
	page = [as_chip(c, chip) for c in shown[start:start + limit]]
	known = journeys([c["id"] for c in page])
	for c in page:
		c["journey"] = known.get(c["id"])
	return {"cards": page, "total": len(shown), "all": len(all_cards), "counts": counts, "chip": chip,
		"chips": [{"key": k, "label": _(CHIP_LABELS[k]), "count": counts[k]} for k in CHIPS],
		"start": start, "more": max(0, len(shown) - start - len(page))}


def count(user: str | None = None) -> int:
	"""How many companies are on the person's To do (the count beside My Work), kept 30 s."""
	from vertex_outreach.central import actions as A

	user = user or frappe.session.user
	teams = A._scope_teams(user)
	if not teams:
		return 0
	key = f"vo_todo_count|{'|'.join(teams)}"
	hit = None if frappe.flags.in_test else frappe.cache.get_value(key)  # the cache outlives a test's rollback
	if hit is not None:
		return hit
	n = len(cards_for(teams, user=user))
	if not frappe.flags.in_test:
		frappe.cache.set_value(key, n, expires_in_sec=30)
	return n


@frappe.whitelist(methods=["POST"])
def sla_chased(lead: str, note: str | None = None) -> dict:
	"""SLA sent, no reply -> Chased (D2): recorded as a contact, and the card waits 3 days for the answer."""
	from vertex_outreach import company_groups
	from vertex_outreach.central.journey import _check_can_work, snooze
	from vertex_outreach.central.owner import log_event
	from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

	main = company_groups.main_of(lead) or lead
	_check_can_work(main)
	log_event(main, "SLA chased", _("{0} chased the SLA").format(frappe.utils.get_fullname()), (note or "").strip(),
		team=team_of_user(frappe.session.user), direction="Vertex to Partner")
	snooze(main)
	from vertex_outreach.central.actions import close_covered

	close_covered(main, _("SLA chased"))
	return {"message": _("Chase recorded. It comes back in 3 days if they haven't signed.")}
