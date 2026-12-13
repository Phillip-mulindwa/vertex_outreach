# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Width sweep (live, 13 Dec: System health scrolled sideways). No browser on the VM, so the rules that keep every
Vertex page inside 1280px and 1440px are checked in the stylesheet and the pages' markup."""

import os
import re
import unittest

import frappe

APP = frappe.get_app_path("vertex_outreach")
CSS = os.path.join(APP, "public", "css", "vertex_ui.bundle.css")


def scripts():
	for root in (os.path.join(APP, "public", "js"), os.path.join(APP, "vertex_outreach", "page")):
		for folder, _dirs, files in os.walk(root):
			for name in files:
				if name.endswith(".js") and "dist" not in folder:
					yield os.path.join(folder, name)


class TestWidthSweep(unittest.TestCase):
	def setUp(self):
		self.css = open(CSS).read()

	def test_long_text_wraps_and_boxes_may_shrink(self):
		for rule in (".vertex-ui .vx-health-list li > div", ".vertex-ui .vx-row > *", "overflow-wrap: anywhere",
			".vertex-ui .vx-dr-rows {\n\tmax-width: 100%;\n\toverflow-x: auto;"):
			self.assertIn(rule, self.css)
		self.assertIn("@media (max-width: 1440px)", self.css)

	def test_no_fixed_width_wider_than_a_phone_inside_the_page(self):
		# a fixed width over 420px would push a 1280px page sideways next to the sidebar and panels
		for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", self.css):
			if "table" in selector:  # a table's own width: it scrolls inside its wrapper (checked below)
				continue
			for value in re.findall(r"(?<![-\w])(?:min-)?width:\s*(\d+)px", body):
				self.assertLessEqual(int(value), 420, f"{selector.strip()}: {value}")
		mix = re.search(r"\.vertex-ui \.vx-mix \{[^}]*\}", self.css).group(0)
		self.assertIn("width: 100%", mix)

	def test_every_vertex_table_sits_in_a_box_that_scrolls_inside(self):
		wrappers = ("vx-table-wrap", "vx-cal-wrap", "overflow-x: auto", "overflow:auto", "vx-dr-rows", "vx-teams-table",
			"vx-tp", "vx-chk-pair")
		for path in scripts():
			text = open(path).read()
			for m in re.finditer(r"<table class=\"([^\"]*)\"", text):
				before = text[max(0, m.start() - 300):m.start()]
				ok = any(w in before or w in m.group(1) for w in wrappers) or "vx-dr-table" in m.group(1)
				self.assertTrue(ok, f"{os.path.basename(path)}: <table class=\"{m.group(1)}\">")
