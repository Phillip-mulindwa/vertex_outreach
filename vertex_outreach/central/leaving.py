# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Someone is leaving (P9, K5). Operations marks the person as left on the Teams page, or a System Manager
disables their user in the desk; either way:

- their Staff Profile becomes Left and their user is disabled (never deleted), so their history keeps their name;
- their upcoming meetings move to their team's lead (else IT partner), each with a Company Event;
- a team they lead or partner is reported, to pick someone new on the Teams page (the Team record is the one
  place for that);
- wins stay credited to them (P5), and companies stay with their team (companies belong to teams);
- when vertex_inventory is installed, the answer links to its leaving checklist for that person
  (/app/devices?person=...), to collect their devices and move company eSIMs off their personal phone."""

import frappe
from frappe import _
from frappe.utils import get_fullname, getdate

from vertex_outreach.central.constants import UPCOMING
from vertex_outreach.operations import metrics
from vertex_outreach.vertex_outreach.doctype.team.team import PAIR_FIELDS

MEETING = "Meeting Log"


def _cover(user: str, team: str | None) -> str | None:
	"""Who takes over the person's upcoming meetings: the team's lead, else its IT partner (not the person)."""
	if not team:
		return None
	row = frappe.db.get_value("Team", team, list(PAIR_FIELDS), as_dict=True) or {}
	return next((row[f] for f in PAIR_FIELDS if row.get(f) and row[f] != user), None)


def reassign(user: str) -> dict:
	"""Move the person's open work to their team. Safe to run again: a second run finds nothing to move."""
	from vertex_outreach.central.owner import log_event
	from vertex_outreach.central.recompute import recompute_many

	team = frappe.db.get_value("Staff Profile", user, "team")
	cover = _cover(user, team)
	name = get_fullname(user)
	meetings = frappe.get_all(MEETING, filters={"staff": user, "status": UPCOMING,
		"meeting_date": [">=", getdate()]}, fields=["name", "lead"])
	moved = []
	if cover:
		for m in meetings:
			frappe.db.set_value(MEETING, m.name, "staff", cover)
			if m.lead:
				log_event(m.lead, "Meeting moved", _("{0}'s upcoming meeting moved to {1}: {0} has left").format(
					name, get_fullname(cover)))
			moved.append(m.lead)
		recompute_many([lead for lead in set(moved) if lead])
	teams = [t for f in PAIR_FIELDS for t in frappe.get_all("Team", filters={f: user, "active": 1}, pluck="name")]
	metrics.clear_cache()
	return {"meetings": len(moved), "not_moved": len(meetings) - len(moved), "cover": cover and get_fullname(cover),
		"pair_of": sorted(set(teams))}


@frappe.whitelist(methods=["POST"])
def mark_left(user: str) -> dict:
	"""The Teams page's "Someone is leaving" (Operations)."""
	from vertex_outreach.central.owner import only_managers

	only_managers()
	if not frappe.db.exists("User", user) or user in ("Administrator", "Guest"):
		frappe.throw(_("Pick a person from the list."))
	if user == frappe.session.user:
		frappe.throw(_("You can't mark yourself as left. Ask another manager."))
	if frappe.db.exists("Staff Profile", user):
		frappe.db.set_value("Staff Profile", user, "status", "Left")
	frappe.flags.vo_leaving = user  # on_user_update below doesn't move the work a second time
	manager = frappe.session.user
	try:
		u = frappe.get_doc("User", user)
		if u.enabled:
			# as Administrator: Frappe's own disable steps (logging them out, their notification settings) need
			# rights a manager doesn't have; the manager check above is the permission
			frappe.set_user("Administrator")
			u.enabled = 0
			u.save(ignore_permissions=True)
	finally:
		frappe.flags.vo_leaving = None
		if frappe.session.user != manager:
			frappe.set_user(manager)
	result = reassign(user)
	return result | {"message": message(user, result), "devices": devices_link(user)}


def message(user: str, r: dict) -> str:
	parts = [_("{0} has left and can no longer log in. Their history keeps their name.").format(get_fullname(user))]
	if r["meetings"]:
		parts.append(_("{0} upcoming meetings moved to {1}.").format(r["meetings"], r["cover"]))
	if r["not_moved"]:
		parts.append(_("{0} upcoming meetings have no one to move to: their team has no lead or IT partner.").format(
			r["not_moved"]))
	if r["pair_of"]:
		from vertex_outreach.operations.setup import team_label

		parts.append(_("Pick someone new for {0} on this page.").format(", ".join(team_label(t) for t in r["pair_of"])))
	return " ".join(parts)


def devices_link(user: str) -> str | None:
	"""vertex_inventory's leaving checklist for the person, when that app is installed."""
	from vertex_outreach.operations import inventory

	return f"/app/devices?person={frappe.utils.quote(user)}" if inventory.installed() else None


def on_user_update(doc, method=None):
	"""doc_event User.on_update: a user disabled in the desk leaves the same way (their Staff Profile is
	marked Left and their work moves to their team)."""
	if doc.enabled or not doc.has_value_changed("enabled") or frappe.flags.vo_leaving == doc.name:
		return
	if frappe.db.get_value("Staff Profile", doc.name, "status") not in (None, "Left"):
		frappe.db.set_value("Staff Profile", doc.name, "status", "Left")
	if frappe.db.exists("Staff Profile", doc.name):
		reassign(doc.name)
