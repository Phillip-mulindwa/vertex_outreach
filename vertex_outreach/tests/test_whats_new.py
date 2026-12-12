# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""What's new shows once per person per release (I5), and each person's home is offered to inventory (K3)."""

import frappe

from vertex_outreach import api
from vertex_outreach.central import whats_new
from vertex_outreach.tests.test_goals import GoalsTestCase


class TestWhatsNew(GoalsTestCase):
	def boot(self, user):
		frappe.set_user(user)
		try:
			info = {}
			whats_new.boot(info)
			return info.get("vertex_whats_new")
		finally:
			frappe.set_user("Administrator")

	def test_shown_once_with_lines_for_the_person_s_role(self):
		frappe.defaults.clear_user_default(whats_new.SEEN_KEY, self.tess)
		banner = self.boot(self.tess)
		self.assertTrue(banner["lines"])
		self.assertIn("To do", " ".join(banner["lines"]))
		self.as_user(self.tess, whats_new.seen, banner["release"])
		self.assertIsNone(self.boot(self.tess))
		ops = self.boot(self.dina)
		self.assertIn("Data health", " ".join(ops["lines"]))

	def test_inventory_gets_each_person_s_own_home(self):
		self.assertEqual(self.as_user(self.tess, api.get_vertex_home), {"route": "/app/my-work"})
		self.assertEqual(self.as_user(self.dina, api.get_vertex_home), {"route": "/app/ops-dashboard"})
		self.assertEqual(api.get_vertex_home(), {"route": "/app"})  # Administrator: the normal desk
