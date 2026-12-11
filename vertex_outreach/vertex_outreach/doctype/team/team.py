# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""A team is a pair working hand in hand: a Lead (the scraper) and an IT partner (the technical
side, often the system entry). Neither is above the other: both get Team Lead and Daily Reporter
through the Team record, both send, change and correct the team's report and record its work.
The team is shown as "<IT partner>'s team" (else "<Lead>'s team"), or by its Team name when set.

Every record (Meeting Log, Partner Win, report rows) keeps the team it was recorded for, so
changing a team's members or pair never moves its history."""

import frappe
from frappe import _
from frappe.model.document import Document

from vertex_outreach.operations.metrics import clear_cache

PAIR_FIELDS = ("team_lead", "it_partner")


class Team(Document):
	def validate(self):
		self.team_name = (self.team_name or "").strip()
		self.display_name = (self.display_name or "").strip() or None
		if self.it_partner and self.it_partner == self.team_lead:
			frappe.throw(_("The lead and the IT partner must be two different people."), title=_("Same person twice"))

	def on_update(self):
		clear_cache()
		from vertex_outreach.vertex_outreach.doctype.staff_profile.staff_profile import grant_lead_roles

		# both of the pair record the team's work on My Work: Team Lead and Daily Reporter
		for field in PAIR_FIELDS:
			grant_lead_roles(self.get(field))
		if self.has_value_changed("team_lead"):
			follow_lead(self.name, self.team_lead)


def follow_lead(team: str, lead: str | None):
	"""The Team record is the one place a lead is set (P9): every Staff Profile in the team shows it."""
	for name, user in frappe.get_all("Staff Profile", filters={"team": team}, fields=["name", "user"], as_list=True):
		frappe.db.set_value("Staff Profile", name, "team_lead", lead if lead and lead != user else None,
			update_modified=False)


def pair(team: str | None) -> list[str]:
	"""The team's lead and IT partner (those set)."""
	if not team:
		return []
	row = frappe.db.get_value("Team", team, list(PAIR_FIELDS), as_dict=True) or {}
	return [row[f] for f in PAIR_FIELDS if row.get(f)]


def pair_team(user: str | None, exclude: str | None = None) -> str | None:
	"""The active team whose lead or IT partner `user` is."""
	if not user:
		return None
	for field in PAIR_FIELDS:
		filters = {field: user, "active": 1}
		if exclude:
			filters["name"] = ["!=", exclude]
		if team := frappe.db.get_value("Team", filters, "name"):
			return team
	return None


def team_of_user(user: str | None) -> str | None:
	"""The team `user` works for now: the team they are in the pair of, else their Staff Profile's."""
	if not user:
		return None
	return pair_team(user) or frappe.db.get_value("Staff Profile", user, "team")


def members(team: str, include_left: bool = False) -> list[str]:
	"""The users whose Staff Profile is in `team` (Left staff only when asked), and the pair."""
	filters = {"team": team}
	if not include_left:
		filters["status"] = ["!=", "Left"]
	users = frappe.get_all("Staff Profile", filters=filters, pluck="user", order_by="full_name")
	for user in pair(team):
		if user in users:
			continue
		if not include_left and frappe.db.get_value("Staff Profile", user, "status") == "Left":
			continue
		users.append(user)
	return users


def stamp_team(doc, user_field: str, fallback: str | None = None):
	"""Keep on `doc` the team it is recorded for: the team being reported for (a report sent from
	My Work sets frappe.flags.vo_record_team), else `fallback`, else the team the person it is
	credited to works for now. Set once; it changes only when the record is given to someone else."""
	if doc.get("team") and (doc.is_new() or not doc.has_value_changed(user_field)):
		return
	doc.team = frappe.flags.get("vo_record_team") or fallback or team_of_user(doc.get(user_field)) or doc.get("team")
