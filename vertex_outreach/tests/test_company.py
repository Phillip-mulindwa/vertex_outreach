# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Company search and the company page: search by name, email, WhatsApp and domain; who may see
which company; the timeline keeps corrected, cancelled and rejected items with why; the warnings;
linking records as the same company and unlinking them; one SLA per linked company; linking never
changes the totals; and the speed on a live-sized table of companies."""

import time
from datetime import timedelta

import frappe
from frappe.utils import add_days, getdate, now_datetime

from vertex_outreach import company_groups
from vertex_outreach.operations import company as C
from vertex_outreach.operations import daily_report as DR
from vertex_outreach.operations import metrics, quick, wins
from vertex_outreach.tests.test_daily_report import FRIDAY, MEETING, WIN, ReportTestCase
from vertex_outreach.vertex_outreach.doctype.partner_win.partner_win import review_claim

SLA, PORTAL = wins.SLA_SIGNED, wins.PORTAL_GIVEN
CONTACT = "Outreach Contact"
SEARCH_TARGET = 0.3  # seconds: what one search should take on the live data size
SEARCH_LIMIT = 1.0  # seconds: fail above this, so a slow machine doesn't fail the suite
LIVE_CONTACTS = 12000


class CompanyTestCase(ReportTestCase):
	def setUp(self):
		super().setUp()
		self.set_today(FRIDAY)
		# Afrique Conseil, on two records (one per email), met by Team 1
		self.africo = self.lead(company="Afrique Conseil", email="contact@cabinet-africo-vo.example",
			whatsapp="+221771234567")
		self.africo2 = self.lead(company="Afrique Conseil Academy", email="lamine@cabinet-africo-vo.example")
		self.booked(self.amina, "contact@cabinet-africo-vo.example", "Afrique Conseil", day="2026-11-24")
		# Oak College: met only by Team 2
		self.booked(self.chloe, "info@oak-co-vo.example", "Oak College", day="2026-11-25")
		self.oak = self.lead_of("info@oak-co-vo.example")
		metrics.clear_cache()

	def lead(self, *args, **kwargs) -> str:
		"""A Contacted lead stamps last_contacted_on with the real clock, not the test's today:
		clear it, so only the meetings and wins in each test date the company."""
		name = super().lead(*args, **kwargs)
		frappe.db.set_value(CONTACT, name, "last_contacted_on", None, update_modified=False)
		return name

	def search(self, query, user=None):
		return self.as_user(user or self.dina, C.search, query)["results"]

	def page(self, lead, user=None):
		return self.as_user(user or self.dina, C.get_company, lead)

	def link(self, main, others, confirm=0, user=None):
		return self.as_user(user or self.dina, C.link_records, main, others, confirm)

	def slas(self, team="Team 1", day=FRIDAY):
		metrics.clear_cache()
		return metrics.per_team(day, day).get(team, metrics.empty())["slas_signed"]


class TestSearch(CompanyTestCase):
	def test_finds_by_name_email_whatsapp_and_domain(self):
		for query in ("afrique", "Afrique Conseil Ltd", "contact@cabinet-africo", "lamine@cabinet-africo-vo.example",
			"771234567", "+221 77 123 45 67", "077 123 4567", "cabinet-africo-vo.example"):
			ids = [r["id"] for r in self.search(query)]
			self.assertTrue({self.africo, self.africo2} & set(ids), query)
		self.assertEqual(self.search("x"), [])  # too short

	def test_a_result_line_has_what_the_list_shows(self):
		r = next(r for r in self.search("afrique conseil") if r["id"] == self.africo)
		self.assertEqual((r["company"], r["email"], r["stage"], r["team"]), ("Afrique Conseil",
			"contact@cabinet-africo-vo.example", "Meeting held", "Team 1"))
		self.assertEqual(r["last_activity"], "2026-11-24")
		self.assertTrue(r["team_label"])

	def test_free_email_domains_are_not_a_company_domain(self):
		self.assertTrue(company_groups.is_free_domain("Gmail.com"))
		self.assertFalse(company_groups.is_free_domain("cabinet-africo-vo.example"))
		conditions, values, _exact = C.search_conditions("gmail.com")
		self.assertNotIn("domain", values)

	def test_wildcards_are_taken_literally(self):
		self.assertEqual(C.like("a_b%"), "a\\_b\\%")
		self.assertEqual(self.search("%%%"), [])

	def test_linked_records_come_back_as_one_company(self):
		self.link(self.africo, [self.africo2])
		ids = [r["id"] for r in self.search("afrique")]
		self.assertEqual(ids.count(self.africo), 1)
		self.assertNotIn(self.africo2, ids)
		self.assertEqual([r["id"] for r in self.search("lamine@cabinet-africo")], [self.africo])


class TestWhoSeesWhat(CompanyTestCase):
	def test_managers_see_every_company(self):
		self.assertIn(self.oak, [r["id"] for r in self.search("oak college")])
		self.assertEqual(self.page(self.oak)["company"], "Oak College")

	def test_a_lead_finds_and_opens_only_companies_their_team_touched(self):
		self.assertIn(self.africo, [r["id"] for r in self.search("afrique", self.tess)])
		self.assertEqual(self.search("oak college", self.tess), [])
		self.assertEqual(self.search("info@oak-co-vo.example", self.tess), [])
		self.assertTrue(self.page(self.africo, self.tess))
		with self.assertRaises(frappe.PermissionError):
			self.page(self.oak, self.tess)
		frappe.clear_messages()

	def test_team_members_are_scoped_the_same_way(self):
		self.assertEqual(self.search("oak", self.amina), [])
		with self.assertRaises(frappe.PermissionError):
			self.page(self.oak, self.amina)
		frappe.clear_messages()
		self.assertTrue(self.page(self.oak, self.chloe))
		with self.assertRaises(frappe.PermissionError):
			self.page(self.africo, self.chloe)
		frappe.clear_messages()

	def test_a_win_for_the_team_is_touching_too(self):
		lone = self.lead(company="Birch School", email="hi@birch-co-vo.example")
		self.assertEqual(self.search("birch", self.tess), [])
		self.record(self.brian, lead=lone)
		self.assertEqual([r["id"] for r in self.search("birch", self.tess)], [lone])

	def test_a_linked_record_is_seen_with_its_company(self):
		# africo2 has no meeting of its own; linked to africo (met by Team 1) it shows with it
		self.assertEqual(self.as_user(self.tess, C.visible, C.scope(self.tess), [self.africo2]), set())
		self.link(self.africo, [self.africo2])
		self.assertEqual(self.page(self.africo2, self.tess)["id"], self.africo)

	def test_people_without_an_operations_role_are_refused(self):
		user = frappe.get_doc({"doctype": "User", "email": "nobody-co@vertex-vo.example", "first_name": "Nobody",
			"send_welcome_email": 0}).insert(ignore_permissions=True).name
		for fn, arg in ((C.search, "afrique"), (C.get_company, self.africo)):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(user, fn, arg)
		frappe.clear_messages()

	def test_only_managers_link_and_unlink(self):
		with self.assertRaises(frappe.PermissionError):
			self.link(self.africo, [self.africo2], user=self.tess)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, C.unlink_record, self.africo2)
		frappe.clear_messages()
		self.assertFalse(self.page(self.africo, self.tess)["can"]["link"])


class TestTimeline(CompanyTestCase):
	def setUp(self):
		super().setUp()
		self.kite = self.lead(company="Kite School", email="hello@kite-co-vo.example")
		self.meeting = self.booked(self.amina, "hello@kite-co-vo.example", "Kite School")

	def events(self, kind=None):
		return [e for e in self.page(self.kite)["timeline"] if kind is None or e["kind"] == kind]

	def test_newest_first_one_line_per_event(self):
		self.booked(self.amina, "hello@kite-co-vo.example", "Kite School", day="2026-11-20", meeting_type="New")
		dates = [e["date"] for e in self.events("meeting")]
		self.assertEqual(dates, ["2026-11-27", "2026-11-20"])
		self.assertRegex(self.events("meeting")[1]["text"], r"\(Amina Okello\) · New · Held$")

	def test_a_meeting_taken_out_stays_greyed_with_the_reason(self):
		DR.take_out_meetings([frappe._dict(name=self.meeting, moved=True)], FRIDAY, "Only there for the SLA")
		e = self.events("meeting")[0]
		self.assertTrue(e["muted"])
		self.assertIn("Only there for the SLA", e["reason"])

	def test_rejected_and_cancelled_wins_stay_with_why(self):
		sla = self.record(self.amina, lead=self.kite)["name"]
		claim = self.record(self.brian, lead=self.kite, claim_reason="I signed it with them")["name"]
		self.as_user(self.dina, review_claim, claim, "Rejected", "Amina signed it first")
		self.as_user(self.dina, wins.cancel_win, sla, "Signed by mistake")
		by_id = {e["win"]: e for e in self.events("win")}
		self.assertEqual((by_id[claim]["status"], by_id[claim]["muted"]), ("Rejected", True))
		self.assertIn("Amina signed it first", by_id[claim]["reason"])
		self.assertEqual((by_id[sla]["status"], by_id[sla]["muted"]), ("Cancelled", True))
		self.assertIn("Signed by mistake", by_id[sla]["reason"])
		self.assertFalse(by_id[sla]["can_cancel"])

	def test_a_claim_waiting_for_review_says_so(self):
		self.record(self.amina, lead=self.kite)
		claim = self.record(self.brian, lead=self.kite, claim_reason="Mine too")["name"]
		e = next(e for e in self.events("win") if e["win"] == claim)
		self.assertEqual((e["status"], e["muted"], e["review"]), ("Waiting for review", False, True))
		self.assertIn("Mine too", e["reason"])

	def test_counted_wins_can_be_cancelled_by_managers_only(self):
		sla = self.record(self.amina, lead=self.kite)["name"]
		self.assertTrue(next(e for e in self.events("win") if e["win"] == sla)["can_cancel"])
		tess = self.page(self.kite, self.tess)["timeline"]
		self.assertFalse(next(e for e in tess if e.get("win") == sla)["can_cancel"])

	def test_report_corrections_about_the_company(self):
		frappe.get_doc({"doctype": "Report Correction", "team": "Team 1", "report_date": FRIDAY, "status": "Corrected",
			"corrected_by": self.dina, "corrected_on": now_datetime(), "reason": "Kite was a no-show",
			"changes": "Kite School: What happened changed from Held to No-show\nAdded Elm Academy"}).insert(
			ignore_permissions=True)
		frappe.get_doc({"doctype": "Report Correction", "team": "Team 1", "report_date": FRIDAY, "status": "Corrected",
			"corrected_by": self.dina, "corrected_on": now_datetime(), "reason": "Elm only",
			"changes": "Added Elm Academy"}).insert(ignore_permissions=True)
		found = self.events("correction")
		self.assertEqual(len(found), 1)
		self.assertEqual((found[0]["reason"], found[0]["detail"]), ("Kite was a no-show",
			"Kite School: What happened changed from Held to No-show"))
		self.assertIn("Dina Director", found[0]["text"])
		self.assertEqual(found[0]["correction"], {"team": "Team 1", "date": FRIDAY})

	def test_comments_on_the_company(self):
		frappe.get_doc(CONTACT, self.kite).add_comment("Comment", "Wants the portal next week")
		e = self.events("comment")[0]
		self.assertEqual(e["detail"], "Wants the portal next week")


class TestWarnings(CompanyTestCase):
	def kinds(self, lead):
		return {w["kind"] for w in self.page(lead)["warnings"]}

	def test_sla_without_portal_after_3_working_days(self):
		kite = self.lead(company="Kite School", email="hello@kite-co-vo.example")
		self.record(self.amina, lead=kite, win_date="2026-11-25")  # Wednesday
		self.set_today("2026-11-27")  # Thu, Fri: 2 working days
		self.assertNotIn("no_portal", self.kinds(kite))
		self.set_today("2026-11-30")  # Mon: 3 (the weekend doesn't count)
		self.assertIn("no_portal", self.kinds(kite))
		self.record(self.amina, PORTAL, lead=kite, win_date="2026-11-30")
		self.assertNotIn("no_portal", self.kinds(kite))

	def test_two_no_shows_in_a_row(self):
		email = "hi@elm-co-vo.example"
		self.booked(self.amina, email, "Elm Academy", day="2026-11-23", status="No-show")
		elm = self.lead_of(email)
		self.assertNotIn("no_shows", self.kinds(elm))
		self.booked(self.amina, email, "Elm Academy", day="2026-11-24", status="No-show")
		self.assertIn("no_shows", self.kinds(elm))
		self.booked(self.amina, email, "Elm Academy", day="2026-11-25")
		self.assertNotIn("no_shows", self.kinds(elm))

	def test_quiet_for_14_days_while_not_signed(self):
		self.assertNotIn("quiet", self.kinds(self.africo))
		self.set_today(add_days(getdate("2026-11-24"), 14))
		self.assertIn("quiet", self.kinds(self.africo))
		self.record(self.amina, lead=self.africo, win_date=str(add_days(getdate("2026-11-24"), 10)))
		self.assertNotIn("quiet", self.kinds(self.africo))

	def test_met_by_more_than_one_team(self):
		self.assertNotIn("teams", self.kinds(self.africo))
		self.booked(self.chloe, "contact@cabinet-africo-vo.example", "Afrique Conseil", day="2026-11-25")
		warning = next(w for w in self.page(self.africo)["warnings"] if w["kind"] == "teams")
		self.assertEqual(set(warning["teams"]), {"Team 1", "Team 2"})

	def test_possible_duplicates(self):
		page = self.page(self.africo)
		self.assertIn("likely", self.kinds(self.africo))
		likely = {x["id"]: x for x in page["likely"]}
		self.assertIn("Same email domain", likely[self.africo2]["reasons"])
		self.link(self.africo, [self.africo2])
		self.assertNotIn(self.africo2, {x["id"] for x in self.page(self.africo)["likely"]})

	def test_same_name_and_same_whatsapp_are_possible_duplicates_free_domains_are_not(self):
		a = self.lead(company="Kaj Bangla Employment", email="kaj.one@gmail.com")
		b = self.lead(company="Kaj Bangla Employment Ltd", email="kaj.two@gmail.com")
		c = self.lead(company="Other Co", email="third@gmail.com", whatsapp="+8801711223344")
		d = self.lead(company="Different Name", email="fourth@yahoo.com", whatsapp="+447711223344")  # same last 9
		self.assertEqual({x["id"]: x["reasons"] for x in company_groups.likely_duplicates(a)}, {b: ["name"]})
		self.assertEqual(company_groups.likely_duplicates(d), [{"id": c, "reasons": ["whatsapp"]}])
		frappe.db.set_value(CONTACT, d, "whatsapp", "+447711999999")
		self.assertEqual(company_groups.likely_duplicates(d), [])


class TestLinking(CompanyTestCase):
	def test_link_shows_history_together_and_unlink_undoes_it(self):
		self.booked(self.brian, "lamine@cabinet-africo-vo.example", "Afrique Conseil Academy", day="2026-11-26")
		r = self.link(self.africo, [self.africo2])
		self.assertEqual((r["linked"], r["id"]), ([self.africo2], self.africo))
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo2, "company_group"), self.africo)
		page = self.page(self.africo2)
		self.assertEqual(page["id"], self.africo)
		self.assertEqual(sorted(page["emails"]), ["contact@cabinet-africo-vo.example", "lamine@cabinet-africo-vo.example"])
		self.assertEqual([e["date"] for e in page["timeline"] if e["kind"] == "meeting"], ["2026-11-26", "2026-11-24"])
		self.assertTrue(any("Linked as the same company" in e["text"] for e in page["timeline"] if e["kind"] == "note"))

		self.as_user(self.dina, C.unlink_record, self.africo2)
		self.assertFalse(frappe.db.get_value(CONTACT, self.africo2, "company_group"))
		self.assertEqual(self.page(self.africo2)["id"], self.africo2)
		self.assertEqual([e["date"] for e in self.page(self.africo)["timeline"] if e["kind"] == "meeting"], ["2026-11-24"])

	def test_unlinking_the_main_record_keeps_the_others_together(self):
		third = self.lead(company="Afrique Conseil", email="info@cabinet-africo-vo.example")
		self.link(self.africo, [self.africo2, third])
		self.as_user(self.dina, C.unlink_record, self.africo)
		self.assertFalse(frappe.db.get_value(CONTACT, self.africo, "company_group"))
		self.assertEqual(company_groups.members(third), [self.africo2, third])

	def test_linking_a_linked_record_brings_its_company(self):
		third = self.lead(company="Afrique Conseil", email="info@cabinet-africo-vo.example")
		self.link(self.africo2, [third])
		self.link(self.africo, [third])
		self.assertEqual(set(company_groups.members(self.africo)), {self.africo, self.africo2, third})
		self.assertEqual(company_groups.main_of(third), self.africo)

	def test_one_sla_per_linked_company(self):
		self.link(self.africo, [self.africo2])
		first = self.record(self.amina, lead=self.africo)
		self.assertEqual(first["status"], wins.COUNTED)
		again = self.record(self.brian, lead=self.africo2)
		self.assertIn("already", again)  # "Already credited", on the other record
		claimed = self.record(self.brian, lead=self.africo2, claim_reason="Signed with Lamine")
		self.assertEqual(claimed["status"], wins.UNDER_REVIEW)
		self.assertEqual(frappe.db.get_value(WIN, claimed["name"], "duplicate_of"), first["name"])
		self.assertEqual(self.slas(), 1)
		# and the companies list and the report see it as counted
		credits = quick.credits_for([self.africo2])
		self.assertEqual(credits[(self.africo2, SLA)].credited_to, self.amina)

	def test_portal_after_an_sla_on_another_linked_record(self):
		self.link(self.africo, [self.africo2])
		self.record(self.amina, lead=self.africo)
		portal = self.record(self.amina, PORTAL, lead=self.africo2)
		self.assertEqual(portal["status"], wins.COUNTED)

	def test_daily_report_wins_are_deduplicated_across_linked_records(self):
		self.link(self.africo, [self.africo2])
		self.record(self.amina, lead=self.africo)
		row = self.win_row(self.africo2, sla=True)
		self.assertTrue(row.get("sla_state"))  # already counted for the company
		self.send([], win_rows=[row])
		self.assertEqual(self.slas(), 1)


class TestTotalsUnchanged(CompanyTestCase):
	def setUp(self):
		super().setUp()
		self.one = self.record(self.amina, lead=self.africo)["name"]
		self.two = self.record(self.brian, lead=self.africo2)["name"]
		self.before = self.slas()

	def test_two_counted_slas_are_reported_before_linking(self):
		self.assertEqual(self.before, 2)
		r = self.link(self.africo, [self.africo2])
		self.assertTrue(r["needs_confirm"])
		self.assertEqual({w["id"] for w in r["conflicts"][0]["wins"]}, {self.one, self.two})
		self.assertFalse(frappe.db.get_value(CONTACT, self.africo2, "company_group"))  # nothing linked yet

	def test_once_confirmed_both_stay_counted_and_the_page_says_so(self):
		r = self.link(self.africo, [self.africo2], confirm=1)
		self.assertEqual(r["linked"], [self.africo2])
		self.assertEqual(self.slas(), self.before)
		warning = next(w for w in self.page(self.africo)["warnings"] if w["kind"] == "counted_twice")
		self.assertEqual(set(warning["wins"]), {self.one, self.two})
		# saving one of them again (a note) doesn't turn it into a duplicate
		doc = frappe.get_doc(WIN, self.two)
		doc.note = "Copy of the SLA attached"
		doc.save(ignore_permissions=True)
		self.assertFalse(frappe.db.get_value(WIN, self.two, "duplicate_of"))
		self.assertEqual(self.slas(), self.before)
		self.as_user(self.dina, C.unlink_record, self.africo2)
		self.assertEqual(self.slas(), self.before)

	def test_linking_without_a_duplicate_win_changes_no_total(self):
		kite = self.lead(company="Kite School", email="hello@kite-co-vo.example")
		kite2 = self.lead(company="Kite School", email="office@kite-co-vo.example")
		self.booked(self.amina, "hello@kite-co-vo.example", "Kite School")
		self.booked(self.brian, "office@kite-co-vo.example", "Kite School")
		self.record(self.amina, lead=kite)
		metrics.clear_cache()
		before = metrics.per_team(FRIDAY, FRIDAY)["Team 1"]
		r = self.link(kite, [kite2])
		self.assertFalse(r.get("needs_confirm"))
		metrics.clear_cache()
		self.assertEqual(metrics.per_team(FRIDAY, FRIDAY)["Team 1"], before)


class TestSpeed(CompanyTestCase):
	def seed(self, n=LIVE_CONTACTS):
		stamp = now_datetime()
		existing = frappe.db.count(CONTACT)
		rows = [
			(f"SPEED-CO-{i}", stamp, stamp, "Administrator", "Administrator", f"Speed Company {i} Recruitment",
				f"speed company {i}", f"info{i}@speed{i % 3000}-co-vo.example", f"speed{i % 3000}-co-vo.example",
				f"+2547{i:08d}", "Contacted", "Prospect")
			for i in range(max(n - existing, 0))
		]
		frappe.db.bulk_insert(CONTACT, ["name", "creation", "modified", "owner", "modified_by", "organization",
			"organization_key", "email", "domain", "whatsapp", "status", "partner_stage"], rows, chunk_size=2000)
		meetings = [
			(f"SPEED-CM-{i}", stamp, stamp, "Administrator", "Administrator", FRIDAY, f"SPEED-CO-{i}", self.amina, "Team 1",
				"Done", "New", 0)
			for i in range(0, len(rows), 7)
		]
		frappe.db.bulk_insert(MEETING, ["name", "creation", "modified", "owner", "modified_by", "meeting_date", "lead",
			"staff", "team", "status", "meeting_type", "removed_from_source"], meetings, chunk_size=2000)

	def timed(self, fn, *args, user=None):
		"""The second of two calls as the same user, like a person typing: switching user between
		them (as_user) throws away the per-request caches and times Frappe's loading, not ours."""
		frappe.set_user(user or self.dina)
		try:
			fn(*args)  # warm
			start = time.perf_counter()
			result = fn(*args)
			return time.perf_counter() - start, result
		finally:
			frappe.set_user("Administrator")

	def test_search_and_the_page_are_fast_on_live_data(self):
		self.seed()
		self.assertGreaterEqual(frappe.db.count(CONTACT), LIVE_CONTACTS)
		for query, user in (("speed company 1234", None), ("info77@speed77", None), ("254700001234", None),
			("speed company", None), ("speed company 14", self.tess), ("afrique", self.tess)):
			took, result = self.timed(C.search, query, user=user)
			print(f"search {query!r} as {(user or 'manager').split('@')[0]}: {took * 1000:.0f} ms, "
				f"{len(result['results'])} results (target {SEARCH_TARGET * 1000:.0f} ms)")
			self.assertLess(took, SEARCH_LIMIT, query)
			self.assertTrue(result["results"], query)
		took, _page = self.timed(C.get_company, "SPEED-CO-14")
		print(f"company page: {took * 1000:.0f} ms")
		self.assertLess(took, SEARCH_LIMIT * 2)
