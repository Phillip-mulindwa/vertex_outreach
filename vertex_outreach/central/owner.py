# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Who owns a company, why, and every change to it.

A company (its group's main Outreach Contact) is owned by exactly one of the Teams, Operations, or
nobody (Unassigned). owner_basis says why: Met (the team held the first meeting), Assigned (given
on a list, not met yet), Operations, Unassigned, or Changed by manager; owner_evidence says what
shows it (a meeting ID or a list name).

The owner changes only here: change_owner (Operations Director, Outreach Manager), the pool
(assign, share out, the 7-day return) and the first-held rule when Operations confirm outcomes.
Every change is a Company Event with who, when and why, and the document keeps a Version. When a
team logs a held meeting with a company owned by Operations or another team, nothing moves: the
company goes on the Ownership check list for Operations to decide.
"""

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime

from vertex_outreach import company_groups
from vertex_outreach.central.constants import (
	BASIS_ASSIGNED,
	BASIS_MANAGER,
	BASIS_MET,
	BASIS_OPERATIONS,
	BASIS_UNASSIGNED,
	CONTACT,
	EVENT,
	HELD,
	MANAGER_ROLES,
	MEETING_BOOKED,
	MEETING_LOG,
	MET,
	NEEDS_FOLLOW_UP,
	OPERATIONS,
	OPERATIONS_LABEL,
	OWNER_TEAM,
	OWNER_TYPES,
	PORTAL_ACTIVE_STATUS,
	SIDE_STATUSES,
	SLA_SIGNED_STATUS,
	STATUS_PATH,
	UNASSIGNED,
	UPCOMING,
)

OWNER_FIELDS = ("owner_type", "owner_team", "owner_basis", "owner_evidence", "owner_since")


def is_manager(user: str | None = None) -> bool:
	user = user or frappe.session.user
	return user == "Administrator" or not set(MANAGER_ROLES).isdisjoint(frappe.get_roles(user))


def only_managers():
	if not is_manager():
		raise frappe.PermissionError(_("Only the Operations Director or an Outreach Manager can do this."))


def uk(day) -> str:
	return getdate(day).strftime("%d/%m/%Y") if day else ""


# The owner line shown everywhere
# --------------------------------


def owner_kind(row) -> str:
	"""met | assigned | operations | unassigned | manager: how the owner line is styled."""
	basis = row.get("owner_basis") or BASIS_UNASSIGNED
	if row.get("owner_type") == OPERATIONS:
		return "operations"
	if row.get("owner_type") != OWNER_TEAM:
		return "unassigned"
	return {BASIS_MET: "met", BASIS_ASSIGNED: "assigned", BASIS_MANAGER: "manager"}.get(basis, "met")


def owner_label(row, labels: dict | None = None) -> str:
	if row.get("owner_type") == OPERATIONS:
		return _("Operations")
	if row.get("owner_type") == OWNER_TEAM and row.get("owner_team"):
		if labels is None:
			from vertex_outreach.operations.setup import team_labels

			labels = team_labels()
		return labels.get(row.owner_team, row.owner_team)
	return _("Unassigned")


def owner_line(row, labels: dict | None = None) -> str:
	""""Owned by Cornelius's team: first meeting held 05/11/2026 (MTG-00688)", "Assigned on the 22
	Nov list, not met yet" style. Assigned reads differently from Met on purpose."""
	label = owner_label(row, labels)
	evidence = (row.get("owner_evidence") or "").strip()
	kind = owner_kind(row)
	if kind == "unassigned":
		return _("Unassigned: {0}").format(evidence) if evidence else _("Unassigned")
	if kind == "assigned":
		return _("Assigned to {0}, not met yet: {1}").format(label, evidence) if evidence else _(
			"Assigned to {0}, not met yet").format(label)
	return _("Owned by {0}: {1}").format(label, evidence) if evidence else _("Owned by {0}").format(label)


def owner_info(row, labels: dict | None = None) -> dict:
	return {
		"owner_type": row.get("owner_type") or UNASSIGNED,
		"owner_team": row.get("owner_team") or "",
		"owner_label": owner_label(row, labels),
		"owner_basis": row.get("owner_basis") or BASIS_UNASSIGNED,
		"owner_kind": owner_kind(row),
		"owner_line": owner_line(row, labels),
		"also_met_by": also_met_by(row, labels),
	}


def also_met_by(row, labels: dict | None = None) -> list[str]:
	"""The other teams that met the company (from the team sheet): information, not ownership."""
	if labels is None:
		from vertex_outreach.operations.setup import team_labels

		labels = team_labels()
	owner = row.get("owner_team") if row.get("owner_type") == OWNER_TEAM else None
	return [labels.get(t, t) for t in dict.fromkeys(x.strip() for x in (row.get("also_met_by") or "").split(","))
		if t and t != owner]


# Events: the company's own timeline entries
# -------------------------------------------


def log_event(lead: str, event_type: str, description: str = "", reason: str = "", **extra) -> str:
	"""A system-entered Company Event: who entered it and when are kept."""
	main = company_groups.main_of(lead) or lead
	doc = frappe.get_doc({
		"doctype": EVENT,
		"lead": main,
		"company_vertex_id": frappe.db.get_value(CONTACT, main, "vertex_id"),
		"event_date": extra.pop("event_date", None) or getdate(now_datetime()),
		"event_type": event_type,
		"description": (description or "")[:2000],
		"reason": reason or None,
		"entered_by": frappe.session.user,
		**extra,
	})
	doc.insert(ignore_permissions=True)
	return doc.name


# Changing the owner
# ------------------


def set_owner(lead: str, owner_type: str, team: str | None, basis: str, evidence: str, *, event: str,
	reason: str = "", extra: dict | None = None, warned: str | None = None) -> bool:
	"""Set the company's owner and log it. False when nothing changes."""
	if owner_type not in OWNER_TYPES:
		frappe.throw(_("Choose a team, Operations or Unassigned."))
	if owner_type == OWNER_TEAM and not team:
		frappe.throw(_("Choose the team."))
	team = team if owner_type == OWNER_TEAM else None
	main = company_groups.main_of(lead) or lead
	doc = frappe.get_doc(CONTACT, main)
	before = owner_line(doc)
	if (doc.owner_type, doc.owner_team or None, doc.owner_basis, doc.owner_evidence or "") == (
		owner_type, team, basis, evidence or ""):
		return False
	doc.update({"owner_type": owner_type, "owner_team": team, "owner_basis": basis,
		"owner_evidence": evidence or None, "owner_since": getdate(now_datetime()), **(extra or {})})
	from_type, from_team = doc.get_db_value("owner_type"), doc.get_db_value("owner_team")
	doc.flags.vo_owner_change = True
	doc.save(ignore_permissions=True)
	log_event(main, event, _("{0} → {1}").format(before, owner_line(doc)), reason)
	record_change(main, from_type, from_team, owner_type, team, basis, reason, warned)
	return True


def record_change(main: str, from_type, from_team, to_type, to_team, basis, reason, warned=None):
	"""Ownership is history (P5): one Company Owner Change per change, never edited afterwards."""
	if (from_type or UNASSIGNED, from_team or None) == (to_type or UNASSIGNED, to_team or None):
		return
	frappe.get_doc({"doctype": "Company Owner Change", "lead": main, "changed_on": now_datetime(),
		"changed_by": frappe.session.user, "basis": basis, "from_type": from_type or UNASSIGNED,
		"from_team": from_team if from_type == OWNER_TEAM else None, "to_type": to_type,
		"to_team": to_team if to_type == OWNER_TEAM else None, "reason": (reason or "")[:140] or None,
		"warned": warned}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def change_owner(id: str, owner_type: str, team: str | None = None, reason: str | None = None) -> dict:  # noqa: A002
	"""The Change owner action (Operations Director, Outreach Manager): a reason is required."""
	only_managers()
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Say why the owner changes."), title=_("Reason needed"))
	if not frappe.db.exists(CONTACT, id):
		raise frappe.DoesNotExistError
	if owner_type == OWNER_TEAM and not frappe.db.exists("Team", team or ""):
		frappe.throw(_("Choose the team."))
	who = frappe.utils.get_fullname(frappe.session.user)
	evidence = _("changed by {0} on {1}: {2}").format(who, uk(now_datetime()), reason)
	extra = {"pool_assigned_on": None, "pool_assigned_by": None}
	if owner_type == UNASSIGNED:
		extra["company_status"] = NEEDS_FOLLOW_UP
		extra["pool_reason"] = _("Returned to the pool by {0}: {1}").format(who, reason)
	changed = set_owner(id, owner_type, team, BASIS_MANAGER if owner_type != UNASSIGNED else BASIS_UNASSIGNED,
		evidence, event="Owner changed", reason=reason, extra=extra)
	return {"changed": changed, "message": _("Owner changed.") if changed else _("Nothing changed.")}


# Status: forward along the path only
# ------------------------------------


def advance_status(lead: str, status: str, reason: str = ""):
	"""Move the company forward to `status`. A side status (No response, Declined, Needs follow-up)
	gives way to real progress; a company further along stays where it is."""
	main = company_groups.main_of(lead) or lead
	current = frappe.db.get_value(CONTACT, main, "company_status") or STATUS_PATH[0]
	if current == status:
		return
	if current in STATUS_PATH and STATUS_PATH.index(current) >= STATUS_PATH.index(status):
		return
	frappe.db.set_value(CONTACT, main, "company_status", status, update_modified=False)
	log_event(main, "Status changed", _("{0} → {1}").format(_(current), _(status)), reason)


# Live meetings: the first-held rule without moving anything owned
# ----------------------------------------------------------------


def first_held(lead: str, extra: dict | None = None) -> dict | None:
	"""The company's first held meeting (all its records), or None. `extra` overrides a meeting's
	status for a decision not saved yet ({meeting: status})."""
	group = company_groups.members(lead)
	rows = frappe.get_all(MEETING_LOG, filters={"lead": ["in", group or [""]], "removed_from_source": 0},
		fields=["name", "vertex_id", "meeting_date", "meeting_time_uk", "team", "operations_meeting", "status",
			"is_imported", "creation"],
		order_by="meeting_date asc, meeting_time_uk asc, creation asc")
	for r in rows:
		status = (extra or {}).get(r.name, r.status)
		if status == HELD:
			return r
	return None


def meeting_evidence(m) -> str:
	return _("first meeting held {0} ({1})").format(uk(m.meeting_date), m.vertex_id or m.name)


def flag_ownership(lead: str, reason: str):
	main = company_groups.main_of(lead) or lead
	row = frappe.db.get_value(CONTACT, main, ["ownership_check", "ownership_check_reason"], as_dict=True) or {}
	if cint(row.get("ownership_check")) and (row.get("ownership_check_reason") or "") == reason:
		return
	frappe.db.set_value(CONTACT, main, {"ownership_check": 1, "ownership_check_reason": reason},
		update_modified=False)
	log_event(main, "Added to the ownership check list", reason)


def on_live_meeting(doc):
	"""After a live Meeting Log is saved: move the status on, and apply the ownership rules."""
	if doc.get("is_imported") or doc.get("removed_from_source") or not doc.get("lead"):
		return
	main = company_groups.main_of(doc.lead) or doc.lead
	if doc.status == UPCOMING:
		advance_status(main, MEETING_BOOKED, _("Meeting {0} booked").format(doc.vertex_id or doc.name))
	if doc.status != HELD or not (doc.is_new() or doc.has_value_changed("status") or doc.flags.get("vo_new")):
		return
	advance_status(main, MET, _("Meeting {0} held").format(doc.vertex_id or doc.name))
	if not doc.team:
		return
	owner = frappe.db.get_value(CONTACT, main, ["owner_type", "owner_team", "owner_basis"], as_dict=True) or {}
	from vertex_outreach.operations.setup import team_labels

	labels = team_labels()
	team_label = labels.get(doc.team, doc.team)
	if owner.get("owner_type") == OPERATIONS or (owner.get("owner_type") == OWNER_TEAM and owner.get("owner_team")
		!= doc.team):
		flag_ownership(main, _("{0} logged a held meeting ({1}, {2}) with a company owned by {3}.").format(
			team_label, doc.vertex_id or doc.name, uk(doc.meeting_date), owner_label(owner, labels)))
		return
	first = first_held(main)
	if not first or first.name != doc.name:
		return
	if owner.get("owner_type") == UNASSIGNED or not owner.get("owner_type"):
		set_owner(main, OWNER_TEAM, doc.team, BASIS_MET, meeting_evidence(doc), event="Owner set",
			reason=_("First held meeting"), extra={"pool_assigned_on": None})
	elif owner.get("owner_basis") == BASIS_ASSIGNED:
		set_owner(main, OWNER_TEAM, doc.team, BASIS_MET, meeting_evidence(doc), event="Owner basis changed",
			reason=_("The assigned team held the first meeting"), extra={"pool_assigned_on": None})


def on_live_win(doc):
	if doc.get("is_imported") or not doc.get("partner"):
		return
	from vertex_outreach.operations.distribute import PORTAL_GIVEN, SLA_SIGNED

	if doc.win_type == SLA_SIGNED:
		advance_status(doc.partner, SLA_SIGNED_STATUS, _("SLA win {0}").format(doc.name))
	elif doc.win_type == PORTAL_GIVEN:
		advance_status(doc.partner, PORTAL_ACTIVE_STATUS, _("Portal win {0}").format(doc.name))


__all__ = ["BASIS_OPERATIONS", "SIDE_STATUSES", "change_owner", "log_event", "owner_line", "set_owner"]
