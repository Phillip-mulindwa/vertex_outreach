# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The company panel: click any company name anywhere and see everything about it in a drawer.

One request (get_company_panel), cached 30 seconds per company and viewer, and cleared as soon as
that company changes (central/changes.py). It reads the same payload as the full company page,
so the two always agree.

Who may open it: whoever may open the company page (Operations see every company, teams the
companies they have worked with), and the VA Manager, read only: every company, but no emails,
phone numbers or contact people anywhere in the answer, and no buttons.

Quick actions, for the team that owns the company and for Operations: Mark SLA sent, Mark SLA
signed, Portal given and Add note (Log meeting opens the Log Meeting dialog). Each one writes a
Company Event saying who did what, and statuses only ever move forward."""

import re
import time

import frappe
from frappe import _
from frappe.utils import getdate, now_datetime

from vertex_outreach import company_groups
from vertex_outreach.central import changes, journey, take
from vertex_outreach.central.owner import advance_status, log_event
from vertex_outreach.contacts import CONTACT
from vertex_outreach.meetings import MEETING_ROLES, only_for
from vertex_outreach.operations import company as C
from vertex_outreach.operations import wins
from vertex_outreach.operations.scope import TEAM_LEAD, allowed_teams, paired_teams, sees_everyone
from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

VA_MANAGER = "VA Manager"
PANEL_ROLES = (*C.COMPANY_ROLES, VA_MANAGER)
# any of these already gives a user more than the VA Manager's read-only view
FULLER_ROLES = (*C.COMPANY_ROLES, "Outreach User", "Meeting Logger")
CACHE_SECONDS = 30
TIMELINE_MAX = 60

SLA_SENT, SLA_SIGNED, PORTAL_GIVEN, NOTE, LOG_MEETING = "sla_sent", "sla_signed", "portal_given", "note", "log_meeting"
ACTIONS = (LOG_MEETING, SLA_SENT, SLA_SIGNED, PORTAL_GIVEN, NOTE)
SIGNED_SLA = "Signed"
SENT_SLA = "Sent"
PORTAL_ACTIVATED = "Account activated"
STATUS_SLA_SENT = "SLA sent"

HEAD_FIELDS = ["name", "vertex_id", "organization", "country", "owner_type", "owner_team", "company_status",
	"sla_status", "portal_status", "sla_ref", "mcl_no", "also_met_by", "sla_first_sent", "sla_last_sent",
	"latest_note", "email", "whatsapp"]

# a phone number: 9 or more digits, maybe with spaces, dashes, dots or brackets (dates have 8)
PHONE = re.compile(r"(?<![\w/-])\+?\d(?:[\s\-().]*\d){8,16}(?![\w/-])")
EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
HIDDEN = "•••"


# Who
# ---


def is_va_reader(user: str | None = None) -> bool:
	"""The VA Manager without any role that already gives more: read only, no contact details."""
	user = user or frappe.session.user
	if user == "Administrator":
		return False
	roles = set(frappe.get_roles(user))
	return VA_MANAGER in roles and roles.isdisjoint(FULLER_ROLES)


def my_teams(user: str | None = None) -> set[str]:
	user = user or frappe.session.user
	teams = set(paired_teams(user))
	if team := team_of_user(user):
		teams.add(team)
	if TEAM_LEAD in frappe.get_roles(user):
		teams.update(allowed_teams(user) or [])
	return teams


def owns(head, user: str | None = None) -> bool:
	"""The viewer's team owns the company, or the viewer is Operations."""
	if is_va_reader(user):
		return False
	if sees_everyone(user):
		return True
	return head.owner_type == "Team" and bool(head.owner_team) and head.owner_team in my_teams(user)


def actions_for(head, user: str | None = None) -> list[str]:
	if not owns(head, user):
		return []
	roles = set(frappe.get_roles(user or frappe.session.user))
	admin = (user or frappe.session.user) == "Administrator"
	# only what makes sense now (E5): nothing to send or sign once signed, no portal twice, and no portal before
	# the SLA is signed (the win would be refused with "needs its SLA first": a button that can't work)
	signed = head.get("sla_status") == SIGNED_SLA or head.get("company_status") in C.metrics.SIGNED_STATUSES
	portal = head.get("portal_status") == PORTAL_ACTIVATED
	out = []
	if admin or roles & set(MEETING_ROLES):
		out.append(LOG_MEETING)
	if not signed:
		out.append(SLA_SENT)
	if admin or roles & set(wins.WIN_ROLES):
		out += [a for a, show in ((SLA_SIGNED, not signed), (PORTAL_GIVEN, signed and not portal)) if show]
	out.append(NOTE)
	return out


def check_can_view(lead: str):
	only_for(PANEL_ROLES)
	if not lead or not frappe.db.exists(CONTACT, lead):
		raise frappe.DoesNotExistError(_("This company isn't in the system."))
	if not is_va_reader():
		C.check_can_open(lead)


# Labels
# ------


def owner_text(head) -> str:
	"""The owning team's display name (Team.display_name, P9); "Operations" or "Unassigned" otherwise."""
	if head.owner_type == "Operations":
		return _("Operations")
	if head.owner_type != "Team" or not head.owner_team:
		return _("Unassigned")
	from vertex_outreach.operations.setup import team_labels

	return team_labels().get(head.owner_team) or head.owner_team


# Contact details out, for the VA Manager
# ---------------------------------------

KEEP_AS_IS = {"id", "asked", "name", "lead", "record", "win", "meeting", "date", "vertex_id", "kind", "type"}


def _digits(text: str) -> str:
	return re.sub(r"\D", "", text or "")


def scrub(value, known: set[str], allow: set[str] | frozenset = frozenset()):
	"""`value` with every email and phone number (and the company's own, as typed) hidden, except
	those in `allow` (what the viewer typed in themselves)."""
	if isinstance(value, dict):
		return {k: (v if k in KEEP_AS_IS else scrub(v, known, allow)) for k, v in value.items()}
	if isinstance(value, list | tuple):
		return [scrub(v, known, allow) for v in value]
	if not isinstance(value, str) or not value:
		return value
	allowed_text = {a.lower() for a in allow if a}
	allowed_digits = {_digits(a) for a in allow if a and len(_digits(a)) >= 7}
	for k in known:
		if k and k in value and k.lower() not in allowed_text and _digits(k) not in allowed_digits:
			value = value.replace(k, HIDDEN)
	value = EMAIL.sub(lambda m: m.group(0) if m.group(0).lower() in allowed_text else HIDDEN, value)
	return PHONE.sub(lambda m: m.group(0) if _digits(m.group(0)) in allowed_digits else HIDDEN, value)


# The panel
# ---------


def share_with_vas() -> bool:
	"""Outreach Settings "Share contacts with VAs" (default off, F3)."""
	return bool(frappe.db.get_single_value("Outreach Settings", "share_contacts_with_vas"))


def build(main: str, va: bool, show_contacts: bool | None = None) -> dict:
	show_contacts = not va if show_contacts is None else show_contacts
	d = C.company_payload(main)
	head = frappe.db.get_value(CONTACT, main, HEAD_FIELDS, as_dict=True)
	also = [x.strip() for x in re.split(r"[,;\n]", head.also_met_by or "") if x.strip()] or d.get("also_met_by") or []
	timeline = d["timeline"]
	out = {
		"id": main,
		"vertex_id": d["vertex_id"],
		"company": d["company"],
		"nameless": d.get("nameless", False),
		"country": d["country"] or head.country or "",
		"owner": owner_text(head),
		"owner_kind": d.get("owner_kind"),
		"owner_team": head.owner_team if head.owner_type == "Team" else None,
		"company_status": head.company_status or "New",
		"sla_status": head.sla_status or "",
		"portal_status": head.portal_status or "",
		"sla_ref": head.sla_ref or "",
		"mcl_no": head.mcl_no or "",
		"also_met_by": also,
		"stage": d["stage"],
		"first_contact": d["first_contact"],
		"last_contact": d["last_contact"],
		"contacts": None if not show_contacts else {
			"emails": d["emails"],
			"whatsapps": d["whatsapps"],
			"points": d["contact_points"],
			"main_contact": d["profile"].get("main_contact") or "",
		},
		"checks": d["checks"],
		"attention": d["attention"],
		"warnings": d["warnings"],
		"timeline": timeline[:TIMELINE_MAX],
		"timeline_more": max(0, len(timeline) - TIMELINE_MAX),
		"records": len(d["records"]),
		"can": {
			"actions": [] if va else actions_for(head),
			"take": False if va else take.can_take(head),
			"full_page": not va,
		},
		"journey": None if va else journey.journey(main),
		"read_only": va,
		"for_log_meeting": None if va else {"email": head.email or (d["emails"] or [""])[0],
			"number": head.whatsapp or (d["whatsapps"] or [""])[0], "company": d["company"], "country": head.country},
	}
	if not show_contacts:
		known = set(d["emails"]) | set(d["whatsapps"]) | {p.get("value") for p in d["contact_points"]}
		known |= {d["profile"].get("main_contact") or ""}
		out = scrub(out, {k for k in known if k and len(k) > 3})
	return out


@frappe.whitelist()
def get_company_panel(lead: str | None = None) -> dict:
	check_can_view(lead)
	main = company_groups.main_of(lead) or lead
	va = is_va_reader()
	key, user = changes.panel_key(main), frappe.session.user
	hit = frappe.cache.hget(key, user)
	if hit and time.time() - hit.get("at", 0) < CACHE_SECONDS:
		return hit["data"]
	data = build(main, va, show_contacts=not va or share_with_vas())
	frappe.cache.hset(key, user, {"at": time.time(), "data": data})
	frappe.cache.expire(frappe.cache.make_key(key), CACHE_SECONDS * 4)
	return data


# Quick actions
# -------------


def _head(main: str):
	return frappe.db.get_value(CONTACT, main, HEAD_FIELDS, as_dict=True)


def mark_sla_sent(main: str, note: str = "") -> str:
	head = _head(main)
	if head.sla_status == SIGNED_SLA or head.company_status in C.metrics.SIGNED_STATUSES:
		frappe.throw(_("The SLA is already signed, so it stays signed."), title=_("Already signed"))
	today = getdate(now_datetime())
	values = {"sla_last_sent": today, "sla_sent_by": frappe.utils.get_fullname(frappe.session.user)}
	if not head.sla_first_sent:
		values["sla_first_sent"] = today
	if head.sla_status != SENT_SLA:
		values["sla_status"] = SENT_SLA
	frappe.db.set_value(CONTACT, main, values, update_modified=False)
	log_event(main, "SLA sent", _("{0} marked the SLA sent").format(frappe.utils.get_fullname()), note,
		team=team_of_user(frappe.session.user))
	advance_status(main, STATUS_SLA_SENT, _("SLA sent"))
	return _("SLA marked sent.")


def mark_win(main: str, action: str, win_date: str | None, note: str = "") -> dict:
	from vertex_outreach.operations import quick

	win_type = wins.SLA_SIGNED if action == SLA_SIGNED else wins.PORTAL_GIVEN
	result = quick.mark(main, win_type, win_date)
	if result.get("ok"):
		what = _("SLA signed") if action == SLA_SIGNED else _("Portal given")
		text = _("{0} marked {1}").format(frappe.utils.get_fullname(), what.lower()) if result["state"] == "done" else \
			_("{0} marked {1}; sent to Operations to check").format(frappe.utils.get_fullname(), what.lower())
		log_event(main, f"{what} marked", text, note, team=team_of_user(frappe.session.user))
		if result["state"] == "done":
			field, value = ("sla_status", SIGNED_SLA) if action == SLA_SIGNED else ("portal_status", PORTAL_ACTIVATED)
			if _head(main).get(field) != value:
				frappe.db.set_value(CONTACT, main, field, value, update_modified=False)
	return result


def add_note(main: str, note: str) -> str:
	if not note:
		frappe.throw(_("Type the note."), title=_("Note needed"))
	log_event(main, "Note", note, team=team_of_user(frappe.session.user))
	frappe.db.set_value(CONTACT, main, "latest_note", note[:1000], update_modified=False)
	return _("Note added.")


@frappe.whitelist(methods=["POST"])
def company_action(lead: str, action: str, note: str | None = None, win_date: str | None = None) -> dict:
	"""One quick action from the panel or the company page."""
	only_for(C.COMPANY_ROLES)
	if action not in ACTIONS or action == LOG_MEETING:
		frappe.throw(_("Unknown action."))
	check_can_view(lead)
	main = company_groups.main_of(lead) or lead
	if action not in actions_for(_head(main)):
		# the owner asking for something already done: say so (E5), never move it back
		if owns(_head(main)) and action == PORTAL_GIVEN and _head(main).get("portal_status") != PORTAL_ACTIVATED:
			frappe.throw(_("Mark the SLA signed first; portal access comes after it."), title=_("SLA first"))
		if owns(_head(main)) and action in (SLA_SENT, SLA_SIGNED, PORTAL_GIVEN):
			frappe.throw(_("Already done: this company's SLA is signed.") if action != PORTAL_GIVEN
				else _("Already done: this company is on the portal."), title=_("Already done"))
		if take.can_take(_head(main)):
			raise frappe.PermissionError(_("Your team doesn't own this company yet. Use \"Take this company\" on it "
				"first, then this works straight away."))
		raise frappe.PermissionError(_("Only the team that owns this company, or Operations, can do this."))
	note = (note or "").strip()
	if action == SLA_SENT:
		result = {"ok": True, "message": mark_sla_sent(main, note)}
	elif action == NOTE:
		result = {"ok": True, "message": add_note(main, note)}
	else:
		result = mark_win(main, action, win_date, note)
	changes.touch(main, action)
	return result
