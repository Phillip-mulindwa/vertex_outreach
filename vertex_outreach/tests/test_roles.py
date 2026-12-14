# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Role tests on the seeded dataset (brief, section 6): as each role, press every button the server offers and
check it saves, and check what is not offered is refused in plain words.

This is the test for "buttons whose permissions the roles didn't have" (everything clicked, nothing saved):
the pages draw their buttons from what these calls return, so a button offered here that fails as that role is
a button that fails on live. Each press runs in a savepoint and is rolled back, so every button is tried on
the same seeded state.
"""

import frappe

from vertex_outreach.central import actions as X
from vertex_outreach.central import changes, journey, recompute, todo
from vertex_outreach.operations import company as C
from vertex_outreach.operations import dashboard, my_work
from vertex_outreach.operations import panel as P
from vertex_outreach.tests.seed import SeededTestCase

TEAM_1 = ("new", "met", "following", "sla_sent", "signed", "declined")


class RoleTestCase(SeededTestCase):
	def setUp(self):
		super().setUp()
		self.roles = {"team lead": self.tess, "daily reporter": self.amina, "other team": self.chloe,
			"operations": self.dina, "va manager": self.va}

	def fresh_panel(self, lead, user):
		frappe.cache.delete_value(changes.panel_key(lead))
		return self.panel(lead, user)

	def press(self, user, fn, *args, **kwargs):
		"""Press one button as `user`, then put everything back. Returns the result, or the refusal."""
		frappe.db.savepoint("vo_press")
		try:
			return self.as_user(user, fn, *args, **kwargs)
		except (frappe.PermissionError, frappe.ValidationError) as e:
			return e
		finally:
			frappe.db.rollback(save_point="vo_press")
			frappe.clear_messages()

	def assert_saved(self, result, what):
		self.assertNotIsInstance(result, Exception, f"{what}: {result!r}")
		self.assertTrue(result.get("ok", True), what)

	def assert_refused(self, result, what):
		self.assertIsInstance(result, frappe.PermissionError, what)
		# a plain sentence, never a field name or a traceback
		text = str(result)
		self.assertNotIn("Traceback", text, what)
		self.assertNotIn("_", text.replace("Take this company", ""), what)


class TestPanelButtons(RoleTestCase):
	def test_every_button_offered_on_a_company_saves_as_that_role(self):
		pressed = 0
		for role, user in self.roles.items():
			for key, lead in self.co.items():
				try:
					d = self.fresh_panel(lead, user)
				except frappe.PermissionError:
					continue
				for action in d["can"]["actions"]:
					if action == P.LOG_MEETING:  # opens the Log a meeting form
						continue
					result = self.press(user, P.company_action, lead, action, note="Checked by phone",
						win_date=str(recompute.today()))
					self.assert_saved(result, f"{role} pressed {action} on {key}")
					pressed += 1
		self.assertGreater(pressed, 20)

	def test_buttons_only_where_the_role_may_act(self):
		for key in TEAM_1:
			for user in (self.tess, self.amina, self.dina):
				self.assertTrue(self.fresh_panel(self.co[key], user)["can"]["actions"], (user, key))
		for user in (self.tess, self.amina):
			for key in ("team2", "ops"):
				self.assert_refused(self.press(user, P.company_action, self.co[key], P.NOTE, note="x"), (user, key))
		for key in TEAM_1:
			self.assert_refused(self.press(self.chloe, P.company_action, self.co[key], P.NOTE, note="x"), key)
		self.assertTrue(self.fresh_panel(self.co.ops, self.dina)["can"]["actions"])

	def test_the_va_manager_reads_every_company_without_buttons_or_contacts(self):
		for key, lead in self.co.items():
			d = self.fresh_panel(lead, self.va)
			self.assertTrue(d["read_only"], key)
			self.assertEqual(d["can"]["actions"], [], key)
			self.assertIsNone(d["contacts"], key)
			self.assertNotIn("-vo.example", frappe.as_json(d), key)
			self.assert_refused(self.press(self.va, P.company_action, lead, P.NOTE, note="x"), key)

	def test_a_signed_company_offers_nothing_to_send_or_sign_again(self):
		actions = self.fresh_panel(self.co.signed, self.tess)["can"]["actions"]
		self.assertNotIn(P.SLA_SENT, actions)
		self.assertNotIn(P.SLA_SIGNED, actions)


class TestNextStepButtons(RoleTestCase):
	def test_every_next_step_on_the_panel_and_the_to_do_saves(self):
		pressed = set()
		for role, user in self.roles.items():
			offered = []
			for key, lead in self.co.items():
				try:
					j = self.fresh_panel(lead, user)["journey"]
				except frappe.PermissionError:
					continue
				if j and j["next"] and self.fresh_panel(lead, user)["can"]["actions"]:
					offered.append((key, lead, j["next"]["step"]))
			if user not in (self.dina, self.va):
				for card in self.as_user(user, todo.get_todo)["cards"]:
					if card.get("journey") and card["journey"]["next"]:
						offered.append((card["id"], card["id"], card["journey"]["next"]["step"]))
			for key, lead, step in offered:
				result = self.press(user, journey.do_next_step, lead, step, note="Done", win_date=str(recompute.today()))
				self.assert_saved(result, f"{role}: {step} on {key}")
				pressed.add((role, step))
		steps = {step for _r, step in pressed}
		for step in ("Follow-up email", "WhatsApp group", "SLA signed", "Portal access"):
			self.assertIn(step, steps)

	def test_a_next_step_on_a_company_the_role_may_not_work_on_is_refused(self):
		self.assert_refused(self.press(self.chloe, journey.do_next_step, self.co.met, "Follow-up email"), "chloe")
		self.assert_refused(self.press(self.va, journey.do_next_step, self.co.met, "Follow-up email"), "va")
		self.assert_refused(self.press(self.amina, journey.do_next_step, self.co.team2, "Follow-up email"), "amina")


class TestAnswerButtons(RoleTestCase):
	def offered_items(self, user) -> list[dict]:
		if user == self.dina:
			return self.as_user(user, X.get_fix_list)["items"]
		if user == self.va:
			return []
		return self.as_user(user, X.get_my_answers)["items"]

	def test_every_answer_offered_saves_and_can_be_undone_as_that_role(self):
		pressed = set()
		seeded = set(self.checks.values())
		for role, user in self.roles.items():
			for it in self.offered_items(user):
				if it["name"] not in seeded:
					continue
				for b in it["buttons"]:
					if b["action"] in X.CLIENT_ONLY:  # opens a form; the item closes when the work is recorded
						continue
					frappe.db.savepoint("vo_answer")
					try:
						result = self.as_user(user, X.resolve_needs_checking, it["name"], b["action"],
							note="Checked with the partner", value=b.get("value"))
						self.assert_saved(result, f"{role}: {b['action']} on {it['name']}")
						self.assertNotEqual(frappe.db.get_value("Needs Checking", it["name"], "status"), "Open")
						self.as_user(user, X.undo_needs_checking, it["name"])
						self.assertEqual(frappe.db.get_value("Needs Checking", it["name"], "status"), "Open")
					finally:
						frappe.db.rollback(save_point="vo_answer")
						frappe.clear_messages()
					pressed.add((role, b["action"]))
		roles = {r for r, _a in pressed}
		self.assertEqual(roles, {"team lead", "daily reporter", "operations"})
		self.assertIn(("operations", "keep_owner"), pressed)

	def test_each_role_is_asked_only_what_it_may_answer(self):
		team1 = {self.checks[k] for k in ("sla", "follow_up", "fix", "data", "junk")}
		for user in (self.tess, self.amina):
			mine = {i["name"] for i in self.offered_items(user)} & set(self.checks.values())
			self.assertEqual(mine, team1, user)
		chloe = {i["name"] for i in self.offered_items(self.chloe)} & set(self.checks.values())
		self.assertEqual(chloe, set())  # the ownership item on Team 2's company is for Operations
		ops = {i["name"] for i in self.offered_items(self.dina)}
		self.assertTrue(set(self.checks.values()) <= ops)

	def test_answers_outside_the_role_are_refused(self):
		self.assert_refused(self.press(self.chloe, X.resolve_needs_checking, self.checks.sla, "not_a_problem"), "chloe")
		self.assert_refused(self.press(self.va, X.resolve_needs_checking, self.checks.sla, "not_a_problem"), "va")
		self.assert_refused(self.press(self.tess, X.resolve_needs_checking, self.checks.ownership, "keep_owner"), "tess")
		self.assert_refused(self.press(self.tess, X.resolve_needs_checking, self.checks.ops, "not_a_problem"), "ops")
		self.assert_refused(self.press(self.tess, X.get_fix_list), "fix list")


class TestPagesPerRole(RoleTestCase):
	def test_each_role_s_own_pages_load_with_the_seeded_companies(self):
		for user in (self.tess, self.amina):
			cards = {c["id"] for c in self.as_user(user, todo.get_todo)["cards"]}
			self.assertIn(self.co.met, cards, user)
			self.assertTrue(cards <= set(self.co.values()) | {self.africo, self.africo2, self.oak}, user)
			self.assertNotIn(self.co.team2, cards, user)
			self.assertIsInstance(self.as_user(user, my_work.get_my_work), dict)
		self.assertIn(self.co.team2, {c["id"] for c in self.as_user(self.chloe, todo.get_todo)["cards"]})
		self.assertTrue(self.as_user(self.dina, todo.get_todo)["operations"])
		self.assertIsInstance(self.as_user(self.dina, dashboard.get_dashboard), dict)

	def test_search_shows_every_company_s_status_to_every_role(self):
		for role, user in self.roles.items():
			if user == self.va:
				continue
			out = self.as_user(user, C.search, "Seed Guava")
			# their own team's companies in full; anyone else's as its safe status only (F1)
			found = {r["id"]: r for r in out["results"] + out.get("others", [])}
			self.assertIn(self.co.team2, found, role)
			self.assertEqual(found[self.co.team2]["stage"], "Met", role)

	def test_the_va_manager_has_no_team_pages(self):
		self.assert_refused(self.press(self.va, todo.get_todo), "to do")
		self.assert_refused(self.press(self.va, X.get_my_answers), "answers")
