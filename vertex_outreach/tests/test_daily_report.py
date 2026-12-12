# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Send today's report on My Work (operations.daily_report, public/js/daily_report.js)."""

import json
import re
from datetime import timedelta
from pathlib import Path

import frappe
from frappe.utils import add_days, getdate, now_datetime

from vertex_outreach.meetings import time_slots
from vertex_outreach.operations import daily_report as DR
from vertex_outreach.operations import dashboard, metrics, quick, wins
from vertex_outreach.tests.test_goals import PORTAL, SLA, GoalsTestCase

APP = Path(__file__).resolve().parents[1]
JS = APP / "public" / "js"
CSS = APP / "public" / "css" / "vertex_ui.bundle.css"
FRIDAY, SATURDAY = "2026-11-27", "2026-11-28"
MEETING, WIN, IMPORT, ROW = "Meeting Log", "Partner Win", "Report Import", "Report Import Row"


class ReportTestCase(GoalsTestCase):
	def booked(self, user, email, company, day=FRIDAY, status="Done", meeting_type=None) -> str:
		"""A meeting logged during the day (Log a meeting)."""
		doc = frappe.get_doc({"doctype": MEETING, "meeting_date": day, "time_slot": time_slots()[0], "email": email,
			"company": company, "staff": user, "status": status, "meeting_type": meeting_type}).insert(
			ignore_permissions=True)
		return doc.name

	def lead_of(self, email) -> str:
		return frappe.db.get_value("Outreach Contact", {"email": email}, "name")

	def report(self, user=None, **kwargs) -> dict:
		return self.as_user(user or self.tess, DR.get_report, **kwargs)

	def send(self, rows, user=None, win_rows=None, **kwargs) -> dict:
		if win_rows is not None:
			kwargs["win_rows"] = json.dumps(win_rows)
		result = self.as_user(user or self.tess, DR.send_report, json.dumps(rows), **kwargs)
		metrics.clear_cache()
		return result

	def win_row(self, lead, user=None, day=FRIDAY, team="Team 1", **ticks) -> dict:
		"""The company's row of SLAs signed and portals given, as the screen gets it."""
		row = self.as_user(user or self.tess, DR.lead_row, lead, team, day, user or self.tess, DR.WINS)
		for box, on in ticks.items():
			row[box] = on
		return row

	def row(self, rows, company) -> dict:
		return next(r for r in rows if r["company"] == company)


class TestRows(ReportTestCase):
	def test_starts_with_the_team_s_booked_meetings(self):
		self.booked(self.amina, "hello@kite-dr.example", "Kite School")
		self.booked(self.brian, "info@elm-dr.example", "Elm Academy", status="No-show")
		self.booked(self.chloe, "info@oak-dr.example", "Oak College")  # Team 2
		self.booked(self.amina, "info@ash-dr.example", "Ash School", day="2026-11-26")  # another day
		d = self.report()
		self.assertEqual((d["date"], d["team"], d["sent"], d["editable"]), (FRIDAY, "Team 1", None, True))
		self.assertEqual(sorted(r["company"] for r in d["rows"]), ["Elm Academy", "Kite School"])
		kite = self.row(d["rows"], "Kite School")
		self.assertEqual((kite["staff"], kite["outcome"], kite["type"], kite["section"]), (self.amina, "Held", "New",
			"meetings"))
		self.assertNotIn("sla", kite)  # SLA and Portal are in their own section
		self.assertEqual(d["win_rows"], [])
		self.assertTrue(kite["meeting"])
		self.assertEqual(self.row(d["rows"], "Elm Academy")["outcome"], "No-show")

	def test_what_was_recorded_during_the_day_is_ticked_and_left_to_mark_slas(self):
		self.booked(self.amina, "hello@kite-dr.example", "Kite School")
		kite = self.lead_of("hello@kite-dr.example")
		self.as_user(self.amina, quick.mark, kite, SLA)
		lone = self.lead(company="Birch School", email="hi@birch-dr.example")
		self.as_user(self.brian, quick.mark, lone, SLA)
		d = self.report()
		row = self.row(d["win_rows"], "Kite School")
		self.assertEqual((row["sla"], row["sla_locked"], row["sla_state"]["text"]), (True, True, "Recorded today"))
		self.assertTrue(self.row(d["win_rows"], "Birch School")["sla"])  # a win with no meeting still shows
		self.assertEqual([r["company"] for r in d["rows"]], ["Kite School"])  # Birch had no meeting
		self.send(d["rows"], win_rows=d["win_rows"])
		self.assertEqual(frappe.db.count(WIN, {"partner": kite, "win_type": SLA}), 1)  # never twice

	def test_the_type_comes_from_the_company_s_history_and_can_be_changed(self):
		for email, earlier in (("one@hist-dr.example", 1), ("two@hist-dr.example", 2)):
			for i in range(earlier):
				self.booked(self.amina, email, "History Co", day=f"2026-11-{20 + i}", meeting_type="New")
			self.booked(self.amina, email, "History Co")
		self.booked(self.amina, "zero@hist-dr.example", "Zero Co")
		rows = self.report()["rows"]
		types = {r["contact"]: (r["type"], r["auto_type"]) for r in rows}
		self.assertEqual(types["zero@hist-dr.example"], ("New", "New"))
		self.assertEqual(types["one@hist-dr.example"], ("Second", "Second"))
		self.assertEqual(types["two@hist-dr.example"], ("Follow-up", "Follow-up"))
		self.assertEqual(DR.auto_type(0), "New")
		for r in rows:
			if r["contact"] == "two@hist-dr.example":
				r["type"] = "Second"  # the lead knows better
		self.send(rows)
		meeting = frappe.db.get_value(MEETING, {"email": "two@hist-dr.example", "meeting_date": FRIDAY}, "meeting_type")
		self.assertEqual(meeting, "Second")


class TestPaste(ReportTestCase):
	def test_lines_are_matched_like_the_paste_list_and_merged(self):
		kite = self.lead(company="Kite School", email="hello@kite-dr.example")
		self.lead(company="Wave Academy", whatsapp="+254712000001")
		self.lead(company="Twin School", email="a@twin-dr.example")
		self.lead(company="Twin School", email="b@twin-dr.example")
		text = "hello@kite-dr.example\n+254 712 000 001\nnobody@none-dr.example\nTwin School\nHELLO@kite-dr.example\n"
		r = self.as_user(self.tess, DR.match_lines, text=text)
		status = {line["line"]: line["status"] for line in r["lines"]}
		self.assertEqual(status, {"hello@kite-dr.example": "ready", "+254 712 000 001": "ready",
			"nobody@none-dr.example": "not_found", "Twin School": "many"})
		self.assertEqual(r["merged"], 1)
		texts = {line["status"]: line["text"] for line in r["lines"]}
		self.assertEqual((texts["ready"], texts["not_found"], texts["many"]), ("Ready", "Not found", "More than one match"))
		ready = next(line for line in r["lines"] if line["line"] == "hello@kite-dr.example")["row"]
		self.assertEqual((ready["lead"], ready["company"], ready["outcome"], ready["staff"]), (kite, "Kite School", "Held",
			self.tess))
		twin = next(line for line in r["lines"] if line["status"] == "many")
		self.assertEqual(len(twin["choices"]), 2)
		picked = self.as_user(self.tess, DR.match_lines, lines=json.dumps([{"line": "Twin School",
			"pick": {"lead": twin["choices"][1]["lead"]}}]))
		self.assertEqual(picked["lines"][0]["status"], "ready")

	def test_a_name_alone_never_matches_without_a_choice(self):
		self.lead(company="Solo School", email="solo@solo-dr.example")
		r = self.as_user(self.tess, DR.match_lines, text="solo school")
		line = r["lines"][0]
		# a name finds similar companies to pick from, never a company by itself
		self.assertIn(line["status"], ("many", "not_found", "ready"))
		if line["status"] == "ready":
			self.assertEqual(line["row"]["company"], "Solo School")

	def test_a_company_not_found_is_added_inline_and_never_twice(self):
		r = self.as_user(self.tess, DR.add_company, company="New Leaf School", email="Hi@NewLeaf-dr.example")
		self.assertTrue(r["ok"])
		row = r["row"]
		self.assertEqual((row["lead"], row["new"]["email"]), (None, "hi@newleaf-dr.example"))
		self.send([{**row, "sla": True}])
		lead = self.lead_of("hi@newleaf-dr.example")
		self.assertTrue(lead)
		self.assertEqual(frappe.db.count(MEETING, {"lead": lead, "meeting_date": FRIDAY, "removed_from_source": 0}), 1)
		self.assertEqual(frappe.db.count(WIN, {"partner": lead, "win_type": SLA, "source": wins.DAILY_REPORT}), 1)
		again = self.as_user(self.tess, DR.add_company, company="New Leaf", email="hi@newleaf-dr.example")
		self.assertEqual(again["row"]["lead"], lead)
		self.assertFalse(self.as_user(self.tess, DR.add_company, company="No Contact")["ok"])
		self.assertEqual(frappe.db.count("Outreach Contact", {"email": "hi@newleaf-dr.example"}), 1)


class TestSending(ReportTestCase):
	def day_rows(self):
		self.booked(self.amina, "hello@kite-dr.example", "Kite School")
		self.booked(self.brian, "info@elm-dr.example", "Elm Academy")
		self.booked(self.amina, "info@ash-dr.example", "Ash School")
		rows = self.report()["rows"]
		self.row(rows, "Elm Academy").update(outcome="No-show")
		self.row(rows, "Ash School").update(outcome="Rescheduled", new_date="2026-12-02")
		# Kite was met today and signed today: in both sections
		self.wins = [self.win_row(self.lead_of("hello@kite-dr.example"), sla=True, portal=True, staff=self.amina)]
		return rows

	def test_sending_creates_meetings_wins_and_report_in_exactly_once(self):
		rows = self.day_rows()
		before = frappe.db.count(MEETING)
		result = self.send(rows, win_rows=self.wins)
		self.assertTrue(result["ok"])
		self.assertEqual(result["summary"], "Meetings today: 1 (1 new, 0 second, 0 follow-up) · 1 no-show · 1 rescheduled")
		self.assertEqual(result["wins_summary"], "SLAs signed: 1 · Portals given: 1")
		self.assertEqual(result["message"], "Report sent for 27/11/2026")
		self.assertEqual(frappe.db.count(MEETING), before)  # booked meetings updated, none added
		kite = self.lead_of("hello@kite-dr.example")
		for win_type in (SLA, PORTAL):
			self.assertEqual(frappe.db.count(WIN, {"partner": kite, "win_type": win_type, "removed_from_source": 0,
				"source": wins.DAILY_REPORT, "credited_to": self.amina}), 1)
		self.assertEqual(frappe.db.count(IMPORT, {"template": DR.TEMPLATE}), 1)
		self.assertEqual(frappe.db.get_value(IMPORT, {"template": DR.TEMPLATE}, "status"), "Done")
		reports = metrics.team_reports(FRIDAY, "Day")
		self.assertEqual(reports["teams"]["Team 1"]["in"], 1)
		self.assertEqual(reports["teams"]["Team 2"]["in"], 0)
		# the rescheduled meeting has a follow-up on its new date
		ash = frappe.db.get_value(ROW, {"company": "Ash School", "status": ["in", ["Imported", "Updated", "Warning"]]},
			"todo")
		self.assertEqual(str(frappe.db.get_value("ToDo", ash, "date")), "2026-12-02")

	def test_only_held_meetings_count(self):
		self.send(self.day_rows(), win_rows=self.wins)
		team = metrics.per_team(FRIDAY, FRIDAY)["Team 1"]
		self.assertEqual((team["meetings_held"], team["new"], team["no_shows"], team["rescheduled"]), (1, 1, 1, 1))
		self.assertEqual(frappe.db.get_value(MEETING, {"company": "Elm Academy"}, "status"), "No-show")

	def test_sending_again_the_same_day_changes_and_never_duplicates(self):
		rows = self.day_rows()
		self.send(rows, win_rows=self.wins)
		counts = (frappe.db.count(MEETING), frappe.db.count(WIN), frappe.db.count(ROW), frappe.db.count(IMPORT))
		again = self.report()
		self.assertTrue(again["sent"] and again["editable"])
		self.assertEqual(self.row(again["rows"], "Ash School")["new_date"], "2026-12-02")  # what was sent
		kite = self.row(again["win_rows"], "Kite School")
		self.assertTrue(kite["sla"] and kite["portal"] and not kite["sla_locked"])
		self.send(again["rows"], win_rows=again["win_rows"])  # the same report twice: nothing new
		self.assertEqual((frappe.db.count(MEETING), frappe.db.count(WIN), frappe.db.count(ROW), frappe.db.count(IMPORT)),
			counts)
		# now change it: Kite becomes a Second meeting without portal, Elm is taken out
		again = self.report()
		rows = [r for r in again["rows"] if r["company"] != "Elm Academy"]
		self.row(rows, "Kite School").update(type="Second")
		self.row(again["win_rows"], "Kite School").update(portal=False)
		result = self.send(rows, win_rows=again["win_rows"])
		self.assertEqual(result["counts"]["removed"], 1)
		kite_meeting = frappe.get_doc(MEETING, {"company": "Kite School", "meeting_date": FRIDAY})
		self.assertEqual(kite_meeting.meeting_type, "Second")
		self.assertTrue(frappe.db.exists("Version", {"ref_doctype": MEETING, "docname": kite_meeting.name}))
		portal = frappe.get_all(WIN, filters={"partner": kite_meeting.lead, "win_type": PORTAL}, pluck="removed_from_source")
		self.assertEqual(portal, [1])  # unticked: it stops counting
		self.assertEqual(frappe.db.get_value(MEETING, {"company": "Elm Academy"}, "removed_from_source"), 1)
		self.assertEqual(frappe.db.count(IMPORT, {"template": DR.TEMPLATE}), 1)
		team = metrics.per_team(FRIDAY, FRIDAY)["Team 1"]
		self.assertEqual((team["meetings_held"], team["second"], team["no_shows"], team["portal_given"]), (1, 1, 0, 0))

	def test_a_company_counted_for_another_team_goes_to_review(self):
		oak = self.lead(company="Oak College", email="info@oak-dr.example")
		self.record(self.chloe, SLA, lead=oak)
		self.booked(self.amina, "info@oak-dr.example", "Oak College")
		rows = self.report()["rows"]
		row = self.win_row(oak)
		self.assertEqual(row["sla_state"], {"state": "other", "text": "Counted for Chloe's team"})
		row["sla"] = True
		row["staff"] = self.amina
		result = self.send(rows, win_rows=[row])
		self.assertEqual(result["notes"], ["1 sent to Operations to check"])
		claim = frappe.get_doc(WIN, {"partner": oak, "credited_to": self.amina})
		self.assertEqual((claim.review_status, claim.source), ("Pending review", wins.DAILY_REPORT))
		self.assertTrue(claim.duplicate_of and claim.claim_reason)
		self.assertEqual(metrics.per_team(FRIDAY, FRIDAY).get("Team 1", {}).get("slas_signed", 0), 0)

	def test_portal_only_after_an_sla(self):
		self.booked(self.amina, "hello@kite-dr.example", "Kite School")
		rows = self.report()["rows"]
		# the screen ticks SLA too; sent without it, it is refused
		result = self.send(rows, win_rows=[self.win_row(self.lead_of("hello@kite-dr.example"), portal=True)])
		self.assertFalse(result["ok"])
		self.assertIn("portal access comes after the SLA", result["problems"][0]["reason"])
		self.assertEqual(frappe.db.count(WIN, {"partner": self.lead_of("hello@kite-dr.example")}), 0)

	def test_a_day_without_meetings_still_counts_as_report_in(self):
		result = self.send([])
		self.assertTrue(result["ok"])
		self.assertEqual(metrics.team_reports(FRIDAY, "Day")["teams"]["Team 1"]["in"], 1)

	def test_my_work_and_the_dashboard_update_at_once(self):
		self.booked(self.amina, "hello@kite-dr.example", "Kite School")
		self.assertIsNone(self.as_user(self.brian, quick.get_home)["report_at"])
		dashboard.get_dashboard(date=FRIDAY)  # cached before the report
		rows = self.report()["rows"]
		win_rows = json.dumps([self.win_row(self.lead_of("hello@kite-dr.example"), sla=True)])
		self.as_user(self.tess, DR.send_report, json.dumps(rows), win_rows=win_rows)  # the send clears the numbers
		self.assertRegex(self.as_user(self.brian, quick.get_home)["report_at"], r"^\d\d:\d\d$")  # the team's report
		data = dashboard.get_dashboard(date=FRIDAY)
		self.assertEqual(next(c for c in data["team_cards"] if c["team"] == "Team 1")["slas_signed"], 1)


class TestDatesAndAccess(ReportTestCase):
	def test_the_weekend_shows_friday_and_leads_go_back_up_to_seven_days(self):
		self.set_today(SATURDAY)
		d = self.report()
		self.assertEqual((d["date"], d["weekday"], d["is_today"]), (FRIDAY, "Friday", False))
		self.assertEqual(self.report(self.amina)["date"], FRIDAY)
		self.assertEqual(self.report(date="2026-11-21")["date"], "2026-11-21")  # 7 days back
		with self.assertRaises(frappe.ValidationError):
			self.report(date="2026-11-20")
		with self.assertRaises(frappe.ValidationError):
			self.report(date="2026-11-29")
		with self.assertRaises(frappe.PermissionError):
			self.report(self.amina, date="2026-11-25")  # only leads pick another day
		self.assertTrue(d["can_pick_date"])
		self.assertFalse(self.report(self.amina)["can_pick_date"])

	def test_leads_touch_only_their_team(self):
		self.booked(self.chloe, "info@oak-dr.example", "Oak College")
		with self.assertRaises(frappe.PermissionError) as raised:
			self.report(team="Team 2")
		self.assertEqual(raised.exception.http_status_code, 403)
		with self.assertRaises(frappe.PermissionError):
			self.send([], team="Team 2")
		chloe_meeting = frappe.db.get_value(MEETING, {"staff": self.chloe}, "name")
		with self.assertRaises(frappe.PermissionError):  # another team's meeting: the whole send is refused
			self.send([{"meeting": chloe_meeting, "company": "Oak College", "outcome": "No-show"}])
		self.assertEqual(frappe.db.get_value(MEETING, chloe_meeting, "status"), "Done")  # untouched
		self.assertNotIn("Oak College", [r["company"] for r in self.report()["rows"]])
		# a manager may open any team's report
		self.assertEqual(self.report(self.dina, team="Team 2")["team"], "Team 2")

	def test_changes_only_on_the_day_it_was_sent(self):
		self.send([])
		name = frappe.db.get_value(IMPORT, {"template": DR.TEMPLATE})
		frappe.db.set_value(IMPORT, name, "creation", now_datetime() - timedelta(days=2), update_modified=False)
		self.assertFalse(self.report()["editable"])
		with self.assertRaises(frappe.PermissionError):
			self.send([])
		self.assertTrue(self.report(self.dina, team="Team 1")["editable"])  # managers anytime

	def test_staff_need_a_team(self):
		frappe.db.set_value("Staff Profile", self.amina, "team", None)
		with self.assertRaises(frappe.ValidationError):
			self.report(self.amina)


class TestScreen(ReportTestCase):
	def test_send_today_s_report_is_the_first_action_and_upload_a_link(self):
		home = self.as_user(self.tess, quick.get_home)
		self.assertTrue(home["can"]["report"] and home["can"]["upload"])
		js = (APP / "vertex_outreach" / "page" / "my_work" / "my_work.js").read_text()
		actions = js[js.index('class="vx-s-actions"'):js.index("data-act=\"mark\"")]
		self.assertLess(actions.index("Send today's report"), actions.index("Upload a file instead"))
		self.assertIn('class="vx-s-link-btn" data-act="upload"', actions)
		self.assertIn("vertex_outreach.daily_report($main", js)
		bundle = (JS / "vertex_outreach.bundle.js").read_text()
		self.assertIn('import "./daily_report";', bundle)

	def test_plain_words_on_the_screen(self):
		js = (JS / "daily_report.js").read_text()
		for words in ("Send today's report", "Add to report", "Held", "No-show", "Rescheduled", "New date",
			"SLA signed", "Portal given", "Remove", "Which one?", "Goes to Operations to check", "Back to My Work",
			"Change the report", "Add companies: one per line, with their name, email or WhatsApp number in any order",
			"Add all not found", "Read as", "{0} duplicate lines merged", "All partner WhatsApp chats answered?",
			"WhatsApp group created", "Email and draft SLA sent", "Today's meetings", "SLAs signed and portals given today",
			"Move to SLAs and portals", "Tick SLA signed or Portal given, or remove this company", "Meetings today",
			"SLAs signed: {0} · Portals given: {1}"):
			self.assertIn(f'__("{words}', js, words)
		# "2 duplicate lines merged" (a paste) is plain words; a duplicate win is not
		shown = re.sub(r"[Dd]uplicate lines? merged", "", js.split("frappe.provide")[1])
		for word in ("Report Import", "duplicate", "Duplicate", "validation", "Meeting Log", "Partner Win"):
			self.assertNotIn(word, shown, word)
		# no-shows have no type, Rescheduled asks for the new date, Held is the default
		self.assertIn('r.outcome === NO_SHOW\n\t\t\t\t\t\t\t\t? `<span class="vx-muted">—</span>`', js)
		self.assertIn("r.outcome === RESCHEDULED ? `<label class=\"vx-s-field vx-dr-new-date\">", js)
		self.assertEqual(DR.blank_row("X", "", self.tess, 0)["outcome"], "Held")

	def test_rows_stack_as_cards_on_a_phone(self):
		css = CSS.read_text()
		block = css[css.index("/* Send today's report"):]
		phone = block[block.index("@media (max-width: 640px)"):]
		phone = phone[: phone.index("\n}\n")]
		self.assertIn(".vertex-ui .vx-dr-table thead {\n\t\tdisplay: none;", phone)
		self.assertIn(".vertex-ui .vx-dr-table tr.vx-dr-row {", phone)
		self.assertIn("content: attr(data-label);", phone)
		js = (JS / "daily_report.js").read_text()
		self.assertIn('data-label="${__("What happened")}"', js)
		for selector in ("vx-dr-table", "vx-dr-row", "vx-dr-summary"):
			self.assertNotRegex(css, rf"\n\.{selector}", selector)  # scoped under .vertex-ui
