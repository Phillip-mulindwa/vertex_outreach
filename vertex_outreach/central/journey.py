# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The follow-up journey after a meeting (workstream C): Follow-up email -> WhatsApp group -> Second meeting
(if needed) -> SLA sent -> SLA signed -> Portal access.

Every step is read from the records (central/recompute.gather, lifecycle.steps_done), never ticked by hand:
doing a step writes the record it stands for (the held meeting's follow_up_email_sent / whatsapp_group_created,
the company's SLA fields, a counted win) and recompute moves the card on, closing what it answers. Snooze and
Not interested are the only things a card can do besides its next step."""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint

from vertex_outreach import company_groups
from vertex_outreach import lifecycle as L
from vertex_outreach.central.constants import CONTACT

MEETING = "Meeting Log"
SNOOZE_DAYS = 3
BATCH_STEPS = (L.STEP_EMAIL, L.STEP_WHATSAPP)
MAX_BATCH = 200
# the step -> what its button does
ACTIONS = {
	L.STEP_EMAIL: "email",
	L.STEP_WHATSAPP: "whatsapp",
	L.STEP_SECOND: "log_meeting",
	L.STEP_SLA_SENT: "sla_sent",
	L.STEP_SLA_SIGNED: "sla_signed",
	L.STEP_PORTAL: "portal_given",
}
BUTTONS = {
	L.STEP_EMAIL: "Follow-up email sent",
	L.STEP_WHATSAPP: "WhatsApp group created",
	L.STEP_SECOND: "Log the second meeting",
	L.STEP_SLA_SENT: "SLA sent",
	L.STEP_SLA_SIGNED: "SLA signed",
	L.STEP_PORTAL: "Portal given",
}


def journeys(mains: list[str], day=None) -> dict[str, dict]:
	"""{main: {"steps": [{"step", "label", "done", "optional"}], "next": {...} | None, "whatsapp", "stage"}}
	for these companies, in the same handful of queries recompute uses."""
	from vertex_outreach.central.recompute import gather, today

	from vertex_outreach.central.owner import is_manager

	day = day or today()
	manager = is_manager()
	out = {}
	for main, (facts, head) in gather(mains, day).items():
		stage = L.stage(facts, head.lifecycle_stage)
		done = L.steps_done(facts)
		step = L.next_step(facts, stage)
		due = L.due_date(facts, step, day)
		out[main] = {
			"stage": stage,
			"whatsapp": bool(facts.whatsapp_group),
			"steps": [{"step": s, "label": _(s), "done": bool(done[s]), "optional": L.is_optional(facts, s)}
				for s in L.JOURNEY] if L.rank(stage) >= L.rank(L.MET) and stage not in L.SIDE_STATES else [],
			"next": {"step": step, "action": ACTIONS[step], "label": _(BUTTONS[step]),
				"due": str(due) if due else None, "due_words": _(L.day_words(due, day)) if due else "",
				"overdue": bool(due and due < day)} if step else None,
			"snoozed_until": str(head.snoozed_until) if head.get("snoozed_until") else None,
			# only actions that fit (live, 13 Dec): a signed partner is never "Not interested"; only Operations
			# can record that it stopped working with us, under More
			"signed": L.rank(stage) >= L.rank(L.SLA_SIGNED) and stage not in L.SIDE_STATES,
			"can_end": manager and L.rank(stage) >= L.rank(L.SLA_SIGNED) and stage not in L.SIDE_STATES,
			"ended": bool(facts.partner_ended),
		}
	return out


def journey(lead: str) -> dict | None:
	main = company_groups.main_of(lead) or lead
	return journeys([main]).get(main)


def _check_can_work(main: str):
	"""The owning team or Operations (the panel's rule); a plain refusal that offers Take otherwise."""
	from vertex_outreach.central import take
	from vertex_outreach.operations import panel

	head = panel._head(main)
	if panel.owns(head):
		return head
	if take.can_take(head):
		raise frappe.PermissionError(_("Your team doesn't own this company yet. Use \"Take this company\" on it "
			"first, then this works straight away."))
	raise frappe.PermissionError(_("Only the team that owns this company, or Operations, can do this."))


def _latest_held(main: str) -> str | None:
	records = company_groups.members(main) or [main]
	found = frappe.get_all(MEETING, filters={"lead": ["in", records], "status": "Done", "removed_from_source": 0},
		pluck="name", order_by="meeting_date desc, creation desc", limit=1)
	return found[0] if found else None


def _mark_meeting(main: str, step: str) -> str:
	"""Write the step on the latest held meeting (its own hooks recompute the company); a Company Event says
	who did it. A company met before the system (no held meeting here) gets the event only."""
	from vertex_outreach.central.owner import log_event
	from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

	name = _latest_held(main)
	who = frappe.utils.get_fullname(frappe.session.user)
	if name:
		doc = frappe.get_doc(MEETING, name)
		if step == L.STEP_EMAIL:
			doc.follow_up_email_sent = 1
			if doc.follow_up in (None, "", "Pending"):
				doc.follow_up = "Sent"
		else:
			doc.whatsapp_group_created = 1
		doc.flags.ignore_permissions = True
		doc.save()
	event = "Follow-up email sent" if step == L.STEP_EMAIL else "WhatsApp group created"
	log_event(main, event, _("{0} marked: {1}").format(who, _(event).lower()), team=team_of_user(frappe.session.user),
		direction="Vertex to Partner")
	return _(event)


def do(main: str, step: str, note: str = "", win_date: str | None = None) -> dict:
	"""Do one journey step for a company the caller may work on."""
	from vertex_outreach.central import changes
	from vertex_outreach.central.recompute import recompute_company
	from vertex_outreach.operations import panel

	head = _check_can_work(main)
	if step in (L.STEP_EMAIL, L.STEP_WHATSAPP):
		message = _("{0}: {1}.").format(head.organization or main, _mark_meeting(main, step))
		result = {"ok": True, "message": message}
	elif step == L.STEP_SLA_SENT:
		result = {"ok": True, "message": panel.mark_sla_sent(main, note)}
	elif step in (L.STEP_SLA_SIGNED, L.STEP_PORTAL):
		result = panel.mark_win(main, ACTIONS[step], win_date, note)
	else:
		frappe.throw(_("Log the meeting itself to do this step."))
	changes.touch(main, ACTIONS[step], recompute=False)
	from vertex_outreach.central.actions import close_covered

	close_covered(main, _(step))  # one question per thing: the step answers the old items about it
	recompute_company(main)
	result["journey"] = journey(main)
	return result


@frappe.whitelist(methods=["POST"])
def do_next_step(lead: str, step: str, note: str | None = None, win_date: str | None = None) -> dict:
	"""The card's one "Next step" button."""
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.company import COMPANY_ROLES

	only_for(COMPANY_ROLES)
	if step not in ACTIONS:
		frappe.throw(_("Unknown step."))
	main = company_groups.main_of(lead) or lead
	if not frappe.db.exists(CONTACT, main):
		raise frappe.DoesNotExistError(_("This company isn't in the system."))
	return do(main, step, (note or "").strip(), win_date)


@frappe.whitelist(methods=["POST"])
def do_step_many(leads: str | list, step: str) -> dict:
	"""Batch (C6): tick several companies -> "Follow-up emails sent" / "WhatsApp groups created". Each company
	is checked on its own; the ones that can't be done are listed with the reason."""
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.company import COMPANY_ROLES

	only_for(COMPANY_ROLES)
	if step not in BATCH_STEPS:
		frappe.throw(_("Only follow-up emails and WhatsApp groups can be marked for several companies at once."))
	leads = frappe.parse_json(leads) if isinstance(leads, str) else leads
	mains = list(dict.fromkeys(company_groups.main_of(x) or x for x in (leads or []) if x))[:MAX_BATCH]
	done, skipped = [], []
	for main in mains:
		frappe.db.savepoint("vo_step")  # one company's refusal never undoes the others
		try:
			do(main, step)
			done.append(main)
		except (frappe.PermissionError, frappe.ValidationError) as e:
			frappe.db.rollback(save_point="vo_step")
			frappe.clear_last_message()
			skipped.append({"id": main, "why": str(e) or _("Not allowed")})
	label = _("follow-up emails sent") if step == L.STEP_EMAIL else _("WhatsApp groups created")
	return {"done": done, "skipped": skipped,
		"message": _("{0} {1}.").format(len(done), label) + (_(" {0} skipped.").format(len(skipped)) if skipped else "")}


@frappe.whitelist(methods=["POST"])
def snooze(lead: str, days: int | str = SNOOZE_DAYS) -> dict:
	"""Hide the card from Due today / Overdue for a few days (C4); it comes back by itself."""
	from vertex_outreach.central.owner import log_event
	from vertex_outreach.central.recompute import recompute_company, today

	main = company_groups.main_of(lead) or lead
	_check_can_work(main)
	until = today() + timedelta(days=min(max(cint(days) or SNOOZE_DAYS, 1), 30))
	frappe.db.set_value(CONTACT, main, "snoozed_until", until, update_modified=False)
	log_event(main, "Snoozed", _("Snoozed until {0}").format(until.strftime("%-d %b")))
	recompute_company(main)
	return {"message": _("Snoozed until {0}.").format(until.strftime("%-d %b")), "until": str(until)}


@frappe.whitelist(methods=["POST"])
def not_interested(lead: str, note: str | None = None) -> dict:
	"""The partner said no (C4): Declined. Never downgrades a signed company."""
	from vertex_outreach.central.owner import log_event
	from vertex_outreach.central.recompute import recompute_company

	main = company_groups.main_of(lead) or lead
	head = _check_can_work(main)
	stage = frappe.db.get_value(CONTACT, main, "lifecycle_stage")
	if L.rank(stage) >= L.rank(L.SLA_SIGNED) or head.sla_status == "Signed":
		frappe.throw(_("This company has signed, so it can't be marked not interested. Ask Operations if it "
			"has really ended."), title=_("Already signed"))
	before = head.company_status
	frappe.db.set_value(CONTACT, main, "company_status", "Declined", update_modified=False)
	log_event(main, "Not interested", _("{0} → Declined").format(before or "New"), (note or "").strip(),
		direction="Partner to Vertex")
	recompute_company(main)
	return {"message": _("{0} marked not interested.").format(head.organization or main)}


@frappe.whitelist(methods=["POST"])
def partner_stopped(lead: str, reason: str | None = None) -> dict:
	"""Operations: a signed partner stopped working with us. The company shows as Declined from now on; the
	wins stay counted where and when they were won (P5). A reason is needed; Undo (partner_back) clears it."""
	from vertex_outreach.central.owner import is_manager, log_event
	from vertex_outreach.central.recompute import recompute_company

	if not is_manager():
		raise frappe.PermissionError(_("Only Operations can record that a partner stopped working with us."))
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Say why the partnership ended."), title=_("Reason needed"))
	main = company_groups.main_of(lead) or lead
	head = frappe.db.get_value(CONTACT, main, ["organization", "lifecycle_stage", "partner_ended"], as_dict=True)
	if not head:
		raise frappe.DoesNotExistError(_("This company isn't in the system."))
	if head.partner_ended:
		return {"message": _("Already recorded.")}
	frappe.db.set_value(CONTACT, main, "partner_ended", 1, update_modified=False)
	log_event(main, "Partner stopped working with us", _("{0} → Declined").format(head.lifecycle_stage or ""),
		reason)
	recompute_company(main)
	return {"message": _("{0}: recorded as no longer working with us.").format(head.organization or main),
		"undo": True}


@frappe.whitelist(methods=["POST"])
def partner_back(lead: str) -> dict:
	"""Operations: undo "Partner stopped working with us" (or the partner came back)."""
	from vertex_outreach.central.owner import is_manager, log_event
	from vertex_outreach.central.recompute import recompute_company

	if not is_manager():
		raise frappe.PermissionError(_("Only Operations can change this."))
	main = company_groups.main_of(lead) or lead
	if not frappe.db.get_value(CONTACT, main, "partner_ended"):
		return {"message": _("Nothing to undo.")}
	frappe.db.set_value(CONTACT, main, {"partner_ended": 0, "lifecycle_stage": None}, update_modified=False)
	log_event(main, "Partner working with us again", _("Partner stopped working with us: undone"))
	recompute_company(main)
	return {"message": _("Undone: a partner again.")}


MET_ONWARDS = (L.MET, L.FOLLOWING_UP, L.SLA_SENT, L.SLA_SIGNED, L.PORTAL_ACTIVE)


@frappe.whitelist()
def without_step(team: str, step: str = L.STEP_WHATSAPP, limit: int | str = 200) -> dict:
	"""The team's met companies still missing a WhatsApp group (or the follow-up email), for the batch panel
	(C5, C6). Operations see any team; a team user their own."""
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.company import COMPANY_ROLES
	from vertex_outreach.operations.scope import is_team_user, record_teams
	from vertex_outreach.operations.setup import display_team

	only_for(COMPANY_ROLES)
	if is_team_user() and team not in record_teams():
		raise frappe.PermissionError(_("You can only see your own team's companies."))
	if step not in BATCH_STEPS:
		frappe.throw(_("Unknown step."))
	filters = {"owner_type": "Team", "owner_team": team, "lifecycle_stage": ["in", MET_ONWARDS]}
	rows = frappe.get_all(CONTACT, filters=filters, fields=["name", "organization", "vertex_id", "met_on",
		"lifecycle_stage", "company_group", "whatsapp_group", "next_step"], order_by="met_on desc, name asc",
		limit=min(cint(limit) or 200, 500))
	rows = [r for r in rows if not r.company_group or r.company_group == r.name]
	if step == L.STEP_WHATSAPP:
		rows = [r for r in rows if not r.whatsapp_group]
	else:
		rows = [r for r in rows if r.next_step == L.NEXT_LABELS.get(L.STEP_EMAIL)]
	return {"team": team, "label": display_team(team), "step": step, "rows": [{"id": r.name,
		"company": r.organization or r.name, "vertex_id": r.vertex_id, "met_on": str(r.met_on) if r.met_on else "",
		"stage": r.lifecycle_stage} for r in rows]}
