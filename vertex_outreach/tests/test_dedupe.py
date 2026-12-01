# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""One counted win per company and win type, also when the same win is sent twice at once (a
double click, two tabs): the locked check, the unique dedupe_key index, the patch that fixes
double submissions already counted, and the busy buttons on every entry path."""

import threading
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from vertex_outreach.contacts import CONTACT, CONTACTED
from vertex_outreach.operations import distribute, wins
from vertex_outreach.operations.distribute import PENDING_REVIEW, REJECTED
from vertex_outreach.patches.v1_11 import dedupe_partner_wins
from vertex_outreach.tests.test_goals import SLA, GoalsTestCase

APP = Path(__file__).resolve().parents[1]


def counted_wins(lead, win_type=SLA) -> list[str]:
	return frappe.get_all(
		"Partner Win",
		filters={"partner": lead, "win_type": win_type, "duplicate_of": ["is", "not set"], "removed_from_source": 0,
			"review_status": ["not in", [REJECTED, "Superseded"]]},
		pluck="name",
		order_by="creation, name",
	)


def unguarded(doc):
	"""claim_dedupe_key without the check: how a win was saved before the fix."""
	doc.dedupe_key = None


class TestDedupe(GoalsTestCase):
	def test_counted_win_carries_the_key_and_a_duplicate_none(self):
		lead = self.lead()
		first = self.record(self.amina, lead=lead)
		self.assertEqual(frappe.db.get_value("Partner Win", first["name"], "dedupe_key"), f"{lead}|{SLA}")
		claim = self.record(self.chloe, lead=lead, claim_reason="We signed it")
		self.assertEqual(claim["status"], wins.UNDER_REVIEW)
		self.assertIsNone(frappe.db.get_value("Partner Win", claim["name"], "dedupe_key"))

	def test_a_stale_read_still_gives_one_counted_win(self):
		"""The second request read before the first was saved: the locked check catches it."""
		lead = self.lead()
		self.record(self.amina, lead=lead)
		real = wins.credited_win

		def stale(*args, **kwargs):
			return real(*args, **kwargs) if kwargs.get("for_update") else None

		with patch("vertex_outreach.operations.wins.credited_win", side_effect=stale):
			again = self.record(self.amina, lead=lead)
		self.assertTrue(again["already"]["mine"], again)
		self.assertEqual(len(counted_wins(lead)), 1)

	def test_the_unique_index_stops_what_slips_past_the_check(self):
		lead = self.lead()
		self.record(self.amina, lead=lead)
		doc = frappe.get_doc({"doctype": "Partner Win", "source": wins.MANUAL, "partner": lead, "company": "Sunrise",
			"win_type": SLA, "win_date": "2026-11-27", "credited_to": self.amina})
		with patch("vertex_outreach.operations.wins.credited_win", return_value=None), patch(
			"vertex_outreach.operations.distribute.lock_partner"
		):
			with self.assertRaises(wins.AlreadyCreditedError) as caught:
				doc.insert()
		self.assertIn("Already recorded", str(caught.exception))
		frappe.clear_messages()
		self.assertEqual(len(counted_wins(lead)), 1)

	def test_a_report_sent_twice_makes_the_second_a_duplicate(self):
		"""A daily report or import win (no person to answer) becomes a duplicate, never a second
		counted win."""
		lead = self.lead()
		self.record(self.amina, lead=lead)
		row = frappe._dict(row_key="race-test", date=frappe.utils.getdate("2026-11-27"), staff=self.chloe, warnings=[])
		with patch("vertex_outreach.operations.distribute.credited_win", return_value=None):
			name = distribute.upsert_win(row, lead, "Sunrise", SLA, True)
		doc = frappe.get_doc("Partner Win", name)
		self.assertEqual(doc.review_status, PENDING_REVIEW)
		self.assertTrue(doc.duplicate_of)
		self.assertIsNone(doc.dedupe_key)
		self.assertEqual(len(counted_wins(lead)), 1)

	def test_taken_out_of_a_report_frees_the_company(self):
		lead = self.lead()
		row = frappe._dict(row_key="out-test", date=frappe.utils.getdate("2026-11-27"), staff=self.amina, warnings=[])
		name = distribute.upsert_win(row, lead, "Sunrise", SLA, True)
		distribute.upsert_win(row, lead, "Sunrise", SLA, False)
		self.assertIsNone(frappe.db.get_value("Partner Win", name, "dedupe_key"))
		self.assertEqual(self.record(self.chloe, lead=lead)["status"], wins.COUNTED)

	def test_an_approved_claim_takes_over_the_key(self):
		from vertex_outreach.vertex_outreach.doctype.partner_win.partner_win import review_claim

		lead = self.lead()
		first = self.record(self.amina, lead=lead)["name"]
		claim = self.record(self.chloe, lead=lead, claim_reason="Ours")["name"]
		review_claim(claim, "Approved", "Chloe signed it")
		self.assertIsNone(frappe.db.get_value("Partner Win", first, "dedupe_key"))
		self.assertEqual(frappe.db.get_value("Partner Win", claim, "dedupe_key"), f"{lead}|{SLA}")

	def test_patch_rejects_double_submissions_and_keeps_them(self):
		lead = self.lead()
		names = []
		with patch("vertex_outreach.operations.wins.claim_dedupe_key", side_effect=unguarded), patch(
			"vertex_outreach.operations.wins.credited_win", return_value=None
		), patch("vertex_outreach.operations.wins.validate_manual"):
			for _i in range(3):
				names.append(frappe.get_doc({"doctype": "Partner Win", "source": wins.QUICK, "partner": lead,
					"company": "Sunrise", "win_type": SLA, "win_date": "2026-11-27", "credited_to": self.amina})
					.insert().name)
		for name in names:  # created in the same second, like PW-00003 and PW-00004
			frappe.db.set_value("Partner Win", name, "creation", "2026-11-27 10:00:00", update_modified=False)
		self.assertEqual(len(counted_wins(lead)), 3)

		self.assertEqual(dedupe_partner_wins.fix_double_submissions(), 2)
		dedupe_partner_wins.backfill_keys()
		self.assertEqual(counted_wins(lead), [names[0]])
		self.assertEqual(frappe.db.get_value("Partner Win", names[0], "dedupe_key"), f"{lead}|{SLA}")
		for name in names[1:]:
			doc = frappe.get_doc("Partner Win", name)  # never deleted
			self.assertEqual((doc.duplicate_of, doc.review_status, doc.decision_reason),
				(names[0], REJECTED, "Automatic: double submission"))
			self.assertIsNone(doc.dedupe_key)
			self.assertTrue(frappe.db.exists("Version", {"ref_doctype": "Partner Win", "docname": name}))
		# run again: nothing more to fix
		self.assertEqual(dedupe_partner_wins.fix_double_submissions(), 0)

	def test_every_entry_path_uses_the_busy_button(self):
		ui = (APP / "public" / "js" / "vertex_ui.js").read_text()
		self.assertIn("ui.busy = function", ui)
		my_work = (APP / "vertex_outreach" / "page" / "my_work" / "my_work.js").read_text()
		for method in ("mark", "ask_operations", "bulk_save", "bulk_send", "add_company"):
			self.assertRegex(my_work, rf'ui\.busy\([^\n]*call\("{method}"', method)
		self.assertRegex((APP / "public" / "js" / "daily_report.js").read_text(), r'ui\.busy\(button, \(\) =>\s+call\("send_report"')
		self.assertRegex((APP / "public" / "js" / "wins.js").read_text(), r"busy\(d\.get_primary_btn\(\)")


class TestConcurrentDoubleSubmit(FrappeTestCase):
	"""Two requests on two database connections, both past the first check before either saves."""

	def setUp(self):
		self.site, self.sites_path = frappe.local.site, frappe.local.sites_path
		self.lead = self.in_thread(self.make_lead)
		self.addCleanup(self.in_thread, self.clean_up)

	def in_thread(self, fn, *args):
		out = {}

		def run():
			frappe.init(site=self.site, sites_path=self.sites_path)
			frappe.connect()
			try:
				frappe.set_user("Administrator")
				out["value"] = fn(*args)
				frappe.db.commit()
			finally:
				frappe.destroy()

		thread = threading.Thread(target=run)
		thread.start()
		thread.join(60)
		return out.get("value")

	def make_lead(self):
		return frappe.get_doc({"doctype": CONTACT, "status": CONTACTED, "organization": "Race Academy",
			"email": f"race-{frappe.generate_hash(length=8)}@race-vo.example"}).insert(ignore_permissions=True).name

	def clean_up(self):
		names = frappe.get_all("Partner Win", filters={"partner": self.lead}, pluck="name")
		for name in names:
			frappe.db.delete("Version", {"ref_doctype": "Partner Win", "docname": name})
		frappe.db.delete("Partner Win", {"partner": self.lead})
		frappe.db.delete(CONTACT, {"name": self.lead})

	def test_two_identical_requests_count_once(self):
		both_checked = threading.Barrier(2, timeout=30)
		first_read = threading.local()
		real = wins.credited_win
		results = [None, None]

		def credited(*args, **kwargs):
			found = real(*args, **kwargs)
			if not kwargs.get("for_update") and not getattr(first_read, "done", False):
				first_read.done = True
				both_checked.wait()  # neither has saved yet: both saw no counted win
			return found

		def submit(i):
			results[i] = wins.save_win(SLA, {"lead": self.lead, "win_date": str(frappe.utils.today())},
				source=wins.QUICK)

		threads = []
		with patch("vertex_outreach.operations.wins.credited_win", side_effect=credited), patch(
			"vertex_outreach.operations.wins.check_date"
		):
			for i in (0, 1):
				threads.append(threading.Thread(target=self.in_thread, args=(submit, i)))
				threads[-1].start()
			for thread in threads:
				thread.join(90)

		statuses = sorted("counted" if r and r.get("status") == wins.COUNTED else "already" if r and r.get("already")
			else repr(r) for r in results)
		self.assertEqual(statuses, ["already", "counted"], results)
		self.assertEqual(len(self.in_thread(counted_wins, self.lead)), 1)
		self.assertEqual(self.in_thread(lambda: frappe.db.count("Partner Win", {"partner": self.lead})), 1)
