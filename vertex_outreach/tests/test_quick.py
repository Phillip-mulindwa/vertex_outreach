# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""My Work for staff: the home screen, uploading today's report, Undo, and marking SLAs and
portal access from the team's companies, a pasted list or the single form."""

import json
import re
from datetime import datetime
from pathlib import Path

import frappe

from vertex_outreach.operations import quick, wins
from vertex_outreach.operations.distribute import PENDING_REVIEW
from vertex_outreach.tests.test_goals import PORTAL, SLA, GoalsTestCase
from vertex_outreach.tests.test_operations import row, xlsx

APP = Path(__file__).resolve().parents[1]
PAGE_JS = APP / "vertex_outreach" / "page" / "my_work" / "my_work.js"
CSS = APP / "public" / "css" / "vertex_ui.bundle.css"
# words staff never see
# "2 duplicate lines merged" (a paste) is plain words; a duplicate win is not
JARGON = re.compile(r"duplicate(?! lines? merged)|validation|partner win|claim|PW-\d|RI-\d|traceback", re.I)


def counted(lead, win_type=SLA) -> list[str]:
	return frappe.get_all("Partner Win", filters={"partner": lead, "win_type": win_type, "duplicate_of": ["is", "not set"]},
		pluck="name")


class QuickTestCase(GoalsTestCase):
	def met(self):
		"""Amina and Brian (Team 1) met Kite and Oak; Chloe (Team 2) met Elm. Returns the leads."""
		self.upload(xlsx([
			row(day=24, company="Kite School", email="hello@kite-vo.example"),
			row(day=26, staff="Brian Mutua", company="Oak College", email="hi@oak-vo.example"),
		]))
		self.upload(xlsx([row(day=25, staff="Chloe Nakato", company="Elm Academy", email="elm@elm-vo.example")]),
			user=self.chloe)
		lead = lambda email: frappe.db.get_value("Outreach Contact", {"email": email})  # noqa: E731
		return lead("hello@kite-vo.example"), lead("hi@oak-vo.example"), lead("elm@elm-vo.example")

	def companies(self, user=None, **kwargs):
		return self.as_user(user or self.amina, quick.team_companies, **kwargs)

	def created_on(self, doctype, name, when):
		frappe.db.set_value(doctype, name, "creation", when, update_modified=False)

	def assert_plain(self, value):
		text = json.dumps(value, default=str)
		# record ids travel only as "id"/"lead" for the buttons, never in what is shown
		shown = re.sub(r'"(id|lead|signed_partner|upload|name|goal)": "[^"]*"', "", text)
		self.assertIsNone(JARGON.search(shown), shown)


class TestHome(QuickTestCase):
	def test_report_status_and_the_team_goal_line(self):
		home = self.as_user(self.amina, quick.get_home)
		self.assertIsNone(home["report_at"])
		self.assertIsNone(home["goal"]["main"])
		self.goal(metric="slas_signed", target_value=12)
		self.goal(metric="meetings_held", target_value=20)
		self.upload(xlsx([row(day=27, company="Kite School", email="hello@kite-vo.example")]))
		home = self.as_user(self.amina, quick.get_home)
		self.assertRegex(home["report_at"], r"^\d\d:\d\d$")
		main = home["goal"]["main"]
		self.assertEqual((main["label"], main["actual"], main["target"], main["period"]), ("SLAs", 0, 12, "week"))
		self.assertEqual([o["label"] for o in home["goal"]["others"]], ["Meetings"])
		self.assertRegex(home["goal"]["place"], r"^\d(st|nd|rd|th) place$")
		self.assertTrue(home["can"]["upload"] and home["can"]["mark"] and home["can"]["log_meeting"])
		self.assert_plain(home)

	def test_recently_added_and_undo_only_for_todays_own_entries(self):
		kite, oak, _elm = self.met()
		today = self.as_user(self.amina, quick.mark, kite, SLA)
		self.assertEqual(today["message"], "SLA signed recorded for Kite School")
		mine = counted(kite)[0]
		self.created_on("Partner Win", mine, datetime(2026, 11, 27, 10, 42))
		self.as_user(self.amina, quick.mark, oak, SLA)
		yesterday = counted(oak)[0]
		self.created_on("Partner Win", yesterday, datetime(2026, 11, 26, 9, 0))
		uploads = frappe.get_all("Report Import", filters={"uploaded_by": self.amina}, pluck="name")
		for name in uploads:
			self.created_on("Report Import", name, datetime(2026, 11, 27, 8, 0))

		recent = self.as_user(self.amina, quick.get_home)["recent"]
		by_text = {e["text"]: e for e in recent}
		# times are shown in UK time, whatever the server's time zone
		at = lambda *when: quick.london_time(datetime(2026, 11, *when))  # noqa: E731
		self.assertTrue(by_text[f"Kite School, SLA signed, {at(27, 10, 42)}"]["undo"])
		self.assertFalse(by_text[f"Oak College, SLA signed, {at(26, 9, 0)}"]["undo"])  # yesterday's
		self.assertTrue(any(e["kind"] == "upload" and e["view"] and not e["undo"] for e in recent))
		self.assert_plain(recent)

		with self.assertRaises(frappe.PermissionError):  # not Brian's
			self.as_user(self.brian, quick.undo, "win", mine)
		with self.assertRaises(frappe.PermissionError):  # yesterday's
			self.as_user(self.amina, quick.undo, "win", yesterday)
		self.assertEqual(self.as_user(self.amina, quick.undo, "win", mine)["message"], "Removed: Kite School, SLA signed")
		self.assertFalse(frappe.db.exists("Partner Win", mine))
		self.assertTrue(frappe.db.exists("Deleted Document", {"deleted_doctype": "Partner Win", "deleted_name": mine}))
		# daily report wins change only through a new upload
		self.upload(xlsx([row(day=27, company="Pine School", email="pine@pine-vo.example", sla="Yes")]))
		imported = frappe.get_all("Partner Win", filters={"source": wins.IMPORT, "company": "Pine School"}, pluck="name")[0]
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.amina, quick.undo, "win", imported)


class TestUpload(QuickTestCase):
	def test_plain_summary_and_row_reasons(self):
		doc = self.upload(xlsx([
			row(day=27, company="Kite School", email="hello@kite-vo.example", sla="Yes", portal="Yes"),
			row(day=27, company="Oak College", email="hi@oak-vo.example", sla="Yes"),
			(None, "Amina Okello", "No Date Co", "nodate@nd-vo.example", None, "New", "Held", "", "No", "No", None, None, "09:00"),
			row(day=27, company="Who Co", email="who@who-vo.example", staff="Somebody Unknown"),
		]))
		result = self.as_user(self.amina, quick.upload_result, doc.name)
		self.assertEqual(result["text"], "Done: 2 meetings, 2 SLAs, 1 portal. 2 rows need fixing")
		self.assertFalse(result["ok"])
		self.assertEqual(result["fix"][0], {"row": 4, "reason": "the date is missing"})
		self.assertIn("isn't one we know", result["fix"][1]["reason"])
		self.assert_plain(result)
		with self.assertRaises(frappe.PermissionError):  # someone else's upload
			self.as_user(self.chloe, quick.upload_result, doc.name)
		clean = self.upload(xlsx([row(day=26, company="Elm Academy", email="elm@elm-vo.example")]))
		self.assertEqual(self.as_user(self.amina, quick.upload_result, clean.name)["text"], "Done: 1 meetings, 0 SLAs, 0 portal")

	def test_upload_starts_the_import_without_the_form(self):
		def upload_as(user, owner):
			frappe.set_user(owner)
			f = frappe.get_doc({"doctype": "File", "file_name": "today.xlsx", "is_private": 1,
				"content": xlsx([row(day=27)])}).insert(ignore_permissions=True)
			return self.as_user(user, quick.upload_report, f.file_url)

		from unittest.mock import patch

		with patch("vertex_outreach.operations.importer.enqueue"):
			name = upload_as(self.amina, self.amina)["upload"]
			self.assertEqual(frappe.db.get_value("Report Import", name, "uploaded_by"), self.amina)
			with self.assertRaises(frappe.ValidationError):  # not their file
				upload_as(self.amina, self.chloe)
		self.assertEqual(self.as_user(self.amina, quick.upload_result, name)["text"], "Reading your file…")

	def test_staff_never_reach_the_report_import_form_or_desk_lists(self):
		from vertex_outreach import access

		for user, staff in ((self.amina, True), (self.dina, False)):
			frappe.set_user(user)
			bootinfo = {"user": {}}
			access.trim_checker_boot(bootinfo)
			self.assertEqual(bool(bootinfo.get("uploads_on_my_work")), staff, user)
		frappe.set_user("Administrator")
		guard = (APP / "public" / "js" / "checker_routes.js").read_text()
		self.assertIn('boot.uploads_on_my_work && (first === "report-import"', guard)
		rail = (APP / "public" / "js" / "vertex_ui.js").read_text()
		self.assertNotIn("report-import", rail)  # the rail's Reports is the Vertex page
		js = PAGE_JS.read_text()
		for forbidden in ("new_doc", "set_route", "/app/report-import", "/app/partner-win", "/app/meeting-log",
			"/app/outreach-contact", "frappe.open_in_new_tab"):
			self.assertNotIn(forbidden, js)
		self.assertIn("quick.", js)
		self.assertIn("upload_report", js)


class TestCompaniesList(QuickTestCase):
	def test_only_the_teams_companies_newest_meeting_first(self):
		kite, oak, elm = self.met()
		data = self.companies()
		self.assertEqual([c["lead"] for c in data["companies"]], [oak, kite])
		self.assertEqual((data["total"], data["companies"][0]["last_meeting"]), (2, "2026-11-26"))
		self.assertEqual([c["lead"] for c in self.companies(self.chloe)["companies"]], [elm])
		self.assertEqual([c["lead"] for c in self.companies(search="kite")["companies"]], [kite])
		self.assertEqual([c["lead"] for c in self.companies(search="hi@oak")["companies"]], [oak])
		self.assertEqual(self.companies(stage="Meeting held")["total"], 2)
		self.assertEqual(self.companies(stage="SLA signed")["total"], 0)
		page = self.companies(start=1, page_length=1)
		self.assertEqual(([c["lead"] for c in page["companies"]], page["total"]), ([kite], 2))
		self.assert_plain(data)

	def test_button_states(self):
		kite, oak, elm = self.met()
		fresh = {c["lead"]: c for c in self.companies()["companies"]}[kite]
		self.assertEqual((fresh["sla"], fresh["portal"]["state"]), (None, "needs_sla"))
		self.as_user(self.chloe, quick.mark, kite, SLA)  # Team 2 got Kite's SLA
		self.as_user(self.brian, quick.mark, oak, SLA)  # Brian is in Amina's team
		rows = {c["lead"]: c for c in self.companies()["companies"]}
		self.assertEqual((rows[kite]["sla"]["state"], rows[kite]["sla"]["text"]), ("other", "Counted for Chloe's team"))
		self.assertIsNone(rows[kite]["portal"])  # an SLA is counted, so portal can be given
		self.assertEqual(rows[oak]["sla"]["state"], "done")
		# marking something already counted for another team says so, and saves nothing
		again = self.as_user(self.amina, quick.mark, kite, SLA)
		self.assertEqual((again["state"], again["message"]), ("other", "Kite School is already counted for Chloe's team"))
		self.assertEqual(len(counted(kite)), 1)
		# Ask Operations to check: under review, with the reason
		sent = self.as_user(self.amina, quick.ask_operations, kite, SLA, reason="I signed it on Monday")
		self.assertEqual((sent["state"], sent["message"]), ("sent", "Sent to Operations to check: Kite School"))
		claim = frappe.get_all("Partner Win", filters={"partner": kite, "credited_to": self.amina},
			fields=["review_status", "claim_reason", "source"])[0]
		self.assertEqual((claim.review_status, claim.claim_reason, claim.source), (PENDING_REVIEW, "I signed it on Monday",
			quick.QUICK))
		# portal before an SLA: not saved
		self.assertEqual(self.as_user(self.chloe, quick.mark, elm, PORTAL)["state"], "needs_sla")
		self.assertEqual(counted(elm, PORTAL), [])
		self.assert_plain([again, sent])

	def test_the_date_can_be_changed(self):
		kite, _oak, _elm = self.met()
		self.as_user(self.amina, quick.mark, kite, SLA, win_date="2026-11-25")
		self.assertEqual(str(frappe.db.get_value("Partner Win", counted(kite)[0], "win_date")), "2026-11-25")
		too_old = self.as_user(self.amina, quick.mark, kite, PORTAL, win_date="2026-11-01")
		self.assertEqual(too_old["state"], "error")


class TestPastedList(QuickTestCase):
	def setUp(self):
		super().setUp()
		self.kite, self.oak, self.elm = self.met()
		self.by_phone = self.lead("Palm Institute", None, whatsapp="+256772000111")
		self.by_name = self.lead("Sunrise Academy Ltd", "info@sunrise-vo.example")
		self.twin_1 = self.lead("Maple School", "a@maple1-vo.example")
		self.twin_2 = self.lead("Maple School", "b@maple2-vo.example")
		self.as_user(self.chloe, quick.mark, self.elm, SLA)  # counted for Team 2

	def check(self, text, win_type=SLA, user=None):
		return self.as_user(user or self.amina, quick.bulk_check, text=text, win_type=win_type)

	def test_preview_statuses(self):
		data = self.check("\n".join([
			"HELLO@kite-vo.example",  # email
			"+256 772 000111",  # WhatsApp
			"sunrise academy",  # exact name once Ltd, case and spaces are ignored
			"Maple School",  # two companies
			"Nobody Here Ltd",  # unknown
			"elm@elm-vo.example",  # Team 2's
			"kite school",  # the same company by its name: listed twice
			"hello@kite-vo.example",  # the same line again: merged
			"",
		]))
		rows = data["rows"]
		self.assertEqual([r["status"] for r in rows], ["ready", "ready", "ready", "many", "not_found", "other_team", "twice"])
		self.assertEqual([r["text"] for r in rows], ["Ready", "Ready", "Ready", "More than one match", "Not found",
			"Counted for Chloe's team", "Listed twice"])
		self.assertEqual((rows[0]["lead"], rows[1]["lead"], rows[2]["lead"]), (self.kite, self.by_phone, self.by_name))
		self.assertEqual({c["lead"] for c in rows[3]["choices"]}, {self.twin_1, self.twin_2})
		self.assertEqual(data["ready"], 3)
		self.assertEqual((data["merged"], data["merged_text"]), (1, "1 duplicate line merged"))
		portal = self.check("hello@kite-vo.example\nelm@elm-vo.example", PORTAL)["rows"]
		self.assertEqual([r["text"] for r in portal], ["Needs SLA first", "Ready"])
		self.assert_plain(data)

	def test_only_ready_rows_are_saved_and_others_sent_in_one_go(self):
		lines = [
			{"line": "hello@kite-vo.example"},
			{"line": "Maple School", "pick": {"lead": self.twin_2}},
			{"line": "Maple School again"},
			{"line": "New Horizons", "add": {"company": "New Horizons", "email": "hi@horizons-vo.example"}},
			{"line": "Missing Details Co"},
			{"line": "elm@elm-vo.example"},
		]
		result = self.as_user(self.amina, quick.bulk_save, json.dumps(lines), SLA, "2026-11-26")
		self.assertEqual((result["saved"], result["needs_details"], result["skipped"]), (3, 2, 1))
		self.assertEqual(result["message"], "Saved 3, 2 need details")
		self.assertEqual(len(counted(self.kite)), 1)
		self.assertEqual(len(counted(self.twin_2)), 1)
		self.assertEqual(counted(self.twin_1), [])
		new = frappe.db.get_value("Outreach Contact", {"email": "hi@horizons-vo.example"}, ["name", "organization"], as_dict=True)
		self.assertEqual(new.organization, "New Horizons")
		saved = frappe.get_all("Partner Win", filters={"credited_to": self.amina}, fields=["source", "win_date"])
		self.assertEqual({(s.source, str(s.win_date)) for s in saved}, {(quick.BULK, "2026-11-26")})
		# Team 2's Elm was not saved; one click sends it to Operations
		self.assertEqual([w for w in counted(self.elm) if frappe.db.get_value("Partner Win", w, "credited_to") == self.amina], [])
		sent = self.as_user(self.amina, quick.bulk_send, json.dumps(lines), SLA, None, "Signed with me")
		self.assertEqual((sent["sent"], sent["message"]), (1, "Saved 0, 1 sent to Operations"))
		self.assertEqual(frappe.db.get_value("Partner Win", {"partner": self.elm, "credited_to": self.amina}, "review_status"),
			PENDING_REVIEW)
		self.assertEqual(quick.summary(12, 2, 1), "Saved 12, 2 sent to Operations, 1 needs details")
		self.assert_plain([result, sent])


class TestRules(QuickTestCase):
	def test_once_per_company_per_type_across_every_path(self):
		self.upload(xlsx([row(day=26, company="Kite School", email="hello@kite-vo.example", sla="Yes")]))
		kite = frappe.db.get_value("Outreach Contact", {"email": "hello@kite-vo.example"})
		self.assertEqual(len(counted(kite)), 1)
		quick_try = self.as_user(self.amina, quick.mark, kite, SLA)
		self.assertEqual((quick_try["state"], quick_try["message"]), ("done", "SLA signed is already counted for Kite School"))
		bulk = self.as_user(self.amina, quick.bulk_check, text="hello@kite-vo.example", win_type=SLA)["rows"][0]
		self.assertEqual(bulk["status"], "already")
		self.assertEqual(self.as_user(self.amina, quick.bulk_save, json.dumps([{"line": "hello@kite-vo.example"}]), SLA)["saved"], 0)
		manual = self.as_user(self.chloe, quick.add_company, SLA,
			json.dumps({"company": "Kite School", "email": "hello@kite-vo.example"}))
		self.assertEqual(manual["state"], "other")
		self.assertIn("already", self.record(self.brian, lead=kite))
		self.assertEqual(len(counted(kite)), 1)
		# and the other way round: a quick SLA makes the daily report's SLA a claim, not a second count
		oak = self.lead("Oak College", "hi@oak-vo.example")
		self.as_user(self.chloe, quick.mark, oak, SLA)
		self.upload(xlsx([row(day=27, company="Oak College", email="hi@oak-vo.example", sla="Yes")]))
		self.assertEqual(len(counted(oak)), 1)

	def test_the_single_form_checks_similar_names_and_needs_contact_details(self):
		self.lead("Sunrise Academy", "info@sunrise-vo.example")
		none = self.as_user(self.amina, quick.add_company, SLA, json.dumps({"company": "Brand New Co"}))
		self.assertEqual(none["state"], "error")
		self.assertIn("email or WhatsApp", none["message"])
		similar = self.as_user(self.amina, quick.add_company, SLA,
			json.dumps({"company": "Sunrise Academy Limited", "email": "new@sunrise2-vo.example"}))
		self.assertEqual((similar["state"], similar["message"]), ("similar", "Is it one of these?"))
		saved = self.as_user(self.amina, quick.add_company, SLA, json.dumps({"company": "Sunrise Academy Limited",
			"email": "new@sunrise2-vo.example", "not_similar_to": "Sunrise Academy Limited"}))
		self.assertEqual((saved["ok"], saved["message"]), (True, "SLA signed recorded for Sunrise Academy Limited"))
		self.assertEqual(frappe.db.get_value("Partner Win", {"company": "Sunrise Academy Limited"}, "source"), wins.MANUAL)

	def test_quick_and_bulk_wins_follow_the_same_day_rule(self):
		kite, _oak, _elm = self.met()
		self.as_user(self.amina, quick.mark, kite, SLA)
		name = counted(kite)[0]
		self.created_on("Partner Win", name, datetime(2026, 11, 26, 10, 0))
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.amina, wins.update_manual_win, name, {"note": "late"})
		self.created_on("Partner Win", name, datetime(2026, 11, 27, 10, 0))
		self.as_user(self.amina, wins.update_manual_win, name, {"note": "Scan attached"})
		versions = frappe.get_all("Version", filters={"ref_doctype": "Partner Win", "docname": name}, pluck="data")
		self.assertTrue(any("Scan attached" in v for v in versions))


class TestPageText(QuickTestCase):
	def test_plain_language(self):
		js = PAGE_JS.read_text()
		strings = re.findall(r"__\(\"([^\"]+)\"", js)
		self.assertGreater(len(strings), 40)
		for s in strings:
			self.assertIsNone(JARGON.search(s), s)
		for words in ("Upload today's report", "Mark SLAs and portal", "Log a meeting", "Today's report: Not sent yet",
			"Recently added", "Download the template", "Paste a list", "Company not in the list?", "Check list",
			"Ask Operations to check"):
			self.assertIn(words, js)
		self.assertEqual(quick.plain_reason("Date is missing"), "the date is missing")

	def test_phone_layout(self):
		css = CSS.read_text()
		phone = css[css.index("@media (max-width: 640px)"):]
		self.assertRegex(phone, r"\.vx-s-actions \{\s*grid-template-columns: 1fr;")
		for selector in (".vx-s-btn {", ".vx-s-big {", ".vx-s-tabs [role=\"tab\"] {", ".vx-s-field input,"):
			block = css[css.index(f".vertex-ui {selector}"):]
			self.assertRegex(block[: block.index("}")], r"min-height: (4[4-9]|[5-9]\d|1\d\d)px", selector)
		self.assertIn(".vertex-ui .vx-s-btn:focus-visible", css)
