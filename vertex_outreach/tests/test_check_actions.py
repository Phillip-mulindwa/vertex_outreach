# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Needs checking answered with one click: plain questions and the buttons per kind, who may
answer, never a downgrade, every answer logged, Undo within 10 minutes putting every number back,
other items the change answered closing by themselves, My Work's count and the Fix list."""

from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.utils import now_datetime

from vertex_outreach.central import actions as X
from vertex_outreach.operations import quick
from vertex_outreach.tests.test_company_panel import PanelTestCase

CHECK = "Needs Checking"
CONTACT = "Outreach Contact"


class ChecksTestCase(PanelTestCase):
	def item(self, lead=None, kind="SLA unclear", category="", problem="SLA status unclear", team="Team 1",
		owner_type="Team", severity="High", **values) -> str:
		lead = lead or self.africo
		return frappe.get_doc({"doctype": CHECK, "vertex_id": f"NC-{frappe.generate_hash(length=6)}", "lead": lead,
			"company": frappe.db.get_value(CONTACT, lead, "organization"), "kind": kind, "category": category,
			"severity": severity, "owner_type": owner_type, "owner_team": team if owner_type == "Team" else None,
			"status": "Open", "problem": problem, **values}).insert(ignore_permissions=True).name

	def answer(self, user, name, action, **kwargs):
		return self.as_user(user, X.resolve_needs_checking, name, action, **kwargs)

	def mine(self, user=None) -> dict:
		return {i["name"]: i for i in self.as_user(user or self.tess, X.get_my_answers)["items"]}

	def status(self, name):
		return frappe.db.get_value(CHECK, name, "status")


class TestQuestions(ChecksTestCase):
	def test_each_kind_reads_as_a_question_with_its_buttons(self):
		sla = self.item()
		follow = self.item(kind="Follow-up", problem="No follow-up after the meeting")
		data = self.item(kind="Data problem", problem="Country missing", recommended_resolution="Set country to Kenya")
		odd = self.item(kind="Data problem", problem="Two spellings", recommended_resolution="Check with the partner")
		items = self.mine()
		self.assertEqual(items[sla]["question"], "Has Afrique Conseil signed the SLA?")
		self.assertEqual([b["action"] for b in items[sla]["buttons"]], ["signed", "sent", "not_sent", "not_a_problem"])
		self.assertEqual([b["action"] for b in items[follow]["buttons"]], ["follow_up_sent", "book_meeting", "not_needed"])
		self.assertEqual([b["action"] for b in items[data]["buttons"]], ["use_fix", "keep", "edit", "resolve", "not_a_problem"])
		# "Resolve with a note" only under More (live, 13 Dec)
		self.assertEqual([b["action"] for b in items[odd]["buttons"] if not b["more"]], ["keep", "edit"])
		self.assertEqual([b["action"] for b in items[odd]["buttons"] if b["more"]], ["resolve", "not_a_problem"])

	def test_suggested_fixes_we_can_read(self):
		self.assertEqual(X.parse_fix("Set country to Kenya."), ("country", "Kenya"))
		self.assertEqual(X.parse_fix("Country: kenya"), ("country", "Kenya"))
		self.assertEqual(X.parse_fix("MCL No should be MCL-44"), ("mcl_no", "MCL-44"))
		self.assertEqual(X.parse_fix('Use "Acme Recruit" as the company name'), ("organization", "Acme Recruit"))
		self.assertEqual(X.parse_fix("SLA status: signed"), ("sla_status", "Signed"))
		for text in ("Check with the partner", "Set country to Atlantis", "", None, "Status: maybe"):
			self.assertIsNone(X.parse_fix(text), text)

	def test_ownership_is_for_operations_only(self):
		own = self.item(kind="Ownership", problem="Met by Team 1 and Team 2")
		self.assertNotIn(own, self.mine())
		self.assertRaises(frappe.PermissionError, self.answer, self.tess, own, "keep_owner")
		page = self.panel(self.africo, self.dina)
		[item] = [c for c in page["checks"] if c["name"] == own]
		actions = [b["action"] for b in item["buttons"]]
		self.assertEqual(actions[0], "keep_owner")
		self.assertIn("to_operations", actions)
		self.assertNotIn(own, [c["name"] for c in self.panel(self.africo, self.tess)["checks"]])

	def test_who_may_answer(self):
		name = self.item()
		self.assertRaises(frappe.PermissionError, self.answer, self.chloe, name, "not_a_problem")
		self.assertRaises(frappe.PermissionError, self.answer, self.va, name, "not_a_problem")
		self.assertTrue(all(not c["buttons"] for c in self.panel(self.africo, self.va)["checks"]))
		self.assertTrue(self.answer(self.amina, name, "not_a_problem")["ok"])  # a daily reporter of the team
		self.assertRaises(frappe.ValidationError, self.answer, self.tess, name, "not_a_problem")  # already answered

	def test_an_answer_that_does_not_fit_is_refused(self):
		name = self.item()
		self.assertRaises(frappe.ValidationError, self.answer, self.tess, name, "use_fix")
		self.assertRaises(frappe.ValidationError, self.answer, self.tess, name, "book_meeting")


class TestAnswers(ChecksTestCase):
	def test_signed_counts_closes_what_it_answers_and_undo_puts_everything_back(self):
		sla = self.item()
		send = self.item(kind="Follow-up", problem="Send the SLA after the meeting")
		before = self.slas()
		self.assertEqual(len(self.mine()), 2)

		out = self.answer(self.tess, sla, "signed", note="Signed copy on WhatsApp")
		self.assertTrue(out["ok"])
		done = frappe.db.get_value(CHECK, sla, ["status", "resolved_by", "action_taken", "resolution_reason"], as_dict=True)
		self.assertEqual((done.status, done.resolved_by, done.action_taken), ("Resolved", self.tess, "signed"))
		self.assertIn("SLA signed", done.resolution_reason)
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "sla_status"), "Signed")
		self.assertEqual(self.slas(), before + 1)
		events = frappe.get_all("Company Event", filters={"lead": self.africo}, pluck="event_type")
		self.assertIn("Needs checking resolved", events)
		# "Send the SLA" is answered by the signed SLA: closed by itself, with why
		self.assertEqual(self.status(send), "Resolved")
		self.assertIn("Closed automatically", frappe.db.get_value(CHECK, send, "resolution_reason"))
		self.assertIn("Needs checking closed automatically", events)
		self.assertEqual(self.mine(), {})
		# the panel moved too
		self.assertEqual(self.panel(self.africo, self.tess)["sla_status"], "Signed")

		self.as_user(self.tess, X.undo_needs_checking, sla)
		self.assertEqual((self.status(sla), self.status(send)), ("Open", "Open"))
		self.assertNotEqual(frappe.db.get_value(CONTACT, self.africo, "sla_status"), "Signed")
		self.assertEqual(self.slas(), before)
		self.assertEqual(len(self.mine()), 2)
		self.assertEqual(self.panel(self.africo, self.tess)["sla_status"], "")

	def test_undo_only_for_ten_minutes_and_only_by_who_answered_or_operations(self):
		name = self.item()
		self.answer(self.tess, name, "not_a_problem")
		self.assertRaises(frappe.PermissionError, self.as_user, self.amina, X.undo_needs_checking, name)
		later = now_datetime() + timedelta(minutes=11)
		with patch("vertex_outreach.central.actions.now_datetime", return_value=later):
			self.assertRaises(frappe.ValidationError, self.as_user, self.tess, X.undo_needs_checking, name)
		self.as_user(self.dina, X.undo_needs_checking, name)
		self.assertEqual(self.status(name), "Open")

	def test_statuses_never_go_back(self):
		frappe.db.set_value(CONTACT, self.africo, "sla_status", "Signed")
		for action in ("sent", "not_sent"):
			name = self.item()  # not offered on a signed company (E5), and refused if sent anyway
			self.assertRaises(frappe.ValidationError, self.answer, self.tess, name, action)
			self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "sla_status"), "Signed")
		fix = self.item(kind="Data problem", problem="Portal", recommended_resolution="SLA status: sent")
		self.answer(self.tess, fix, "use_fix")
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "sla_status"), "Signed")

	def test_sent_not_signed_moves_the_company_forward(self):
		name = self.item()
		self.answer(self.tess, name, "sent")
		c = frappe.db.get_value(CONTACT, self.africo, ["sla_status", "company_status"], as_dict=True)
		self.assertEqual((c.sla_status, c.company_status), ("Sent", "SLA sent"))

	def test_use_suggested_fix_and_resolve_with_a_note(self):
		fix = self.item(kind="Data problem", problem="Country missing", recommended_resolution="Set country to Kenya")
		self.answer(self.tess, fix, "use_fix")
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "country"), "Kenya")
		self.as_user(self.tess, X.undo_needs_checking, fix)
		self.assertNotEqual(frappe.db.get_value(CONTACT, self.africo, "country"), "Kenya")
		odd = self.item(kind="Data problem", problem="Two spellings", recommended_resolution="Check with the partner")
		self.assertRaises(frappe.ValidationError, self.answer, self.tess, odd, "resolve")
		self.answer(self.tess, odd, "resolve", note="Confirmed the spelling by phone")
		self.assertIn("Confirmed the spelling", frappe.db.get_value(CHECK, odd, "resolution_reason"))

	def test_operations_move_a_company_between_teams(self):
		own = self.item(kind="Ownership", problem="Met by Team 1 and Team 2")
		self.answer(self.dina, own, "move", value="Team 2", note="Team 2 held the first meeting")
		c = frappe.db.get_value(CONTACT, self.africo, ["owner_type", "owner_team"], as_dict=True)
		self.assertEqual((c.owner_type, c.owner_team), ("Team", "Team 2"))
		self.as_user(self.dina, X.undo_needs_checking, own)
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "owner_team"), "Team 1")


class TestClosingByItself(ChecksTestCase):
	def test_a_new_meeting_answers_a_follow_up(self):
		follow = self.item(kind="Follow-up", problem="No follow-up after the meeting")
		frappe.db.set_value(CHECK, follow, "creation", "2026-11-20 08:00:00", update_modified=False)
		self.booked(self.amina, "contact@cabinet-africo-vo.example", "Afrique Conseil", day="2026-11-27")
		self.assertEqual(self.status(follow), "Resolved")
		self.assertEqual(frappe.db.get_value(CHECK, follow, "action_taken"), "Closed automatically")

	def test_unrelated_changes_leave_items_open(self):
		sla = self.item()
		self.booked(self.amina, "contact@cabinet-africo-vo.example", "Afrique Conseil", day="2026-11-27")
		self.assertEqual(self.status(sla), "Open")


class TestWhereTheyShow(ChecksTestCase):
	def test_my_work_counts_down_as_they_are_answered(self):
		a, b = self.item(severity="Low"), self.item(kind="Follow-up", problem="No follow-up", severity="High")
		work = self.as_user(self.tess, quick.get_home)["work"]
		self.assertEqual(work["checks_count"], 2)
		mine = [i["name"] for i in self.as_user(self.tess, X.get_my_answers)["items"]]
		self.assertEqual(mine, [b, a])  # highest severity first
		self.answer(self.tess, a, "not_a_problem")
		self.assertEqual(self.as_user(self.tess, quick.get_home)["work"]["checks_count"], 1)

	def test_fix_list_filters_and_same_answer_for_all(self):
		names = [self.item(), self.item(), self.item(kind="Follow-up", problem="x", severity="Low")]
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, X.get_fix_list)
		got = self.as_user(self.dina, X.get_fix_list, kind="SLA unclear", team="Team 1")
		self.assertEqual({i["name"] for i in got["items"]}, set(names[:2]))
		out = self.as_user(self.dina, X.resolve_many, names, "not_a_problem", "Checked the register")
		self.assertEqual((out["done"], out["skipped"]), (3, []))
		out = self.as_user(self.dina, X.resolve_many, [self.item()] + names[:1], "signed")
		self.assertEqual((out["done"], len(out["skipped"])), (1, 1))  # the second was already answered
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, X.resolve_many, names, "not_a_problem")
