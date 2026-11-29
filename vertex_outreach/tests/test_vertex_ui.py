# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Vertex look (public/css/vertex_ui.bundle.css, from design/ops-dashboard-reference.html):
every text colour meets WCAG AA (4.5:1) on the backgrounds it is used on, in light and dark mode;
lime is never text; the design's palette is used; Manrope is bundled, not fetched; and every style
stays inside .vertex-ui."""

import os
import re
import unittest

import frappe

CSS = frappe.get_app_path("vertex_outreach", "public", "css", "vertex_ui.bundle.css")
FONTS = frappe.get_app_path("vertex_outreach", "public", "fonts")
AA = 4.5

PAGE_TEXT = ("ink", "body", "muted", "faint", "brand-ink", "amber-ink", "red-ink")
PAGE_BACKGROUNDS = ("porcelain", "panel", "hover")
PAIRS = (
	("brand-ink", "mint-2"),  # up badges, "in" pills, positive notes
	("amber-ink", "amber-bg"),  # warn badges and pills
	("note-ink", "amber-bg"),  # the signed-but-no-portal note
	("red-ink", "red-bg"),  # bad badges, missing pills
	("muted", "line-2"),  # "same" badges, off pills
	("on-mint", "mint"),  # avatars
	("muted", "seg"),  # segmented control, not chosen
	("ink", "seg-on"),  # segmented control, chosen
	("on-brand", "brand"),  # primary button
	("on-brand", "brand-2"),  # primary button, hovered
)
# the forest rail and race panel
DARK_TEXT = ("on-dark", "on-dark-muted", "warn-on-dark")
DARK_BACKGROUNDS = ("forest", "forest-2", "rail")


def block(start: str) -> dict[str, str]:
	css = open(CSS).read()
	body = css[css.index(start) :]
	body = body[body.index("{") + 1 : body.index("}")]
	return dict(re.findall(r"--vx-([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})", body))


def palettes() -> dict[str, dict[str, str]]:
	light = block("\n.vertex-ui {")
	return {"light": light, "dark": {**light, **block('[data-theme="dark"] .vertex-ui {')}}


def luminance(hex_colour: str) -> float:
	channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
	r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
	return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
	hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
	return (hi + 0.05) / (lo + 0.05)


def over(fg: str, alpha: float, bg: str) -> str:
	"""`fg` at `alpha` over `bg`, as a solid colour."""
	f = [int(fg[i : i + 2], 16) for i in (1, 3, 5)]
	b = [int(bg[i : i + 2], 16) for i in (1, 3, 5)]
	return "#" + "".join(f"{round(f[i] * alpha + b[i] * (1 - alpha)):02x}" for i in range(3))


class TestPalette(unittest.TestCase):
	def check(self, mode, colours, text, background, bg_name=None):
		ratio = contrast(colours[text] if text in colours else text, colours.get(background, background))
		self.assertGreaterEqual(ratio, AA, f"{mode}: {text} on {bg_name or background} is {ratio:.2f}")

	def test_contrast_ratio_maths(self):
		self.assertAlmostEqual(contrast("#000000", "#ffffff"), 21, places=2)
		self.assertAlmostEqual(contrast("#777777", "#ffffff"), 4.48, places=2)
		self.assertEqual(over("#ffffff", 0.5, "#000000"), "#808080")

	def test_every_text_colour_meets_aa_in_both_modes(self):
		for mode, colours in palettes().items():
			for text in PAGE_TEXT:
				for background in PAGE_BACKGROUNDS:
					self.check(mode, colours, text, background)
			for text, background in PAIRS:
				self.check(mode, colours, text, background)
			# the race panel's brightest glow: brand-2 at 45% over forest
			glow = over(colours["brand-2"], 0.45, colours["forest"])
			for text in DARK_TEXT:
				for background in DARK_BACKGROUNDS:
					self.check(mode, colours, text, background)
				self.check(mode, colours, text, glow, "the race glow")
			self.check(mode, colours, "on-coral", "coral")  # last-place pin
			self.check(mode, colours, "forest", "amber-pin")  # last but on pace
			self.check(mode, colours, "forest", "#ffffff", "the white pin")

	def test_lime_is_never_text(self):
		css = open(CSS).read()
		self.assertIsNone(re.search(r"(?<![-\w])color:\s*var\(--vx-lime\)", css))

	def test_the_design_palette(self):
		colours = palettes()["light"]
		design = {"forest": "#0f2e21", "forest-2": "#163d2c", "brand": "#266649", "lime": "#9bd04a",
			"mint": "#dcebe2", "mint-2": "#eef5f0", "porcelain": "#f4f6f3", "amber": "#b8690a", "red": "#c0281c"}
		self.assertEqual({k: colours[k].lower() for k in design}, design)

	def test_manrope_is_bundled_not_fetched(self):
		css = open(CSS).read()
		self.assertNotIn("fonts.googleapis", css)
		self.assertNotIn("fonts.gstatic", css)
		urls = re.findall(r'url\("/assets/vertex_outreach/fonts/([^"]+)"\)', css)
		self.assertEqual(len(urls), 6)
		for url in urls:
			self.assertTrue(url.startswith("manrope-"), url)
			self.assertTrue(os.path.exists(os.path.join(FONTS, url)), url)
		self.assertTrue(os.path.exists(os.path.join(FONTS, "OFL-manrope.txt")))
		self.assertEqual(set(re.findall(r'font-family:\s*"([^"]+)"', css)), {"Manrope"})

	def test_logos_are_in_the_app(self):
		images = frappe.get_app_path("vertex_outreach", "public", "images")
		for name in ("vertex-logo-horizontal-white.png", "vertex-logo-horizontal.png", "vertex-logo.png",
			"vertex-logo-white.png", "vertex-mark.png"):
			self.assertTrue(os.path.exists(os.path.join(images, name)), name)

	def test_styles_stay_inside_vertex_ui(self):
		css = re.sub(r"/\*.*?\*/", "", open(CSS).read(), flags=re.S)
		css = re.sub(r"@font-face\s*{[^}]*}", "", css)
		css = re.sub(r"@keyframes[^{]*{(?:[^{}]*{[^}]*})*\s*}", "", css)
		for selector in re.findall(r"([^{}@]+){", css):
			for part in selector.split(","):
				part = part.strip()
				# the one exception: on Vertex pages the desk navbar hides its breadcrumb and logo
				navbar = part.startswith('body[data-route^="') and part.endswith(
					(".navbar .navbar-brand", "#navbar-breadcrumbs"))
				if part and not navbar and not part.startswith(("media", "from", "to")):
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
		# sparklines: each day of the week, or the last 7 days for a day
		self.assertEqual([d["date"] for d in week_view["series"]][0::6], ["2026-11-23", "2026-11-29"])
		by_day = {d["date"]: d for d in week_view["series"]}
		self.assertEqual((by_day["2026-11-23"]["meetings_held"], by_day["2026-11-23"]["new"]), (1, 1))
		self.assertEqual([d["date"] for d in data["series"]][0::6], ["2026-11-18", "2026-11-24"])
		self.assertEqual(team["lead_name"], "Tess Lead")

	def test_sla_needed_per_day(self):
		from unittest.mock import patch as mock_patch

		from vertex_outreach.operations import dashboard

		panels = {"team_cards": [], "below_concern": [],
			"sla_card": {"actual": 3, "target": 13, "from_goals": 13, "from_setting": 0}}
		with mock_patch.object(dashboard, "goal_panels", return_value=panels):
			# Tuesday: 10 still to sign over the 4 working days left, today included
			self.assertEqual(dashboard.get_dashboard(date="2026-11-24", period="Week")["sla_needed_per_day"], 3)
			panels["sla_card"]["actual"] = 13
			dashboard.metrics.clear_cache()  # the dashboard is cached for 60 seconds
			self.assertEqual(dashboard.get_dashboard(date="2026-11-24", period="Week")["sla_needed_per_day"], 0)


class TestShell(unittest.TestCase):
	"""The rail: who is signed in, and the challenge card while a goal with an end date runs."""

	def setUp(self):
		from vertex_outreach.tests.test_operations import OperationsTestCase

		self.case = OperationsTestCase("run")
		self.case.setUp()
		self.addCleanup(self.case.doCleanups)

	def test_user_and_role(self):
		from vertex_outreach.operations import shell

		self.assertEqual((shell.initials("Amina Okello"), shell.initials("amina"), shell.initials("")), ("AO", "AM", "?"))
		frappe.set_user(self.case.amina)
		data = shell.get_shell()
		frappe.set_user("Administrator")
		self.assertEqual(data["user"], {"full_name": "Amina Okello", "first_name": "Amina", "initials": "AO",
			"role": "Daily reporter"})
		self.assertIsNone(data["challenge"])

	def test_challenge_only_while_a_goal_with_an_end_date_runs_and_only_if_readable(self):
		from datetime import date
		from unittest.mock import patch as mock_patch

		from vertex_outreach.operations import goals, shell

		frappe.get_doc({"doctype": goals.GOAL, "scope": "Team", "team": "Team 1", "metric": "slas_signed",
			"period": "Week", "target_value": 5, "start_date": "2026-11-20"}).insert()  # ongoing: no card
		challenge = frappe.get_doc({"doctype": goals.GOAL, "scope": "Team", "team": "Team 1",
			"metric": "meetings_held", "period": "Week", "target_value": 40, "start_date": "2026-11-20",
			"end_date": "2026-12-04"}).insert()
		with mock_patch.object(goals, "london_today", return_value=date(2026, 11, 24)):
			card = shell.challenge(date(2026, 11, 24), self.case.amina)
			self.assertEqual((card["goal"], card["days"], card["day"], card["label"]),
				(challenge.name, 15, 5, "15-day challenge"))
			self.assertIsNone(shell.challenge(date(2026, 12, 5), self.case.amina))  # over
			self.assertIsNone(shell.challenge(date(2026, 11, 19), self.case.amina))  # not started
			# Chloe (Team 2) cannot read Team 1's goals
			self.assertIsNone(shell.challenge(date(2026, 11, 24), self.case.chloe))


class TestLogoPatch(unittest.TestCase):
	def setUp(self):
		frappe.db.savepoint("logo")
		self.addCleanup(frappe.db.rollback, save_point="logo")
		self.addCleanup(frappe.clear_cache)

	def test_sets_the_mark_only_where_nothing_is_set(self):
		from vertex_outreach.patches.v1_9 import vertex_logo

		frappe.db.set_single_value("Navbar Settings", "app_logo", None)
		frappe.db.set_single_value("Website Settings", "favicon", "/files/our-own.png")
		vertex_logo.execute()
		vertex_logo.execute()
		self.assertEqual(frappe.db.get_single_value("Navbar Settings", "app_logo"), vertex_logo.MARK)
		self.assertEqual(frappe.db.get_single_value("Website Settings", "favicon"), "/files/our-own.png")
