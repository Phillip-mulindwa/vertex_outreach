# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Team sheet update: tabs map to teams by VA pair; rows find their company by any email, then a
phone, and never create one; SLA sent / Signed / Portal only move forward (a lower sheet is a
conflict); Signed is confirmed by the team, with or without an SLA ref, and goes to no checking list;
unassigned companies on one tab go to that team,
everything else keeps its owner with "also met by" and an ownership check; every change is stamped
and logged; a dry run saves nothing; applying twice changes nothing; sheet wins never count.

Every workbook here is made up in a temporary folder: no real partner data."""

import json
import os
import shutil
import tempfile
from datetime import date
from unittest.mock import patch

import frappe
import openpyxl
from frappe.utils import add_to_date, now_datetime

from vertex_outreach.central import lists, team_sheet, upload
from vertex_outreach.central.constants import BASIS_MET, OPERATIONS, OWNER_TEAM, UNASSIGNED
from vertex_outreach.operations import metrics
from vertex_outreach.tests.test_daily_report import FRIDAY, ReportTestCase

CONTACT, WIN, EVENT, CHECK = "Outreach Contact", "Partner Win", "Company Event", "Needs Checking"
HEADER = ["Company", "Country", "Status", "Last meeting", "Meetings", "Next meeting", "Contact", "Email", "Phone",
	"First meeting", "Last meeting type", "No-shows", "SLA sent", "Signed", "Portal", "SLA ref", "MCL No.",
	"Team in Master Client List", "Latest note"]
PAIRS = {"Team 1": "Rienette & Elisabeth", "Team 2": "Ange & Sarah", "Team 3": "Enari & Danielle",
	"Team 4": "Channe & Paige"}
SOURCE = "Team sheet 3 Dec 2026"


def row(company, email, phone="", meetings=1, sent=None, signed=None, portal=None, ref="", mcl="", note="",
	first=date(2026, 11, 10), last=date(2026, 11, 20), next_meeting=None, no_shows=0, country="Kenya",
	kind="First meeting"):
	return {"Company": company, "Country": country, "Status": "", "Last meeting": last, "Meetings": meetings,
		"Next meeting": next_meeting, "Contact": "Someone", "Email": email, "Phone": phone, "First meeting": first,
		"Last meeting type": kind, "No-shows": no_shows, "SLA sent": sent, "Signed": signed, "Portal": portal,
		"SLA ref": ref, "MCL No.": mcl, "Team in Master Client List": "", "Latest note": note}


class TeamSheetTestCase(ReportTestCase):
	def setUp(self):
		super().setUp()
		# applying commits every batch: here the test's transaction is rolled back instead
		no_commit = patch.object(frappe.db, "commit", lambda *a, **k: None)
		no_commit.start()
		self.addCleanup(no_commit.stop)
		self.set_today(FRIDAY)
		self.dir = tempfile.mkdtemp(prefix="vo-sheet-")
		self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
		for team, pair in PAIRS.items():
			if not frappe.db.exists("Team", team):
				frappe.get_doc({"doctype": "Team", "team_name": team, "active": 1}).insert(ignore_permissions=True)
			frappe.db.set_value("Team", {"va_team": pair, "name": ["!=", team]}, "va_team", None)
			frappe.db.set_value("Team", team, "va_team", pair)
		frappe.clear_cache(doctype="Team")
		metrics.clear_cache()
		self.tabs = {pair: [] for pair in PAIRS.values()}

	def company(self, name, email, owner_type=UNASSIGNED, team=None, **values) -> str:
		lead = self.lead(company=name, email=email)
		frappe.db.set_value(CONTACT, lead, {"owner_type": owner_type, "owner_team": team, "owner_basis":
			BASIS_MET if team else owner_type, **values})
		return lead

	def write(self, extra_tabs=None, title="Partner list by group — updated 3 Dec 2026") -> str:
		wb = openpyxl.Workbook()
		ws = wb.active
		ws.title = "Summary"
		ws.append([title])
		for pair, rows in {**self.tabs, **(extra_tabs or {})}.items():
			ws = wb.create_sheet(pair)
			ws.append([f"{pair} — partners met (updated 3 Dec 2026)"])
			ws.append(HEADER)
			for r in rows:
				ws.append([r.get(h) for h in HEADER])
		path = os.path.join(self.dir, "sheet.xlsx")
		wb.save(path)
		return path

	def sheet(self, dry_run=False, **kwargs):
		report = team_sheet.run(self.write(**kwargs), dry_run=dry_run)
		metrics.clear_cache()
		return report

	def team(self, report, team="Team 1"):
		return report["teams"][team]

	def get(self, lead, *fields):
		return frappe.db.get_value(CONTACT, lead, list(fields), as_dict=True)

	def counts(self):
		return {d: frappe.db.count(d) for d in (CONTACT, WIN, EVENT, CHECK)}


class TestReading(TeamSheetTestCase):
	def test_tabs_map_to_teams_by_va_pair_and_the_date_comes_from_the_sheet(self):
		self.tabs["Rienette & Elisabeth"].append(row("Nobody Ltd", "a@nobody-ts.example"))
		report = self.sheet(dry_run=True, extra_tabs={"Some Other Pair": [row("X", "x@x-ts.example")]})
		self.assertEqual(report["source"], SOURCE)
		self.assertEqual({t["tab"]: t["team"] for t in report["tabs"]}["Ange & Sarah"], "Team 2")
		self.assertIn("Some Other Pair", [t["tab"] for t in report["skipped_tabs"]])
		self.assertEqual(self.team(report)["rows"], 1)

	def test_rows_match_by_any_email_then_phone_and_never_create_companies(self):
		by_second_email = self.company("Acacia", "info@acacia-ts.example")
		by_phone = self.company("Baobab", "desk@baobab-ts.example", whatsapp="+254711222333")
		self.tabs["Rienette & Elisabeth"] += [
			row("Acacia", "old@acacia-ts.example, INFO@acacia-ts.example"),
			row("Baobab", "", phone="Dumi (+254) 711 222 333 / 0711 999"),
			row("Cedar", "nobody@cedar-ts.example"),
			row("Date", ""),
		]
		before = frappe.db.count(CONTACT)
		report = self.sheet()
		self.assertEqual(frappe.db.count(CONTACT), before)
		t = self.team(report)
		self.assertEqual({x["company"] for x in t["assigned"]}, {"Acacia", "Baobab"})
		self.assertEqual(self.get(by_second_email, "owner_team").owner_team, "Team 1")
		self.assertEqual(self.get(by_phone, "owner_team").owner_team, "Team 1")
		not_found = {x["company"]: x["detail"] for x in t["not_found"]}
		self.assertIn("nobody@cedar-ts.example", not_found["Cedar"])
		self.assertEqual(not_found["Date"], "no email or phone on the row")

	def test_a_row_matching_two_unlinked_companies_is_a_conflict_and_not_applied(self):
		one = self.company("One", "a@one-ts.example")
		two = self.company("Two", "b@two-ts.example")
		self.tabs["Rienette & Elisabeth"].append(row("One or two", "a@one-ts.example, b@two-ts.example", signed="Yes",
			sent="Yes", ref="VIRL/X/1"))
		report = self.sheet()
		self.assertIn("more than one company", self.team(report)["conflicts"][0]["detail"])
		for lead in (one, two):
			c = self.get(lead, "sla_status", "owner_type", "ownership_check", "ownership_check_reason")
			self.assertFalse(c.sla_status)
			self.assertEqual(c.owner_type, UNASSIGNED)
			# on the ownership check list, so Operations can link the real duplicates
			self.assertEqual(c.ownership_check, 1)
			self.assertIn("row 3 of the Rienette & Elisabeth tab", c.ownership_check_reason)
			self.assertIn("Link the real duplicates", c.ownership_check_reason)
		self.assertIn(one, [r["name"] for r in lists.get_ownership_check()["rows"]])
		self.assertFalse(frappe.db.count(WIN, {"partner": ["in", [one, two]]}))
		# once linked as the same company, the next upload applies the row
		frappe.db.set_value(CONTACT, two, "company_group", one)
		report = self.sheet()
		self.assertFalse(self.team(report)["conflicts"])
		self.assertEqual(self.get(one, "sla_status").sla_status, "Signed")
		self.assertEqual(frappe.db.count(WIN, {"partner": ["in", [one, two]], "win_type": "SLA signed"}), 1)

	def test_an_email_in_the_company_or_contact_cell_matches_when_the_email_cell_has_none(self):
		uim = self.company("UIM", "steve@uim-ts.example")
		ridwan = self.company("Ridwan", "nene@ridwan-ts.example")
		self.company("Specs Link", "info@specs-ts.example")
		named = row("UIM: steve@uim-ts.example — Steve", "")
		contact = {**row("Ridwan Group", "see contact"), "Contact": "Néné <NENE@ridwan-ts.example>"}
		# an email in the Email cell wins: the Company cell is not read then
		both = row("Other: steve@uim-ts.example", "nobody@cypress-ts.example")
		# never a name match
		name_only = row("Specs Link", "")
		self.tabs["Ange & Sarah"] += [named, contact, both, name_only]
		report = self.sheet()
		t = self.team(report, "Team 2")
		self.assertEqual(self.get(uim, "owner_team").owner_team, "Team 2")
		self.assertEqual(self.get(ridwan, "owner_team").owner_team, "Team 2")
		notes = {x["company"]: x["detail"] for x in t["match_notes"]}
		self.assertEqual(notes, {"UIM": "email taken from the Company/Contact cell: steve@uim-ts.example",
			"Ridwan": "email taken from the Company/Contact cell: nene@ridwan-ts.example"})
		not_found = {x["company"]: x["detail"] for x in t["not_found"]}
		self.assertEqual(set(not_found), {"Other: steve@uim-ts.example", "Specs Link"})
		self.assertEqual(not_found["Specs Link"], "no email or phone on the row")
		event = frappe.get_all(EVENT, filters={"lead": uim, "event_type": "Assigned from team sheet"}, pluck="name")
		self.assertTrue(event)

	def test_phone_only_matches_are_flagged_with_a_needs_checking_item(self):
		lead = self.company("Baobab", "desk@baobab-ts.example", OWNER_TEAM, "Team 1", whatsapp="+254711222333")
		self.tabs["Rienette & Elisabeth"].append(row("Baobab", "other@elsewhere-ts.example",
			phone="+254 711 222 333", meetings=2))
		report = self.sheet()
		t = self.team(report)
		self.assertEqual([x["detail"] for x in t["match_notes"]], ["matched by phone only: +254711222333"])
		self.assertEqual([x["detail"] for x in t["needs_checking"]], ["matched by phone only"])
		check = frappe.get_all(CHECK, filters={"lead": lead}, fields=["kind", "category", "for_whom", "source",
			"vertex_id"])
		self.assertEqual([(c.kind, c.category, c.for_whom, c.source) for c in check], [("Data problem",
			"Matched by phone only", "Operations", SOURCE)])
		self.assertEqual(self.get(lead, "sheet_meetings").sheet_meetings, 2)  # still applied
		self.sheet()
		self.assertEqual(frappe.db.count(CHECK, {"lead": lead}), 1)  # one item, however often it is uploaded

	def test_rows_of_linked_records_apply_to_their_company(self):
		main = self.company("Linked", "a@linked-ts.example")
		other = self.lead(company="Linked branch", email="b@linked-ts.example")
		frappe.db.set_value(CONTACT, other, "company_group", main)
		self.tabs["Rienette & Elisabeth"].append(row("Linked", "a@linked-ts.example, b@linked-ts.example",
			sent="Yes"))
		report = self.sheet()
		self.assertFalse(self.team(report)["conflicts"])
		self.assertEqual(self.get(main, "sla_status").sla_status, "Sent")


class TestOneSla(TeamSheetTestCase):
	def test_one_company_on_several_tabs_gives_one_company_and_one_win(self):
		lead = self.company("Fern", "f@fern-ts.example", OWNER_TEAM, "Team 1")
		for pair in ("Rienette & Elisabeth", "Ange & Sarah", "Enari & Danielle"):
			self.tabs[pair].append(row("Fern", "f@fern-ts.example", sent="Yes", signed="Yes", portal="Yes",
				ref="VIRL/FRN-2026/00001"))
		before = frappe.db.count(CONTACT)
		self.sheet()
		self.assertEqual(frappe.db.count(CONTACT), before)
		self.assertEqual(frappe.db.count(WIN, {"partner": lead, "win_type": "SLA signed"}), 1)
		self.assertEqual(frappe.db.count(WIN, {"partner": lead, "win_type": "Portal access given"}), 1)

	def test_rows_sharing_an_sla_ref_give_one_company_and_one_win(self):
		# the same company under two names on two tabs, sharing an email: one company, one win
		same = self.company("Agrijobs Africa", "a@agri-ts.example")
		self.tabs["Ange & Sarah"].append(row("Agrijobs Africa", "a@agri-ts.example", sent="Yes", signed="Yes",
			portal="Yes", ref="VIRL/GRJ-2026/00519"))
		self.tabs["Rienette & Elisabeth"].append(row("Agrijobs Careers", "jobs@agri-ts.example, a@agri-ts.example",
			sent="Yes", signed="Yes", portal="Yes", ref="VIRL/GRJ-2026/00519"))
		# one ref on two companies not linked as the same company: neither gets the SLA until they are
		first = self.company("First Manpower", "x@first-ts.example")
		second = self.company("First International Manpower", "y@firstintl-ts.example")
		self.tabs["Ange & Sarah"].append(row("First Manpower", "x@first-ts.example", sent="Yes", signed="Yes",
			portal="Yes", ref="VIRL/FRS-2026/00540"))
		self.tabs["Rienette & Elisabeth"].append(row("First International Manpower", "y@firstintl-ts.example",
			sent="Yes", signed="Yes", portal="Yes", ref="VIRL/FRS-2026/00540"))
		# a ref another company holds already
		holder = self.company("Holder", "h@holder-ts.example", OWNER_TEAM, "Team 4", sla_status="Signed",
			sla_ref="VIRL/HLD-2026/00001")
		late = self.company("Late", "l@late-ts.example")
		self.tabs["Enari & Danielle"].append(row("Late", "l@late-ts.example", sent="Yes", signed="Yes",
			ref="virl/hld-2026/00001"))
		report = self.sheet()
		self.assertEqual(frappe.db.count(WIN, {"partner": same, "win_type": "SLA signed"}), 1)
		self.assertEqual(frappe.db.count(WIN, {"partner": same, "win_type": "Portal access given"}), 1)
		for lead in (first, second, late):
			c = self.get(lead, "sla_status", "sla_ref", "portal_status", "ownership_check", "ownership_check_reason")
			self.assertEqual((c.sla_status or None, c.sla_ref or None, c.portal_status or None), (None, None, None), lead)
			self.assertEqual(c.ownership_check, 1)
			self.assertIn("Link them as the same company", c.ownership_check_reason)
			self.assertFalse(frappe.db.count(WIN, {"partner": lead}))
		self.assertIn("VIRL/FRS-2026/00540 is also on First", " ".join(x["detail"] for x in
			self.team(report, "Team 2")["conflicts"]))
		self.assertEqual(self.get(holder, "ownership_check").ownership_check, 1)
		self.assertFalse(frappe.db.count(WIN, {"partner": holder}))

	def test_portal_without_a_signed_sla_gives_a_check_and_no_portal_win(self):
		lead = self.company("Pems", "p@pems-ts.example", OWNER_TEAM, "Team 4")
		self.tabs["Channe & Paige"].append(row("Pems", "p@pems-ts.example", sent="Yes", signed="No", portal="Yes"))
		report = self.sheet()
		c = self.get(lead, "sla_status", "portal_status", "company_status")
		self.assertEqual((c.sla_status, c.portal_status or None, c.company_status), ("Sent", None, "SLA sent"))
		self.assertFalse(frappe.db.count(WIN, {"partner": lead}))
		check = frappe.get_all(CHECK, filters={"lead": lead}, fields=["kind", "category", "for_whom"])
		self.assertEqual([(x.kind, x.category) for x in check], [("SLA unclear", "Portal with no signed SLA")])
		t = self.team(report, "Team 4")
		self.assertFalse(t["portal_given"])
		self.assertEqual(len(t["needs_checking"]), 1)
		self.assertIn("no signed SLA", t["conflicts"][0]["detail"])
		# with the SLA signed in the system, the portal applies
		frappe.db.set_value(CONTACT, lead, "sla_status", "Signed")
		self.sheet()
		self.assertEqual(self.get(lead, "portal_status").portal_status, "Account activated")
		self.assertEqual(frappe.db.count(WIN, {"partner": lead, "win_type": "Portal access given"}), 1)

	def test_no_meeting_logs_are_made_from_the_meeting_columns(self):
		lead = self.company("Ash", "a@ash-ts.example", OWNER_TEAM, "Team 1")
		self.company("Box", "b@box-ts.example")
		self.tabs["Rienette & Elisabeth"] += [row("Ash", "a@ash-ts.example", meetings=4, no_shows=2,
			next_meeting=date(2026, 12, 9)), row("Box", "b@box-ts.example", meetings=1)]
		self.tabs["Ange & Sarah"].append(row("Ash", "a@ash-ts.example", meetings=3, no_shows=1))
		before = frappe.db.count("Meeting Log")
		self.sheet()
		self.assertEqual(frappe.db.count("Meeting Log"), before)
		c = self.get(lead, "sheet_meetings", "sheet_no_shows")
		self.assertEqual((c.sheet_meetings, c.sheet_no_shows), (7, 3))  # figures only


class TestStatus(TeamSheetTestCase):
	def test_signed_with_a_ref_records_a_win_that_never_counts(self):
		lead = self.company("Kite", "k@kite-ts.example", OWNER_TEAM, "Team 1")
		self.tabs["Rienette & Elisabeth"].append(row("Kite", "k@kite-ts.example", sent="Yes", signed="Yes",
			portal="Yes", ref="VIRL/KIT-2026/001", mcl="77", note="Wants the portal guide"))
		report = self.sheet()
		t = self.team(report)
		self.assertEqual([x["company"] for x in t["newly_signed"]], ["Kite"])
		self.assertEqual([x["company"] for x in t["portal_given"]], ["Kite"])
		c = self.get(lead, "sla_status", "sla_ref", "portal_status", "company_status", "mcl_no", "latest_note",
			"team_sheet_source", "sla_source", "sla_confirmation")
		self.assertEqual((c.sla_status, c.sla_ref, c.portal_status, c.company_status, c.mcl_no), ("Signed",
			"VIRL/KIT-2026/001", "Account activated", "Active partner", "77"))
		self.assertEqual((c.team_sheet_source, c.sla_source, c.latest_note), (SOURCE, SOURCE, "Wants the portal guide"))
		self.assertEqual(c.sla_confirmation, "Confirmed by team")
		wins = frappe.get_all(WIN, filters={"partner": lead}, fields=["win_type", "is_imported", "source", "team",
			"import_source", "win_date"])
		self.assertEqual({(w.win_type, w.is_imported, w.source, w.team) for w in wins}, {
			("SLA signed", 1, "Team sheet", "Team 1"), ("Portal access given", 1, "Team sheet", "Team 1")})
		self.assertEqual(str(wins[0].win_date), "2026-12-03")
		self.assertEqual(metrics.per_team("2026-12-03", "2026-12-03").get("Team 1", metrics.empty())["slas_signed"], 0)
		event = frappe.get_all(EVENT, filters={"lead": lead, "event_type": "Team sheet update"},
			fields=["description", "source"])[0]
		self.assertEqual(event.source, SOURCE)
		self.assertIn("SLA ref: VIRL/KIT-2026/001", event.description)
		self.assertIn("Latest note: Wants the portal guide", event.description)

	def test_signed_with_no_ref_is_signed_confirmed_by_the_team_with_no_check(self):
		lead = self.company("Elm", "e@elm-ts.example", OWNER_TEAM, "Team 1")
		self.tabs["Rienette & Elisabeth"].append(row("Elm", "e@elm-ts.example", sent="Yes", signed="Yes"))
		report = self.sheet()
		c = self.get(lead, "sla_status", "sla_ref", "sla_confirmation", "sla_source", "company_status")
		self.assertEqual((c.sla_status, c.sla_ref or None, c.sla_confirmation, c.sla_source, c.company_status),
			("Signed", None, "Confirmed by team", SOURCE, "SLA signed"))
		self.assertFalse(frappe.db.count(CHECK, {"lead": lead}))  # no Legal check, nothing to check at all
		self.assertNotIn("legal_checks", report["totals"])
		self.assertEqual(len(self.team(report)["newly_signed"]), 1)
		self.assertEqual(frappe.db.count(WIN, {"partner": lead, "win_type": "SLA signed"}), 1)

	def test_signed_in_the_system_is_stamped_confirmed_by_the_team_from_the_sheet(self):
		lead = self.company("Birch", "b@birch-ts.example", OWNER_TEAM, "Team 1", sla_status="Signed")
		self.tabs["Rienette & Elisabeth"].append(row("Birch", "b@birch-ts.example", sent="Yes", signed="Yes"))
		self.sheet()
		self.assertEqual(self.get(lead, "sla_confirmation").sla_confirmation, "Confirmed by team")
		self.assertFalse(frappe.db.count(CHECK, {"lead": lead}))

	def test_a_missing_sla_ref_shows_on_the_company_page_and_the_owning_team_adds_it(self):
		from vertex_outreach.operations import company

		lead = self.company("Elm", "e@elm-ts.example", OWNER_TEAM, "Team 1")
		other = self.company("Rowan", "r@rowan-ts.example", OWNER_TEAM, "Team 2", sla_ref="VIRL/ROW-2026/00009")
		self.tabs["Rienette & Elisabeth"].append(row("Elm", "e@elm-ts.example", sent="Yes", signed="Yes"))
		self.sheet()
		page = self.as_user(self.tess, company.get_company, lead)
		self.assertEqual((page["profile"]["sla"]["status"], page["profile"]["sla"]["ref"]), ("Signed", ""))
		self.assertTrue(page["can"]["add_sla_ref"])
		frappe.set_user("Administrator")
		self.assertFalse(company.get_company(other)["can"]["add_sla_ref"])  # it has one
		frappe.db.set_value(CONTACT, other, "sla_ref", None)
		# another team's lead may not add it; the owning team's lead may
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, company.add_sla_ref, other, "VIRL/X/1")
		self.assertRaises(frappe.ValidationError, self.as_user, self.tess, company.add_sla_ref, lead, "  ")
		frappe.db.set_value(CONTACT, other, "sla_ref", "VIRL/ROW-2026/00009")
		self.assertRaises(frappe.ValidationError, self.as_user, self.tess, company.add_sla_ref, lead,
			"virl/row-2026/00009")  # already on another company
		self.as_user(self.tess, company.add_sla_ref, lead, " virl/elm-2026/00001 ")
		frappe.set_user("Administrator")
		self.assertEqual(self.get(lead, "sla_ref", "sla_confirmation").sla_ref, "VIRL/ELM-2026/00001")
		self.assertEqual(self.get(lead, "sla_confirmation").sla_confirmation, "Confirmed by team")  # kept
		self.assertTrue(frappe.db.exists(EVENT, {"lead": lead, "event_type": "SLA ref added"}))
		self.assertRaises(frappe.ValidationError, self.as_user, self.tess, company.add_sla_ref, lead, "VIRL/Y/2")

	def test_an_mcl_number_among_the_exports_cc_numbers_is_no_conflict(self):
		same = self.company("Ash", "a@ash-ts.example", legacy_cc_no="36 | 87")
		other = self.company("Elm", "e@elm-ts.example", legacy_cc_no="40")
		self.tabs["Ange & Sarah"] += [row("Ash", "a@ash-ts.example", mcl="36"), row("Elm", "e@elm-ts.example",
			mcl="41")]
		report = self.sheet()
		self.assertEqual(self.get(same, "mcl_no").mcl_no, "36")
		self.assertEqual(self.get(other, "mcl_no").mcl_no, "41")
		self.assertEqual([x["company"] for x in self.team(report, "Team 2")["conflicts"]], ["Elm"])

	def test_never_downgrades_a_lower_sheet_is_a_conflict(self):
		lead = self.company("Oak", "o@oak-ts.example", OWNER_TEAM, "Team 1", sla_status="Signed",
			portal_status="Account activated", company_status="Active partner", sheet_meetings=3,
			sheet_last_meeting="2026-11-25", sla_ref="VIRL/OAK/1")
		self.tabs["Rienette & Elisabeth"].append(row("Oak", "o@oak-ts.example", meetings=2, sent="Yes", signed="No",
			portal="No", ref="VIRL/OAK/2", last=date(2026, 11, 20)))
		report = self.sheet()
		details = " | ".join(x["detail"] for x in self.team(report)["conflicts"])
		for words in ("not signed", "no portal", "Meetings: the sheet has 2", "Last meeting", "SLA ref"):
			self.assertIn(words, details)
		c = self.get(lead, "sla_status", "portal_status", "company_status", "sheet_meetings", "sla_ref")
		self.assertEqual((c.sla_status, c.portal_status, c.company_status, c.sheet_meetings, c.sla_ref), ("Signed",
			"Account activated", "Active partner", 3, "VIRL/OAK/1"))
		self.assertFalse(self.team(report)["newly_signed"])

	def test_every_company_on_the_sheet_is_at_least_met_and_never_moved_back(self):
		cases = {"New": "Met", "Contacted": "Met", "Replied": "Met", "Meeting booked": "Met", "Met": "Met",
			"SLA sent": "SLA sent", "SLA signed": "SLA signed", "Active partner": "Active partner"}
		leads = {}
		for i, status in enumerate(cases):
			email = f"s{i}@status-ts.example"
			leads[status] = self.company(f"Status {i}", email, OWNER_TEAM, "Team 1", company_status=status)
			# a blank Meetings cell, as on many rows of the live sheet
			self.tabs["Rienette & Elisabeth"].append({**row(f"Status {i}", email), "Meetings": None})
		self.sheet()
		self.assertEqual({s: self.get(lead, "company_status").company_status for s, lead in leads.items()}, cases)
		event = frappe.get_all(EVENT, filters={"lead": leads["Contacted"], "event_type": "Status changed"},
			fields=["description", "reason"])
		self.assertEqual([(e.description, e.reason) for e in event], [("Contacted → Met", SOURCE)])
		self.sheet()  # uploading it again changes nothing
		self.assertEqual(frappe.db.count(EVENT, {"lead": leads["Contacted"], "event_type": "Status changed"}), 1)

	def test_meeting_figures_and_next_meeting_are_kept(self):
		lead = self.company("Ash", "a@ash-ts.example", OWNER_TEAM, "Team 1")
		self.tabs["Rienette & Elisabeth"].append(row("Ash", "a@ash-ts.example", meetings=2, no_shows=1,
			next_meeting=date(2026, 12, 8), kind="Second meeting"))
		self.sheet()
		c = self.get(lead, "sheet_meetings", "sheet_no_shows", "sheet_first_meeting", "sheet_last_meeting",
			"sheet_last_meeting_type", "sheet_next_meeting", "company_status")
		self.assertEqual((c.sheet_meetings, c.sheet_no_shows, str(c.sheet_first_meeting), str(c.sheet_last_meeting),
			c.sheet_last_meeting_type, str(c.sheet_next_meeting)), (2, 1, "2026-11-10", "2026-11-20", "Second meeting",
			"2026-12-08"))
		self.assertEqual(c.company_status, "Met")


class TestOwners(TeamSheetTestCase):
	def test_unassigned_on_one_tab_is_assigned_to_that_team(self):
		lead = self.company("Pine", "p@pine-ts.example", pool_assigned_on=None)
		self.tabs["Ange & Sarah"].append(row("Pine", "p@pine-ts.example"))
		report = self.sheet()
		c = self.get(lead, "owner_type", "owner_team", "owner_basis", "owner_evidence")
		self.assertEqual((c.owner_type, c.owner_team, c.owner_basis), (OWNER_TEAM, "Team 2", BASIS_MET))
		self.assertIn("assigned from team sheet 3 Dec 2026", c.owner_evidence)
		self.assertTrue(frappe.db.exists(EVENT, {"lead": lead, "event_type": "Assigned from team sheet"}))
		self.assertEqual([x["company"] for x in self.team(report, "Team 2")["assigned"]], ["Pine"])

	def test_an_imported_company_with_only_contact_points_can_be_assigned(self):
		lead = self.company("Larch", "l@larch-ts.example", pool_assigned_on=None)
		doc = frappe.get_doc(CONTACT, lead)
		doc.append("contact_points", {"contact_type": "Email", "value": "office@larch-ts.example",
			"normalized": "office@larch-ts.example"})
		doc.save(ignore_permissions=True)
		frappe.db.set_value(CONTACT, lead, {"email": None, "whatsapp": None})
		self.tabs["Ange & Sarah"].append(row("Larch", "office@larch-ts.example"))
		self.sheet()
		c = self.get(lead, "owner_type", "owner_team")
		self.assertEqual((c.owner_type, c.owner_team), (OWNER_TEAM, "Team 2"))
		doc = frappe.get_doc(CONTACT, lead)
		doc.whatsapp = None
		doc.save(ignore_permissions=True)  # still no identifier of its own: allowed
		doc.email = "l@larch-ts.example"
		doc.save(ignore_permissions=True)
		doc.email = None
		self.assertRaises(frappe.ValidationError, doc.save)  # clearing the last one is not

	def test_unassigned_on_two_tabs_waits_for_operations(self):
		lead = self.company("Fir", "f@fir-ts.example")
		self.tabs["Ange & Sarah"].append(row("Fir", "f@fir-ts.example"))
		self.tabs["Enari & Danielle"].append(row("Fir", "f@fir-ts.example", meetings=2))
		report = self.sheet()
		c = self.get(lead, "owner_type", "ownership_check", "ownership_check_reason", "also_met_by", "sheet_meetings")
		self.assertEqual((c.owner_type, c.ownership_check), (UNASSIGNED, 1))
		self.assertIn("Operations to choose", c.ownership_check_reason)
		self.assertEqual(c.also_met_by, "Team 2, Team 3")
		self.assertEqual(c.sheet_meetings, 3)  # each team's meetings
		self.assertEqual(len(self.team(report, "Team 2")["ownership_checks"]), 1)
		self.assertEqual(len(self.team(report, "Team 3")["ownership_checks"]), 1)
		self.assertFalse(self.team(report, "Team 2")["assigned"])

	def credited_sla(self, lead, team):
		doc = frappe.get_doc({"doctype": WIN, "partner": lead, "company": "Fly Talent Bridge", "win_type": "SLA signed",
			"win_date": "2026-11-20", "team": team, "source": "Manual", "review_status": ""})
		doc.flags.vo_import = doc.flags.ignore_permissions = doc.flags.ignore_mandatory = True
		doc.insert()
		frappe.db.set_value(CONTACT, lead, {"sla_status": "Signed", "sla_ref": "VIRL/FTB-2026/00645"})

	def test_fly_talent_bridge_another_teams_tab_and_mcl_team_go_on_the_check_list_and_it_is_not_moved(self):
		# tab Enari & Danielle (Team 3), MCL team Channe & Paige (Team 4), live SLA credited to Team 3.
		# Owned by Team 4: a real ownership question when Team 3 held a meeting first. Owned by Team 3: the
		# Master Client List team is not the owner.
		for owner in ("Team 4", "Team 3"):
			with self.subTest(owner=owner):
				lead = self.company("Fly Talent Bridge", f"info@fly-{owner[-1]}-ts.example", OWNER_TEAM, owner)
				self.credited_sla(lead, "Team 3")
				if owner == "Team 4":
					self.held(lead, "Team 3", "2026-10-01")
					self.held(lead, "Team 4", "2026-10-20")
				self.tabs["Enari & Danielle"] = [{**row("Fly Talent Bridge", f"info@fly-{owner[-1]}-ts.example",
					sent="Yes", signed="Yes", portal="Yes", ref="VIRL/FTB-2026/00645", mcl="645"),
					"Team in Master Client List": "Channe & Paige"}]
				self.sheet()
				c = self.get(lead, "owner_type", "owner_team", "ownership_check", "ownership_check_reason")
				self.assertEqual((c.owner_type, c.owner_team, c.ownership_check), (OWNER_TEAM, owner, 1))
				self.assertIn("Master Client List team: Channe & Paige", c.ownership_check_reason)
				self.assertIn(lead, [r["name"] for r in lists.get_ownership_check()["rows"]])
				self.assertEqual(frappe.db.count(WIN, {"partner": lead, "win_type": "SLA signed"}), 1)
				self.assertEqual(frappe.db.get_value(WIN, {"partner": lead, "win_type": "SLA signed"}, "team"), "Team 3")

	def held(self, lead, team, day, operations=0):
		n = frappe.db.count("Meeting Log") + 1
		frappe.get_doc({"doctype": "Meeting Log", "name": f"MTG-TS-{n:04d}-{team[-1]}", "lead": lead, "team": team,
			"status": "Done", "meeting_date": day, "removed_from_source": 0, "operations_meeting": operations,
			"vertex_id": f"MTG-TS{n:04d}", "company": "x", "is_imported": 1}).db_insert()

	def test_also_met_by_is_information_and_not_an_ownership_check(self):
		ops = self.company("Yew", "y@yew-ts.example", OPERATIONS, ownership_check=1,
			ownership_check_reason="From the export.")
		team1 = self.company("Teak", "t@teak-ts.example", OWNER_TEAM, "Team 1")
		self.held(team1, "Team 1", "2026-10-01")
		self.held(team1, "Team 2", "2026-10-15")  # after the owner's first held meeting
		self.tabs["Ange & Sarah"] += [row("Yew", "y@yew-ts.example"), row("Teak", "t@teak-ts.example")]
		self.tabs["Rienette & Elisabeth"].append(row("Teak", "t@teak-ts.example"))
		report = self.sheet()
		y = self.get(ops, "owner_type", "also_met_by", "ownership_check", "ownership_check_reason")
		self.assertEqual((y.owner_type, y.also_met_by, y.ownership_check), (OPERATIONS, "Team 2", 1))
		self.assertEqual(y.ownership_check_reason, "From the export.")  # an existing check is kept as it is
		t = self.get(team1, "owner_team", "also_met_by", "ownership_check")
		self.assertEqual((t.owner_team, t.also_met_by, t.ownership_check), ("Team 1", "Team 2", 0))
		self.assertNotIn(team1, [r["name"] for r in lists.get_ownership_check()["rows"]])
		self.assertTrue(frappe.db.exists(EVENT, {"lead": team1, "event_type": "Also met by"}))
		self.assertFalse(self.team(report, "Team 2")["ownership_checks"])
		self.assertEqual({x["company"] for x in self.team(report, "Team 2")["also_met"]}, {"Yew", "Teak"})
		self.assertEqual(self.sheet()["totals"]["also_met"], 0)  # recorded once

	def test_another_team_holding_a_meeting_before_the_owner_is_an_ownership_check(self):
		before = self.company("Teak", "t@teak-ts.example", OWNER_TEAM, "Team 1")
		self.held(before, "Team 2", "2026-09-30")
		self.held(before, "Team 1", "2026-10-01")
		never = self.company("Cedar", "c@cedar-ts.example", OWNER_TEAM, "Team 1")  # the owner has held none
		self.held(never, "Team 2", "2026-10-05")
		ops = self.company("Yew", "y@yew-ts.example", OPERATIONS)
		self.held(ops, "Team 2", "2026-10-05")
		self.held(ops, "Team 2", "2026-10-04", operations=1)  # Operations held first: no question
		self.tabs["Ange & Sarah"] += [row("Teak", "t@teak-ts.example"), row("Cedar", "c@cedar-ts.example"),
			row("Yew", "y@yew-ts.example")]
		self.sheet()
		t = self.get(before, "owner_team", "ownership_check", "ownership_check_reason")
		self.assertEqual((t.owner_team, t.ownership_check), ("Team 1", 1))
		self.assertIn("held a meeting with it on 30/09/2026", t.ownership_check_reason)
		self.assertIn("before the owner's first held meeting on 01/10/2026", t.ownership_check_reason)
		self.assertEqual(self.get(never, "ownership_check").ownership_check, 1)
		self.assertEqual(self.get(ops, "ownership_check").ownership_check, 0)

	def test_also_met_by_shows_on_the_company_page_in_search_and_on_the_teams_list(self):
		from vertex_outreach.operations import company, quick

		lead = self.company("Teak Staffing", "t@teak-ts.example", OWNER_TEAM, "Team 1", also_met_by="Team 2, Team 1")
		self.booked(self.tess, "t@teak-ts.example", "Teak Staffing")
		from vertex_outreach.operations.setup import team_labels

		label = team_labels()["Team 2"]
		page = company.get_company(lead)
		self.assertEqual(page["also_met_by"], [label])  # the owner itself is never listed
		found = company.search("Teak Staffing")["results"]
		self.assertEqual(found[0]["also_met_by"], [label])
		listed = self.as_user(self.tess, quick.team_companies)["companies"]
		self.assertEqual(next(c for c in listed if c["lead"] == lead)["also_met_by"], [label])


class TestRunning(TeamSheetTestCase):
	def fill(self):
		self.company("Kite", "k@kite-ts.example", OWNER_TEAM, "Team 1")
		self.company("Pine", "p@pine-ts.example")
		self.company("Yew", "y@yew-ts.example", OPERATIONS)
		self.tabs["Rienette & Elisabeth"] += [
			row("Kite", "k@kite-ts.example", sent="Yes", signed="Yes", portal="Yes", note="Hello", mcl="5"),
			row("Pine", "p@pine-ts.example", meetings=2),
			row("Yew", "y@yew-ts.example", sent="Yes"),
		]

	def test_a_dry_run_saves_nothing_and_reports_what_applying_does(self):
		self.fill()
		before = self.counts()
		dry = self.sheet(dry_run=True)
		self.assertEqual(self.counts(), before)
		self.assertTrue(dry["dry_run"])
		real = self.sheet()
		self.assertEqual(dry["totals"], real["totals"])

	def test_applying_twice_changes_nothing(self):
		self.fill()
		self.sheet()
		after = self.counts()
		second = self.sheet()
		self.assertEqual(self.counts(), after)
		self.assertEqual({k: v for k, v in second["totals"].items() if v}, {})

	def test_only_importers_upload_and_the_job_runs_the_team_sheet(self):
		self.fill()
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, upload.new_import, "Team sheet update")
		name = self.as_user(self.dina, upload.new_import, "Team sheet update")["name"]
		path = self.write()
		with open(path, "rb") as f:
			file = frappe.get_doc({"doctype": "File", "file_name": "sheet.xlsx", "content": f.read(), "is_private": 1,
				"attached_to_doctype": "Vertex Data Import", "attached_to_name": name}).insert(ignore_permissions=True)
		frappe.db.set_value("Vertex Data Import", name, "file", file.file_url)
		self.assertRaises(frappe.ValidationError, self.as_user, self.dina, upload.start, name, 0)  # dry run first
		original = frappe.db.commit
		frappe.db.commit = lambda *a, **k: None  # the job commits; the test's transaction is rolled back instead
		try:
			upload.run_job(name, True, self.dina)
			doc = frappe.get_doc("Vertex Data Import", name)
			self.assertEqual(doc.status, "Dry run done", doc.error_log)
			self.assertIn('"kind": "Team sheet update"', doc.dry_run_report)
			upload.run_job(name, False, self.dina)
		finally:
			frappe.db.commit = original
			frappe.set_user("Administrator")
		doc = frappe.get_doc("Vertex Data Import", name)
		self.assertEqual((doc.status, doc.file_deleted), ("Imported", 1))
		self.assertEqual(frappe.db.get_value(CONTACT, {"email": "k@kite-ts.example"}, "sla_status"), "Signed")

	def upload_sheet(self) -> str:
		name = self.as_user(self.dina, upload.new_import, "Team sheet update")["name"]
		with open(self.write(), "rb") as f:
			file = frappe.get_doc({"doctype": "File", "file_name": "sheet.xlsx", "content": f.read(), "is_private": 1,
				"attached_to_doctype": "Vertex Data Import", "attached_to_name": name}).insert(ignore_permissions=True)
		frappe.db.set_value("Vertex Data Import", name, "file", file.file_url)
		return name

	def test_dry_run_and_apply_run_on_the_long_queue_with_at_least_an_hour(self):
		self.fill()
		name = self.upload_sheet()
		jobs = []
		with patch.object(frappe, "enqueue", lambda method, **kw: jobs.append((method, kw))):
			self.as_user(self.dina, upload.start, name, 1)
			frappe.db.set_value("Vertex Data Import", name, {"status": "Dry run done", "dry_run_report": "{}"})
			self.as_user(self.dina, upload.start, name, 0)
		self.assertEqual([(m, kw["queue"], kw["dry_run"]) for m, kw in jobs], [
			("vertex_outreach.central.upload.run_job", "long", True), ("vertex_outreach.central.upload.run_job", "long",
			False)])
		self.assertTrue(all(kw["timeout"] >= 3600 for _m, kw in jobs))

	def test_apply_commits_in_batches_shows_progress_and_resumes_after_an_interruption(self):
		names = [f"C{i}" for i in range(1, 6)]
		leads = [self.company(n, f"{n.lower()}@batch-ts.example") for n in names]
		self.tabs["Ange & Sarah"] = [row(n, f"{n.lower()}@batch-ts.example", sent="Yes") for n in names]
		name = self.upload_sheet()
		db = frappe.db
		commits = []

		def commit(*a, **k):  # a commit is a savepoint here; the test's transaction is rolled back after
			commits.append(1)
			db.sql("savepoint vo_batch")

		def interrupted(*a, **k):
			db.sql("rollback to savepoint vo_batch")

		original_apply = team_sheet.TeamSheet.apply

		def worker_stops_at_c4(update, main, rows):
			if rows[0]["Company"] == "C4":
				raise RuntimeError("the worker stopped")
			return original_apply(update, main, rows)

		try:
			with patch.object(db, "commit", commit), patch.object(db, "rollback", interrupted), \
				patch.object(team_sheet, "BATCH", 2):
				upload.run_job(name, True, self.dina)
				self.assertEqual(frappe.db.get_value("Vertex Data Import", name, "status"), "Dry run done")
				with patch.object(team_sheet.TeamSheet, "apply", worker_stops_at_c4):
					upload.run_job(name, False, self.dina)
				doc = frappe.get_doc("Vertex Data Import", name)
				self.assertEqual(doc.status, "Failed")
				# C1 and C2 were committed with the first batch; C3 was rolled back with the stop
				self.assertEqual([self.get(x, "sla_status").sla_status or None for x in leads], ["Sent", "Sent", None,
					None, None])
				self.assertEqual(frappe.cache.get_value(upload.progress_key(name), expires=True), {"done": 2,
					"total": 5})
				partial = json.loads(doc.import_report)
				self.assertTrue(partial["partial"])
				self.assertEqual([x["company"] for x in partial["teams"]["Team 2"]["assigned"]], ["C1", "C2"])
				listed = next(r for r in self.as_user(self.dina, upload.list_imports) if r["name"] == name)
				self.assertTrue(listed["can_apply"] and listed["resume"])
				before = len(commits)
				upload.run_job(name, False, self.dina)  # resume
		finally:
			frappe.set_user("Administrator")
		self.assertGreaterEqual(len(commits) - before, 3)  # batches of two, then the end
		doc = frappe.get_doc("Vertex Data Import", name)
		self.assertEqual(doc.status, "Imported", doc.error_log)
		self.assertEqual([self.get(x, "sla_status").sla_status for x in leads], ["Sent"] * 5)
		report = json.loads(doc.import_report)
		self.assertNotIn("partial", report)
		self.assertEqual(sorted(x["company"] for x in report["teams"]["Team 2"]["assigned"]), names)
		self.assertEqual(report["totals"]["assigned"], 5)
		self.assertIn("Resumed", " ".join(report["notes"]))
		self.assertEqual(frappe.db.count(EVENT, {"lead": ["in", leads], "event_type": "Assigned from team sheet"}), 5)
		self.assertIsNone(frappe.cache.get_value(upload.progress_key(name), expires=True))

	def test_a_stopped_apply_can_be_started_again(self):
		self.fill()
		name = self.upload_sheet()
		frappe.db.set_value("Vertex Data Import", name, {"status": "Importing", "dry_run_report": "{}"})
		with patch.object(frappe, "enqueue", lambda method, **kw: None):
			self.assertRaises(frappe.ValidationError, self.as_user, self.dina, upload.start, name, 0)  # still running
			frappe.db.set_value("Vertex Data Import", name, "modified", add_to_date(now_datetime(), hours=-2),
				update_modified=False)  # no sign of life for longer than a job may run
			self.as_user(self.dina, upload.start, name, 0)
		self.assertEqual(frappe.db.get_value("Vertex Data Import", name, "status"), "Import queued")
