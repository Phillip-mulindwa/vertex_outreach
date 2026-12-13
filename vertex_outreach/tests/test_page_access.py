# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Page access per role: everyone lands on a page they can open, the sidebar offers only pages they can open,
team users keep their team pages even when they also check leads, and a Custom Role made for one role never
locks the others out (central/page_access.py)."""

import frappe
from frappe.boot import get_allowed_pages
from frappe.tests.utils import FrappeTestCase

from vertex_outreach import access
from vertex_outreach.central.page_access import ensure_page_roles

TEAM_PAGES = {"my-work", "vertex-company", "check-leads", "ops-dashboard", "vertex-goals", "vertex-reports"}
PEOPLE = {
	"pa-dorothy": ["Outreach User", "Daily Reporter", "Team Lead"],
	"pa-lead": ["Team Lead"],
	"pa-reporter": ["Daily Reporter"],
	"pa-director": ["Operations Director"],
	"pa-manager": ["Outreach Manager"],
	"pa-va": ["VA Manager"],
	"pa-checker": ["Outreach User"],
}


class TestPageAccess(FrappeTestCase):
	def setUp(self):
		self.users = {}
		for name, roles in PEOPLE.items():
			email = f"{name}@pages.example"
			if not frappe.db.exists("User", email):
				frappe.get_doc({"doctype": "User", "email": email, "first_name": name, "send_welcome_email": 0,
					"roles": [{"role": r} for r in roles]}).insert(ignore_permissions=True)
			self.users[name] = email
		self.addCleanup(frappe.set_user, "Administrator")

	def boot(self, user):
		frappe.set_user(user)
		allowed = set(get_allowed_pages(cache=False))
		info = {"page_info": {p: {} for p in allowed}, "user": {"can_read": [], "can_search": [], "can_create": []},
			"allowed_workspaces": []}
		access.trim_checker_boot(info)
		home = access.get_vertex_home(user)
		frappe.set_user("Administrator")
		return allowed, info, home

	def check_everyone(self):
		for name, user in self.users.items():
			allowed, info, home = self.boot(user)
			self.assertLessEqual(set(info["page_info"]), allowed, name)
			if home and frappe.db.exists("Page", access._page_of(home)):
				self.assertIn(access._page_of(home), allowed, f"{name} lands on {home}")
			if set(PEOPLE[name]) & {"Team Lead", "Daily Reporter"}:
				self.assertLessEqual(TEAM_PAGES, set(info["page_info"]), name)
				self.assertEqual(home, "/app/my-work", name)
		return True

	def test_every_role_lands_and_links_only_where_it_may_go(self):
		self.assertTrue(self.check_everyone())

	def test_a_custom_role_for_one_role_no_longer_locks_the_others_out(self):
		for page in ("check-leads", "vertex-company"):
			frappe.get_doc({"doctype": "Custom Role", "page": page, "roles": [{"role": "VA Manager"}]}).insert(
				ignore_permissions=True)
		frappe.clear_cache()
		allowed, _info, home = self.boot(self.users["pa-dorothy"])
		self.assertNotIn("check-leads", allowed, "the live fault, reproduced")
		self.assertEqual(home, "/app/my-work")
		changed = ensure_page_roles()
		self.assertTrue(any(c.startswith("check-leads: added") for c in changed))
		self.assertEqual(ensure_page_roles(), [], "a second run adds nothing")
		self.assertTrue(self.check_everyone())
		self.assertIn("check-leads", self.boot(self.users["pa-va"])[0], "the VA Manager keeps it")

	def test_safe_on_top_of_the_hand_fix_done_on_live(self):
		# live, 13 Dec: the two Custom Roles made for the VA Manager, with the roles added by hand
		by_hand = {
			"vertex-company": ["VA Manager", "Team Lead", "Daily Reporter", "Operations Director", "Outreach Manager",
				"System Manager"],
			"check-leads": ["VA Manager", "Outreach User", "Team Lead", "Daily Reporter", "Operations Director",
				"Outreach Manager", "System Manager"],
		}
		names = {}
		for page, roles in by_hand.items():
			names[page] = frappe.get_doc({"doctype": "Custom Role", "page": page,
				"roles": [{"role": r} for r in roles]}).insert(ignore_permissions=True).name
		ensure_page_roles()
		ensure_page_roles()
		for page, roles in by_hand.items():
			after = frappe.get_all("Has Role", filters={"parenttype": "Custom Role", "parent": names[page]},
				pluck="role")
			self.assertLessEqual(set(roles), set(after), f"{page}: nothing removed")
			self.assertEqual(len(after), len(set(after)), f"{page}: no role twice")
		self.assertEqual(ensure_page_roles(), [])
		self.assertTrue(self.check_everyone())

	def test_home_falls_back_when_the_page_is_closed(self):
		frappe.get_doc({"doctype": "Custom Role", "page": "my-work", "roles": [{"role": "VA Manager"}]}).insert(
			ignore_permissions=True)
		frappe.clear_cache()
		_allowed, _info, home = self.boot(self.users["pa-lead"])
		self.assertEqual(home, "/app/ops-dashboard", "the next page they can open, never a blank one")
