# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Send today's report in two sections: Today's meetings (Meeting Logs) and SLAs signed and
portals given (Partner Wins only, never a Meeting Log), moving a company from the first to the
second in Correct report, and the managers' list of meetings likely added only for an SLA."""

import json
from datetime import datetime
from unittest.mock import patch

import frappe

from vertex_outreach.operations import daily_report as DR
from vertex_outreach.operations import manage, metrics, quick, wins
from vertex_outreach.tests.test_daily_report import FRIDAY, MEETING, ROW, WIN, ReportTestCase
from vertex_outreach.tests.test_goals import PORTAL, SLA
from vertex_outreach.tests.test_operations import row as sheet_row
from vertex_outreach.tests.test_operations import xlsx


def team1(metric, day=FRIDAY) -> int:
	return metrics.per_team(day, day).get("Team 1", {}).get(metric, 0)


class TestWinsSection(ReportTestCase):
	def test_section_2_rows_create_wins_but_no_meeting_logs(self):
		met_before = self.lead(company="Kite School", email="hello@kite-sc.example")
		self.booked(self.amina, "hello@kite-sc.example", "Kite School", day="2026-11-10")  # met weeks ago
		paste = self.as_user(self.tess, DR.match_lines, text="hello@kite-sc.example", section="wins")
		row = paste["lines"][0]["row"]
		self.assertEqual((row["section"], row["sla"], row["portal"]), ("wins", False, False))
		self.assertNotIn("outcome", row)  # no meeting status, no type
		self.assertNotIn("type", row)
		added = self.as_user(self.tess, DR.add_company, "Birch School", "hi@birch-sc.example", section="wins")["row"]
		meetings_before = frappe.db.count(MEETING)
		result = self.send([], win_rows=[{**row, "sla": True, "portal": True}, {**added, "sla": True}])
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual(frappe.db.count(MEETING), meetings_before)  # never a Meeting Log
		birch = self.lead_of("hi@birch-sc.example")
		for lead, win_type in ((met_before, SLA), (met_before, PORTAL), (birch, SLA)):
			win = frappe.get_doc(WIN, {"partner": lead, "win_type": win_type})
			self.assertEqual((str(win.win_date), win.credited_to, win.team, win.source, win.removed_from_source),
				(FRIDAY, self.tess, "Team 1", wins.DAILY_REPORT, 0))
		self.assertEqual((team1("slas_signed"), team1("portal_given"), team1("meetings_held")), (2, 1, 0))
		self.assertEqual(result["summary"], "Meetings today: 0 (0 new, 0 second, 0 follow-up)")
		self.assertEqual(result["wins_summary"], "SLAs signed: 2 · Portals given: 1")
		self.assertEqual(metrics.team_reports(FRIDAY, "Day")["teams"]["Team 1"]["in"], 1)  # still a report
		# opened again: the companies are in SLAs signed and portals given only
		d = self.report()
		self.assertEqual((d["rows"], sorted(r["company"] for r in d["win_rows"])), ([], ["Birch School", "Kite School"]))

	def test_a_company_in_both_sections_is_one_meeting_and_one_sla(self):
		self.booked(self.amina, "hello@kite-sc.example", "Kite School")
		kite = self.lead_of("hello@kite-sc.example")
		d = self.report()
		result = self.send(d["rows"], win_rows=[self.win_row(kite, sla=True, staff=self.amina)])
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual(frappe.db.count(MEETING, {"lead": kite, "removed_from_source": 0}), 1)
		self.assertEqual(frappe.db.count(WIN, {"partner": kite, "removed_from_source": 0}), 1)
		self.assertEqual((team1("meetings_held"), team1("slas_signed")), (1, 1))
		# two rows of the report, one per section
		report = DR.sent_report("Team 1", FRIDAY)
		self.assertEqual(frappe.db.count(ROW, {"report_import": report.name, "partner": kite}), 2)
		again = self.report()
		self.assertEqual(([r["company"] for r in again["rows"]], [r["company"] for r in again["win_rows"]]),
			(["Kite School"], ["Kite School"]))
		# sent again unchanged: nothing new
		counts = (frappe.db.count(MEETING), frappe.db.count(WIN), frappe.db.count(ROW))
		self.send(again["rows"], win_rows=again["win_rows"])
		self.assertEqual((frappe.db.count(MEETING), frappe.db.count(WIN), frappe.db.count(ROW)), counts)

	def test_a_row_with_neither_tick_blocks_sending(self):
		kite = self.lead(company="Kite School", email="hello@kite-sc.example")
		with self.assertRaises(frappe.ValidationError) as raised:
			self.send([], win_rows=[self.win_row(kite)])
		self.assertIn("Tick SLA signed or Portal given, or remove this company", str(raised.exception))
		frappe.clear_messages()
		self.assertFalse(DR.sent_report("Team 1", FRIDAY))  # nothing was sent
		self.assertEqual(frappe.db.count(WIN, {"partner": kite}), 0)

	def test_already_counted_stays_once_org_wide(self):
		kite = self.lead(company="Kite School", email="hello@kite-sc.example")
		self.record(self.amina, SLA, lead=kite, win_date="2026-11-25")  # counted on an earlier day
		row = self.win_row(kite)
		self.assertEqual(row["sla_state"], {"state": "done", "text": "Already counted"})
		result = self.send([], win_rows=[{**row, "sla": True}])
		self.assertEqual(result["counts"]["already"], 1)
		self.assertEqual(frappe.db.count(WIN, {"partner": kite, "win_type": SLA}), 1)
		# counted for another team: the claim goes to Operations to check
		oak = self.lead(company="Oak College", email="info@oak-sc.example")
		self.record(self.chloe, SLA, lead=oak)
		other = self.win_row(oak, sla=True)
		self.assertEqual(other["sla_state"]["state"], "other")
		result = self.send([], win_rows=[{**self.win_row(kite), "sla": True}, other])
		self.assertEqual(result["notes"], ["1 sent to Operations to check"])
		self.assertEqual(frappe.db.get_value(WIN, {"partner": oak, "credited_to": self.tess}, "review_status"),
			"Pending review")
		self.assertEqual(team1("slas_signed"), 0)

	def test_portal_only_after_a_counted_sla(self):
		kite = self.lead(company="Kite School", email="hello@kite-sc.example")
		result = self.send([], win_rows=[self.win_row(kite, portal=True)])
		self.assertFalse(result["ok"])
		self.assertIn("portal access comes after the SLA", result["problems"][0]["reason"])
		self.assertEqual(frappe.db.count(WIN, {"partner": kite}), 0)
		# with Portal and SLA ticked together, both count
		self.assertTrue(self.send([], win_rows=[self.win_row(kite, portal=True, sla=True)])["ok"])
		self.assertEqual((team1("slas_signed"), team1("portal_given")), (1, 1))

	def test_portal_alone_after_an_sla_counted_on_an_earlier_day(self):
		kite = self.lead(company="Kite School", email="hello@kite-sc.example")
		self.record(self.tess, SLA, lead=kite, win_date="2026-11-24")
		row = self.win_row(kite, portal=True)
		self.assertEqual(row["sla_state"]["state"], "done")
		result = self.send([], win_rows=[row])
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual((team1("slas_signed"), team1("portal_given")), (0, 1))

	def test_unticking_or_removing_a_win_row_stops_it_counting(self):
		kite = self.lead(company="Kite School", email="hello@kite-sc.example")
		elm = self.lead(company="Elm Academy", email="info@elm-sc.example")
		self.send([], win_rows=[self.win_row(kite, sla=True, portal=True), self.win_row(elm, sla=True)])
		self.assertEqual((team1("slas_signed"), team1("portal_given")), (2, 1))
		d = self.report()
		self.row(d["win_rows"], "Kite School")["portal"] = False
		self.send([], win_rows=[r for r in d["win_rows"] if r["company"] != "Elm Academy"])
		self.assertEqual((team1("slas_signed"), team1("portal_given")), (1, 0))
		self.assertEqual(frappe.db.count(WIN, {"partner": elm}), 1)  # kept, not deleted

	def test_a_report_sent_before_the_two_sections_keeps_its_wins(self):
		"""Wins sent with the old layout were keyed by the company's meeting row: the company's row
		of SLAs signed and portals given takes them over, so unticking still works."""
		self.booked(self.amina, "hello@kite-sc.example", "Kite School")
		kite = self.lead_of("hello@kite-sc.example")
		rows = self.report()["rows"]
		rows[0].update(sla=True, portal=True)
		self.send(rows)  # an old page: no win_rows, the ticks on the meeting row
		self.assertEqual((team1("meetings_held"), team1("slas_signed"), team1("portal_given")), (1, 1, 1))
		old_key = frappe.db.get_value(WIN, {"partner": kite, "win_type": SLA}, "import_row_key")
		self.assertNotEqual(old_key, DR.row_key("Team 1", FRIDAY, kite))  # already the new key
		# a win saved with the meeting row's key, as the old layout did
		frappe.db.sql("update `tabPartner Win` set import_row_key = %s where partner = %s",
			(DR.row_key("Team 1", FRIDAY, kite), kite))
		d = self.report()
		win = self.row(d["win_rows"], "Kite School")
		self.assertTrue(win["sla"] and win["portal"])
		win["portal"] = False
		self.send(d["rows"], win_rows=d["win_rows"])
		self.assertEqual((team1("meetings_held"), team1("slas_signed"), team1("portal_given")), (1, 1, 0))
		self.assertEqual(frappe.db.count(WIN, {"partner": kite, "win_type": SLA}), 1)

	def test_drafts_keep_both_sections(self):
		self.booked(self.amina, "hello@kite-sc.example", "Kite School")
		kite = self.lead_of("hello@kite-sc.example")
		elm = self.lead(company="Elm Academy", email="info@elm-sc.example")
		d = self.report()
		meeting = d["rows"][0]["meeting"]
		self.as_user(self.tess, DR.save_draft, json.dumps([]), removed=json.dumps([d["rows"][0]["key"]]),
			win_rows=json.dumps([self.win_row(kite), self.win_row(elm, sla=True)]),
			win_lines=json.dumps([{"line": "nobody@x.example", "status": "not_found"}]),
			taken_out=json.dumps([{"meeting": meeting, "moved": True, "company": "Kite School"}]))
		again = self.report()
		self.assertEqual(again["rows"], [])  # moved out, it stays out
		self.assertEqual([(r["company"], r["sla"]) for r in again["win_rows"]], [("Kite School", False),
			("Elm Academy", True)])
		self.assertEqual(again["draft"]["taken_out"][0]["meeting"], meeting)
		self.assertEqual(again["draft"]["win_lines"][0]["line"], "nobody@x.example")


class TestMovingMeetings(ReportTestCase):
	def setUp(self):
		super().setUp()
		self.set_today("2026-11-30")  # Monday
		self.now = patch("vertex_outreach.operations.daily_report.london_now",
			return_value=datetime(2026, 11, 30, 11, tzinfo=wins.LONDON))  # a lead may still change Friday's
		self.now.start()
		self.addCleanup(self.now.stop)

	def imported_friday(self):
		"""Friday's report uploaded as a file, before the two sections: Kite (met two weeks ago)
		was given a Held meeting only to record its SLA; Elm was really met. No times: no slot."""
		self.booked(self.amina, "hello@kite-sc.example", "Kite School", day="2026-11-13")
		report = self.upload(xlsx([
			sheet_row(day=27, company="Kite School", email="hello@kite-sc.example", meeting_type="Second", sla="Yes",
				at=None),
			sheet_row(day=27, company="Elm Academy", email="info@elm-sc.example", at=None),
		]))
		self.assertEqual(report.status, "Done")
		frappe.db.sql("update `tabMeeting Log` set team = 'Team 1' where meeting_date = %s", FRIDAY)
		frappe.db.sql("update `tabPartner Win` set team = 'Team 1' where win_date = %s", FRIDAY)
		metrics.clear_cache()
		self.kite = self.lead_of("hello@kite-sc.example")
		self.meeting = frappe.db.get_value(MEETING, {"lead": self.kite, "meeting_date": FRIDAY})
		self.assertFalse(frappe.db.get_value(MEETING, self.meeting, "time_slot"))
		self.assertTrue(frappe.db.get_value(MEETING, self.meeting, "source_import_row"))  # linked: never deleted
		self.assertEqual((team1("meetings_held"), team1("slas_signed")), (2, 1))

	def test_moving_an_imported_meeting_to_slas_drops_it_from_the_counts(self):
		self.imported_friday()
		d = self.report(self.dina, date=FRIDAY, team="Team 1")
		self.assertTrue(d["correction"])
		kite = self.row(d["rows"], "Kite School")
		self.assertEqual(kite["meeting"], self.meeting)
		self.assertEqual(self.row(d["win_rows"], "Kite School")["sla"], True)  # already shown in section 2
		moved = self.as_user(self.dina, DR.move_row, json.dumps(kite), date=FRIDAY, team="Team 1")["row"]
		self.assertEqual((moved["section"], moved["lead"], moved["staff"]), ("wins", self.kite, self.amina))
		rows = [r for r in d["rows"] if r["company"] != "Kite School"]
		result = self.send(rows, self.dina, date=FRIDAY, team="Team 1", reason="Kite was only signing the SLA",
			win_rows=d["win_rows"], taken_out=json.dumps([{"meeting": self.meeting, "moved": True}]))
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual(result["counts"]["taken_out"], 1)
		self.assertEqual(frappe.db.get_value(MEETING, self.meeting, "removed_from_source"), 1)
		self.assertTrue(frappe.db.exists(MEETING, self.meeting))  # kept, never deleted
		self.assertEqual((team1("meetings_held"), team1("second"), team1("slas_signed")), (1, 0, 1))
		comment = frappe.db.get_value("Comment", {"reference_doctype": MEETING, "reference_name": self.meeting,
			"comment_type": "Info"}, ["content", "owner"], as_dict=True)
		self.assertIn("Moved to SLAs signed and portals given", comment.content)
		self.assertIn("Kite was only signing the SLA", comment.content)
		self.assertEqual(comment.owner, self.dina)
		correction = frappe.get_doc(DR.CORRECTION, {"team": "Team 1", "report_date": FRIDAY})
		self.assertIn("Moved Kite School from the meetings to SLAs signed and portals given", correction.changes)
		self.assertNotIn("Removed Kite School", correction.changes)
		# the dashboard, standings and My Work read the same numbers
		again = self.report(self.dina, date=FRIDAY, team="Team 1")
		self.assertEqual([r["company"] for r in again["rows"]], ["Elm Academy"])
		self.assertEqual([r["company"] for r in again["win_rows"]], ["Kite School"])
		self.assertEqual(metrics.count("meetings_held", FRIDAY, FRIDAY), 1)

	def test_a_lead_can_move_it_within_their_window_with_a_reason(self):
		self.booked(self.amina, "hello@kite-sc.example", "Kite School", day="2026-11-13")
		self.booked(self.amina, "hello@kite-sc.example", "Kite School")
		self.send(self.report(date=FRIDAY)["rows"], date=FRIDAY)
		self.assertEqual(team1("meetings_held"), 1)
		d = self.report(date=FRIDAY)
		self.assertTrue(d["editable"] and not d["correction"])
		kite = self.row(d["rows"], "Kite School")
		taken = json.dumps([{"meeting": kite["meeting"], "moved": True}])
		win = self.win_row(self.lead_of("hello@kite-sc.example"), sla=True)
		with self.assertRaises(frappe.ValidationError) as raised:  # why is needed
			self.send([], date=FRIDAY, win_rows=[win], taken_out=taken)
		self.assertIn("Say why you're taking these meetings out", str(raised.exception))
		frappe.clear_messages()
		result = self.send([], date=FRIDAY, win_rows=[win], taken_out=taken, reason="Only signed the SLA")
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual((team1("meetings_held"), team1("slas_signed")), (0, 1))
		self.assertFalse(frappe.db.exists(DR.CORRECTION, {"team": "Team 1"}))  # not a manager's correction

	def test_removing_a_meeting_row_entirely_drops_it_the_same_way(self):
		self.imported_friday()
		d = self.report(self.dina, date=FRIDAY, team="Team 1")
		elm = self.row(d["rows"], "Elm Academy")
		rows = [r for r in d["rows"] if r["company"] != "Elm Academy"]
		result = self.send(rows, self.dina, date=FRIDAY, team="Team 1", reason="Elm was never met",
			win_rows=d["win_rows"], taken_out=json.dumps([{"meeting": elm["meeting"], "moved": False}]))
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual(frappe.db.get_value(MEETING, elm["meeting"], "removed_from_source"), 1)
		self.assertEqual((team1("meetings_held"), team1("slas_signed")), (1, 1))
		changes = frappe.db.get_value(DR.CORRECTION, {"team": "Team 1", "report_date": FRIDAY}, "changes")
		self.assertIn("Took out the meeting with Elm Academy", changes)
		comment = frappe.db.get_value("Comment", {"reference_doctype": MEETING, "reference_name": elm["meeting"]},
			"content")
		self.assertIn("Taken out of the report for 27/11/2026", comment)

	def test_another_team_s_meeting_cannot_be_taken_out(self):
		self.booked(self.chloe, "info@oak-sc.example", "Oak College")  # Team 2
		oak = frappe.db.get_value(MEETING, {"staff": self.chloe})
		with self.assertRaises(frappe.PermissionError):
			self.send([], date=FRIDAY, taken_out=json.dumps([{"meeting": oak}]), reason="x")
		frappe.clear_messages()
		self.assertEqual(frappe.db.get_value(MEETING, oak, "removed_from_source"), 0)

	def test_the_review_list_finds_meetings_likely_added_for_an_sla(self):
		self.imported_friday()
		listed = self.as_user(self.dina, manage.get_reports)["sla_only"]
		self.assertEqual([(q["company"], q["date"], q["team"], q["earlier"]) for q in listed],
			[("Kite School", FRIDAY, "Team 1", "2026-11-13")])  # Elm: no SLA; nothing changed by itself
		self.assertEqual((listed[0]["status"], listed[0]["wins"]), ("Held", "SLA signed"))
		self.assertEqual(frappe.db.get_value(MEETING, self.meeting, "removed_from_source"), 0)
		self.assertEqual(self.as_user(self.dina, manage.get_reports, team="Team 2")["sla_only"], [])
		# fixed with Correct report: off the list
		d = self.report(self.dina, date=FRIDAY, team="Team 1")
		self.send([r for r in d["rows"] if r["company"] != "Kite School"], self.dina, date=FRIDAY, team="Team 1",
			reason="Only the SLA", win_rows=d["win_rows"], taken_out=json.dumps([{"meeting": self.meeting,
			"moved": True}]))
		self.assertEqual(self.as_user(self.dina, manage.get_reports)["sla_only"], [])
		# a company met today for the first time and signed today isn't listed
		self.booked(self.amina, "new@fresh-sc.example", "Fresh School", day="2026-11-30")
		fresh = self.lead_of("new@fresh-sc.example")
		self.as_user(self.tess, quick.mark, fresh, SLA)
		self.assertEqual(DR.sla_only_meetings(), [])


class TestOneRowPerMeeting(ReportTestCase):
	"""Correct report loads every Meeting Log of the team and day as a row of its own: two meetings
	with one company, or with two companies of the same name, are never merged into one row."""

	def held(self) -> int:
		return team1("meetings_held")

	def test_same_company_name_with_different_emails_is_two_rows(self):
		north = self.booked(self.amina, "north@twin-sc.example", "Twin Academy")
		south = self.booked(self.brian, "south@twin-sc.example", "Twin Academy")
		self.assertNotEqual(self.lead_of("north@twin-sc.example"), self.lead_of("south@twin-sc.example"))
		self.send(self.report(date=FRIDAY)["rows"], date=FRIDAY)
		self.assertEqual(self.held(), 2)

		d = self.report(self.dina, date=FRIDAY, team="Team 1")
		twins = [r for r in d["rows"] if r["company"] == "Twin Academy"]
		self.assertEqual(sorted(r["meeting"] for r in twins), sorted([north, south]))
		self.assertEqual({r["contact"] for r in twins}, {"north@twin-sc.example", "south@twin-sc.example"})
		self.assertEqual(len({r["key"] for r in twins}), 2)
		# correcting one leaves the other as it was
		next(r for r in twins if r["meeting"] == south)["outcome"] = "No-show"
		result = self.send(d["rows"], self.dina, date=FRIDAY, team="Team 1", reason="South didn't show")
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual(frappe.db.get_value(MEETING, north, ["status", "removed_from_source"]), ("Done", 0))
		self.assertEqual(frappe.db.get_value(MEETING, south, ["status", "removed_from_source"]), ("No-show", 0))
		self.assertEqual(self.held(), 1)
		again = [r for r in self.report(self.dina, date=FRIDAY, team="Team 1")["rows"] if r["company"] == "Twin Academy"]
		self.assertEqual(sorted((r["meeting"], r["outcome"]) for r in again),
			sorted([(north, "Held"), (south, "No-show")]))

	def test_two_people_meeting_one_company_is_two_rows(self):
		first = self.booked(self.amina, "hello@pair-sc.example", "Pair School")
		second = self.booked(self.brian, "hello@pair-sc.example", "Pair School")
		self.assertEqual(frappe.db.get_value(MEETING, first, "lead"), frappe.db.get_value(MEETING, second, "lead"))
		d = self.report(date=FRIDAY)
		rows = [r for r in d["rows"] if r["company"] == "Pair School"]
		self.assertEqual([r["meeting"] for r in rows], [first, second])
		self.assertEqual([r["staff"] for r in rows], [self.amina, self.brian])
		self.assertTrue(all(r["person"] for r in rows))
		self.assertNotEqual(rows[0]["key"], rows[1]["key"])
		result = self.send(d["rows"], date=FRIDAY)
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual(self.held(), 2)  # neither was dropped as "the same company twice"
		self.assertEqual(frappe.db.count(ROW, {"meeting_log": ["in", [first, second]]}), 2)

		# a manager corrects only Brian's meeting
		d = self.report(self.dina, date=FRIDAY, team="Team 1")
		rows = [r for r in d["rows"] if r["company"] == "Pair School"]
		self.assertEqual([r["meeting"] for r in rows], [first, second])  # still two rows after a send
		rows[1]["outcome"] = "No-show"
		result = self.send(d["rows"], self.dina, date=FRIDAY, team="Team 1", reason="Brian's call didn't happen")
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual(frappe.db.get_value(MEETING, first, "status"), "Done")
		self.assertEqual(frappe.db.get_value(MEETING, second, "status"), "No-show")
		self.assertEqual(self.held(), 1)
		self.assertEqual(result["counts"]["removed"], 0)

	def test_rows_sent_with_the_same_key_still_send_both_meetings(self):
		"""A page that sends the company's key on both rows (opened before this change) loses neither."""
		first = self.booked(self.amina, "hello@pair-sc.example", "Pair School")
		second = self.booked(self.brian, "hello@pair-sc.example", "Pair School")
		rows = [r for r in self.report(date=FRIDAY)["rows"] if r["company"] == "Pair School"]
		rows[1]["key"] = rows[0]["key"]
		result = self.send(rows, date=FRIDAY)
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual(self.held(), 2)
		self.assertEqual(frappe.db.count(ROW, {"meeting_log": ["in", [first, second]]}), 2)
		# the same meeting twice is still once
		rows = self.report(date=FRIDAY)["rows"]
		self.send(rows + [dict(rows[0])], date=FRIDAY)
		self.assertEqual(self.held(), 2)

	def test_moving_one_of_two_meetings_keeps_the_other_and_the_win(self):
		first = self.booked(self.amina, "hello@pair-sc.example", "Pair School")
		second = self.booked(self.brian, "hello@pair-sc.example", "Pair School")
		lead = self.lead_of("hello@pair-sc.example")
		d = self.report(date=FRIDAY)
		self.send(d["rows"], date=FRIDAY, win_rows=[self.win_row(lead, sla=True)])
		self.assertEqual((self.held(), team1("slas_signed")), (2, 1))

		d = self.report(self.dina, date=FRIDAY, team="Team 1")
		moving = next(r for r in d["rows"] if r["meeting"] == second)
		moved = self.as_user(self.dina, DR.move_row, json.dumps(moving), date=FRIDAY, team="Team 1")["row"]
		self.assertEqual((moved["section"], moved["lead"]), ("wins", lead))
		self.assertTrue(moved["sla"])  # the SLA sent today shows ticked
		rows = [r for r in d["rows"] if r["meeting"] != second]
		result = self.send(rows, self.dina, date=FRIDAY, team="Team 1", reason="Brian only got the SLA signed",
			win_rows=d["win_rows"], taken_out=json.dumps([{"meeting": second, "moved": True}]))
		self.assertTrue(result["ok"], result["problems"])
		self.assertEqual(frappe.db.get_value(MEETING, first, "removed_from_source"), 0)
		self.assertEqual(frappe.db.get_value(MEETING, second, "removed_from_source"), 1)
		self.assertEqual((self.held(), team1("slas_signed")), (1, 1))  # the win is kept
