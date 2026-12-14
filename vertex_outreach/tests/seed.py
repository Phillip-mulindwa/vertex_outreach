# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The seeded dataset the role tests click through (brief, section 6).

On top of the shared test staff (Team 1: Tess the lead, Amina and Brian; Team 2: Chloe; Dina in Operations;
Jason the VA Manager) it adds, inside the test's transaction (rolled back afterwards, nothing commits):
- Team 1 companies at each step of the lifecycle: New, Met, Following up, SLA sent, SLA signed, and one that
  Declined;
- a company of Team 2's and one Operations holds;
- one Needs Checking item of each kind: SLA unclear, Follow-up, a data problem with a suggested fix, a plain
  data problem, Not a company, Ownership (Operations only) and an Operations data problem.

Each step is recorded the way the pages record it (meetings logged, journey steps done, the SLA marked signed
from the panel), so recompute has set every derived field just as on live.
"""

import frappe

from vertex_outreach import lifecycle as L
from vertex_outreach.central import journey, recompute
from vertex_outreach.operations import panel as P
from vertex_outreach.tests.test_check_actions import ChecksTestCase

CONTACT, MEETING, CHECK = "Outreach Contact", "Meeting Log", "Needs Checking"


def company(name: str, slug: str, team: str | None = "Team 1") -> str:
	owner = {"owner_type": "Team", "owner_team": team, "owner_basis": "Assigned"} if team else \
		{"owner_type": "Operations", "owner_basis": "Operations"}
	return frappe.get_doc({"doctype": CONTACT, "organization": name, "email": f"hello@{slug}-vo.example",
		**owner}).insert(ignore_permissions=True).name


def held(lead: str, staff: str | None) -> str:
	c = frappe.db.get_value(CONTACT, lead, ["organization", "email"], as_dict=True)
	return frappe.get_doc({"doctype": MEETING, "lead": lead, "meeting_date": recompute.today(), "status": "Done",
		"company": c.organization, "email": c.email, "staff": staff}).insert(ignore_permissions=True).name


def as_user(user: str, fn, *args, **kwargs):
	frappe.set_user(user)
	try:
		return fn(*args, **kwargs)
	finally:
		frappe.set_user("Administrator")


def seed(case) -> frappe._dict:
	"""Companies {key: name} and items {key: name}; `case` is a ChecksTestCase after its setUp."""
	tess, amina, chloe = case.tess, case.amina, case.chloe
	co = frappe._dict(
		new=company("Seed Acacia School", "seed-acacia"),
		met=company("Seed Baobab Lodge", "seed-baobab"),
		following=company("Seed Cedar College", "seed-cedar"),
		sla_sent=company("Seed Date Palm Academy", "seed-datepalm"),
		signed=company("Seed Ebony Institute", "seed-ebony"),
		declined=company("Seed Fig Tree Centre", "seed-figtree"),
		team2=company("Seed Guava Partners", "seed-guava", team="Team 2"),
		ops=company("Seed Hibiscus Holdings", "seed-hibiscus", team=None),
	)
	for key in ("met", "following", "sla_sent", "signed", "declined"):
		held(co[key], amina)
	held(co.team2, chloe)
	held(co.ops, None)
	as_user(tess, journey.do_next_step, co.following, L.STEP_EMAIL)
	for step in (L.STEP_EMAIL, L.STEP_WHATSAPP, L.STEP_SLA_SENT):
		as_user(tess, journey.do_next_step, co.sla_sent, step)
		as_user(tess, journey.do_next_step, co.signed, step)
	as_user(tess, P.company_action, co.signed, P.SLA_SIGNED, win_date=str(recompute.today()))
	as_user(tess, journey.not_interested, co.declined, "They hire in-house now")
	for lead in co.values():
		recompute.recompute_company(lead)

	item = case.item
	checks = frappe._dict(
		sla=item(co.met),
		follow_up=item(co.following, kind="Follow-up", problem="No follow-up after the meeting"),
		fix=item(co.new, kind="Data problem", problem="Country missing", recommended_resolution="Set country to Kenya"),
		data=item(co.met, kind="Data problem", problem="Two spellings of the name",
			recommended_resolution="Check with the partner"),
		junk=item(co.new, kind="Data problem", category="Not a company", problem="Looks like a newsletter"),
		ownership=item(co.team2, kind="Ownership", problem="Met by Team 1 and Team 2", team="Team 2"),
		ops=item(co.ops, kind="Data problem", problem="Country missing", owner_type="Operations"),
	)
	return frappe._dict(companies=co, checks=checks)


class SeededTestCase(ChecksTestCase):
	def setUp(self):
		super().setUp()
		self.seeded = seed(self)
		self.co, self.checks = self.seeded.companies, self.seeded.checks
