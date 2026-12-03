# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Team sheet update: tabs map to teams by VA pair; rows find their company by any email, then a
phone, and never create one; SLA sent / Signed / Portal only move forward (a lower sheet is a
conflict); Signed with no SLA ref goes to Legal; unassigned companies on one tab go to that team,
everything else keeps its owner with "also met by" and an ownership check; every change is stamped
and logged; a dry run saves nothing; applying twice changes nothing; sheet wins never count.

Every workbook here is made up in a temporary folder: no real partner data."""

import os
import shutil
import tempfile
from datetime import date

import frappe
import openpyxl

from vertex_outreach.central import team_sheet, upload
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
		self.assertFalse(self.get(one, "sla_status").sla_status)
		self.assertFalse(self.get(two, "sla_status").sla_status)

	def test_rows_of_linked_records_apply_to_their_company(self):
		main = self.company("Linked", "a@linked-ts.example")
		other = self.lead(company="Linked branch", email="b@linked-ts.example")
		frappe.db.set_value(CONTACT, other, "company_group", main)
		self.tabs["Rienette & Elisabeth"].append(row("Linked", "a@linked-ts.example, b@linked-ts.example",
			sent="Yes"))
		report = self.sheet()
		self.assertFalse(self.team(report)["conflicts"])
		self.assertEqual(self.get(main, "sla_status").sla_status, "Sent")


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
		self.assertFalse(c.sla_confirmation)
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

	def test_signed_with_no_ref_is_accepted_and_goes_to_legal(self):
		lead = self.company("Elm", "e@elm-ts.example", OWNER_TEAM, "Team 1")
		self.tabs["Rienette & Elisabeth"].append(row("Elm", "e@elm-ts.example", sent="Yes", signed="Yes"))
		report = self.sheet()
		self.assertEqual(self.get(lead, "sla_confirmation").sla_confirmation, "Confirmed by team, no SLA ref")
		check = frappe.get_all(CHECK, filters={"lead": lead}, fields=["for_whom", "kind", "owner_type", "source"])[0]
		self.assertEqual((check.for_whom, check.kind, check.owner_type, check.source), ("Legal", "SLA unclear",
			OPERATIONS, SOURCE))
		self.assertEqual(len(self.team(report)["legal_checks"]), 1)
		self.assertEqual(len(self.team(report)["newly_signed"]), 1)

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

	def test_owned_companies_keep_their_owner_and_record_who_else_met_them(self):
		ops = self.company("Yew", "y@yew-ts.example", OPERATIONS, ownership_check=1,
			ownership_check_reason="From the export.")
		team1 = self.company("Teak", "t@teak-ts.example", OWNER_TEAM, "Team 1")
		self.tabs["Ange & Sarah"] += [row("Yew", "y@yew-ts.example"), row("Teak", "t@teak-ts.example")]
		self.tabs["Rienette & Elisabeth"].append(row("Teak", "t@teak-ts.example"))
		self.sheet()
		y = self.get(ops, "owner_type", "also_met_by", "ownership_check", "ownership_check_reason")
		self.assertEqual((y.owner_type, y.also_met_by, y.ownership_check), (OPERATIONS, "Team 2", 1))
		self.assertTrue(y.ownership_check_reason.startswith("From the export."))  # kept, not replaced
		self.assertIn("also met by", y.ownership_check_reason)
		t = self.get(team1, "owner_team", "also_met_by", "ownership_check")
		self.assertEqual((t.owner_team, t.also_met_by, t.ownership_check), ("Team 1", "Team 2", 1))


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
