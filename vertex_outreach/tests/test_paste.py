# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Robust pasting (operations/paste.py) in Send today's report and My Work's paste list: reading
lines in any layout, matching by email, phone (in the partner's country) and name, the quick pick,
merged duplicates, Add all not found, the preview of what was understood, and the report's draft
kept on the server."""

import json
import unittest
from datetime import datetime
from unittest.mock import patch

import frappe

from vertex_outreach.operations import daily_report as DR
from vertex_outreach.operations import paste, quick, wins
from vertex_outreach.operations.paste import parse_line, parse_text
from vertex_outreach.tests.test_daily_report import FRIDAY, MEETING, ReportTestCase

SLA = wins.SLA_SIGNED


class TestReadingLines(unittest.TestCase):
	def read(self, line):
		p = parse_line(line)
		return p and (p["name"], p["emails"], p["phones"])

	def test_spreadsheet_columns(self):
		self.assertEqual(self.read("Kite School\thello@kite.example\t+254 712 345 678"),
			("Kite School", ["hello@kite.example"], ["+254712345678"]))
		self.assertEqual(self.read("hello@kite.example\t\tKite School"), ("Kite School", ["hello@kite.example"], []))

	def test_mixed_separators_and_any_order(self):
		for line in ("Elm Academy, info@elm.example; 0712 345 678", "0712-345-678 | info@elm.example | Elm Academy",
			"info@elm.example - Elm Academy - 0712 345 678", "Elm Academy  info@elm.example  0712345678"):
			self.assertEqual(self.read(line), ("Elm Academy", ["info@elm.example"], ["0712345678"]), line)

	def test_numbering_bullets_quotes_and_filler(self):
		self.assertEqual(self.read("1. Oak College"), ("Oak College", [], []))
		self.assertEqual(self.read("12) Oak College"), ("Oak College", [], []))
		self.assertEqual(self.read("• Oak College"), ("Oak College", [], []))
		self.assertEqual(self.read("- “Oak College”"), ("Oak College", [], []))
		self.assertEqual(self.read("Meeting with Oak College"), ("Oak College", [], []))
		self.assertEqual(self.read("had a call with Oak College, hi@oak.example"), ("Oak College", ["hi@oak.example"], []))

	def test_blank_and_header_lines_are_skipped(self):
		for line in ("", "   ", "Company\tEmail\tPhone", "Name, Email, WhatsApp Number", "S/N | Company | Phone"):
			self.assertIsNone(parse_line(line), line)

	def test_several_emails_and_phones_on_a_line(self):
		name, emails, phones = self.read("Ash School a@ash.example, b@ash.example +256 772 123456, 0772 654321")
		self.assertEqual((name, emails, phones), ("Ash School", ["a@ash.example", "b@ash.example"],
			["+256772123456", "0772654321"]))

	def test_phone_formats(self):
		for raw, number in (("+254 712 345 678", "+254712345678"), ("254712345678", "254712345678"),
			("0712 345 678", "0712345678"), ("(0712) 345-678", "0712345678"), ("00254712345678", "00254712345678")):
			self.assertEqual(self.read(raw)[2], [number], raw)
		self.assertEqual(self.read("Room 12 School")[2], [])  # too few digits: part of the name
		self.assertEqual(paste.numbers_of({"phones": ["0712345678", "+254712345678", "254712345678"]}, "Kenya"),
			["+254712345678"])
		# without a country code and no country, a number is never guessed
		self.assertEqual(paste.numbers_of({"phones": ["0712345678"]}), [])
		self.assertEqual(paste.numbers_of({"phones": ["0712345678"], "country": "Uganda"}), ["+256712345678"])
		self.assertEqual(paste.parse_line("Kite, 0712 345 678, Kenya")["country"], "Kenya")
		self.assertIsNone(paste.parse_line("Kenya High School 0712 345 678")["country"])

	def test_duplicate_lines_are_merged(self):
		lines, merged = parse_text("Kite School, hello@kite.example\nhello@kite.example\t+254712345678\n"
			"KITE SCHOOL LTD\nElm Academy\nElm Academy\n")
		self.assertEqual(merged, 2)
		self.assertEqual([(p["name"], p["emails"], p["phones"]) for p in lines], [
			("Kite School", ["hello@kite.example"], ["+254712345678"]),
			("KITE SCHOOL LTD", [], []),  # a name alone is only merged with the same name
			("Elm Academy", [], []),
		])
		self.assertEqual(paste.merged_text(2), "2 duplicate lines merged")
		self.assertEqual(paste.merged_text(1), "1 duplicate line merged")
		self.assertEqual(paste.merged_text(0), "")

	def test_a_line_sent_back_keeps_what_it_was_read_as(self):
		back = paste.from_client({"line": "Kite School", "parsed": {"name": "Kite School",
			"emails": ["hello@kite.example", "not an email"], "phones": ["+254712345678", "12"]}})
		self.assertEqual((back["emails"], back["phones"]), (["hello@kite.example"], ["+254712345678"]))
		self.assertEqual(paste.from_client({"line": "1. Oak College"})["name"], "Oak College")


class PasteTestCase(ReportTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Team", "Team 1", "country", "Kenya")
		self.kite = self.lead(company="Kite School", email="hello@kite-pt.example")
		self.wave = self.lead(company="Wave Academy", email="office@wave-pt.example", whatsapp="+254712000001")
		self.twin_1 = self.lead(company="Twin School", email="a@twin-pt.example")
		self.twin_2 = self.lead(company="Twin School", email="b@twin-pt.ug", whatsapp="+256772000002")

	def match(self, text=None, **kwargs):
		return self.as_user(self.tess, DR.match_lines, text=text, **kwargs)

	def by_line(self, result):
		return {line["line"]: line for line in result["lines"]}


class TestMatching(PasteTestCase):
	def test_email_then_phone_in_the_team_s_country_then_name(self):
		r = self.by_line(self.match(
			"Some Other Name\thello@kite-pt.example\n"  # the email wins over the name
			"Wave\t0712 000 001\n"  # read in Kenya
			"254712000001 again\n"  # same company: merged
			"twin school\n"
			"Nobody School, nobody@none-pt.example, 0700 111 222\n"))
		self.assertEqual(r["Some Other Name\thello@kite-pt.example"]["row"]["lead"], self.kite)
		self.assertEqual(r["Wave\t0712 000 001"]["row"]["lead"], self.wave)
		self.assertNotIn("254712000001 again", r)
		self.assertEqual(r["twin school"]["status"], "many")
		nobody = r["Nobody School, nobody@none-pt.example, 0700 111 222"]
		self.assertEqual(nobody["status"], "not_found")
		# a new company's number without a country code: the team's default country, the last resort
		self.assertEqual(nobody["understood"], {"name": "Nobody School", "email": "nobody@none-pt.example",
			"phone": "+254 700 111222", "country": "", "add": {"company": "Nobody School",
			"email": "nobody@none-pt.example", "whatsapp": "+254700111222", "country": "", "needs_country": False}})

	def test_a_name_with_several_companies_is_a_quick_pick_with_domain_and_country(self):
		twin = self.by_line(self.match("Twin School"))["Twin School"]
		choices = sorted((c["domain"], c["country"]) for c in twin["choices"])
		self.assertEqual(choices, [("twin-pt.example", ""), ("twin-pt.ug", "Uganda")])
		pick = next(c for c in twin["choices"] if c["domain"] == "twin-pt.ug")
		picked = self.match(lines=json.dumps([{"line": "Twin School", "parsed": twin["parsed"],
			"pick": {"lead": pick["lead"]}}]))
		self.assertEqual(picked["lines"][0]["row"]["lead"], self.twin_2)

	def test_the_preview_says_what_was_understood_and_merged(self):
		r = self.match("1. Kite School, hello@kite-pt.example\nhello@kite-pt.example\n\nCompany\tEmail\n")
		self.assertEqual(len(r["lines"]), 1)
		self.assertEqual((r["merged"], r["merged_text"]), (1, "1 duplicate line merged"))
		self.assertEqual(r["lines"][0]["understood"]["name"], "Kite School")
		self.assertEqual(r["lines"][0]["understood"]["email"], "hello@kite-pt.example")

	def test_my_work_paste_list_reads_lines_the_same_way(self):
		data = self.as_user(self.amina, quick.bulk_check, text="Kite School\thello@kite-pt.example\n0712000001\nTwin School",
			win_type=SLA)
		self.assertEqual([r["status"] for r in data["rows"]], ["ready", "ready", "many"])
		self.assertEqual(data["rows"][1]["lead"], self.wave)
		self.assertTrue(all(c["domain"] for c in data["rows"][2]["choices"]))


class TestAddAll(PasteTestCase):
	def test_add_all_not_found_from_the_details_on_each_line(self):
		r = self.match("Birch School, hi@birch-pt.example\nCedar College 0711 222 333\nNo Details School\n")
		lines = [line for line in r["lines"] if line["status"] == "not_found"]
		self.assertEqual(len(lines), 3)
		items = [{"line": line["line"], **line["understood"]["add"]} for line in lines]
		added = self.as_user(self.tess, DR.add_companies, json.dumps(items))
		self.assertEqual(added["added"], 2)
		ok = {x["line"]: x for x in added["results"]}
		self.assertEqual(ok["Birch School, hi@birch-pt.example"]["row"]["company"], "Birch School")
		cedar = ok["Cedar College 0711 222 333"]["row"]
		self.assertEqual((cedar["company"], cedar["new"]["whatsapp"]), ("Cedar College", "+254711222333"))
		self.assertFalse(ok["No Details School"]["ok"])
		self.assertIn("email or a WhatsApp number", ok["No Details School"]["message"])
		# sent with the report, each is made once
		rows = [x["row"] for x in added["results"] if x["ok"]]
		self.send(rows, whatsapp_cleared="Yes")
		self.assertTrue(frappe.db.exists("Outreach Contact", {"email": "hi@birch-pt.example"}))
		self.assertTrue(frappe.db.exists(MEETING, {"company": "Cedar College", "meeting_date": FRIDAY}))

	def test_an_existing_company_is_used_not_added_again(self):
		added = self.as_user(self.tess, DR.add_companies, json.dumps([{"line": "x", "company": "Kite",
			"email": "HELLO@kite-pt.example"}]))
		self.assertEqual(added["results"][0]["row"]["lead"], self.kite)

	def test_my_work_saves_the_ready_lines_and_adds_the_not_found_in_one_click(self):
		data = self.as_user(self.amina, quick.bulk_check, text="hello@kite-pt.example\nOak Hall, hi@oak-pt.example\nNo Details",
			win_type=SLA)
		lines = [{"line": r["line"], "parsed": r["parsed"]} for r in data["rows"]]  # no details typed in
		result = self.as_user(self.amina, quick.bulk_save, json.dumps(lines), SLA)
		self.assertEqual((result["saved"], result["needs_details"]), (2, 1))
		oak = frappe.db.get_value("Outreach Contact", {"email": "hi@oak-pt.example"}, "organization")
		self.assertEqual(oak, "Oak Hall")


class TestDraft(PasteTestCase):
	def at(self, when):
		p = patch("vertex_outreach.operations.daily_report.london_now", return_value=when)
		p.start()
		self.addCleanup(p.stop)

	def draft(self, rows, user=None, **kwargs):
		return self.as_user(user or self.tess, DR.save_draft, json.dumps(rows), **kwargs)

	def test_a_draft_is_restored_after_a_reload(self):
		self.booked(self.amina, "hello@kite-pt.example", "Kite School")
		self.booked(self.brian, "info@elm-pt.example", "Elm Academy")
		rows = self.report()["rows"]
		self.row(rows, "Kite School").update(outcome="No-show", wa_group=True)
		elm = self.row(rows, "Elm Academy")
		rows.remove(elm)
		added = self.as_user(self.tess, DR.add_companies, json.dumps([{"line": "x", "company": "Birch School",
			"email": "hi@birch-pt.example"}]))["results"][0]["row"]
		rows.append(added)
		lines = [{"line": "Twin School", "status": "many", "text": "More than one match"}]
		saved = self.draft(rows, lines=json.dumps(lines), removed=json.dumps([elm["key"]]), whatsapp_cleared="No",
			whatsapp_open=2)
		self.assertTrue(saved["saved_at"])
		self.booked(self.brian, "info@ash-pt.example", "Ash School")  # booked after the draft

		d = self.report()  # opened again
		companies = [r["company"] for r in d["rows"]]
		self.assertEqual(companies, ["Kite School", "Birch School", "Ash School"])  # Elm stays out
		kite = self.row(d["rows"], "Kite School")
		self.assertEqual((kite["outcome"], kite["wa_group"]), ("No-show", True))
		self.assertEqual(d["draft"]["lines"], lines)
		self.assertEqual(d["draft"]["removed"], [elm["key"]])
		self.assertEqual(d["whatsapp"], {"cleared": "No", "open": 2})
		self.assertIn(d["draft"]["by"], ("Tess Lead", self.tess, frappe.db.get_value("User", self.tess, "full_name")))

		# sending turns it into the report: the draft is gone
		self.send(d["rows"], whatsapp_cleared="No", whatsapp_open=2)
		self.assertFalse(frappe.db.exists(DR.DRAFT, DR.draft_name("Team 1", FRIDAY)))
		self.assertIsNone(self.report()["draft"])
		self.assertEqual(frappe.db.get_value(MEETING, {"company": "Kite School"}, "status"), "No-show")

	def test_one_draft_per_team_and_date_saved_again_in_place(self):
		self.booked(self.amina, "hello@kite-pt.example", "Kite School")
		rows = self.report()["rows"]
		self.draft(rows)
		rows[0]["type"] = "Second"
		self.draft(rows)
		self.assertEqual(frappe.db.count(DR.DRAFT, {"team": "Team 1", "report_date": FRIDAY}), 1)
		self.assertEqual(self.report()["rows"][0]["type"], "Second")
		self.assertIsNone(self.as_user(self.users["dina.director"], DR.get_report, team="Team 2")["draft"])

	def test_no_draft_once_the_report_is_closed(self):
		self.booked(self.amina, "hello@kite-pt.example", "Kite School")
		rows = self.report()["rows"]
		self.send(rows, whatsapp_cleared="Yes")
		report = DR.sent_report("Team 1", FRIDAY)
		frappe.db.set_value("Report Import", report.name, "creation", "2026-11-27 16:00:00", update_modified=False)
		self.set_today("2026-11-30")
		self.at(datetime(2026, 11, 30, 12, 30, tzinfo=wins.LONDON))
		with self.assertRaises(frappe.PermissionError):
			self.draft(rows, date=FRIDAY)
		frappe.clear_messages()

	def test_a_save_after_sending_never_brings_the_draft_back(self):
		self.booked(self.amina, "hello@kite-pt.example", "Kite School")
		rows = self.report()["rows"]
		self.draft(rows)
		result = self.send(rows, whatsapp_cleared="Yes")
		self.assertTrue(result["ok"])
		self.assertTrue(result["sent_at"])
		self.assertIn(result["sent_by"], ("Tess Lead", frappe.db.get_value("User", self.tess, "full_name")))
		# an autosave that left before the send, or another laptop still open on the report
		self.assertEqual(self.draft(rows), {"saved_at": None, "sent": True})
		self.assertFalse(frappe.db.exists(DR.DRAFT, DR.draft_name("Team 1", FRIDAY)))

	def test_a_sent_day_shows_when_and_by_whom_and_never_its_draft(self):
		self.booked(self.amina, "hello@kite-pt.example", "Kite School")
		rows = self.report()["rows"]
		self.send(rows, whatsapp_cleared="Yes")
		# a draft left behind by the old page: never restored over a sent day
		frappe.get_doc({"doctype": DR.DRAFT, "name": DR.draft_name("Team 1", FRIDAY), "team": "Team 1",
			"report_date": FRIDAY, "saved_by": self.tess, "data": json.dumps({"rows": rows})}).insert(
			ignore_permissions=True)
		d = self.report()
		self.assertIsNone(d["draft"])
		self.assertTrue(d["sent"]["done"])
		self.assertTrue(d["sent"]["at"])
		self.assertIn("Meetings", d["sent"]["summary"])
		self.assertIn("SLAs signed", d["sent"]["wins_summary"])

	def test_the_cleanup_deletes_only_drafts_of_sent_days(self):
		self.booked(self.amina, "hello@kite-pt.example", "Kite School")
		rows = self.report()["rows"]
		self.send(rows, whatsapp_cleared="Yes")
		for team, day in (("Team 1", FRIDAY), ("Team 2", FRIDAY)):
			frappe.get_doc({"doctype": DR.DRAFT, "name": DR.draft_name(team, day), "team": team, "report_date": day,
				"saved_by": self.tess, "data": "{}"}).insert(ignore_permissions=True)
		dry = DR.clear_sent_drafts(dry_run=True)
		self.assertEqual(dry["deleted"], [DR.draft_name("Team 1", FRIDAY)])
		self.assertTrue(frappe.db.exists(DR.DRAFT, DR.draft_name("Team 1", FRIDAY)))
		self.assertEqual(DR.clear_sent_drafts(), {"deleted": [DR.draft_name("Team 1", FRIDAY)],
			"kept": [DR.draft_name("Team 2", FRIDAY)]})
		# safe to run again: nothing more to delete, the unsent draft stays
		self.assertEqual(DR.clear_sent_drafts()["deleted"], [])
		self.assertTrue(frappe.db.exists(DR.DRAFT, DR.draft_name("Team 2", FRIDAY)))


class TestPartnerCountry(PasteTestCase):
	"""A number without a country code is read in the PARTNER's country, not the team's."""

	def setUp(self):
		super().setUp()
		frappe.db.set_value("Team", "Team 1", "country", None)  # no default: never guessed
		self.nairobi = self.lead(company="Nairobi Prep", email="info@nairobi-pc.example", whatsapp="+254712445566",
			country="Kenya")
		self.kampala = self.lead(company="Kampala High", email="info@kampala-pc.example", whatsapp="+256772445577",
			country="Uganda")

	def test_matched_by_the_last_9_digits_in_the_company_s_own_country(self):
		frappe.db.set_value("Team", "Team 1", "country", "Uganda")  # the team's country plays no part
		r = self.by_line(self.match("0712 445 566\n772445577\n"))
		self.assertEqual(r["0712 445 566"]["row"]["lead"], self.nairobi)
		self.assertEqual(r["772445577"]["row"]["lead"], self.kampala)

	def test_a_company_whose_number_is_not_that_number_in_its_country_is_not_taken(self):
		# stored in Tanzania, but its number is a Kenyan one ending the same: 0712 445 588 read in
		# Tanzania is +255712445588, not the stored number
		self.lead(company="Mixed Up School", email="info@mixed-pc.example", whatsapp="+254712445588", country="Tanzania")
		line = self.by_line(self.match("0712 445 588"))["0712 445 588"]
		self.assertEqual(line["status"], "not_found")

	def test_the_same_last_9_digits_in_two_countries_is_a_choice(self):
		self.lead(company="Dar Academy", email="info@dar-pc.example", whatsapp="+255712445566", country="Tanzania")
		line = self.by_line(self.match("0712445566"))["0712445566"]
		self.assertEqual(line["status"], "many")
		self.assertEqual(sorted(c["country"] for c in line["choices"]), ["Kenya", "Tanzania"])

	def test_a_new_company_without_a_country_asks_for_one(self):
		line = self.by_line(self.match("Fresh School 0700 222 333"))["Fresh School 0700 222 333"]
		self.assertEqual(line["status"], "not_found")
		add = line["understood"]["add"]
		self.assertTrue(add["needs_country"])
		self.assertEqual(line["understood"]["phone"], "0700222333 (country needed)")
		asked = self.as_user(self.tess, DR.add_company, "Fresh School", None, add["whatsapp"])
		self.assertEqual((asked["ok"], asked.get("needs_country")), (False, True))
		added = self.as_user(self.tess, DR.add_company, "Fresh School", None, add["whatsapp"], country="Uganda")
		self.assertEqual(added["row"]["new"]["whatsapp"], "+256700222333")

	def test_a_country_on_the_line_is_used_and_the_number_shown_as_read(self):
		line = self.by_line(self.match("Fresh School, 0700 222 333, Kenya"))["Fresh School, 0700 222 333, Kenya"]
		self.assertEqual(line["understood"]["name"], "Fresh School")
		self.assertEqual(line["understood"]["phone"], "+254 700 222333")
		self.assertFalse(line["understood"]["add"]["needs_country"])
		self.assertEqual(line["understood"]["add"]["whatsapp"], "+254700222333")

	def test_a_number_with_its_country_code_is_matched_as_it_is(self):
		line = self.by_line(self.match("+256 772 445 577"))["+256 772 445 577"]
		self.assertEqual(line["row"]["lead"], self.kampala)
		self.assertEqual(line["understood"]["phone"], "+256 772 445577")

	def test_my_work_asks_for_the_country_too(self):
		data = self.as_user(self.amina, quick.bulk_check, text="Fresh School 0700 222 333", win_type=SLA)
		row = data["rows"][0]
		self.assertTrue(row["understood"]["add"]["needs_country"])
		lines = [{"line": row["line"], "parsed": row["parsed"]}]
		result = self.as_user(self.amina, quick.bulk_save, json.dumps(lines), SLA)
		self.assertEqual((result["saved"], result["needs_details"]), (0, 1))
		self.assertTrue(result["results"][0]["needs_country"])
		lines[0]["add"] = {**row["understood"]["add"], "country": "Uganda"}
		result = self.as_user(self.amina, quick.bulk_save, json.dumps(lines), SLA)
		self.assertEqual(result["saved"], 1)
		self.assertTrue(frappe.db.exists("Outreach Contact", {"whatsapp": "+256700222333"}))
