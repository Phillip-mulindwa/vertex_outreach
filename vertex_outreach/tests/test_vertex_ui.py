# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Vertex look (public/css/vertex_ui.bundle.css): every text colour meets WCAG AA (4.5:1) on the
page and card backgrounds in light and dark mode, and the fonts are bundled, not fetched."""

import os
import re
import unittest

import frappe

CSS = frappe.get_app_path("vertex_outreach", "public", "css", "vertex_ui.bundle.css")
FONTS = frappe.get_app_path("vertex_outreach", "public", "fonts")
TEXT = ("text", "strong", "muted", "faint", "good", "warn", "bad")
BACKGROUNDS = ("bg", "surface", "highlight")
AA = 4.5


def palette(block_start: str) -> dict[str, str]:
	css = open(CSS).read()
	block = css[css.index(block_start) :]
	block = block[block.index("{") + 1 : block.index("}")]
	return dict(re.findall(r"--vx-([a-z-]+):\s*(#[0-9a-fA-F]{6})", block))


def luminance(hex_colour: str) -> float:
	channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
	r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
	return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
	hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
	return (hi + 0.05) / (lo + 0.05)


class TestPalette(unittest.TestCase):
	MODES = {"light": "\n.vertex-ui {", "dark": '[data-theme="dark"] .vertex-ui {'}

	def test_contrast_ratio_maths(self):
		self.assertAlmostEqual(contrast("#000000", "#ffffff"), 21, places=2)
		self.assertAlmostEqual(contrast("#777777", "#ffffff"), 4.48, places=2)

	def test_every_text_colour_meets_aa_in_both_modes(self):
		for mode, start in self.MODES.items():
			colours = palette(start)
			for text in TEXT:
				for bg in BACKGROUNDS:
					ratio = contrast(colours[text], colours[bg])
					self.assertGreaterEqual(ratio, AA, f"{mode}: {text} on {bg} is {ratio:.2f}")
			ratio = contrast(colours["on-primary"], colours["primary"])
			self.assertGreaterEqual(ratio, AA, f"{mode}: primary button text is {ratio:.2f}")

	def test_light_mode_uses_the_vertex_colours(self):
		colours = palette(self.MODES["light"])
		self.assertEqual((colours["bg"], colours["line"], colours["strong"]), ("#fafaf8", "#e7e8e3", "#0c3b1b"))

	def test_fonts_are_bundled_not_fetched(self):
		css = open(CSS).read()
		self.assertNotIn("fonts.googleapis", css)
		self.assertNotIn("fonts.gstatic", css)
		for url in re.findall(r'url\("/assets/vertex_outreach/fonts/([^"]+)"\)', css):
			self.assertTrue(os.path.exists(os.path.join(FONTS, url)), url)
		self.assertEqual(len(re.findall(r"@font-face", css)), 4)

	def test_styles_stay_inside_vertex_ui(self):
		css = re.sub(r"/\*.*?\*/", "", open(CSS).read(), flags=re.S)
		css = re.sub(r"@font-face\s*{[^}]*}", "", css)
		for selector in re.findall(r"([^{}@]+){", css):
			for part in selector.split(","):
				part = part.strip()
				if part and not part.startswith(("media", "from", "to")):
					self.assertIn(".vertex-ui", part, part)


class TestDashboardFigures(unittest.TestCase):
	"""The extra figures the new dashboard layout shows; the existing numbers are unchanged."""

	def setUp(self):
		from vertex_outreach.tests.test_operations import OperationsTestCase

		self.case = OperationsTestCase("run")
		self.case.setUp()
		self.addCleanup(self.case.doCleanups)

	def test_week_report_times_previous_period_and_journey(self):
		from vertex_outreach.operations import dashboard, metrics
		from vertex_outreach.tests.test_operations import row, xlsx

		self.case.upload(xlsx([
			row(day=23, company="Sunrise Academy", email="info@sunrise-vo.example", meeting_type="New"),
			row(day=24, company="Kite School", email="hello@kite-vo.example", meeting_type="Second", sla="Yes"),
			row(day=24, company="Oak College", email="hi@oak-vo.example", meeting_type="Follow-up"),
		]))
		metrics.clear_cache()
		data = dashboard.get_dashboard(date="2026-11-24")
		week = {d["date"]: d for d in data["week"]}
		self.assertEqual(len(week), 7)
		self.assertEqual((week["2026-11-23"]["new"], week["2026-11-24"]["second"], week["2026-11-24"]["follow_up"]),
			(1, 1, 1))
		self.assertEqual(data["previous"]["from_date"], "2026-11-23")
		self.assertEqual(data["previous"]["totals"]["meetings_held"], 1)
		self.assertEqual(data["totals"]["meetings_held"], 2)
		amina = next(r for r in data["rows"] if r["user"] == self.case.amina)
		self.assertRegex(amina["report_at"], r"^\d\d:\d\d$")
		team = next(c for c in data["team_cards"] if c["team"] == amina["team"])
		self.assertEqual(team["reports_in"], 1)
		self.assertEqual(team["missing"], team["reports_expected"] - 1)
		self.assertEqual(data["signed_no_portal"], 1)
		week_view = dashboard.get_dashboard(date="2026-11-24", period="Week")
		self.assertTrue(all(r["report_at"] is None for r in week_view["rows"]))
