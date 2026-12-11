# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import escape_html

from vertex_outreach.operations.metrics import clear_cache
from vertex_outreach.operations.normalize import key


DAILY_REPORTER = "Daily Reporter"


def grant_daily_reporter(user: str) -> bool:
	"""A checker (Outreach User) with a Staff Profile sends daily reports from the same login.
	Adds only the role; never creates or otherwise changes the user. True when it was added."""
	from vertex_outreach.access import is_checker

	if not frappe.db.exists("User", user) or not is_checker(user) or DAILY_REPORTER in frappe.get_roles(user):
		return False
	frappe.get_doc(
		{"doctype": "Has Role", "parenttype": "User", "parentfield": "roles", "parent": user, "role": DAILY_REPORTER}
	).insert(ignore_permissions=True)
	frappe.clear_cache(user=user)
	return True


TEAM_LEAD = "Team Lead"
# see everyone already, so never get the team lead's roles
SEE_ALL_ROLES = ("Operations Director", "Outreach Manager", "System Manager")


def leads_a_team(user: str) -> bool:
	"""In an active team's pair (lead or IT partner), or the lead on someone's Staff Profile."""
	return bool(
		frappe.db.exists("Team", {"team_lead": user, "active": 1})
		or frappe.db.exists("Team", {"it_partner": user, "active": 1})
		or frappe.db.exists("Staff Profile", {"team_lead": user})
	)


def grant_lead_roles(user: str | None) -> list[str]:
	"""A team lead records all their team's work on My Work, so they need Team Lead and Daily
	Reporter (upload today's report, mark SLAs and portal, log a meeting). Anyone leading a team, or
	with Team Lead, gets what is missing. Adds roles only; managers are left alone. Returns the
	roles added."""
	if not user or user in ("Administrator", "Guest") or not frappe.db.exists("User", user):
		return []
	roles = set(frappe.get_roles(user))
	if not roles.isdisjoint(SEE_ALL_ROLES):
		return []
	wanted = []
	if TEAM_LEAD in roles or leads_a_team(user):
		wanted = [r for r in (TEAM_LEAD, DAILY_REPORTER) if r not in roles]
	for role in wanted:
		frappe.get_doc(
			{"doctype": "Has Role", "parenttype": "User", "parentfield": "roles", "parent": user, "role": role}
		).insert(ignore_permissions=True)
	if wanted:
		frappe.clear_cache(user=user)
	return wanted


class StaffProfile(Document):
	def on_update(self):
		# who is listed, their team and On leave all change the dashboard
		clear_cache()
		grant_daily_reporter(self.user)
		grant_lead_roles(self.user)
		grant_lead_roles(self.team_lead)

	def validate(self):
		# the lead comes from the Team record, the one place it is set (P9)
		lead = frappe.db.get_value("Team", self.team, "team_lead") if self.team else None
		self.team_lead = lead if lead and lead != self.user else None
		if not self.full_name:
			self.full_name = frappe.db.get_value("User", self.user, "full_name")
		if (
			self.team
			and self.team != self.get_db_value("team")
			and not frappe.db.get_value("Team", self.team, "active")
		):
			frappe.throw(
				_("{0} is not an active team.").format(escape_html(self.team)), title=_("Inactive team")
			)
		self._check_aliases()

	def _check_aliases(self):
		"""An alias may name only one person, or sheets couldn't be matched."""
		seen = set()
		for row in self.aliases:
			row.alias = (row.alias or "").strip()
			k = key(row.alias)
			if not k or k in seen:
				continue
			seen.add(k)
			for other in frappe.get_all(
				"Staff Alias",
				filters={"parenttype": self.doctype, "parent": ["!=", self.name or ""]},
				fields=["parent", "alias"],
			):
				if key(other.alias) == k:
					frappe.throw(
						_("The alias {0} is already used by {1}.").format(
							escape_html(row.alias), other.parent
						),
						title=_("Alias in use"),
					)
