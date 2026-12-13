# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The central company database: the partner data importer (idempotent, dry run saves nothing,
matching existing records, live data wins), imported meetings and wins never counting towards
goals, owner changes and their log, the follow-up pool (assign, share out, the 7-day return, never
an Operations company), the ownership check, bulk outcome confirmation, the no-outcome-by-morning
flag, the do-not-contact list, and who sees which companies and lists.

Every export here is made up in a temporary folder: no real partner data."""

import csv
import os
import shutil
import tempfile
from datetime import datetime

import frappe
from frappe.utils import add_days, getdate

from vertex_outreach.central import importer, lists, owner, pool
from vertex_outreach.central.constants import (
	BASIS_ASSIGNED,
	BASIS_MET,
	BASIS_UNASSIGNED,
	HELD,
	NEEDS_FOLLOW_UP,
	NOT_RECORDED,
	OPERATIONS,
	OWNER_TEAM,
	UNASSIGNED,
	UPCOMING,
)
from vertex_outreach.contacts import DO_NOT_CONTACT, classify_rows, find_leads
from vertex_outreach.identifiers import LeadInput
from vertex_outreach.operations import company as C
from vertex_outreach.operations import metrics, quick
from vertex_outreach.operations.goals import LONDON
from vertex_outreach.tests.test_daily_report import FRIDAY, ReportTestCase

CONTACT, MEETING, WIN, EVENT, CHECK = "Outreach Contact", "Meeting Log", "Partner Win", "Company Event", "Needs Checking"

HEADERS = {
	"00_SOURCE_FILES.csv": ["source_id", "file_and_tab", "as_of", "how_obtained", "used_for", "records_loaded"],
	"02_EMPLOYEES.csv": ["employee_id", "name", "role", "team_id", "work_email", "evidence"],
	"03_MASTER_COMPANIES.csv": ["company_id", "company_name", "alternative_names", "country", "city", "main_contact",
		"main_email", "main_phone", "partner_type", "legacy_cc_no", "owner_team_id", "owner_basis",
		"first_meeting_team_id", "first_meeting_date", "teams_involved", "team_count", "meetings_booked",
		"meetings_held", "last_meeting_date", "relationship_status", "sla_status", "portal_status", "whatsapp_group",
		"first_contact_date", "last_activity_date", "excluded_country", "verification_status", "name_source", "sources",
		"source_records"],
	"04_COMPANY_CONTACTS.csv": ["contact_id", "company_id", "contact_type", "value", "is_primary", "domain_type",
		"verified", "first_seen_in", "also_seen_in"],
	"06_INTERACTION_HISTORY.csv": ["interaction_id", "company_id", "event_date", "event_type", "channel", "direction",
		"team_id", "employee_id", "meeting_id", "description", "outcome", "date_basis", "source", "also_recorded_in"],
	"07_MEETING_HISTORY.csv": ["meeting_id", "company_id", "team_id", "meeting_date", "time_slot", "booking_sequence",
		"held_sequence", "label_in_sheet", "outcome", "outcome_confidence", "outcome_basis", "meeting_owner_employee",
		"participants", "follow_up_requested", "notes", "sequence_check", "company_name_in_sheet", "link_basis",
		"source"],
	"08_SLA_TRACKER.csv": ["sla_id", "company_id", "sla_references", "status", "sub_status", "first_sent_date",
		"last_sent_date", "sent_evidence", "signed_date", "signed_evidence", "register_sla_sent", "register_sla_signed",
		"register_sla_date_unlabelled", "legal_check_25nov", "requested_in_meeting", "sent_by_team_id", "sources"],
	"09_PARTNER_PORTAL_TRACKER.csv": ["portal_id", "company_id", "status", "evidence", "on_portal_list",
		"candidates_sourced", "register_portal", "access_requested_or_promised", "invite_sent_date", "activated_date",
		"sources"],
	"10_FOLLOW_UP_TRACKER.csv": ["followup_id", "company_id", "action", "owner_team_id", "requested_by_team",
		"priority", "status", "created_date", "due_date", "origin"],
	"11_DATA_QUALITY_ISSUES.csv": ["issue_id", "company_id", "company_name", "category", "severity", "problem",
		"evidence", "sources", "recommended_resolution", "needs_human_confirmation", "status"],
	"12_ARCHIVE_REMOVED_JUNK.csv": ["archive_id", "name", "emails", "reason", "direction", "first_contact",
		"last_contact", "source"],
}


def company(cid, name, email, owner_team="", basis="Unassigned", status="Contacted", **extra):
	return {"company_id": cid, "company_name": name, "country": "Kenya", "main_email": email,
		"owner_team_id": owner_team, "owner_basis": basis, "relationship_status": status, "sla_status": "Not started",
		"portal_status": "Not invited", "excluded_country": "No", "sources": "SRC-01", "last_activity_date": "2026-11-20",
		**extra}


def meeting(mid, cid, team, day, outcome, seq=1, slot="10:00–10:30", held_seq=""):
	return {"meeting_id": mid, "company_id": cid, "team_id": team, "meeting_date": day, "time_slot": slot,
		"booking_sequence": str(seq), "held_sequence": held_seq, "outcome": outcome, "source": f"SHEET!{mid}"}


class CentralTestCase(ReportTestCase):
	def setUp(self):
		super().setUp()
		self.set_today(FRIDAY)
		self.dir = tempfile.mkdtemp(prefix="vo-central-")
		self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
		for team, code in (("Team 1", "TEAM-RE"), ("Team 2", "TEAM-AS"), ("Team 3", "TEAM-ED"), ("Team 4", "TEAM-CP")):
			if not frappe.db.exists("Team", team):
				frappe.get_doc({"doctype": "Team", "team_name": team, "active": 1}).insert(ignore_permissions=True)
			frappe.db.set_value("Team", {"export_team_id": code, "name": ["!=", team]}, "export_team_id", None)
			frappe.db.set_value("Team", team, {"export_team_id": code, "va_team": f"VA pair of {team}", "active": 1})
		self.export = {
			"00_SOURCE_FILES.csv": [{"source_id": "SRC-01", "as_of": "2026-11-23"}],
			"03_MASTER_COMPANIES.csv": [
				company("CMP-90001", "Acacia Recruit", "info@acacia-vo.example", "TEAM-RE",
					"First held meeting 2026-11-10 (MTG-90001)", "Follow-up required"),
				company("CMP-90002", "Baobab Staffing", "hello@baobab-vo.example", "TEAM-OPS",
					"Only Operations (Mercedes) has met or booked them, first slot 2026-07-01", "Awaiting documentation"),
				company("CMP-90003", "Cedar Agency", "desk@cedar-vo.example", "", "Unassigned", "Active partner",
					portal_status="Account activated"),
				company("CMP-90004", "Date Palm Jobs", "jobs@datepalm-vo.example", "TEAM-AS",
					"Assigned, not met (22 Nov team partner list)", "Contacted"),
				company("CMP-90005", "Ebony Excluded", "x@ebony-vo.example", "", "Unassigned", "Contacted",
					excluded_country="Yes", country="Uganda"),
			],
			"04_COMPANY_CONTACTS.csv": [
				{"contact_id": "CON-90001-01", "company_id": "CMP-90001", "contact_type": "Email",
					"value": "info@acacia-vo.example", "is_primary": "Yes"},
				{"contact_id": "CON-90001-02", "company_id": "CMP-90001", "contact_type": "Email",
					"value": "ceo@acacia-vo.example", "is_primary": "No"},
				{"contact_id": "CON-90001-03", "company_id": "CMP-90001", "contact_type": "Phone",
					"value": "+254 711 000 111", "is_primary": "Yes"},
				{"contact_id": "CON-90002-01", "company_id": "CMP-90002", "contact_type": "Email",
					"value": "hello@baobab-vo.example", "is_primary": "Yes"},
			],
			"06_INTERACTION_HISTORY.csv": [
				{"interaction_id": "INT-990001", "company_id": "CMP-90001", "event_date": "2026-11-01",
					"event_type": "First email", "channel": "Email", "direction": "Vertex to partner", "team_id": "TEAM-OPS",
					"description": "Intro", "source": "SRC-12 batch"},
			],
			"07_MEETING_HISTORY.csv": [
				meeting("MTG-90001", "CMP-90001", "TEAM-RE", "2026-11-10", "Held", held_seq="1"),
				meeting("MTG-90002", "CMP-90002", "TEAM-OPS", "2026-07-01", "Unknown"),
				meeting("MTG-90003", "CMP-90002", "TEAM-AS", "2026-11-12", "Unknown", seq=2),
				meeting("MTG-90004", "CMP-90003", "TEAM-ED", "2026-11-27", "Today, not yet recorded"),
				meeting("MTG-90005", "CMP-90001", "TEAM-RE", FRIDAY, "Held", seq=2, held_seq="2"),
			],
			"08_SLA_TRACKER.csv": [
				{"sla_id": "SLA-90001", "company_id": "CMP-90001", "status": "Signed", "signed_date": FRIDAY,
					"signed_evidence": "Signed copy recorded", "sent_by_team_id": "TEAM-LEGAL", "sources": "SRC-01"},
				{"sla_id": "SLA-90002", "company_id": "CMP-90002", "status": "Unclear / requires verification",
					"sub_status": "Register says signed", "sent_by_team_id": "TEAM-LEGAL", "sources": "SRC-01"},
			],
			"09_PARTNER_PORTAL_TRACKER.csv": [
				{"portal_id": "PRT-90003", "company_id": "CMP-90003", "status": "Account activated",
					"evidence": "On the portal list", "sources": "SRC-01"},
			],
			"10_FOLLOW_UP_TRACKER.csv": [
				{"followup_id": "FUP-90001", "company_id": "CMP-90001", "action": "Send the WhatsApp group",
					"owner_team_id": "TEAM-RE", "priority": "High", "status": "Open", "origin": "MTG-90001"},
			],
			"11_DATA_QUALITY_ISSUES.csv": [
				{"issue_id": "DQI-90001", "company_id": "CMP-90004", "category": "Country conflict", "severity": "High",
					"problem": "Two countries", "status": "Open"},
				{"issue_id": "DQI-90002", "company_id": "CMP-90001", "category": "Missing", "severity": "Low",
					"problem": "No phone", "status": "Open"},
			],
			"12_ARCHIVE_REMOVED_JUNK.csv": [
				{"archive_id": "ARC-9001", "name": "Junk Ltd", "emails": "junk@junk-vo.example; other@junk-vo.example",
					"reason": "Address bounced, never replied"},
			],
		}

	def write(self):
		for filename, headers in HEADERS.items():
			with open(os.path.join(self.dir, filename), "w", newline="", encoding="utf-8") as f:
				w = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
				w.writeheader()
				for row in self.export.get(filename, []):
					w.writerow(row)
		return self.dir

	def run_import(self, dry_run=False):
		report = importer.run(self.write(), dry_run=dry_run)
		metrics.clear_cache()
		return report

	def lead_by(self, cid) -> str:
		return frappe.db.get_value(CONTACT, {"vertex_id": cid}, "name")

	def counts(self) -> dict:
		return {d: frappe.db.count(d) for d in (CONTACT, MEETING, WIN, EVENT, CHECK, "Do Not Contact",
			"Company Contact Point")}


class TestImporter(CentralTestCase):
	def test_dry_run_saves_nothing_and_matches_the_real_run(self):
		before = self.counts()
		dry = self.run_import(dry_run=True)
		self.assertEqual(self.counts(), before)
		self.assertTrue(dry["dry_run"])
		real = self.run_import()
		for table in ("companies", "meetings", "interactions"):
			self.assertEqual(dry["tables"][table].get("new"), real["tables"][table].get("new"), table)
		self.assertEqual(dry["owner_basis"], real["owner_basis"])
		self.assertEqual((real["pool"], real["operations_follow_ups"]), (2, 1))
		mapped = {m["export"]: m["status"] for m in real["status_mapping"]}
		self.assertEqual(mapped["Awaiting documentation"], "SLA sent")
		self.assertIn("Operations", real["not_recorded_by_team"])

	def test_running_it_twice_changes_nothing(self):
		self.run_import()
		after_first = self.counts()
		modified = dict(frappe.get_all(CONTACT, filters={"is_imported": 1}, fields=["name", "modified"], as_list=True))
		second = self.run_import()
		self.assertEqual(self.counts(), after_first)
		self.assertEqual(second["tables"]["companies"].get("unchanged"), 5)
		self.assertFalse(second["tables"]["companies"].get("new"))
		self.assertFalse(second["tables"]["meetings"].get("new"))
		self.assertEqual(dict(frappe.get_all(CONTACT, filters={"is_imported": 1}, fields=["name", "modified"],
			as_list=True)), modified)

	def test_companies_keep_their_ids_owner_basis_and_contacts(self):
		self.run_import()
		acacia = frappe.get_doc(CONTACT, self.lead_by("CMP-90001"))
		self.assertEqual((acacia.owner_type, acacia.owner_team, acacia.owner_basis), (OWNER_TEAM, "Team 1", BASIS_MET))
		self.assertIn("MTG-90001", acacia.owner_evidence)
		self.assertEqual(acacia.company_status, NEEDS_FOLLOW_UP)
		self.assertEqual({p.vertex_id for p in acacia.contact_points}, {"CON-90001-01", "CON-90001-02", "CON-90001-03"})
		date_palm = frappe.get_doc(CONTACT, self.lead_by("CMP-90004"))
		self.assertEqual(date_palm.owner_basis, BASIS_ASSIGNED)
		self.assertIn("Assigned to", owner.owner_line(date_palm))  # reads differently from Met
		self.assertIn("Owned by", owner.owner_line(acacia))
		cedar = frappe.get_doc(CONTACT, self.lead_by("CMP-90003"))
		self.assertEqual((cedar.owner_type, cedar.company_status), (UNASSIGNED, NEEDS_FOLLOW_UP))
		self.assertEqual(frappe.db.get_value(MEETING, {"vertex_id": "MTG-90001"}, "held_by_va"), "VA pair of Team 1")
		self.assertEqual(str(frappe.db.get_value(MEETING, {"vertex_id": "MTG-90001"}, "meeting_time_uk"))[:5], "10:00")
		baobab = frappe.get_doc(CONTACT, self.lead_by("CMP-90002"))
		self.assertEqual((baobab.owner_type, baobab.sla_sent_by), (OPERATIONS, "Legal"))
		self.assertTrue(frappe.db.exists(CHECK, {"vertex_id": "SLA-90002", "kind": "SLA unclear"}))
		self.assertTrue(frappe.db.exists(WIN, {"vertex_id": "SLA-90001", "is_imported": 1}))
		self.assertTrue(frappe.db.exists(WIN, {"vertex_id": "PRT-90003", "win_type": "Portal access given"}))
		self.assertEqual(frappe.db.get_value(EVENT, "INT-990001", "lead"), acacia.name)

	def test_matches_existing_records_by_email_and_keeps_what_teams_entered(self):
		mine = self.lead(company="Acacia (our name)", email="ceo@acacia-vo.example")
		other = self.lead(company="Acacia second", email="info@acacia-vo.example")
		phone_only = self.lead(company="Someone else", email="x@unrelated-vo.example", whatsapp="+254711000111")
		report = self.run_import()
		cid = frappe.db.get_value(CONTACT, other, "vertex_id")
		self.assertEqual(cid, "CMP-90001")  # the record with the main email
		self.assertEqual(frappe.db.get_value(CONTACT, other, "organization"), "Acacia second")  # kept
		self.assertEqual(frappe.db.get_value(CONTACT, mine, "company_group"), other)  # linked, not merged
		self.assertTrue(frappe.db.exists(CONTACT, mine))
		self.assertFalse(frappe.db.get_value(CONTACT, phone_only, "company_group"))
		self.assertIn("phone only", report["conflict_counts"])
		self.assertEqual(report["tables"]["companies"]["matched existing"], 1)
		# every email of the company finds it now
		by_email, _w = find_leads(["ceo@acacia-vo.example"], [])
		self.assertTrue(by_email)

	def test_live_meetings_and_owners_win_over_the_export(self):
		existing = self.lead(company="Date Palm Jobs", email="jobs@datepalm-vo.example")
		self.booked(self.amina, "jobs@datepalm-vo.example", "Date Palm Jobs", day="2026-11-20")  # Team 1, live
		report = self.run_import()
		doc = frappe.get_doc(CONTACT, existing)
		self.assertEqual((doc.owner_team, doc.owner_basis), ("Team 1", BASIS_MET))  # not the export's Team 2
		self.assertTrue(doc.ownership_check)
		self.assertEqual(report["owner_conflicts"][0]["company"], "CMP-90004")

	def test_a_live_event_on_an_export_id_is_renumbered_not_overwritten(self):
		lead = self.lead(company="Elsewhere Ltd", email="x@elsewhere-vo.example")
		live = frappe.get_doc({"doctype": EVENT, "lead": lead, "event_type": "Note", "description": "Ours",
			"is_imported": 0})
		live.update({"name": "INT-990001", "creation": "2026-11-26 09:00:00", "modified": "2026-11-26 09:00:00"})
		live.db_insert()
		report = self.run_import()
		self.assertEqual(report["tables"]["interactions"]["live events renumbered"], 1)
		self.assertEqual(frappe.db.get_value(EVENT, "INT-990001", "is_imported"), 1)
		ours = frappe.db.get_value(EVENT, {"description": "Ours"}, ["name", "lead"])
		self.assertEqual(ours[1], lead)
		self.assertGreater(int(ours[0].split("-")[1]), 990001)

	def test_archive_emails_are_caught_by_the_dedupe(self):
		self.run_import()
		[row] = classify_rows([LeadInput(input="junk@junk-vo.example", email="junk@junk-vo.example")])
		self.assertEqual(row["verdict"], DO_NOT_CONTACT)
		self.assertFalse(frappe.db.exists(CONTACT, {"email": "junk@junk-vo.example"}))


class TestImportedNeverCount(CentralTestCase):
	def test_imported_meetings_and_wins_are_out_of_goals_standings_and_targets(self):
		self.run_import()
		team = metrics.per_team(FRIDAY, FRIDAY).get("Team 1", metrics.empty())
		self.assertEqual((team["meetings_held"], team["slas_signed"]), (0, 0))
		self.assertEqual(metrics.per_user(FRIDAY, FRIDAY, None), {})
		page = self.as_user(self.dina, C.get_company, self.lead_by("CMP-90001"))
		ids = {e.get("id") for e in page["timeline"]}
		self.assertTrue({"MTG-90005", "SLA-90001", "INT-990001"} <= ids)
		meeting = next(e for e in page["timeline"] if e.get("id") == "MTG-90005")
		self.assertIn("Booked by: Not recorded", meeting["facts"])
		self.assertTrue(meeting["provenance"].startswith("From the export"))
		# a live meeting still counts
		self.booked(self.amina, "new@live-vo.example", "Live Co")
		metrics.clear_cache()
		self.assertEqual(metrics.per_team(FRIDAY, FRIDAY)["Team 1"]["meetings_held"], 1)

	def test_new_meetings_get_an_id_who_booked_it_and_the_va_pair(self):
		name = self.booked(self.amina, "new@live-vo.example", "Live Co")
		m = frappe.db.get_value(MEETING, name, ["vertex_id", "booked_by", "held_by_va", "is_imported"], as_dict=True)
		self.assertTrue(m.vertex_id.startswith("MTG-"))
		self.assertEqual((m.booked_by, m.held_by_va, m.is_imported), ("Administrator", "VA pair of Team 1", 0))
		self.assertTrue(frappe.db.get_value(CONTACT, self.lead_of("new@live-vo.example"), "vertex_id").startswith("CMP-"))


class TestOwner(CentralTestCase):
	def test_change_owner_needs_a_manager_and_a_reason_and_is_logged(self):
		self.run_import()
		lead = self.lead_by("CMP-90004")
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, owner.change_owner, lead, OWNER_TEAM,
			"Team 1", "mine")
		self.assertRaises(frappe.ValidationError, self.as_user, self.dina, owner.change_owner, lead, OWNER_TEAM,
			"Team 1", "")
		self.as_user(self.dina, owner.change_owner, lead, OWNER_TEAM, "Team 1", "They asked for Team 1")
		doc = frappe.get_doc(CONTACT, lead)
		self.assertEqual((doc.owner_team, doc.owner_basis), ("Team 1", "Changed by manager"))
		event = frappe.get_all(EVENT, filters={"lead": lead, "event_type": "Owner changed"},
			fields=["reason", "entered_by", "description"])[0]
		self.assertEqual((event.reason, event.entered_by), ("They asked for Team 1", self.dina))
		self.assertIn("→", event.description)

	def test_the_owner_cannot_be_edited_directly(self):
		self.run_import()
		doc = frappe.get_doc(CONTACT, self.lead_by("CMP-90004"))
		doc.owner_team = "Team 3"
		self.assertRaises(frappe.PermissionError, doc.save, ignore_permissions=True)


class TestPool(CentralTestCase):
	def test_pool_lists_unassigned_never_operations_and_active_partners_first(self):
		self.run_import()
		rows = self.as_user(self.dina, pool.get_pool)["rows"]
		self.assertEqual([r.vertex_id for r in rows], ["CMP-90003", "CMP-90005"])  # active partner first
		self.assertNotIn("CMP-90002", [r.vertex_id for r in rows])
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, pool.get_pool)

	def test_assign_and_share_out_skip_operations_and_excluded_countries(self):
		self.run_import()
		baobab, cedar = self.lead_by("CMP-90002"), self.lead_by("CMP-90003")
		r = self.as_user(self.dina, pool.assign_to_team, [baobab, cedar], "Team 2")
		self.assertEqual(r["assigned"], 1)  # never the Operations company
		self.assertEqual(frappe.db.get_value(CONTACT, baobab, "owner_type"), OPERATIONS)
		doc = frappe.get_doc(CONTACT, cedar)
		self.assertEqual((doc.owner_team, doc.owner_basis), ("Team 2", BASIS_ASSIGNED))
		self.assertTrue(frappe.db.exists(EVENT, {"lead": cedar, "event_type": "Assigned from the pool"}))
		preview = self.as_user(self.dina, pool.share_out)
		self.assertEqual([(p["vertex_id"], p["team"]) for p in preview["preview"]], [("CMP-90005", None)])
		self.assertEqual(frappe.db.get_value(CONTACT, self.lead_by("CMP-90005"), "owner_type"), UNASSIGNED)

	def test_share_out_round_robin_after_a_preview(self):
		for i in range(5):
			self.export["03_MASTER_COMPANIES.csv"].append(company(f"CMP-9010{i}", f"Pool Co {i}",
				f"p{i}@pool-vo.example"))
		self.run_import()
		preview = self.as_user(self.dina, pool.share_out)
		teams = [p["team"] for p in preview["preview"] if p["team"]]
		self.assertEqual(teams[:4], ["Team 1", "Team 2", "Team 3", "Team 4"])
		self.assertEqual(frappe.db.count(CONTACT, {"owner_type": UNASSIGNED, "is_imported": 1}), 7)  # preview only
		done = self.as_user(self.dina, pool.share_out, None, 1)
		self.assertEqual(done["assigned"], 6)  # the excluded country stays

	def test_back_to_the_pool_after_seven_days_without_contact(self):
		self.run_import()
		cedar, acacia = self.lead_by("CMP-90003"), self.lead_by("CMP-90005")
		self.as_user(self.dina, pool.assign_to_team, [cedar], "Team 1")
		frappe.db.set_value(CONTACT, cedar, "pool_assigned_on", "2026-11-18")
		back = pool.return_stale(today="2026-11-27")
		self.assertEqual(back, [cedar])
		doc = frappe.get_doc(CONTACT, cedar)
		self.assertEqual((doc.owner_type, doc.company_status, str(doc.returned_to_pool_on)), (UNASSIGNED,
			NEEDS_FOLLOW_UP, "2026-11-27"))
		self.assertTrue(frappe.db.exists(EVENT, {"lead": cedar, "event_type": "Returned to the pool"}))
		self.assertEqual(lists.dashboard_flags()["returned_to_pool"], 1)
		self.assertTrue(acacia)

	def test_a_recorded_contact_keeps_the_company(self):
		self.run_import()
		cedar = self.lead_by("CMP-90003")
		self.as_user(self.dina, pool.assign_to_team, [cedar], "Team 1")
		frappe.db.set_value(CONTACT, cedar, "pool_assigned_on", "2026-11-18")
		frappe.db.set_value(EVENT, {"lead": cedar}, "creation", "2026-11-17 09:00:00")  # the assignment log
		self.as_user(self.tess, lists.record_contact, cedar, "Called them", "Phone")
		self.assertEqual(pool.return_stale(today="2026-11-27"), [])
		mine = self.as_user(self.tess, quick.team_work, self.tess)
		self.assertIn(cedar, [c.name for c in mine["from_pool"]])


class TestOwnershipCheck(CentralTestCase):
	def test_operations_companies_a_team_booked_are_flagged_and_moved_only_when_confirmed_first(self):
		self.run_import()
		baobab = self.lead_by("CMP-90002")
		rows = self.as_user(self.dina, lists.get_ownership_check)["rows"]
		row = next(r for r in rows if r["name"] == baobab)
		self.assertEqual([m["vertex_id"] for m in row["meetings"]], ["MTG-90003"])
		self.assertIsNone(row["offer"])
		team_meeting = frappe.db.get_value(MEETING, {"vertex_id": "MTG-90003"})
		r = self.as_user(self.dina, lists.decide_meeting, team_meeting, 1)
		self.assertEqual(r["offer"]["team"], "Team 2")  # the Operations meeting was never held
		self.assertEqual(frappe.db.get_value(CONTACT, baobab, "owner_type"), OPERATIONS)  # nothing moved yet
		self.as_user(self.dina, lists.move_to_first_held, baobab)
		doc = frappe.get_doc(CONTACT, baobab)
		self.assertEqual((doc.owner_team, doc.owner_basis, doc.ownership_check), ("Team 2", BASIS_MET, 0))

	def test_a_held_meeting_with_someone_else_s_company_is_flagged_not_moved(self):
		self.run_import()
		acacia = self.lead_by("CMP-90001")  # Team 1's
		self.booked(self.chloe, "info@acacia-vo.example", "Acacia Recruit", day=FRIDAY)  # Team 2 holds a meeting
		doc = frappe.get_doc(CONTACT, acacia)
		self.assertEqual((doc.owner_team, doc.ownership_check), ("Team 1", 1))
		self.assertIn("Chloe's team", doc.ownership_check_reason)  # Team 2, by its display name

	def test_an_unassigned_company_goes_to_the_team_that_held_the_first_meeting(self):
		self.run_import()
		self.booked(self.amina, "x@ebony-vo.example", "Ebony Excluded", day=FRIDAY)
		doc = frappe.get_doc(CONTACT, self.lead_by("CMP-90005"))
		self.assertEqual((doc.owner_type, doc.owner_team, doc.owner_basis), (OWNER_TEAM, "Team 1", BASIS_MET))


class TestBulkOutcomes(CentralTestCase):
	def test_confirming_outcomes_is_logged_and_applies_the_first_held_rule(self):
		self.run_import()
		data = self.as_user(self.dina, lists.get_unrecorded, "Team 3")
		self.assertEqual([r["vertex_id"] for r in data["rows"]], ["MTG-90004"])
		ops = self.as_user(self.dina, lists.get_unrecorded, OPERATIONS)
		self.assertEqual([r["vertex_id"] for r in ops["rows"]], ["MTG-90002"])
		r = self.as_user(self.dina, lists.confirm_outcomes, [data["rows"][0]["name"]], HELD)
		self.assertEqual((r["updated"], r["moved"]), (1, 1))
		cedar = frappe.get_doc(CONTACT, self.lead_by("CMP-90003"))
		self.assertEqual((cedar.owner_team, cedar.owner_basis), ("Team 3", BASIS_MET))
		m = frappe.db.get_value(MEETING, {"vertex_id": "MTG-90004"}, ["status", "outcome_confirmed_by"], as_dict=True)
		self.assertEqual((m.status, m.outcome_confirmed_by), (HELD, self.dina))
		self.assertTrue(frappe.db.exists(EVENT, {"lead": cedar.name, "event_type": "Meeting outcome confirmed"}))
		self.assertEqual(metrics.per_team(FRIDAY, FRIDAY).get("Team 3", metrics.empty())["meetings_held"], 0)

	def test_operations_companies_stay_operations_when_their_meeting_was_held_first(self):
		self.run_import()
		ops_meeting = frappe.db.get_value(MEETING, {"vertex_id": "MTG-90002"})
		team_meeting = frappe.db.get_value(MEETING, {"vertex_id": "MTG-90003"})
		self.as_user(self.dina, lists.confirm_outcomes, [ops_meeting, team_meeting], HELD)
		self.assertEqual(frappe.db.get_value(CONTACT, self.lead_by("CMP-90002"), "owner_type"), OPERATIONS)

	def test_only_operations_confirm_outcomes(self):
		self.run_import()
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, lists.get_unrecorded)
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, lists.confirm_outcomes, ["x"], HELD)


class TestNeedsAttention(CentralTestCase):
	def at(self, day, hour, minute=0):
		return datetime(*map(int, day.split("-")), hour, minute, tzinfo=LONDON)

	def test_no_outcome_by_ten_the_next_working_day(self):
		name = self.booked(self.amina, "late@live-vo.example", "Late Co", day="2026-11-26", status=UPCOMING)
		self.assertEqual(lists.needing_attention(now=self.at("2026-11-27", 9, 59)), [])
		flagged = lists.needing_attention(now=self.at("2026-11-27", 10, 0))
		self.assertEqual([m["name"] for m in flagged], [name])
		self.assertEqual([m["name"] for m in lists.needing_attention(["Team 1"], now=self.at("2026-11-27", 11))], [name])
		self.assertEqual(lists.needing_attention(["Team 2"], now=self.at("2026-11-27", 11)), [])
		friday = self.booked(self.amina, "fri@live-vo.example", "Fri Co", day=FRIDAY, status=NOT_RECORDED)
		names = [m["name"] for m in lists.needing_attention(now=self.at("2026-11-30", 9))]
		self.assertNotIn(friday, names)  # Monday before 10:00
		self.assertIn(friday, [m["name"] for m in lists.needing_attention(now=self.at("2026-11-30", 10, 1))])

	def test_imported_meetings_never_need_attention(self):
		self.run_import()
		self.assertEqual(lists.needing_attention(now=self.at("2026-12-07", 12)), [])


class TestScope(CentralTestCase):
	def test_leads_see_their_team_s_companies_and_checks_only(self):
		self.run_import()
		acacia, date_palm = self.lead_by("CMP-90001"), self.lead_by("CMP-90004")  # Team 1's, Team 2's
		found = [r["id"] for r in self.as_user(self.tess, C.search, "CMP-90001")["results"]]
		self.assertEqual(found, [acacia])
		self.assertEqual(self.as_user(self.tess, C.search, "CMP-90004")["results"], [])
		self.assertEqual(self.as_user(self.tess, C.search, "MTG-90005")["results"][0]["vertex_id"], "CMP-90001")
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, C.get_company, date_palm)
		from vertex_outreach.central import actions as X

		mine = self.as_user(self.tess, X.get_my_answers)["items"]
		self.assertEqual({c["company_vertex_id"] for c in mine}, {"CMP-90001"})
		other_team = frappe.db.get_value(CHECK, {"vertex_id": "DQI-90001"})
		self.assertRaises(frappe.PermissionError, self.as_user, self.tess, lists.resolve_check, other_team,
			"Resolved", "done")
		mine = frappe.db.get_value(CHECK, {"vertex_id": "DQI-90002"})
		self.assertRaises(frappe.ValidationError, self.as_user, self.tess, lists.resolve_check, mine, "Resolved", "")
		self.as_user(self.tess, lists.resolve_check, mine, "Resolved", "Added the phone")
		self.assertEqual(frappe.db.get_value(CHECK, mine, ["status", "resolved_by"]), ("Resolved", self.tess))
		for fn in (lists.get_ops_follow_ups, lists.get_ownership_check):
			self.assertRaises(frappe.PermissionError, self.as_user, self.tess, fn)

	def test_the_company_page_shows_owner_ids_checks_and_where_it_came_from(self):
		self.run_import()
		page = self.as_user(self.dina, C.get_company, self.lead_by("CMP-90001"))
		self.assertEqual(page["vertex_id"], "CMP-90001")
		self.assertTrue(page["owner_line"].startswith("Owned by"))
		self.assertEqual(page["owner_kind"], "met")
		# the follow-up is the journey step's question (one question per thing), so the data check comes first
		self.assertNotIn("FUP-90001", [c["vertex_id"] for c in page["checks"]])
		self.assertEqual([c["vertex_id"] for c in page["checks"]][:1], ["DQI-90002"])
		self.assertTrue(page["profile"]["provenance"]["imported"])
		self.assertEqual(page["profile"]["sla"]["sent_by"], "Legal")
		self.assertTrue(page["can"]["change_owner"])


def _unused():
	return add_days, getdate, BASIS_UNASSIGNED
