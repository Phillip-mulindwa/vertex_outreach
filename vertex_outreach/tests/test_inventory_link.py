# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The optional link to vertex_inventory (operations/inventory.py) and the live refresh's rules.

Outreach must work without vertex_inventory: with the app missing nothing is called and every
inventory part is hidden; a refusal or failure hides it too, leaving no message behind."""

import re
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from vertex_outreach.operations import inventory

APP = Path(__file__).resolve().parents[1]
JS = APP / "public" / "js"
PAGES = APP / "vertex_outreach" / "page"

SUMMARY = {
	"team": None,
	"gadgets": {
		"categories": [
			{"category": "Phones", "total": 7, "with_people": 5, "store": 1, "missing": 1},
			{"category": "Laptops", "total": 1, "with_people": 1, "store": 0, "missing": 0},
			{"category": "Chargers", "total": 0, "with_people": 0, "store": 0, "missing": 0},
		],
		"personal_phones_with_esims": 2,
	},
	"missing": [
		{"person": "Brivia Akello", "item": "VTX-PH-0002", "item_type": "Inventory Asset",
			"reason": "Phone B reported lost on 12 Dec", "since": "2026-12-12"},
		{"person": "Fre Okot", "item": "VTX-PH-0004", "item_type": "Inventory Asset",
			"reason": "Phone D not confirmed in Friday's check", "since": "2026-12-11"},
		{"person": "Office / store", "item": "VTX-PH-0009", "item_type": "Inventory Asset",
			"reason": "Phone K at the repairer since 1 Nov, overdue", "since": "2026-11-01"},
		{"person": "Ruth Nambi", "item": "VTX-PH-0001", "item_type": "Inventory Asset",
			"reason": "Phone A taken out yesterday, not checked in", "since": "2026-12-09"},
	],
	"lines": {"blocked": 3, "at_risk": 1, "total": 40},
	"block_rate": {
		"teams": [{"team": "T1", "label": "Jude's team", "this_month": 2, "last_month": 1, "lines": 10},
			{"team": "__noteam__", "label": "No team", "this_month": 1, "last_month": 0, "lines": 3}],
		"latest": [], "this_month": "December", "last_month": "November",
	},
}


def without_inventory():
	apps = [a for a in frappe.get_installed_apps() if a != inventory.INVENTORY_APP]
	return patch("frappe.get_installed_apps", return_value=apps)


def with_inventory():
	apps = [*frappe.get_installed_apps(), inventory.INVENTORY_APP]
	return patch("frappe.get_installed_apps", return_value=list(dict.fromkeys(apps)))


class TestInventoryMissing(FrappeTestCase):
	"""The flag-off path: vertex_inventory not installed."""

	def test_boot_flag_off_hides_every_link(self):
		bootinfo = {"page_info": {"devices": {}, "inventory-overview": {}, "team-kit": {}}}
		with without_inventory():
			inventory.boot(bootinfo)
		self.assertEqual(bootinfo["inventory"], {"installed": False, "devices": False, "overview": False, "team_kit": False})

	def test_nothing_is_called_and_everything_is_none(self):
		with without_inventory(), patch("frappe.get_attr", side_effect=AssertionError("must not be called")):
			self.assertIsNone(inventory.summary())
			self.assertIsNone(inventory.gadgets_card())
			self.assertIsNone(inventory.team_line())

	def test_my_work_home_has_no_devices_line(self):
		from vertex_outreach.operations import quick

		with without_inventory(), patch("frappe.get_roles", return_value=["Team Lead"]):
			self.assertIsNone(quick._devices_line("someone@example.com"))

	def test_module_never_imports_the_inventory_app(self):
		source = (APP / "operations" / "inventory.py").read_text()
		self.assertNotRegex(source, r"^\s*(from|import)\s+vertex_inventory", "a hard import would break outreach without it")
		self.assertNotIn("vertex_inventory", (APP / "hooks.py").read_text().split("required_apps")[-1].split("\n")[0])


class TestInventoryInstalled(FrappeTestCase):
	def test_boot_flag_follows_roles_and_pages(self):
		pages = {"page_info": {"devices": {}, "inventory-overview": {}}}
		with with_inventory(), patch("frappe.get_roles", return_value=["Operations Director"]):
			inventory.boot(pages)
		self.assertEqual(pages["inventory"], {"installed": True, "devices": True, "overview": True, "team_kit": False})
		# a role outside the list, or a page the desk would refuse: no rail link
		staff = {"page_info": {"devices": {}}}
		with with_inventory(), patch("frappe.get_roles", return_value=["Daily Reporter"]):
			inventory.boot(staff)
		self.assertFalse(staff["inventory"]["devices"])
		lead = {"page_info": {}}
		with with_inventory(), patch("frappe.get_roles", return_value=["Team Lead"]):
			inventory.boot(lead)
		self.assertFalse(lead["inventory"]["devices"])

	def test_refusal_or_error_hides_quietly(self):
		def refuse():
			frappe.throw("Only inventory managers, approvers and team leads see the inventory summary.", frappe.PermissionError)

		frappe.clear_messages()
		with with_inventory(), patch("frappe.get_attr", return_value=refuse):
			self.assertIsNone(inventory.gadgets_card())
		self.assertFalse(frappe.local.message_log, "a refusal must not pop up on the dashboard")
		with with_inventory(), patch("frappe.get_attr", side_effect=ImportError("old version")):
			self.assertIsNone(inventory.summary())
		with with_inventory(), patch("frappe.get_attr", return_value=lambda: "not a dict"):
			self.assertIsNone(inventory.summary())

	def test_summary_is_read_by_name(self):
		with with_inventory(), patch("frappe.get_attr", return_value=lambda: SUMMARY) as get_attr:
			self.assertEqual(inventory.gadgets_card()["missing_count"], 4)
		get_attr.assert_called_once_with("vertex_inventory.api.dashboard_summary")


class TestCardMapping(FrappeTestCase):
	def test_gadgets_card(self):
		card = inventory.card_from(SUMMARY)
		self.assertEqual(card["gadgets"], [
			{"label": "Phones", "total": 7, "with_people": 5, "store": 1, "missing": 1},
			{"label": "Laptops", "total": 1, "with_people": 1, "store": 0, "missing": 0},
		])  # an empty category is left out
		self.assertEqual(card["personal_phones"], 2)
		self.assertEqual(card["missing_count"], 4)
		self.assertEqual(card["missing"], [
			"Brivia Akello — Phone B reported lost on 12 Dec",
			"Fre Okot — Phone D not confirmed in Friday's check",
			"Office / store — Phone K at the repairer since 1 Nov, overdue",
		])  # the first three sentences
		self.assertEqual((card["blocked"], card["at_risk"]), (3, 1))
		self.assertEqual(card["blocks"], {"this_month": 3, "last_month": 1, "this_label": "December",
			"last_label": "November", "trend": "up"})
		self.assertEqual(card["links"], {"devices": "/app/devices", "overview": "/app/inventory-overview"})

	def test_empty_and_partial_answers(self):
		self.assertIsNone(inventory.card_from(None))
		self.assertIsNone(inventory.card_from({}))
		card = inventory.card_from({"gadgets": {"categories": []}, "missing": [], "lines": {}, "block_rate": {}})
		self.assertEqual((card["gadgets"], card["missing_count"], card["blocked"]), ([], 0, 0))
		self.assertEqual(card["blocks"]["trend"], "same")
		falling = inventory.card_from({**SUMMARY, "block_rate": {"teams": [{"this_month": 0, "last_month": 2}]}})
		self.assertEqual(falling["blocks"]["trend"], "down")

	def test_team_line(self):
		team = {**SUMMARY, "team": "_Test Inv Link Team", "missing": []}
		with patch("vertex_outreach.operations.inventory.display_team", return_value="Jude's team"):
			line = inventory.team_line_from(team)
			self.assertEqual(line, {"text": "Jude's team · 7 phones · 1 laptop · all accounted for", "missing": 0,
				"url": "/app/team-kit"})
			missing = inventory.team_line_from({**team, "missing": SUMMARY["missing"][:2]})
			self.assertTrue(missing["text"].endswith("· 2 missing right now"))
			empty = inventory.team_line_from({"team": "_Test Inv Link Team", "gadgets": {"categories": []}})
			self.assertEqual(empty["text"], "Jude's team · no gadgets yet · all accounted for")
		self.assertIsNone(inventory.team_line_from(SUMMARY), "a summary for everyone is not a team's line")
		self.assertIsNone(inventory.team_line_from(None))

	def test_plural(self):
		self.assertEqual(inventory._plural(6, "Phones"), "6 phones")
		self.assertEqual(inventory._plural(1, "Laptops"), "1 laptop")
		self.assertEqual(inventory._plural(2, "Mi-Fi"), "2 mi-fis")
		self.assertEqual(inventory._plural(1, "Glass"), "1 glass")


class TestPagesUseTheFlag(FrappeTestCase):
	def test_rail_and_dashboard_read_the_flag(self):
		ui = (JS / "vertex_ui.js").read_text()
		self.assertIn('{ key: "devices", label: __("Devices"), icon: "devices", inventory: true }', ui)
		self.assertIn("if (item.inventory) return !!(frappe.boot.inventory || {}).devices;", ui)
		dash = (PAGES / "ops_dashboard" / "ops_dashboard.js").read_text()
		self.assertIn("if (!(frappe.boot.inventory || {}).installed) return render_gadgets(null);", dash)
		self.assertIn(".catch(() => render_gadgets(null))", dash)
		self.assertIn('vertex_outreach.operations.inventory.boot"', (APP / "hooks.py").read_text())


class TestLiveRefreshStaysInPlace(FrappeTestCase):
	"""A live refresh reloads data only: no route change, no tab reset, scroll and ticks kept."""

	def test_live_never_routes(self):
		live = (JS / "live.js").read_text()
		for forbidden in ("set_route", "router.route", "location.href =", "location.assign", "location.reload", "pushState"):
			self.assertNotIn(forbidden, live)
		self.assertIn("!live.busy()", live)  # waits while typing or a dialog / panel is open
		self.assertIn("live.keep(render)", live)  # same scroll

	def test_pages_keep_their_tab_and_draw_the_latest_answer(self):
		for page in ("vertex_ops_lists", "vertex_portfolio"):
			js = (PAGES / page / f"{page}.js").read_text()
			with self.subTest(page=page):
				self.assertIn("vertex_outreach.live.set_tab(state.tab);", js)
				self.assertIn("vertex_outreach.live.latest()", js)
				self.assertIn("wrapper.vo_take_route(true)", js)  # showing the page again keeps the tab
				self.assertIn("tab !== state.tab ? tab : null", js)  # only a link naming a new tab changes it
		lists = (PAGES / "vertex_ops_lists" / "vertex_ops_lists.js").read_text()
		self.assertIn('vertex_outreach.live.watch("vertex-ops-lists", () => state.data && load(true));', lists)
		self.assertNotRegex(lists, r"live\.watch\([^)]*ticked", "ticked boxes no longer stop the refresh; they are kept")
		every = [p.read_text() for p in PAGES.glob("*/*.js")]
		watched = [js for js in every if "live.watch(" in js]
		self.assertGreaterEqual(len(watched), 6)
		for js in watched:
			body = re.search(r"live\.watch\(([^;]*)\);", js).group(1)
			self.assertNotIn("set_route", body)
