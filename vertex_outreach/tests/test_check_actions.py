# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Needs checking as clear actions: plain titles, buttons that do the work and log it, closing by
itself on new evidence, Operations-only items never on a team lead's My Work, and the grouping and
severity rules. Made-up companies only."""

from pathlib import Path

import frappe
from frappe.utils import add_days, getdate

from vertex_outreach.central import actions
from vertex_outreach.operations import company, quick
from vertex_outreach.tests.test_portfolio import PortfolioTestCase

CHECK = "Needs Checking"
EVENT = "Company Event"
APP = Path(__file__).resolve().parents[1]
from vertex_outreach.tests.test_portfolio import DAY as TODAY  # the tests' UK today


class ActionsTestCase(PortfolioTestCase):
	def item(self, lead, category="No follow-up after meeting", kind="Data problem", problem="Meeting held; nothing since",
		team="Team 1", owner_type="Team", **values) -> str:
		doc = frappe.get_doc({"doctype": CHECK, "vertex_id": f"T-{frappe.generate_hash(length=8)}", "lead": lead,
			"company": frappe.db.get_value("Outreach Contact", lead, "organization"), "kind": kind, "category": category,
			"severity": "High", "owner_type": owner_type, "owner_team": team if owner_type == "Team" else None,
			"status": "Open", "problem": problem, **values}).insert(ignore_permissions=True)
		frappe.db.set_value(CHECK, doc.name, "creation", f"{TODAY} 08:00:00", update_modified=False)
		return doc.name

	def status(self, name) -> str:
		return frappe.db.get_value(CHECK, name, "status")

	def events(self, lead, event_type) -> list:
		return frappe.get_all(EVENT, filters={"lead": lead, "event_type": event_type},
			fields=["description", "reason", "entered_by", "event_date"])

	def my_items(self, user=None) -> dict:
		home = self.as_user(user or self.tess, quick.get_home)
		return {i["name"]: i for g in home["work"]["check_groups"] for i in g["items"]}


class TestActions(ActionsTestCase):
	def test_followed_up_today_logs_a_contact_sets_the_next_follow_up_and_closes(self):
		lead = self.company("Follow School")
		self.meeting(lead, day=add_days(TODAY, -10))
		name = self.item(lead)
		item = self.my_items()[name]
		self.assertEqual(item["title"], f"Follow up with Follow School: met {add_days(TODAY, -10).strftime('%d/%m/%Y')}, "
			"nothing since (10 days)")
		self.assertEqual(item["actions"], ["followed_up", "book_meeting", "not_interested", "already_done"])
		self.as_user(self.tess, actions.followed_up, name)
		self.assertEqual(self.status(name), "Resolved")
		contact = self.events(lead, "Contact recorded")
		self.assertEqual((len(contact), contact[0].entered_by), (1, self.tess))
		done = frappe.db.get_value(CHECK, name, ["resolved_by", "action_taken", "resolution_reason"], as_dict=True)
		self.assertEqual((done.resolved_by, done.action_taken), (self.tess, "Followed up today"))
		self.assertGreater(getdate(frappe.db.get_value("Outreach Contact", lead, "next_follow_up")), TODAY)
		self.assertEqual(len(self.events(lead, "Check done")), 1)

	def test_not_interested_needs_a_reason_and_declines_the_company(self):
		lead = self.company("No Thanks", company_status="Met")
		name = self.item(lead)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(self.tess, actions.not_interested, name, "")
		self.as_user(self.tess, actions.not_interested, name, "Using another agency")
		self.assertEqual(frappe.db.get_value("Outreach Contact", lead, "company_status"), "Declined")
		changed = self.events(lead, "Status changed")
		self.assertEqual((changed[0].description, changed[0].reason), ("Met → Declined", "Using another agency"))
		self.assertEqual(self.status(name), "Resolved")

	def test_already_done_records_what_happened_on_its_date(self):
		lead = self.company("Done Before")
		name = self.item(lead)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(self.tess, actions.already_done, name, "Other", str(TODAY), "")
		with self.assertRaises(frappe.ValidationError):
			self.as_user(self.tess, actions.already_done, name, "SLA sent", str(add_days(TODAY, 1)))
		self.as_user(self.tess, actions.already_done, name, "SLA sent", str(add_days(TODAY, -2)))
		sent = self.events(lead, "SLA sent")
		self.assertEqual((len(sent), getdate(sent[0].event_date)), (1, add_days(TODAY, -2)))
		self.assertEqual(getdate(frappe.db.get_value("Outreach Contact", lead, "sla_last_sent")), add_days(TODAY, -2))
		self.assertEqual(self.status(name), "Resolved")
		self.assertIn("SLA sent", frappe.db.get_value(CHECK, name, "resolution_reason"))

	def test_add_email_or_phone_inline_closes_once_both_are_there(self):
		lead = self.company("No Phone")
		name = self.item(lead, category="Incomplete contact details", problem="No WhatsApp number")
		item = self.my_items()[name]
		self.assertEqual((item["type"], item["actions"], item["missing"]), ("contact_missing", ["add_contact"], ["whatsapp"]))
		self.assertEqual(item["title"], "Add a WhatsApp number for No Phone")
		with self.assertRaises(frappe.ValidationError):
			self.as_user(self.tess, actions.add_contact, name, whatsapp="12")
		self.as_user(self.tess, actions.add_contact, name, whatsapp="+256 772 123456")
		self.assertEqual(frappe.db.get_value("Outreach Contact", lead, "whatsapp"), "+256772123456")
		self.assertEqual(self.status(name), "Resolved")
		self.assertEqual(self.events(lead, "Contact details added")[0].description, "+256772123456")

	def test_portal_created_records_the_portal_win_and_requested_goes_to_operations(self):
		lead = self.company("Portal School", sla_status="Signed")
		self.win(lead, day=add_days(TODAY, -9))
		name = self.item(lead, category="Follow-up", kind="Follow-up", problem="Set up partner portal access")
		item = self.my_items()[name]
		self.assertEqual((item["type"], item["severity"]), ("portal_pending", "High"))  # signed over 7 days ago
		self.assertEqual(item["actions"], ["portal_created", "portal_requested"])
		self.as_user(self.tess, actions.portal_created, name)
		self.assertEqual(frappe.db.count("Partner Win", {"partner": lead, "win_type": "Portal access given"}), 1)
		self.assertEqual(self.status(name), "Resolved")
		other = self.company("Ask Ops", sla_status="Signed")
		self.win(other, day=add_days(TODAY, -2))
		asked = self.item(other, category="Follow-up", kind="Follow-up", problem="Set up partner portal access")
		self.assertEqual(self.my_items()[asked]["severity"], "Medium")
		self.as_user(self.tess, actions.portal_requested, asked)
		self.assertEqual(self.status(asked), "Resolved")
		self.assertEqual(len(self.events(other, "Portal requested from Operations")), 1)
		ops = {i["company"]: i for g in self.as_user(self.dina, actions.get_operations_items)["groups"] for i in g["items"]}
		self.assertIn("Ask Ops", ops)
		self.assertNotIn("Ask Ops", {i["company"] for i in self.my_items().values()})

	def test_other_items_need_a_note_and_another_team_cannot_act(self):
		lead = self.company("Group Chat")
		name = self.item(lead, category="Follow-up", kind="Follow-up", problem="Create the WhatsApp group asked for")
		self.assertEqual(self.my_items()[name]["title"], "Create the WhatsApp group for Group Chat")
		with self.assertRaises(frappe.ValidationError):
			self.as_user(self.tess, actions.done, name, "")
		theirs = self.item(self.company("Theirs", team="Team 2"), team="Team 2")
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, actions.followed_up, theirs)
		self.as_user(self.tess, actions.done, name, "Group created")
		self.assertEqual(frappe.db.get_value(CHECK, name, "resolution_reason"), "Group created")


class TestClosingByItself(ActionsTestCase):
	def test_a_meeting_contact_sla_or_report_row_after_the_item_closes_it(self):
		met = self.company("Meets Again")
		a = self.item(met)
		self.meeting_insert(met, "Upcoming")
		self.assertEqual(self.status(a), "Resolved")
		self.assertEqual(frappe.db.get_value(CHECK, a, "action_taken"), "Closed by itself")
		self.assertEqual(len(self.events(met, "Check closed by itself")), 1)
		spoke = self.company("Spoke To")
		b = self.item(spoke)
		self.as_user(self.tess, company_record_contact, spoke)
		self.assertEqual(self.status(b), "Resolved")
		signed = self.company("Signs Up")
		c = self.item(signed, category="Follow-up", kind="Follow-up", problem="Chase the unsigned SLA (sent 01/11/2026)")
		self.win_insert(signed)
		self.assertEqual(self.status(c), "Resolved")

	def test_older_evidence_and_unrelated_types_leave_it_open(self):
		lead = self.company("Still Open")
		item = self.item(lead)
		self.meeting_insert(lead, "Done", day=add_days(TODAY, -30))  # before the item
		self.assertEqual(self.status(item), "Open")
		portal = self.company("Portal Wait", sla_status="Signed")
		self.win(portal, day=add_days(TODAY, -2))
		p = self.item(portal, category="Follow-up", kind="Follow-up", problem="Set up partner portal access")
		self.meeting_insert(portal, "Done")
		self.assertEqual(self.status(p), "Open")  # only a portal closes it
		self.win_insert(portal, "Portal access given")
		self.assertEqual(self.status(p), "Resolved")
		dup = self.item(lead, category="Possible duplicate or alias", problem="May be the same as another record")
		self.meeting_insert(lead, "Done")
		self.assertEqual(self.status(dup), "Open")  # Operations' data checks never close by themselves

	def meeting_insert(self, lead, status, day=None):
		doc = frappe.get_doc({"doctype": "Meeting Log", "meeting_date": day or TODAY,
			"time_slot": self.slot(), "lead": lead, "company": frappe.db.get_value("Outreach Contact", lead, "organization"),
			"email": frappe.db.get_value("Outreach Contact", lead, "email"), "staff": self.amina, "team": "Team 1",
			"status": status})
		doc.insert(ignore_permissions=True)
		return doc.name

	def win_insert(self, lead, win_type="SLA signed"):
		frappe.get_doc({"doctype": "Partner Win", "partner": lead, "win_type": win_type, "win_date": TODAY,
			"credited_to": self.amina, "team": "Team 1", "source": "Manual"}).insert(ignore_permissions=True)

	def slot(self):
		from vertex_outreach.meetings import time_slots

		return time_slots()[0]


def company_record_contact(lead):
	from vertex_outreach.central.lists import record_contact

	return record_contact(lead, "Called them back")


class TestRoutingGroupingSeverity(ActionsTestCase):
	def test_team_leads_never_see_operations_only_items(self):
		lead = self.company("Mixed School")
		team_item = self.item(lead)
		ops_items = [self.item(lead, category=c, problem=p) for c, p in (
			("Possible duplicate or alias", "Looks like another record"), ("Ownership conflict", "Two teams claim it"),
			("Policy", "Excluded country"), ("Conflicting information", "Two different countries"))]
		ops_items.append(self.item(lead, kind="Ownership", category="Ownership", problem="Another team's tab"))
		mine = self.my_items()
		self.assertIn(team_item, mine)
		for name in ops_items:
			self.assertNotIn(name, mine)
		ops = {i["name"] for g in self.as_user(self.dina, actions.get_operations_items)["groups"] for i in g["items"]}
		self.assertTrue(set(ops_items) <= ops)
		self.assertNotIn(team_item, ops)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.tess, actions.get_operations_items)
		# the company page: the same items and buttons; a manager also sees Operations' items
		lead_page = {i["name"] for i in self.as_user(self.tess, company.get_company, lead)["check_items"]}
		self.assertEqual(lead_page, {team_item})
		manager_page = {i["name"] for i in self.as_user(self.dina, company.get_company, lead)["check_items"]}
		self.assertEqual(manager_page, {team_item, *ops_items})

	def test_groups_with_counts_top_five_oldest_first_and_severity_rules(self):
		names = []
		for n in range(7):
			lead = self.company(f"Group {n}")
			self.meeting(lead, day=add_days(TODAY, -(5 + n)))
			names.append(self.item(lead))
			frappe.db.set_value(CHECK, names[-1], "creation", f"{add_days(TODAY, -n)} 08:00:00", update_modified=False)
		quiet = self.company("Quiet Long")
		self.meeting(quiet, day=add_days(TODAY, -30))
		high = self.item(quiet)
		groups = self.as_user(self.tess, quick.get_home)["work"]["check_groups"]
		follow = next(g for g in groups if g["type"] == "follow_up")
		self.assertEqual((follow["count"], follow["top"], follow["heading"]), (8, 5, "Follow-ups overdue (8)"))
		self.assertEqual(follow["items"][0]["name"], high)  # High first: no contact 30 days after the meeting
		self.assertEqual(follow["items"][0]["severity"], "High")
		self.assertEqual([i["name"] for i in follow["items"][1:]], list(reversed(names)))  # then oldest first
		self.assertTrue(all(i["severity"] == "Medium" for i in follow["items"][1:]))
		low = self.item(self.company("Data Thing"), category="Incomplete contact details", problem="No email")
		frappe.db.set_value("Outreach Contact", frappe.db.get_value(CHECK, low, "lead"), "email", None)
		self.assertEqual(self.my_items()[low]["severity"], "Low")

	def test_my_work_and_the_company_page_use_the_shared_buttons(self):
		js = (APP / "public" / "js" / "checks.js").read_text()
		for label in ("Followed up today", "Book next meeting", "Not interested", "Already done…", "Add email/phone",
			"Portal created", "Portal requested from Operations", "Done…", "See all {0}"):
			self.assertIn(label, js)
		self.assertIn('import "./checks";', (APP / "public" / "js" / "vertex_outreach.bundle.js").read_text())
		for page in ("my_work", "vertex_company"):
			text = (APP / "vertex_outreach" / "page" / page / f"{page}.js").read_text()
			self.assertIn("vertex_outreach.checks_html(", text, page)
			self.assertIn("vertex_outreach.bind_checks(", text, page)
			self.assertNotIn("data-notproblem", text, page)
