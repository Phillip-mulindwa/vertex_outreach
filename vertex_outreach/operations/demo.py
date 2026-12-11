# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Demo staff for trying the daily report import with the fixture
vertex_outreach/tests/fixtures/daily_report_fixture.xlsx.

	bench --site vertex.localhost execute vertex_outreach.operations.demo.load

Creates (once) three Daily Reporters named as in the fixture, a Team Lead, an Operations
Director, their Staff Profiles, and Lakeview College, the lead the fixture matches only by its
WhatsApp number. Emails use a reserved example domain. Never run it on production.
"""

from datetime import date

import frappe

from frappe import _

from vertex_outreach.contacts import CONTACT, CONTACTED
from vertex_outreach.operations.scope import DAILY_REPORTER, OPERATIONS_DIRECTOR, TEAM_LEAD

DOMAIN = "vertex-demo.example"
# (local part, first name, last name, roles, team, aliases)
STAFF = [
	("amina.okello", "Amina", "Okello", [DAILY_REPORTER], "Team 1", []),
	("brian.mutua", "Brian", "Mutua", [DAILY_REPORTER], "Team 1", ["Bri"]),
	("chloe.nakato", "Chloe", "Nakato", [DAILY_REPORTER], "Team 2", []),
]
TEAM_LEAD_USER = ("tess.lead", "Tess", "Lead", [TEAM_LEAD], "Team 1", [])
DIRECTOR = ("dina.director", "Dina", "Director", [OPERATIONS_DIRECTOR], None, [])
LAKEVIEW = {
	"organization": "Lakeview College",
	"email": "lakeview@college-vo.example",
	"whatsapp": "+254712000001",
}


def require_developer_mode():
	"""Demo data never goes on a real site: only where developer_mode is on in site_config.json."""
	if not frappe.conf.get("developer_mode"):
		frappe.throw(
			_(
				"The Operations demo only runs on a development site. Turn on developer_mode in this "
				"site's site_config.json first; never do that on production."
			),
			title=_("Not a development site"),
		)


def make_user(email: str, first: str, last: str, roles: list[str], password: str | None = None) -> str:
	if frappe.db.exists("User", email):
		return email
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": first,
			"last_name": last,
			"send_welcome_email": 0,
			"roles": [{"role": r} for r in roles],
		}
	)
	if password:
		user.new_password = password
	user.flags.no_welcome_mail = True
	user.insert(ignore_permissions=True)
	return email


def setup_staff(domain: str = DOMAIN, password: str | None = None) -> dict[str, str]:
	"""{local part: user}: the fixture's staff in Team 1/Team 2 with Tess leading Team 1."""
	users = {}
	lead = make_user(f"{TEAM_LEAD_USER[0]}@{domain}", *TEAM_LEAD_USER[1:4], password=password)
	lead_team = TEAM_LEAD_USER[4]
	for team in sorted({t for *_x, t, _a in [*STAFF, TEAM_LEAD_USER] if t}):
		if not frappe.db.exists("Team", team):
			frappe.get_doc({"doctype": "Team", "team_name": team, "active": 1}).insert(ignore_permissions=True)
		# a team's lead lives on the Team record (every page reads it there); only an empty one is filled
		if team == lead_team and not frappe.db.get_value("Team", team, "team_lead"):
			frappe.db.set_value("Team", team, "team_lead", lead)
	users[TEAM_LEAD_USER[0]] = lead
	users[DIRECTOR[0]] = make_user(f"{DIRECTOR[0]}@{domain}", *DIRECTOR[1:4], password=password)
	for local, first, last, roles, team, aliases in [*STAFF, TEAM_LEAD_USER]:
		email = make_user(f"{local}@{domain}", first, last, roles, password=password)
		users[local] = email
		if not frappe.db.exists("Staff Profile", email):
			frappe.get_doc(
				{
					"doctype": "Staff Profile",
					"user": email,
					"team": team,
					"team_lead": lead if team == "Team 1" and email != lead else None,
					"status": "Active",
					"aliases": [{"alias": a} for a in aliases],
				}
			).insert(ignore_permissions=True)
	return users


def setup_lakeview(staff_user: str | None = None) -> str:
	"""Lakeview College with a held New meeting on 10 Nov 2026, so the fixture's Second is right."""
	name = frappe.db.get_value(CONTACT, {"whatsapp": LAKEVIEW["whatsapp"]}, "name")
	if not name:
		name = (
			frappe.get_doc({"doctype": CONTACT, "status": CONTACTED, "source": "Demo data", **LAKEVIEW})
			.insert(ignore_permissions=True)
			.name
		)
	if not frappe.db.exists("Meeting Log", {"lead": name}):
		frappe.get_doc(
			{
				"doctype": "Meeting Log",
				"meeting_date": date(2026, 11, 10),
				"time_slot": "10:00 - 10:30",
				"email": LAKEVIEW["email"],
				"company": LAKEVIEW["organization"],
				"staff": staff_user,
				"status": "Done",
				"meeting_type": "New",
			}
		).insert(ignore_permissions=True)
	return name


def load(password: str = "Vertex-Demo-2026!"):
	require_developer_mode()
	users = setup_staff(DOMAIN, password)
	setup_lakeview(users["brian.mutua"])
	frappe.db.commit()
	for local, user in users.items():
		print(user)
	print(f"password: {password}")


def clear():
	"""Remove what the demo created: imports uploaded by the demo staff and every record they made,
	the prospects they added, and Lakeview College. The demo users and Staff Profiles stay.

	bench --site vertex.localhost execute vertex_outreach.operations.demo.clear"""
	require_developer_mode()
	staff = frappe.get_all("User", filters={"name": ["like", f"%@{DOMAIN}"]}, pluck="name")
	imports = frappe.get_all(
		"Report Import", filters={"uploaded_by": ["in", staff or [""]]}, fields=["name", "file"]
	)
	names = [i.name for i in imports]
	rows = frappe.get_all(
		"Report Import Row",
		filters={"report_import": ["in", names or [""]]},
		fields=["name", "row_key", "todo"],
	)
	keys = [r.row_key for r in rows if r.row_key] or [""]
	prospects = frappe.get_all(
		CONTACT, filters={"source": "Daily report", "uploaded_by": ["in", staff or [""]]}, pluck="name"
	)
	lakeview = frappe.get_all(
		CONTACT, filters={"whatsapp": LAKEVIEW["whatsapp"], "source": "Demo data"}, pluck="name"
	)
	leads = prospects + lakeview

	def drop(doctype, filters):
		for name in frappe.get_all(doctype, filters=filters, pluck="name"):
			frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)

	drop("Partner Win", {"import_row_key": ["in", keys]})
	drop("ToDo", {"name": ["in", [r.todo for r in rows if r.todo] or [""]]})
	drop("ToDo", {"reference_type": CONTACT, "reference_name": ["in", leads or [""]]})
	drop("Meeting Log", {"import_row_key": ["in", keys]})
	drop("Meeting Log", {"lead": ["in", leads or [""]]})
	drop("Report Import Row", {"report_import": ["in", names or [""]]})
	identities = frappe.get_all(CONTACT, filters={"name": ["in", leads or [""]]}, fields=["email", "whatsapp"])
	for lead in identities:
		for field in ("email", "whatsapp"):
			if lead.get(field):
				drop("Signed Partner", {field: lead.get(field)})
	drop(CONTACT, {"name": ["in", leads or [""]]})
	for i in imports:
		frappe.delete_doc("Report Import", i.name, force=True, ignore_permissions=True)
		drop("File", {"file_url": i.file, "attached_to_doctype": "Report Import"})
		drop("File", {"file_url": i.file, "attached_to_doctype": ["is", "not set"]})
	frappe.db.commit()
	print(f"removed {len(names)} imports, {len(rows)} rows and {len(leads)} leads")
