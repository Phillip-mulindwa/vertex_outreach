# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The team's daily tasks: the two ticks per company and the day's WhatsApp question in Send
today's report, their metrics, goals on them, Today's targets on My Work and the same per team on
the dashboard."""

import frappe
from frappe.utils import getdate

from vertex_outreach.operations import daily_report as DR
from vertex_outreach.operations import dashboard, goals, metrics, quick, targets
from vertex_outreach.tests.test_daily_report import FRIDAY, MEETING, ReportTestCase

DAY = getdate(FRIDAY)


class DailyTasksTestCase(ReportTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Staff Profile", {"user": self.tess}, "team", "Team 1")

	def friday(self):
		"""Kite and Elm held, Oak a no-show; Kite gets both ticks, Elm only the group, Oak both
		(a no-show never counts)."""
		self.booked(self.amina, "hello@kite-dt.example", "Kite School")
		self.booked(self.brian, "info@elm-dt.example", "Elm Academy")
		self.booked(self.amina, "info@oak-dt.example", "Oak College", status="No-show")
		rows = self.report()["rows"]
		for company, group, email in (("Kite School", True, True), ("Elm Academy", True, False),
			("Oak College", True, True)):
			self.row(rows, company).update(wa_group=group, email_sla=email)
		return rows

	def value(self, metric, users=None):
		return metrics.count(metric, DAY, DAY, users)

	def per_team(self, metric):
		by_user = metrics.per_user(DAY, DAY)
		return sum(by_user.get(u, {}).get(metric, 0) for u in goals.members("Team 1"))


class TestTicks(DailyTasksTestCase):
	def test_rows_start_unticked_and_the_ticks_are_kept_on_the_meeting(self):
		rows = self.friday()
		self.assertFalse(any(r["wa_group"] or r["email_sla"] for r in self.report()["rows"]))
		self.send(rows, whatsapp_cleared="Yes")
		kite = frappe.db.get_value(MEETING, {"company": "Kite School"}, ["whatsapp_group_created", "follow_up_email_sent"])
		elm = frappe.db.get_value(MEETING, {"company": "Elm Academy"}, ["whatsapp_group_created", "follow_up_email_sent"])
		self.assertEqual((kite, elm), ((1, 1), (1, 0)))
		again = {r["company"]: (r["wa_group"], r["email_sla"]) for r in self.report()["rows"]}
		self.assertEqual(again["Kite School"], (True, True))
		self.assertEqual(again["Elm Academy"], (True, False))

	def test_metrics_count_held_meetings_only_and_agree_with_their_records(self):
		self.send(self.friday(), whatsapp_cleared="Yes")
		self.assertEqual(self.value("whatsapp_groups_created"), 2)  # not the no-show
		self.assertEqual(self.value("follow_up_emails_sent"), 1)
		self.assertEqual(self.per_team("whatsapp_groups_created"), 2)
		self.assertEqual(self.per_team("follow_up_emails_sent"), 1)
		rate = metrics.follow_up_rate({"meetings_held": 2, "follow_up_emails_sent": 1})
		self.assertEqual(rate, 50)
		self.assertIsNone(metrics.follow_up_rate({"meetings_held": 0}))

	def test_a_company_added_from_a_paste_keeps_its_ticks(self):
		lead = self.lead(company="Birch School", email="hi@birch-dt.example")
		row = self.as_user(self.tess, DR.lead_row, lead, "Team 1", DAY, self.tess)
		row.update(wa_group=True, email_sla=True)
		self.send([row], whatsapp_cleared="Yes")
		self.assertEqual(frappe.db.get_value(MEETING, {"company": "Birch School", "meeting_date": DAY},
			["whatsapp_group_created", "follow_up_email_sent"]), (1, 1))

	def test_unticking_is_a_change_kept_in_the_correction(self):
		before = {"k": {"company": "Kite School", "wa_group": True, "email_sla": False}}
		after = [frappe._dict(key="k", company="Kite School", outcome="Held", type="New", wa_group=False, email_sla=True)]
		changes = DR.describe_changes(before, after)
		self.assertIn("Kite School: WhatsApp group created unticked", changes)
		self.assertIn("Kite School: Email and draft SLA sent ticked", changes)


class TestWhatsAppQuestion(DailyTasksTestCase):
	def test_yes_counts_a_cleared_day_for_the_team(self):
		self.send(self.friday(), whatsapp_cleared="Yes")
		self.assertEqual(self.report()["whatsapp"], {"cleared": "Yes", "open": 0})
		self.assertEqual(self.per_team("whatsapp_cleared"), 1)
		self.assertEqual(self.value("whatsapp_cleared", [self.tess]), 1)  # counted through the lead
		self.assertEqual(self.per_team("whatsapp_open"), 0)

	def test_no_needs_how_many_are_still_open(self):
		rows = self.friday()
		with self.assertRaises(frappe.ValidationError):
			self.send(rows, whatsapp_cleared="No")
		frappe.clear_messages()
		with self.assertRaises(frappe.ValidationError):
			self.send(rows, whatsapp_cleared="Maybe")
		frappe.clear_messages()
		self.send(rows, whatsapp_cleared="No", whatsapp_open=3)
		self.assertEqual(self.report()["whatsapp"], {"cleared": "No", "open": 3})
		self.assertEqual((self.per_team("whatsapp_cleared"), self.per_team("whatsapp_open")), (0, 3))
		self.assertEqual(self.value("whatsapp_open"), 3)

	def test_left_out_the_earlier_answer_stays(self):
		rows = self.friday()
		self.send(rows, whatsapp_cleared="No", whatsapp_open=2)
		self.send(rows)
		self.assertEqual(self.report()["whatsapp"], {"cleared": "No", "open": 2})
		self.send(rows, whatsapp_cleared="Yes")
		self.assertEqual(self.report()["whatsapp"], {"cleared": "Yes", "open": 0})

	def test_unanswered_is_not_a_cleared_day(self):
		self.send(self.friday())
		self.assertEqual(self.report()["whatsapp"], {"cleared": None, "open": 0})
		self.assertEqual(self.per_team("whatsapp_cleared"), 0)

	def test_an_uploaded_report_never_counts_as_an_answer(self):
		frappe.get_doc({"doctype": "Report Import", "template": "Daily Meetings v1", "file": "/private/files/x.xlsx",
			"report_date": DAY, "reported_for": self.tess, "whatsapp_cleared": "Yes"}).insert(ignore_permissions=True)
		metrics.clear_cache()
		self.assertEqual(self.per_team("whatsapp_cleared"), 0)


class TestGoals(DailyTasksTestCase):
	def test_goals_on_the_new_metrics(self):
		self.send(self.friday(), whatsapp_cleared="Yes")
		for metric, actual in (("whatsapp_groups_created", 2), ("follow_up_emails_sent", 1), ("whatsapp_cleared", 1)):
			name = self.goal(metric=metric, period="Day", target_value=2, start_date=FRIDAY).name
			p = goals.progress(frappe.get_doc("Vertex Goal", name), DAY)
			self.assertEqual(p["actual"], actual, metric)
			self.assertEqual(p["metric_label"], metrics.GOAL_METRIC_LABELS[metric])


class TestTodaysTargets(DailyTasksTestCase):
	def setUp(self):
		super().setUp()
		# the usual daily goals: 16 meetings, 10 new, 6 second, 3 SLAs and 3 portal
		for metric, target in (("meetings_held", 16), ("new", 10), ("second", 6), ("slas_signed", 3), ("portal_given", 3)):
			self.goal(metric=metric, period="Day", target_value=target, start_date=FRIDAY)

	def items(self, data):
		return {i["key"]: i for i in data["items"]}

	def test_the_checklist_comes_from_the_goals_and_ticks_what_is_met(self):
		self.send(self.friday(), whatsapp_cleared="Yes")
		data = targets.for_teams(DAY, ["Team 1"])["Team 1"]
		i = self.items(data)
		self.assertEqual(list(i), ["meetings_held", "new", "second", "slas_signed", "portal_given",
			"follow_up_emails_sent", "whatsapp_cleared"])
		self.assertEqual((i["meetings_held"]["text"], i["meetings_held"]["met"]), ("2 of 16", False))
		self.assertEqual((i["new"]["actual"], i["new"]["target"]), (2, 10))
		self.assertEqual((i["follow_up_emails_sent"]["text"], i["follow_up_emails_sent"]["met"]),
			("1 of 2 held meetings", False))
		self.assertEqual((i["whatsapp_cleared"]["text"], i["whatsapp_cleared"]["met"]), ("Yes, all answered", True))
		self.assertEqual((data["met"], data["of"]), (1, 7))

	def test_met_when_the_target_is_reached(self):
		self.goal(metric="meetings_held", period="Day", target_value=2, start_date=FRIDAY)  # the newest applies
		rows = self.friday()
		for r in rows:
			r["email_sla"] = r["outcome"] == "Held"
		self.send(rows, whatsapp_cleared="No", whatsapp_open=4)
		i = self.items(targets.for_teams(DAY, ["Team 1"])["Team 1"])
		self.assertTrue(i["meetings_held"]["met"])
		self.assertEqual((i["follow_up_emails_sent"]["text"], i["follow_up_emails_sent"]["met"]),
			("2 of 2 held meetings", True))
		self.assertEqual((i["whatsapp_cleared"]["text"], i["whatsapp_cleared"]["met"]), ("No, 4 still open", False))

	def test_a_weekly_goal_is_scaled_to_the_day_and_no_goal_is_neither_met_nor_missed(self):
		frappe.db.delete("Vertex Goal", {"metric": "second"})
		self.goal(metric="second", period="Week", target_value=30, start_date="2026-11-23")
		frappe.db.delete("Vertex Goal", {"metric": "portal_given"})
		i = self.items(targets.for_teams(DAY, ["Team 1"])["Team 1"])
		self.assertEqual(i["second"]["target"], 6)
		self.assertEqual((i["portal_given"]["target"], i["portal_given"]["met"], i["portal_given"]["text"]),
			(None, None, "0, no goal"))
		self.assertEqual((i["follow_up_emails_sent"]["met"], i["follow_up_emails_sent"]["text"]),
			(None, "No meetings held yet"))
		self.assertEqual((i["whatsapp_cleared"]["met"], i["whatsapp_cleared"]["text"]), (None, "Not answered yet"))

	def test_my_work_shows_the_team_s_checklist(self):
		self.send(self.friday(), whatsapp_cleared="Yes")
		home = self.as_user(self.amina, quick.get_home)
		self.assertEqual((home["targets"]["team"], home["targets"]["date"]), ("Team 1", FRIDAY))
		self.assertEqual(self.items(home["targets"])["meetings_held"]["text"], "2 of 16")
		self.assertIsNone(self.as_user(self.users["dina.director"], quick.get_home)["targets"])  # no team

	def test_the_dashboard_shows_the_same_per_team_on_the_day(self):
		self.send(self.friday(), whatsapp_cleared="Yes")
		metrics.clear_cache()
		data = self.as_user(self.dina, dashboard.get_dashboard, date=FRIDAY)
		card = next(c for c in data["team_cards"] if c["team"] == "Team 1")
		self.assertEqual(card["targets"], targets.for_teams(DAY, ["Team 1"])["Team 1"])
		week = self.as_user(self.dina, dashboard.get_dashboard, date=FRIDAY, period="Week")
		self.assertNotIn("targets", next(c for c in week["team_cards"] if c["team"] == "Team 1"))
		labels = {c["metric"] for c in data["columns"]}
		self.assertTrue({"whatsapp_groups_created", "follow_up_emails_sent", "whatsapp_cleared"} <= labels)
