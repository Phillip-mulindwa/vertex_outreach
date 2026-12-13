# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Real fix buttons per category (live, 13 Dec, in place of "Resolve"): each fix changes the record the item
is about, writes a Company Event, closes the item and can be undone; "Resolve with a note" only under More."""

import frappe

from vertex_outreach.central import actions as X
from vertex_outreach.tests.test_check_actions import CHECK, CONTACT, ChecksTestCase


class TestFixButtons(ChecksTestCase):
	def acts(self, name, user=None, more=False):
		item = next(i for i in self.as_user(user or self.dina, X.describe, X.open_rows(leads=[self.africo]),
			user or self.dina) if i["name"] == name)
		return [b["action"] for b in item["buttons"] if bool(b["more"]) == more], item

	def event(self, kind):
		return frappe.db.exists("Company Event", {"lead": self.africo, "event_type": kind})

	def meeting(self):
		return frappe.get_all("Meeting Log", filters={"lead": self.africo}, pluck="name")[0]

	def test_meeting_sequence_change_to_new_and_undo(self):
		m = self.meeting()
		frappe.db.set_value("Meeting Log", m, "meeting_type", "Second")
		vid = frappe.db.get_value("Meeting Log", m, "vertex_id") or m
		name = self.item(kind="Data problem", category="Meeting sequence",
			problem="Labelled Second meeting, but no earlier held meeting is recorded", evidence=f"{vid} on 2026-11-24")
		buttons, item = self.acts(name, self.tess)
		self.assertEqual(buttons, ["to_new_meeting", "add_earlier_meeting", "its_right"])
		self.assertEqual(self.acts(name, self.tess, more=True)[0], ["resolve", "not_a_problem"])
		self.answer(self.tess, name, "to_new_meeting")
		self.assertEqual(frappe.db.get_value("Meeting Log", m, "meeting_type"), "New")
		self.assertEqual(self.status(name), "Resolved")
		self.assertTrue(self.event("Meeting corrected"))
		self.as_user(self.tess, X.undo_needs_checking, name)
		self.assertEqual(frappe.db.get_value("Meeting Log", m, "meeting_type"), "Second")
		self.assertEqual(self.status(name), "Open")

	def test_add_the_earlier_meeting_closes_the_sequence_item(self):
		m = self.meeting()
		name = self.item(kind="Data problem", category="Meeting sequence", problem="Second with no earlier",
			evidence=f"{m} on 2026-11-24")
		self.assertRaises(frappe.ValidationError, self.answer, self.tess, name, "add_earlier_meeting")  # a form
		self.booked(self.amina, "contact@cabinet-africo-vo.example", "Afrique Conseil", day="2026-11-20",
			meeting_type="New")
		self.assertEqual(self.status(name), "Resolved")

	def test_contact_details_fix_sets_the_number(self):
		name = self.item(kind="Data problem", category="Incomplete or conflicting contact details",
			problem="2 different phone numbers recorded", evidence="+221 77 123 4567; +221 78 999 0000")
		self.assertEqual(self.acts(name, self.tess)[0], ["fix_contact", "its_right"])
		self.answer(self.tess, name, "fix_contact", value="+221 78 999 0000")
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "whatsapp"), "+221789990000")
		self.assertEqual(self.status(name), "Resolved")
		self.assertTrue(self.event("Contact details corrected"))

	def test_duplicates_side_by_side_merge_or_different(self):
		other = frappe.db.get_value(CONTACT, self.africo2, "vertex_id") or self.africo2
		name = self.item(kind="Data problem", category="Possible duplicate (similar name)",
			problem=f"Similar name to {other} (Afrique Conseil Academy); not merged", evidence="name similarity 0.8")
		buttons, item = self.acts(name)
		self.assertEqual(buttons, ["merge", "different_companies"])
		self.assertEqual([p["name"] for p in item["pair"]], [self.africo, self.africo2])
		self.assertEqual(self.acts(name, self.tess)[0], [], "Operations merges")
		self.answer(self.dina, name, "merge", value=self.africo2)
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo2, "company_group"), self.africo)
		self.assertEqual(self.status(name), "Resolved")
		self.assertTrue(self.event("Merged"))
		self.as_user(self.dina, X.undo_needs_checking, name)
		self.assertFalse(frappe.db.get_value(CONTACT, self.africo2, "company_group"))
		self.answer(self.dina, name, "different_companies")
		self.assertTrue(self.event("Not the same company"))
		self.assertEqual(self.status(name), "Resolved")

	def test_ownership_keep_take_or_give(self):
		name = self.item(kind="Data problem", category="Ownership changed",
			problem="Company was assigned to one team but another team held the first meeting")
		labels = [b["label"] for b in self.acts(name)[1]["buttons"] if not b["more"]]
		self.assertTrue(labels[0].startswith("Keep it"))
		self.assertIn("Take it (Operations)", labels)
		self.assertEqual(self.acts(name, self.tess)[0], [], "Operations decides across teams")

	def test_no_follow_up_after_meeting_gets_the_journey_buttons(self):
		name = self.item(kind="Data problem", category="No follow-up after meeting", problem="Meeting held")
		self.assertEqual(self.acts(name, self.tess)[0], ["follow_up_sent", "book_meeting", "not_needed"])
		self.answer(self.tess, name, "follow_up_sent")
		self.assertEqual(self.status(name), "Resolved")
		self.assertTrue(self.event("Follow-up sent"))

	def test_portal_inconsistent(self):
		name = self.item(kind="Data problem", category="Portal status inconsistent",
			problem="Register says Yes, but not on the portal partner list")
		self.assertEqual(self.acts(name, self.tess)[0], ["portal_given", "no_portal_yet"])
		frappe.db.set_value(CONTACT, self.africo, "portal_status", "Unknown / requires verification")
		self.answer(self.tess, name, "no_portal_yet")
		self.assertEqual(frappe.db.get_value(CONTACT, self.africo, "portal_status"), "Not invited")
		self.assertTrue(self.event("Portal corrected"))
		self.assertEqual(self.status(name), "Resolved")

	def test_wrong_date_gets_a_date_picker(self):
		m = self.meeting()
		name = self.item(kind="Data problem", category="Wrong or uncertain date", problem="Meeting date looks wrong",
			evidence="cell reads Mon-23-Nov; weekday matches 2026-11-24")
		buttons, item = self.acts(name, self.tess)
		self.assertEqual(buttons[0], "set_date")
		self.assertEqual(item["suggested_date"], "2026-11-24")
		self.answer(self.tess, name, "set_date", value="2026-11-23")
		self.assertEqual(str(frappe.db.get_value("Meeting Log", m, "meeting_date")), "2026-11-23")
		self.assertTrue(self.event("Meeting corrected"))
		self.assertEqual(self.status(name), "Resolved")

	def test_policy_shows_the_rule_and_done(self):
		name = self.item(kind="Data problem", category="Policy", problem="Company in an excluded country",
			recommended_resolution="Do not pursue unless Operations decides otherwise.")
		self.assertEqual(self.acts(name, self.tess)[0], ["done"])
		self.answer(self.tess, name, "done")
		self.assertEqual(self.status(name), "Resolved")
		self.assertTrue(self.event("Needs checking resolved"))

	def test_records_already_joined_can_be_split_again(self):
		from vertex_outreach import company_groups

		company_groups.link(self.africo, [self.africo2])
		name = self.item(kind="Data problem", category="Merged on name and country",
			problem="Merged on same name and same country")
		buttons, item = self.acts(name)
		self.assertEqual(buttons, ["its_right", "different_companies"])
		self.assertEqual(len(item["pair"]), 2)
		self.answer(self.dina, name, "different_companies", value=self.africo2)
		self.assertFalse(frappe.db.get_value(CONTACT, self.africo2, "company_group"))
		self.assertTrue(self.event("Unmerged"))
		# a team gets no split button, and the server refuses it too
		self.assertRaises(frappe.ValidationError, self.answer, self.tess, self.item(kind="Data problem",
			category="Merged on name and country", problem="x"), "different_companies", value=self.africo2)

	def test_two_teams_meeting_one_company_is_an_ownership_question(self):
		name = self.item(kind="Data problem", category="Duplicated outreach", problem="2 teams have held meetings")
		self.assertIsNone(X.fix_kind(frappe.get_doc(CHECK, name)))
		self.assertTrue(self.acts(name)[0][0] == "keep_owner")
