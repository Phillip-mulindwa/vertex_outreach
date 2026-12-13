# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Goals, My Work, manual SLA / portal wins, and goals on the Operations Dashboard."""

from datetime import date, datetime, timezone
from unittest.mock import patch

import frappe
from frappe.utils import getdate

from vertex_outreach import access
from vertex_outreach.contacts import CONTACT, CONTACTED
from vertex_outreach.meetings import time_slots
from vertex_outreach.operations import dashboard, goals, metrics, my_work, wins
from vertex_outreach.operations.distribute import PENDING_REVIEW
from vertex_outreach.tests.test_operations import TODAY, OperationsTestCase, row, xlsx
from vertex_outreach.vertex_outreach.doctype.partner_win.partner_win import review_claim

REAL_LONDON_TODAY = goals.london_today
GOAL = "Vertex Goal"
SLA, PORTAL = "SLA signed", "Portal access given"
WED = "2026-11-25"  # TODAY is Friday 27 November 2026


class GoalsTestCase(OperationsTestCase):
	def setUp(self):
		super().setUp()
		self.tess, self.dina = self.users["tess.lead"], self.users["dina.director"]
		frappe.db.set_value("Team", "Team 1", "team_lead", self.tess)
		self._today = None
		self.set_today(TODAY)

	def set_today(self, day):
		if self._today:
			self._today.stop()
		self._today = patch("vertex_outreach.operations.goals.london_today", return_value=getdate(day))
		self._today.start()
		self.addCleanup(lambda: self._today and self._today.stop())

	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def goal(self, by=None, **values):
		"""Insert a goal as `by` (the Director by default)."""
		def insert():
			return frappe.get_doc(
				{
					"doctype": GOAL,
					"scope": "Team",
					"team": "Team 1",
					"metric": "slas_signed",
					"period": "Week",
					"target_value": 5,
					"start_date": "2026-11-23",
					**values,
				}
			).insert()

		return self.as_user(by or self.dina, insert)

	def lead(self, company="Sunrise Academy", email="info@sunrise-vo.example", **values) -> str:
		return (
			frappe.get_doc({"doctype": CONTACT, "status": CONTACTED, "organization": company, "email": email,
				**values})
			.insert(ignore_permissions=True)
			.name
		)

	def record(self, user, win_type=SLA, **values):
		return self.as_user(user, wins.record_win, win_type, values)

	def meetings(self, user, count, day=WED, email="info@meet-vo.example"):
		for _i in range(count):
			frappe.get_doc(
				{
					"doctype": "Meeting Log",
					"meeting_date": day,
					"time_slot": time_slots()[0],
					"email": email,
					"company": "Meeting Co",
					"staff": user,
					"status": "Done",
					"meeting_type": "New",
				}
			).insert(ignore_permissions=True)
		metrics.clear_cache()

	def notifications(self, goal_name) -> list[dict]:
		return frappe.get_all(
			"Notification Log",
			filters={"document_type": GOAL, "document_name": goal_name},
			fields=["for_user", "subject"],
			order_by="creation",
		)


class TestTeams(GoalsTestCase):
	def test_staff_profile_team_is_a_link_to_an_active_team(self):
		meta = frappe.get_meta("Staff Profile").get_field("team")
		self.assertEqual((meta.fieldtype, meta.options), ("Link", "Team"))
		frappe.get_doc({"doctype": "Team", "team_name": "Old Team", "active": 0}).insert()
		doc = frappe.get_doc("Staff Profile", self.amina)
		doc.team = "Old Team"
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_patch_turns_team_names_into_teams(self):
		from vertex_outreach.patches.v1_8 import create_teams

		frappe.get_doc(
			{"doctype": "Meeting Log Option", "parenttype": "Outreach Settings", "parentfield": "teams",
				"parent": "Outreach Settings", "value": "Legacy Team", "idx": 99}
		).db_insert()
		# a value saved while team was still a Select, with a stray space
		frappe.db.set_value("Staff Profile", self.chloe, {"team": "Team Kampala ", "team_lead": self.tess})
		create_teams.execute()
		self.assertTrue(frappe.db.exists("Team", "Legacy Team"))
		self.assertEqual(frappe.db.get_value("Team", "Team Kampala", "team_lead"), self.tess)
		self.assertEqual(frappe.db.get_value("Staff Profile", self.chloe, "team"), "Team Kampala")
		count = frappe.db.count("Team")
		create_teams.execute()  # runs again harmlessly
		self.assertEqual(frappe.db.count("Team"), count)

	def test_team_lead_of_a_team_sees_all_its_members(self):
		from vertex_outreach.operations.scope import allowed_users

		frappe.db.set_value("Staff Profile", self.chloe, "team_lead", None)
		frappe.db.set_value("Team", "Team 2", "team_lead", self.tess)
		self.assertIn(self.chloe, allowed_users(self.tess))


class TestGoalPermissions(GoalsTestCase):
	def test_director_and_outreach_manager_set_team_goals(self):
		self.assertEqual(self.goal().title, "Team 1 · SLAs signed · 5 per week")
		manager = frappe.get_doc("User", self.dina)
		manager.remove_roles("Operations Director")
		manager.add_roles("Outreach Manager")
		self.assertTrue(self.goal(team="Team 2").name)

	def test_team_lead_may_not_set_team_goals(self):
		with self.assertRaises(frappe.PermissionError):
			self.goal(self.tess)

	def test_team_lead_sets_person_goals_for_their_own_team_only(self):
		mine = self.goal(self.tess, scope="Person", user=self.amina, metric="meetings_held", target_value=10)
		self.assertEqual(mine.title, "Amina Okello · Meetings held · 10 per week")
		with self.assertRaises(frappe.PermissionError):
			self.goal(self.tess, scope="Person", user=self.chloe)  # Team 2
		with self.assertRaises(frappe.PermissionError):
			self.goal(self.tess, scope="Person", user=self.tess)  # not themselves

		def move_to_chloe():
			doc = frappe.get_doc(GOAL, mine.name)
			doc.user = self.chloe
			doc.save()

		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, move_to_chloe)
		director_goal = self.goal()  # a Team goal: the lead can't change or delete it
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, frappe.delete_doc, GOAL, director_goal.name)

	def test_staff_cannot_set_goals_and_see_only_their_own_and_their_teams(self):
		with self.assertRaises(frappe.PermissionError):
			self.goal(self.amina, scope="Person", user=self.amina)
		team1 = self.goal()
		team2 = self.goal(team="Team 2")
		amina = self.goal(scope="Person", user=self.amina)
		brian = self.goal(scope="Person", user=self.brian)
		chloe = self.goal(scope="Person", user=self.chloe)
		seen = set(self.as_user(self.amina, frappe.get_list, GOAL, pluck="name"))
		self.assertEqual(seen, {team1.name, amina.name})
		self.assertFalse(self.as_user(self.amina, frappe.has_permission, GOAL, "read", brian.name))
		lead_sees = set(self.as_user(self.tess, frappe.get_list, GOAL, pluck="name"))
		self.assertEqual(lead_sees, {team1.name, amina.name, brian.name})
		self.assertNotIn(team2.name, lead_sees)
		self.assertNotIn(chloe.name, lead_sees)

	def test_goal_rules(self):
		with self.assertRaises(frappe.ValidationError):
			self.goal(target_value=0)
		with self.assertRaises(frappe.ValidationError):
			self.goal(concern_value=5)  # not below the target
		with self.assertRaises(frappe.ValidationError):
			self.goal(end_date="2026-11-01")
		with self.assertRaises(frappe.ValidationError):
			self.goal(metric="no_shows")


class TestPeriodsAndStatus(GoalsTestCase):
	def test_period_boundaries(self):
		self.assertEqual(metrics.period_range("2026-11-27", "Week"), (date(2026, 11, 23), date(2026, 11, 29)))
		self.assertEqual(metrics.period_range("2026-11-23", "Week"), (date(2026, 11, 23), date(2026, 11, 29)))
		self.assertEqual(metrics.period_range("2026-11-29", "Week"), (date(2026, 11, 23), date(2026, 11, 29)))
		self.assertEqual(metrics.period_range("2026-11-27", "Month"), (date(2026, 11, 1), date(2026, 11, 30)))
		self.assertEqual(metrics.period_range("2026-12-31", "Month"), (date(2026, 12, 1), date(2026, 12, 31)))
		self.assertEqual(metrics.period_range("2026-11-27", "Day"), (date(2026, 11, 27), date(2026, 11, 27)))

	def test_working_days_and_expected_by_today(self):
		self.assertEqual(goals.working_days(date(2026, 11, 23), date(2026, 11, 29)), 5)
		self.assertEqual(goals.working_days(date(2026, 11, 1), date(2026, 11, 30)), 21)
		self.assertEqual(goals.expected_share(date(2026, 11, 23), "Week"), 1 / 5)  # Monday
		self.assertEqual(goals.expected_share(date(2026, 11, 25), "Week"), 3 / 5)  # Wednesday
		self.assertEqual(goals.expected_share(date(2026, 11, 28), "Week"), 1.0)  # Saturday
		self.assertEqual(goals.expected_share(date(2026, 11, 27), "Month"), 20 / 21)
		self.assertEqual(goals.expected_share(date(2026, 11, 28), "Day"), 1.0)  # a Saturday's Day is all due
		self.assertEqual(goals.remaining_working_days(date(2026, 11, 25), "Week"), 3)  # Wed, Thu, Fri
		self.assertEqual(goals.remaining_working_days(date(2026, 11, 28), "Week"), 1)

	def test_today_is_uk_time(self):
		self.assertEqual(REAL_LONDON_TODAY(datetime(2026, 11, 27, 23, 30, tzinfo=timezone.utc)), date(2026, 11, 27))
		# British Summer Time: 23:30 UTC is already the next day in London
		self.assertEqual(REAL_LONDON_TODAY(datetime(2026, 6, 30, 23, 30, tzinfo=timezone.utc)), date(2026, 7, 1))

	def test_status_thresholds(self):
		s = goals.status_for
		self.assertEqual(s(10, 10, 6, None), goals.MET)
		self.assertEqual(s(12, 10, 6, 4.8), goals.MET)
		self.assertEqual(s(6, 10, 6, None), goals.ON_PACE)
		self.assertEqual(s(4.8, 10, 6, None), goals.SLIGHTLY_BEHIND)  # exactly 80% of expected
		self.assertEqual(s(4.7, 10, 6, None), goals.BEHIND)
		self.assertEqual(s(4, 10, 6, 4.8), goals.BELOW_CONCERN)
		self.assertEqual(s(5, 10, 6, 4.8), goals.SLIGHTLY_BEHIND)  # above the concern level
		self.assertEqual(goals.worst([goals.MET, goals.BEHIND, goals.ON_PACE]), goals.BEHIND)
		self.assertIsNone(goals.worst([]))

	def test_progress_from_metrics(self):
		self.set_today(WED)
		goal = self.goal(scope="Person", user=self.amina, metric="meetings_held", target_value=10, concern_value=8)
		cases = ((4, goals.BELOW_CONCERN), (1, goals.SLIGHTLY_BEHIND), (1, goals.ON_PACE), (4, goals.MET))
		for add, status in cases:
			self.meetings(self.amina, add)
			p = goals.progress(frappe.get_doc(GOAL, goal.name), WED)
			self.assertEqual(p["status"], status, p)
		self.assertEqual((p["actual"], p["percent"], p["expected"], p["needed_per_day"]), (10, 100, 6.0, 0))
		self.meetings(self.brian, 3)  # someone else's meetings never count
		self.assertEqual(goals.progress(frappe.get_doc(GOAL, goal.name), WED)["actual"], 10)

	def test_needed_per_day(self):
		self.set_today(WED)
		goal = self.goal(scope="Person", user=self.amina, metric="meetings_held", target_value=10)
		self.meetings(self.amina, 3)
		p = goals.progress(frappe.get_doc(GOAL, goal.name), WED)
		self.assertEqual((p["left"], p["needed_per_day"]), (7, 3))  # 7 over Wed, Thu, Fri

	def test_reports_submitted_counts_days_with_a_report(self):
		self.upload(xlsx([row(day=23), row(day=24, company="Hilltop", email="hi@hilltop-vo.example")]))
		goal = self.goal(scope="Person", user=self.amina, metric="reports_submitted", target_value=5)
		self.assertEqual(goals.progress(frappe.get_doc(GOAL, goal.name), TODAY)["actual"], 2)

	def test_ended_and_inactive_goals_dont_apply(self):
		self.goal(end_date="2026-11-22", start_date="2026-11-16")
		self.goal(active=0)
		live = self.goal()
		self.assertEqual([g.name for g in goals.current_goals(getdate(TODAY))], [live.name])


class TestCopyGoals(GoalsTestCase):
	def test_copy_last_weeks_goals(self):
		ended = self.goal(start_date="2026-11-16", end_date="2026-11-22", target_value=6)
		ongoing = self.goal(start_date="2026-11-02", metric="meetings_held", target_value=20)
		self.goal(scope="Person", user=self.amina, metric="new", start_date="2026-11-16", end_date="2026-11-22")
		self.goal(scope="Person", user=self.amina, metric="new", start_date="2026-11-23", end_date="2026-11-29")
		result = self.as_user(self.dina, goals.copy_last_period, "Week")
		self.assertEqual(len(result["created"]), 1)
		copy = frappe.get_doc(GOAL, result["created"][0])
		self.assertEqual(
			(copy.team, copy.metric, copy.target_value, str(copy.start_date), str(copy.end_date)),
			("Team 1", "slas_signed", 6, "2026-11-23", "2026-11-29"),
		)
		self.assertNotEqual(copy.name, ended.name)
		self.assertTrue(frappe.db.exists(GOAL, ongoing.name))
		self.assertEqual(self.as_user(self.dina, goals.copy_last_period, "Week")["created"], [])

	def test_team_lead_copies_only_goals_they_may_set(self):
		self.goal(start_date="2026-11-16", end_date="2026-11-22")
		self.goal(scope="Person", user=self.brian, start_date="2026-11-16", end_date="2026-11-22")
		result = self.as_user(self.tess, goals.copy_last_period, "Week")
		self.assertEqual((len(result["created"]), result["skipped"]), (1, 1))
		self.assertEqual(frappe.db.get_value(GOAL, result["created"][0], "user"), self.brian)

	def test_staff_cannot_copy(self):
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.amina, goals.copy_last_period)


class TestNotifications(GoalsTestCase):
	def test_team_goal_notifies_members_and_lead_on_create_and_target_change(self):
		goal = self.goal()
		sent = self.notifications(goal.name)
		self.assertEqual({n.for_user for n in sent}, {self.amina, self.brian, self.tess})
		self.assertIn("New goal", sent[0].subject)

		def change(**values):
			doc = frappe.get_doc(GOAL, goal.name)
			doc.update(values)
			doc.save()

		self.as_user(self.dina, change, notes="Push for December")  # not the target: nobody told
		self.assertEqual(len(self.notifications(goal.name)), 3)
		self.as_user(self.dina, change, target_value=8)
		changed = self.notifications(goal.name)[3:]
		self.assertEqual({n.for_user for n in changed}, {self.amina, self.brian, self.tess})
		self.assertIn("Goal changed", changed[0].subject)
		self.assertIn("8", changed[0].subject)
		self.assertEqual(frappe.db.get_value(GOAL, goal.name, "title"), "Team 1 · SLAs signed · 8 per week")

	def test_person_goal_notifies_only_that_person_never_its_author(self):
		goal = self.goal(self.tess, scope="Person", user=self.amina)
		self.assertEqual([n.for_user for n in self.notifications(goal.name)], [self.amina])
		lead_goal = self.goal(scope="Person", user=self.tess)  # set by the Director for Tess
		self.assertEqual([n.for_user for n in self.notifications(lead_goal.name)], [self.tess])


class TestManualWins(GoalsTestCase):
	def test_sla_for_an_existing_company(self):
		lead = self.lead()
		result = self.record(self.amina, lead=lead, note="Signed on a call")
		self.assertEqual(result["status"], wins.COUNTED)
		win = frappe.get_doc("Partner Win", result["name"])
		self.assertEqual((win.source, win.credited_to, win.partner, win.win_date), ("Manual", self.amina, lead,
			getdate(TODAY)))
		self.assertEqual(frappe.db.get_value(CONTACT, lead, "partner_stage"), "SLA signed")
		self.assertEqual(metrics.per_user(TODAY, TODAY, [self.amina])[self.amina]["slas_signed"], 1)

	def test_search_finds_a_company_by_name_email_or_whatsapp(self):
		lead = self.lead("Quokkaville Academy", whatsapp="+256772123456")
		for query in ("Quokkaville", "INFO@sunrise-vo.example", "+256 772 123 456"):
			matches = self.as_user(self.amina, wins.search_company, query)["matches"]
			self.assertEqual([m["lead"] for m in matches], [lead], query)
		self.record(self.brian, lead=lead)
		credit = self.as_user(self.amina, wins.search_company, "Quokkaville")["matches"][0]["credits"][SLA]
		self.assertEqual(credit["text"], "Already credited to Brian Mutua on 27/11/2026")

	def test_new_company_needs_an_email_or_whatsapp_and_is_never_added_twice(self):
		result = self.record(self.amina, company="Brand New Academy")
		self.assertIn("email or WhatsApp", result["error"])
		self.assertFalse(frappe.db.exists(CONTACT, {"organization": "Brand New Academy"}))
		result = self.record(self.amina, company="Brand New Academy", email=" Admissions@BrandNew-vo.example ")
		self.assertEqual(result["status"], wins.COUNTED)
		lead = frappe.get_doc(CONTACT, result["lead"])
		self.assertEqual((lead.organization, lead.email, lead.source), ("Brand New Academy",
			"admissions@brandnew-vo.example", "Manual win"))
		# the same email under another spelling of the name: the same company, already credited
		again = self.record(self.brian, company="Brand-New Academy Ltd", email="admissions@brandnew-vo.example")
		self.assertEqual(again["lead"], lead.name)
		self.assertIn("already", again)
		self.assertEqual(frappe.db.count(CONTACT, {"email": "admissions@brandnew-vo.example"}), 1)

	def test_signed_partner_is_matched_to_its_lead_or_becomes_one(self):
		# an older Signed Partner without a lead (saving one now adds its lead)
		partner = frappe.get_doc(
			{"doctype": "Signed Partner", "name": "SP-VO-TEST", "organization": "Partner Only College",
				"email": "po@partner-vo.example"}
		)
		partner.db_insert()
		match = self.as_user(self.amina, wins.search_company, "po@partner-vo.example")["matches"][0]
		self.assertEqual(match["signed_partner"], partner.name)
		result = self.record(self.amina, signed_partner=partner.name)
		self.assertEqual(frappe.db.get_value(CONTACT, result["lead"], "email"), "po@partner-vo.example")
		match = self.as_user(self.amina, wins.search_company, "po@partner-vo.example")["matches"][0]
		self.assertEqual((match["lead"], match["signed_partner"]), (result["lead"], None))

	def test_already_credited_company_goes_to_the_review_list_with_a_reason(self):
		lead = self.lead()
		first = self.record(self.amina, lead=lead)
		claim = self.record(self.brian, lead=lead)
		self.assertEqual(claim["already"]["text"], "Already credited to Amina Okello on 27/11/2026")
		self.assertEqual(frappe.db.count("Partner Win", {"partner": lead}), 1)  # nothing saved yet
		self.assertTrue(self.record(self.amina, lead=lead)["already"]["mine"])
		sent = self.record(self.brian, lead=lead, claim_reason="I ran the meeting where they signed")
		self.assertEqual(sent["status"], wins.UNDER_REVIEW)
		win = frappe.get_doc("Partner Win", sent["name"])
		self.assertEqual((win.duplicate_of, win.review_status, win.claim_reason),
			(first["name"], PENDING_REVIEW, "I ran the meeting where they signed"))
		totals = metrics.per_user(TODAY, TODAY, [self.amina, self.brian])
		self.assertEqual((totals[self.amina]["slas_signed"], totals.get(self.brian, metrics.empty())["slas_signed"]), (1, 0))
		self.as_user(self.dina, review_claim, sent["name"], "Approved", "Brian closed it")
		metrics.clear_cache()
		totals = metrics.per_user(TODAY, TODAY, [self.amina, self.brian])
		self.assertEqual((totals.get(self.amina, metrics.empty())["slas_signed"], totals[self.brian]["slas_signed"]), (0, 1))

	def test_portal_needs_a_counted_sla_unless_a_manager_overrides(self):
		lead = self.lead()
		blocked = self.record(self.amina, PORTAL, lead=lead)
		self.assertTrue(blocked["needs_sla"])
		self.assertFalse(blocked["can_override"])
		self.assertIn("no counted SLA", blocked["message"])
		with self.assertRaises(frappe.PermissionError):
			self.record(self.amina, PORTAL, lead=lead, portal_override_reason="They insisted")
		self.assertEqual(frappe.db.count("Partner Win", {"partner": lead}), 0)

		self.assertTrue(self.record(self.dina, PORTAL, lead=lead)["can_override"])
		result = self.record(self.dina, PORTAL, lead=lead, portal_override_reason="SLA signed on paper, scan to follow")
		win = frappe.get_doc("Partner Win", result["name"])
		self.assertEqual((win.portal_override_by, win.portal_override_reason),
			(self.dina, "SLA signed on paper, scan to follow"))
		self.assertEqual(result["status"], wins.COUNTED)

	def test_portal_after_an_sla(self):
		lead = self.lead()
		self.record(self.amina, lead=lead)
		result = self.record(self.amina, PORTAL, lead=lead)
		self.assertEqual(result["status"], wins.COUNTED)
		self.assertIsNone(frappe.db.get_value("Partner Win", result["name"], "portal_override_by"))
		self.assertEqual(frappe.db.get_value(CONTACT, lead, "partner_stage"), "Portal active")

	def test_backdating_limits(self):
		lead = self.lead()
		future = self.record(self.amina, lead=lead, win_date="2026-11-28")
		self.assertIn("future", future["error"])
		too_old = self.record(self.amina, lead=lead, win_date="2026-11-19")  # 8 days back
		self.assertIn("7 days", too_old["error"])
		self.assertEqual(self.record(self.amina, lead=lead, win_date="2026-11-20")["status"], wins.COUNTED)
		other = self.lead("Older Co", "old@older-vo.example")
		self.assertEqual(self.record(self.dina, lead=other, win_date="2026-10-01")["status"], wins.COUNTED)
		self.assertIn("future", self.record(self.dina, lead=other, win_date="2026-11-30")["error"])

	def test_staff_change_or_delete_own_manual_wins_on_the_same_day_only(self):
		lead = self.lead()
		name = self.record(self.amina, lead=lead)["name"]
		frappe.db.set_value("Partner Win", name, "creation", datetime(2026, 11, 27, 10, 0))
		self.as_user(self.amina, wins.update_manual_win, name, {"note": "Scan attached", "win_date": "2026-11-26"})
		self.assertEqual(frappe.db.get_value("Partner Win", name, "note"), "Scan attached")
		versions = frappe.get_all("Version", filters={"ref_doctype": "Partner Win", "docname": name}, pluck="data")
		self.assertTrue(any("Scan attached" in v for v in versions))
		with self.assertRaises(frappe.PermissionError):  # not Brian's to change
			self.as_user(self.brian, wins.update_manual_win, name, {"note": "Mine"})

		def change_win_type():
			doc = frappe.get_doc("Partner Win", name)
			doc.win_type = PORTAL
			doc.save()

		with self.assertRaises(frappe.PermissionError):  # only the date, evidence and note
			self.as_user(self.amina, change_win_type)

		self.set_today("2026-11-28")
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.amina, wins.update_manual_win, name, {"note": "Too late"})
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.amina, wins.delete_manual_win, name)
		self.as_user(self.dina, wins.update_manual_win, name, {"note": "Checked by Dina"})
		self.assertEqual(frappe.db.get_value("Partner Win", name, "note"), "Checked by Dina")

		self.set_today(TODAY)
		self.as_user(self.amina, wins.delete_manual_win, name)
		self.assertFalse(frappe.db.exists("Partner Win", name))

	def test_staff_cannot_touch_imported_wins(self):
		self.upload(xlsx([row(day=24, sla="Yes")]))
		name = frappe.db.get_value("Partner Win", {"credited_to": self.amina}, "name")
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.amina, wins.update_manual_win, name, {"note": "x"})
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.amina, frappe.delete_doc, "Partner Win", name)

	def test_manual_and_imported_win_for_the_same_company_count_once(self):
		# manual first, then the same company ticked on a daily report
		lead = self.lead()
		self.record(self.amina, lead=lead, win_date="2026-11-23")
		self.upload(xlsx([row(day=24, staff="Brian Mutua", sla="Yes")]), user=self.brian)
		imported = frappe.get_all("Partner Win", filters={"partner": lead, "source": "Import"},
			fields=["review_status", "duplicate_of"])
		self.assertEqual([w.review_status for w in imported], [PENDING_REVIEW])
		metrics.clear_cache()
		week = metrics.per_user("2026-11-23", "2026-11-29")
		self.assertEqual(sum(m["slas_signed"] for m in week.values()), 1)

		# imported first, then entered by hand
		self.upload(xlsx([row(day=24, company="Hilltop", email="hi@hilltop-vo.example", sla="Yes")]))
		hilltop = frappe.db.get_value(CONTACT, {"email": "hi@hilltop-vo.example"}, "name")
		claim = self.record(self.brian, lead=hilltop)
		self.assertEqual(claim["already"]["text"], "Already credited to Amina Okello on 24/11/2026")
		metrics.clear_cache()
		week = metrics.per_user("2026-11-23", "2026-11-29")
		self.assertEqual(sum(m["slas_signed"] for m in week.values()), 2)

	def test_only_operations_staff_record_wins(self):
		checker = frappe.get_doc(
			{"doctype": "User", "email": "checker@vertex-vo.example", "first_name": "Check",
				"roles": [{"role": "Outreach User"}], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		with self.assertRaises(frappe.PermissionError):
			self.record(checker.name, lead=self.lead())


class TestCompanySearchInWins(GoalsTestCase):
	def bare_lead(self, company) -> str:
		"""A lead without an email or WhatsApp, as older imports left them (saving one now needs either)."""
		from vertex_outreach.identifiers import organization_key

		doc = frappe.get_doc(
			{"doctype": CONTACT, "name": f"LEAD-VO-{organization_key(company).replace(' ', '-')}", "status": CONTACTED,
				"organization": company, "organization_key": organization_key(company)}
		)
		doc.db_insert()
		return doc.name

	def test_name_search_finds_companies_without_contact_details(self):
		bare = self.bare_lead("Zebrafinch Tutors")
		with_email = self.lead("Zebrafinch Tutors Annex", "annex@zebra-vo.example")
		matches = self.as_user(self.amina, wins.search_company, "zebrafinch")["matches"]
		by_lead = {m["lead"]: m for m in matches}
		self.assertEqual(set(by_lead), {bare, with_email})
		self.assertTrue(by_lead[bare]["no_contact"])
		self.assertFalse(by_lead[with_email]["no_contact"])

	def test_contact_details_are_asked_for_and_saved_on_the_company(self):
		bare = self.bare_lead("Zebrafinch Tutors")
		missing = self.record(self.amina, lead=bare)
		self.assertIn("Add one before saving", missing["error"])
		self.assertEqual(frappe.db.count("Partner Win", {"partner": bare}), 0)

		self.lead("Other School", "taken@other-vo.example")
		taken = self.record(self.amina, lead=bare, email="taken@other-vo.example")
		self.assertIn("already belongs to Other School", taken["error"])
		self.assertIsNone(frappe.db.get_value(CONTACT, bare, "email"))

		saved = self.record(self.amina, lead=bare, email=" Info@Zebra-VO.example ", whatsapp="+256 772 555 111")
		self.assertEqual(saved["status"], wins.COUNTED)
		self.assertEqual(frappe.db.get_value(CONTACT, bare, ["email", "whatsapp"]),
			("info@zebra-vo.example", "+256772555111"))
		self.assertFalse(self.as_user(self.amina, wins.search_company, "zebrafinch")["matches"][0]["no_contact"])

	def test_contact_details_survive_a_claim_retry(self):
		bare = self.bare_lead("Zebrafinch Tutors")
		self.record(self.amina, lead=bare, email="info@zebra-vo.example")
		# Brian now finds it with its email; his claim goes to review
		claim = self.record(self.brian, lead=bare, claim_reason="Mine")
		self.assertEqual(claim["status"], wins.UNDER_REVIEW)

	def test_similar_names_are_shown_before_adding_a_new_company(self):
		gro = self.lead("Quillwort Consult Ltd", "gro@gro-vo.example")
		similar = self.as_user(self.amina, wins.check_new_company, "quillwort   consult, LIMITED")["similar"]
		self.assertEqual([m["lead"] for m in similar], [gro])
		self.assertEqual(self.as_user(self.amina, wins.check_new_company, "Quillwort Consulting")["similar"], [])

		leads = frappe.db.count(CONTACT)
		asked = self.record(self.amina, company="Quillwort-Consult Co.", email="new@gro2-vo.example")
		self.assertEqual([m["lead"] for m in asked["similar"]], [gro])
		self.assertEqual(frappe.db.count(CONTACT), leads)  # nothing added yet
		# a confirmation for another name doesn't count
		other = self.record(self.amina, company="Quillwort-Consult Co.", email="new@gro2-vo.example",
			not_similar_to="Something Else")
		self.assertIn("similar", other)

		added = self.record(self.amina, company="Quillwort-Consult Co.", email="new@gro2-vo.example",
			not_similar_to="Quillwort-Consult Co.")
		self.assertEqual(added["status"], wins.COUNTED)
		self.assertNotEqual(added["lead"], gro)
		self.assertEqual(frappe.db.count(CONTACT), leads + 1)

	def test_a_new_company_known_by_its_email_is_not_asked_about(self):
		gro = self.lead("Quillwort Consult Ltd", "gro@gro-vo.example")
		result = self.record(self.amina, company="Quillwort Consult", email="gro@gro-vo.example")
		self.assertEqual((result["lead"], result["status"]), (gro, wins.COUNTED))


class TestMyWork(GoalsTestCase):
	def test_shows_only_my_goals_and_my_entries(self):
		mine = self.goal(scope="Person", user=self.amina, metric="meetings_held", target_value=10)
		self.goal(scope="Person", user=self.brian, metric="meetings_held", target_value=10)
		team1 = self.goal()
		self.goal(team="Team 2")
		lead = self.lead()
		self.record(self.amina, lead=lead)
		self.record(self.brian, lead=self.lead("Brian Co", "b@brianco-vo.example"))
		self.meetings(self.amina, 2)
		self.meetings(self.brian, 1, email="x@other-vo.example")
		data = self.as_user(self.amina, my_work.get_my_work)
		self.assertEqual([g["name"] for g in data["my_goals"]], [mine.name])
		self.assertEqual([g["name"] for g in data["team_goals"]], [team1.name])
		self.assertEqual(data["team"], "Team 1")
		kinds = sorted((e["kind"], e["company"], e["status"]) for e in data["recent"])
		self.assertEqual(kinds, [("Meeting", "Meeting Co", "Counted"), ("Meeting", "Meeting Co", "Counted"),
			(SLA, "Sunrise Academy", "Counted")])
		self.assertTrue(all(data["can"].values()))
		g = data["my_goals"][0]
		self.assertEqual((g["actual"], g["status"]), (2, goals.BEHIND))

	def test_team_total_and_what_i_contributed(self):
		self.goal(target_value=6)
		for i in range(2):
			self.record(self.amina, lead=self.lead(f"Amina Co {i}", f"a{i}@amina-vo.example"))
		self.record(self.brian, lead=self.lead("Brian Co", "b@brianco-vo.example"))
		self.record(self.chloe, lead=self.lead("Chloe Co", "c@chloeco-vo.example"))  # Team 2
		team = self.as_user(self.amina, my_work.get_my_work)["team_goals"][0]
		self.assertEqual((team["actual"], team["contributed"], team["percent"]), (3, 2, 50))
		self.assertEqual(self.as_user(self.brian, my_work.get_my_work)["team_goals"][0]["contributed"], 1)

	def test_recent_entries_show_review_status(self):
		lead = self.lead()
		self.record(self.amina, lead=lead)
		claim = self.record(self.brian, lead=lead, claim_reason="Mine")
		statuses = [e["status"] for e in self.as_user(self.brian, my_work.get_my_work)["recent"]]
		self.assertEqual(statuses, [wins.UNDER_REVIEW])
		self.as_user(self.dina, review_claim, claim["name"], "Rejected", "Amina's")
		statuses = [e["status"] for e in self.as_user(self.brian, my_work.get_my_work)["recent"]]
		self.assertEqual(statuses, [wins.REJECTED_LABEL])
		old = self.record(self.amina, lead=self.lead("Old Co", "o@oldco-vo.example"), win_date="2026-11-20")
		frappe.db.set_value("Partner Win", old["name"], "win_date", "2026-11-01")  # outside 14 days
		names = [e["name"] for e in self.as_user(self.amina, my_work.get_my_work)["recent"]]
		self.assertNotIn(old["name"], names)

	def test_staff_see_only_their_own_wins(self):
		lead = self.lead()
		amina = self.record(self.amina, lead=lead)["name"]
		brian = self.record(self.brian, lead=self.lead("Brian Co", "b@brianco-vo.example"))["name"]
		self.assertEqual(self.as_user(self.amina, frappe.get_list, "Partner Win", pluck="name"), [amina])
		self.assertFalse(self.as_user(self.amina, frappe.has_permission, "Partner Win", "read", brian))

	def test_landing_pages(self):
		self.assertEqual(access.home_route(self.amina), "/app/my-work")
		self.assertEqual(access.home_route(self.tess), "/app/my-work")
		self.assertEqual(access.home_route(self.dina), "/app/ops-dashboard")
		checker = frappe.get_doc(
			{"doctype": "User", "email": "checker@vertex-vo.example", "first_name": "Check",
				"roles": [{"role": "Outreach User"}, {"role": "Daily Reporter"}], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		# a Daily Reporter lands on My Work, also when they check leads (first match wins)
		self.assertEqual(access.home_route(checker.name), "/app/my-work")
		self.assertTrue(self.as_user(self.amina, frappe.get_doc("Page", "my-work").is_permitted))
		self.assertTrue(self.as_user(self.amina, frappe.get_doc("Page", "vertex-goals").is_permitted))  # read only
		self.assertTrue(self.as_user(self.dina, frappe.get_doc("Page", "vertex-goals").is_permitted))

	def test_my_work_needs_an_operations_role(self):
		checker = frappe.get_doc(
			{"doctype": "User", "email": "checker@vertex-vo.example", "first_name": "Check",
				"roles": [{"role": "Outreach User"}], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(checker.name, my_work.get_my_work)


class TestDashboardGoals(GoalsTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Outreach Settings", {"default_sla_target": 4, "default_sla_period": "Week"})
		frappe.clear_document_cache("Outreach Settings", "Outreach Settings")
		metrics.clear_cache()

	def cards(self, period="Week"):
		metrics.clear_cache()
		data = dashboard.get_dashboard(date=TODAY, period=period)
		return data, {c["team"]: c for c in data["team_cards"]}

	def test_falls_back_to_the_setting_without_a_goal(self):
		_data, cards = self.cards()
		self.assertEqual((cards["Team 1"]["sla_target"], cards["Team 1"]["sla_target_source"]), (4, "setting"))
		_data, cards = self.cards("Day")  # the default is weekly
		self.assertIsNone(cards["Team 1"]["sla_target"])

	def test_uses_active_goals_when_present(self):
		self.goal(target_value=7)
		self.record(self.amina, lead=self.lead())
		data, cards = self.cards()
		team1 = cards["Team 1"]
		self.assertEqual((team1["sla_target"], team1["sla_target_source"], team1["slas_signed"]), (7, "goal", 1))
		self.assertEqual((cards["Team 2"]["sla_target"], cards["Team 2"]["sla_target_source"]), (4, "setting"))
		self.assertEqual(data["sla_card"]["actual"], 1)
		self.assertEqual(data["sla_card"]["target"], 7 + 4 * (len(cards) - 1))

	def test_people_get_a_goal_pill_and_below_concern_needs_attention(self):
		goal = self.goal(scope="Person", user=self.amina, metric="meetings_held", target_value=10, concern_value=8)
		self.goal(scope="Person", user=self.amina, metric="slas_signed", target_value=1)
		self.record(self.amina, lead=self.lead())  # the SLA goal is met, meetings far behind
		data, _cards = self.cards()
		rows = {r["user"]: r for r in data["rows"]}
		self.assertEqual(rows[self.amina]["goal_status"], goals.BELOW_CONCERN)
		self.assertIsNone(rows[self.chloe]["goal_status"])
		self.assertEqual([g["name"] for g in data["attention"]["goals_below_concern"]], [goal.name])

	def test_team_lead_sees_only_their_teams_goals(self):
		self.goal(team="Team 2", concern_value=4, target_value=5)
		self.goal(concern_value=4, target_value=5)
		data = self.as_user(self.tess, dashboard.get_dashboard, date=TODAY, period="Week")
		self.assertEqual([c["team"] for c in data["team_cards"]], ["Team 1"])
		self.assertEqual({g["who"] for g in data["attention"]["goals_below_concern"]}, {"Tess's team"})


class TestGoalsPage(GoalsTestCase):
	def test_groups_goals_by_team(self):
		self.goal()
		self.goal(scope="Person", user=self.chloe, metric="new", period="Month", target_value=8)
		data = self.as_user(self.dina, goals.get_goals, TODAY)
		groups = {g["team"]: g["goals"] for g in data["groups"]}
		self.assertEqual([g["who"] for g in groups["Team 1"]], ["Tess's team"])  # named after its lead
		self.assertEqual([g["who"] for g in groups["Team 2"]], ["Chloe Nakato"])
		monthly = self.as_user(self.dina, goals.get_goals, TODAY, "Month")
		self.assertEqual(sum(len(g["goals"]) for g in monthly["groups"]), 1)
		# a team lead reads their own team's goals only, and may not set any (live, 13 Dec)
		mine = self.as_user(self.tess, goals.get_goals, TODAY)
		self.assertFalse(mine["can_edit"])
		self.assertNotIn("Team 2", [g["team"] for g in mine["groups"]])
		self.assertIn("Team 1", [g["team"] for g in mine["groups"]])

	def test_quick_add_and_edit(self):
		saved = self.as_user(self.dina, goals.save_goal, {"scope": "Team", "team": "Team 2", "metric": "meetings_held",
			"period": "Day", "target_value": 6, "start_date": TODAY})
		self.as_user(self.dina, goals.save_goal, {"name": saved["name"], "target_value": 9})
		self.assertEqual(frappe.db.get_value(GOAL, saved["name"], "target_value"), 9)
		versions = frappe.get_all("Version", filters={"ref_doctype": GOAL, "docname": saved["name"]}, pluck="data")
		self.assertTrue(any("target_value" in v for v in versions))
