# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The daily re-check (central/recheck.py): open items the records already answer are closed, each
with a Company Event; everything still true stays open; a dry run changes nothing."""

import frappe
from frappe.utils import add_days, nowdate

from vertex_outreach.central import recheck as R
from vertex_outreach.tests.test_check_actions import CHECK, ChecksTestCase

CONTACT, EVENT = "Outreach Contact", "Company Event"


class TestRecheck(ChecksTestCase):
	def meeting(self, lead, day):
		"""A meeting saved without the after-change hook, as an import or an old record would be."""
		doc = frappe.get_doc({"doctype": "Meeting Log", "lead": lead, "meeting_date": day, "status": "Done",
			"company": frappe.db.get_value(CONTACT, lead, "organization"), "staff": self.tess})
		doc.name = frappe.generate_hash(length=10)
		doc.db_insert()

	def stale_items(self):
		# raised before the records changed (the change itself skipped the hook)
		self.sla = self.item()
		frappe.db.set_value(CONTACT, self.africo, "sla_status", "Signed")
		self.met = self.item(lead=self.oak, kind="Follow-up", problem="No follow-up after the meeting")
		self.meeting(self.oak, nowdate())
		self.missing = self.item(lead=self.oak, kind="Data problem", problem="Country missing")
		frappe.db.set_value(CONTACT, self.oak, "country", "Kenya")
		# still true
		self.wrong = self.item(lead=self.oak, kind="Data problem", problem="Wrong country",
			recommended_resolution="Set country to Uganda")
		self.owner = self.item(lead=self.oak, kind="Ownership", problem="Two teams claim it")
		self.old_meeting = self.item(lead=self.oak, kind="Follow-up", problem="Send the SLA",
			recommended_resolution="Send the SLA")
		frappe.db.set_value(CHECK, self.old_meeting, "creation", add_days(nowdate(), 1))  # the meeting is earlier

	def test_dry_run_counts_by_kind_and_changes_nothing(self):
		self.stale_items()
		events = frappe.db.count(EVENT)
		result = R.recheck(dry_run=True)
		self.assertEqual({i["name"] for i in result["items"]}, {self.sla, self.met, self.missing})
		self.assertEqual(result["by_kind"], {"SLA unclear": 1, "Follow-up": 1, "Data problem": 1})
		self.assertEqual(result["closed"], [])
		self.assertEqual(self.status(self.sla), "Open")
		self.assertEqual(frappe.db.count(EVENT), events)

	def test_closes_what_is_no_longer_true_with_a_reason_and_an_event(self):
		self.stale_items()
		result = R.recheck()
		self.assertEqual(set(result["closed"]), {self.sla, self.met, self.missing})
		for name, why in ((self.sla, "the SLA is now signed"), (self.met, "a later meeting on"),
			(self.missing, "country is now filled in")):
			self.assertEqual(self.status(name), "Resolved")
			self.assertIn(f"Closed automatically: {why}", frappe.db.get_value(CHECK, name, "resolution_reason"))
		for name in (self.wrong, self.owner, self.old_meeting):
			self.assertEqual(self.status(name), "Open", name)
		reasons = frappe.get_all(EVENT, filters={"event_type": R.CLOSED_EVENT, "lead": ["in", [self.africo, self.oak]]},
			pluck="reason")
		self.assertEqual(len(reasons), 3)
		self.assertTrue(all(r.startswith("Closed automatically: ") for r in reasons))
		# the status was never touched
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "sla_status"), "Signed")
		# safe to run again
		self.assertEqual(R.recheck()["closed"], [])


class TestAnswersInSight(ChecksTestCase):
	def test_counts_for_the_team_the_rail_and_the_dashboard(self):
		from vertex_outreach.central import actions as X
		from vertex_outreach.operations import dashboard, shell

		a, b = self.item(), self.item(lead=self.oak, kind="Follow-up", problem="No follow-up after the meeting")
		self.item(kind="Ownership", problem="Two teams claim it")  # Operations only: not counted for the team
		self.assertEqual(self.as_user(self.tess, X.answer_count), 2)
		# the rail counts the companies on the To do (central/todo.py), these two among them
		from vertex_outreach.central import todo

		cards = self.as_user(self.tess, todo.get_todo, limit=50)
		self.assertEqual(self.as_user(self.tess, shell.get_shell)["answers"], cards["all"])
		self.assertTrue({self.africo, self.oak} <= {c["id"] for c in cards["cards"]})
		self.assertEqual(self.as_user(self.dina, X.answer_count), 0)  # Operations use the Fix list
		self.answer(self.tess, a, "signed")
		R.recheck()  # an automatic close is not someone clearing theirs
		team = dashboard.checks_by_team()["Team 1"]
		self.assertEqual(team["checks_cleared_today"], 1)
		self.assertEqual(team["checks_open"], frappe.db.count(CHECK, {"status": "Open", "owner_team": "Team 1"}))
		self.assertEqual(self.status(b), "Open")

	def test_data_questions_name_the_field_and_the_company(self):
		fix = self.item(kind="Data problem", problem="Country wrong", recommended_resolution="Set country to Kenya")
		odd = self.item(kind="Data problem", problem="Two spellings of the name.")
		items = self.mine()
		self.assertEqual(items[fix]["question"], "Should the country of Afrique Conseil be Kenya?")
		self.assertEqual(items[odd]["question"], "Two spellings of the name: is this right for Afrique Conseil?")

	def test_my_work_asks_at_the_top_ten_at_a_time(self):
		from pathlib import Path

		js = (Path(__file__).resolve().parents[1] / "vertex_outreach" / "page" / "my_work" / "my_work.js").read_text()
		home = js[js.index("function render_home()"):js.index("// Our portfolio")]
		# the one To do comes right after the greeting, before the buttons and everything else (D1, D4)
		todo = home.index('class="vx-s-work vx-s-todo"')
		self.assertLess(home.index('class="vx-s-hello"'), todo)
		for later in ('class="vx-s-actions"', "portfolio_html(d.portfolio)", "targets_html(d)", "devices_html(d.devices)",
			"recent_html(d.recent)"):
			self.assertLess(todo, home.index(later), later)
		self.assertIn("const ANSWERS_PAGE = 10;", js)
		self.assertIn("data-answer-link", home)
