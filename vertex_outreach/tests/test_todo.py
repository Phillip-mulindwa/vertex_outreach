# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""My Work's one To do (workstream D): one card per company with its questions, its next step and its
no-show; filter chips with counts; 10 at a time in a stable order; doing the work takes the card away."""

import frappe
from frappe.utils import add_days

from vertex_outreach import lifecycle as L
from vertex_outreach.central import journey, todo
from vertex_outreach.central.recompute import today
from vertex_outreach.tests.test_recompute import CONTACT, RecomputeTestCase


class TestTodo(RecomputeTestCase):
	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def todo(self, user=None, **kwargs):
		return self.as_user(user or self.tess, todo.get_todo, **kwargs)

	def mine(self, out):
		return next((c for c in out["cards"] if c["id"] == self.co), None)

	def test_one_card_per_company_with_its_question_and_its_next_step(self):
		self.held(self.co)
		self.item(lead=self.co)
		self.item(lead=self.co, kind="Data problem", problem="Country is missing", severity="Low")
		out = self.todo()
		cards = [c for c in out["cards"] if c["id"] == self.co]
		self.assertEqual(len(cards), 1)
		card = cards[0]
		# the SLA question is the journey's to ask (one question per thing); the data problem stays
		self.assertEqual([q["type"] for q in card["questions"]], ["data"])
		self.assertEqual(card["step"], L.STEP_EMAIL)
		self.assertEqual(card["group"], L.DUE_TODAY)
		self.assertEqual(card["journey"]["next"]["step"], L.STEP_EMAIL)
		self.assertIn("due_today", card["chips"])
		self.assertIn("data", card["chips"])

	def test_doing_the_step_takes_it_off_due_today(self):
		self.held(self.co)
		self.as_user(self.tess, journey.do_next_step, self.co, L.STEP_EMAIL)
		card = self.mine(self.todo())
		self.assertNotEqual(card and card["step"], L.STEP_EMAIL)
		self.assertNotIn("due_today", (card or {}).get("chips", []))

	def test_a_no_show_waits_to_be_rebooked_and_goes_once_it_is(self):
		self.held(self.co, day=add_days(today(), -2), status="No-show")
		card = self.mine(self.todo(chip="no_shows"))
		self.assertTrue(card and card["no_show"])
		self.held(self.co, day=add_days(today(), 3), status="Upcoming")  # rebooked
		self.assertIsNone(self.mine(self.todo(chip="no_shows")))

	def test_try_again_later_hides_a_no_show_for_now(self):
		self.held(self.co, day=add_days(today(), -2), status="No-show")
		self.as_user(self.tess, journey.snooze, self.co)
		self.assertIsNone(self.mine(self.todo(chip="no_shows")))

	def test_chips_filter_and_count_and_pages_are_stable(self):
		for n in range(12):
			lead = frappe.get_doc({"doctype": CONTACT, "organization": f"Page Co {n:02d}",
				"email": f"hi{n}@pageco-vo.example", "owner_type": "Team", "owner_team": "Team 1",
				"owner_basis": "Assigned"}).insert(ignore_permissions=True).name
			self.item(lead=lead, kind="Data problem", problem="Country is missing", severity="Low")
		first = self.todo(chip="data")
		self.assertEqual(len(first["cards"]), 10)
		self.assertGreaterEqual(first["counts"]["data"], 12)
		again = self.todo(chip="data")
		self.assertEqual([c["id"] for c in first["cards"]], [c["id"] for c in again["cards"]])
		rest = self.todo(chip="data", start=10)
		self.assertFalse({c["id"] for c in rest["cards"]} & {c["id"] for c in first["cards"]})

	def test_another_teams_company_is_not_on_the_list(self):
		self.held(self.co)
		self.assertIsNone(self.mine(self.todo(self.chloe)))

	def test_operations_use_the_fix_list(self):
		self.assertTrue(self.todo(self.dina)["operations"])

	def test_chasing_an_sla_records_it_and_waits(self):
		self.held(self.co, whatsapp_group_created=1)
		frappe.db.set_value(CONTACT, self.co, {"sla_status": "Sent", "sla_first_sent": add_days(today(), -4)})
		from vertex_outreach.central.recompute import recompute_company

		recompute_company(self.co)
		card = self.mine(self.todo(chip="slas"))
		self.assertTrue(card and card["sla_waiting"])
		self.as_user(self.tess, todo.sla_chased, self.co)
		self.assertTrue(frappe.db.exists("Company Event", {"lead": self.co, "event_type": "SLA chased"}))
		self.assertEqual(frappe.db.get_value(CONTACT, self.co, "todo_group"), L.WAITING)


class TestOneQuestionPerThing(TestTodo):
	"""Live, 13 Dec: "SLA sent, no reply" and "Has X been followed up since 19/11?" on the same card."""

	def test_a_journey_step_hides_the_old_questions_about_it_and_doing_it_closes_them(self):
		self.held(self.co)
		follow = self.item(lead=self.co, kind="Follow-up", problem="No follow-up since the meeting", severity="Medium")
		sla = self.item(lead=self.co)
		after = self.item(lead=self.co, kind="Data problem", category="No follow-up after meeting", problem="x")
		data = self.item(lead=self.co, kind="Data problem", problem="Country is missing", severity="Low")
		card = self.mine(self.todo())
		self.assertEqual([q["name"] for q in card["questions"]], [data])
		self.as_user(self.tess, journey.do_next_step, self.co, L.STEP_EMAIL)
		for name in (follow, sla, after):
			self.assertEqual(frappe.db.get_value("Needs Checking", name, "status"), "Resolved", name)
		self.assertEqual(frappe.db.get_value("Needs Checking", data, "status"), "Open", "not about the journey")
		self.assertTrue(frappe.db.exists("Company Event", {"lead": self.co,
			"event_type": "Needs checking closed automatically", "reason": ["like", "Answered by the journey step%"]}))

	def test_without_a_journey_step_the_question_stays(self):
		follow = self.item(lead=self.co, kind="Follow-up", problem="Follow up", severity="Medium")
		card = self.mine(self.todo())
		self.assertIn(follow, [q["name"] for q in card["questions"]])


class TestChips(TestTodo):
	"""Live, 13 Dec: "Data checks" showed follow-ups, "Due today" showed overdue cards."""

	def test_due_today_and_overdue_are_separate_and_counts_match(self):
		from vertex_outreach.central.recompute import recompute_company

		late_co = frappe.get_doc({"doctype": CONTACT, "organization": "Late Lodge", "email": "hi@late-vo.example",
			"owner_type": "Team", "owner_team": "Team 1", "owner_basis": "Assigned"}).insert(ignore_permissions=True).name
		self.held(self.co)  # met today: the email is due today
		self.held(late_co, day=add_days(today(), -20))
		recompute_company(late_co)
		out = self.todo(limit=50)
		self.assertIn("due_today", self.mine(out)["chips"])
		self.assertNotIn("overdue", self.mine(out)["chips"])
		late = next(c for c in out["cards"] if c["id"] == late_co)
		self.assertEqual(late["chips"][:1], ["overdue"])
		self.assertNotIn("due_today", late["chips"])
		for chip in ("overdue", "due_today", "follow_ups", "data"):
			shown = self.todo(chip=chip, limit=50)
			self.assertEqual(shown["total"], shown["counts"][chip], chip)
			self.assertEqual(len(shown["cards"]), min(shown["total"], 50), chip)
		self.assertEqual({c["id"] for c in self.todo(chip="due_today", limit=50)["cards"]} & {late_co}, set())
		self.assertEqual({c["id"] for c in self.todo(chip="overdue", limit=50)["cards"]} & {self.co}, set())

	def test_data_checks_show_only_data_problems(self):
		self.held(self.co)
		data = self.item(lead=self.co, kind="Data problem", problem="Country is missing", severity="Low")
		self.item(lead=self.co, kind="Follow-up", problem="Follow up", severity="Medium")
		card = next(c for c in self.todo(chip="data")["cards"] if c["id"] == self.co)
		self.assertEqual([q["name"] for q in card["questions"]], [data])
		self.assertTrue(card["hide_step"])
		self.assertIsNone(card["no_show"])
		js = (frappe.get_app_path("vertex_outreach", "vertex_outreach", "page", "my_work", "my_work.js"))
		self.assertIn('c.hide_step ? "" :', open(js).read())


class TestSpeed(TestTodo):
	"""Live, 13 Dec: get_todo took 1.34 s (two queries per item). The number of queries no longer grows with
	the number of items, and My Work asks for the To do alongside the page."""

	def queries(self, fn):
		count = [0]
		real = frappe.db.sql

		def counting(*args, **kwargs):
			count[0] += 1
			return real(*args, **kwargs)

		frappe.db.sql = counting
		try:
			self.as_user(self.tess, fn)
		finally:
			frappe.db.sql = real
		return count[0]

	def test_queries_do_not_grow_with_the_items(self):
		def companies(n, start):
			for i in range(start, start + n):
				lead = frappe.get_doc({"doctype": CONTACT, "organization": f"Speed Co {i}",
					"email": f"s{i}@speed-vo.example", "owner_type": "Team", "owner_team": "Team 1",
					"owner_basis": "Assigned"}).insert(ignore_permissions=True).name
				self.item(lead=lead, kind="Data problem", problem="Country is missing", severity="Low")

		companies(5, 0)
		few = self.queries(todo.get_todo)
		companies(20, 5)
		many = self.queries(todo.get_todo)
		self.assertLessEqual(many, few + 3, (few, many))
		js = (frappe.get_app_path("vertex_outreach", "vertex_outreach", "page", "my_work", "my_work.js"))
		text = open(js).read()
		self.assertIn("const todo = first ? fetch_todo()", text)
		self.assertNotIn('call("get_home", {}, { freeze', text)
