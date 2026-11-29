# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Server time of every API the Operations Dashboard and the Goals page call, on a month of busy
test data (4 teams of 10, thousands of meetings). The times are printed in the test output; the
test fails above a generous limit, well over the 1.5s target for the dashboard."""

import random
import time
from datetime import date, timedelta

import frappe
from frappe.utils import now_datetime

from vertex_outreach.operations import dashboard, goals, metrics, shell, standings
from vertex_outreach.tests.test_goals import GoalsTestCase

TARGET = 1.5  # seconds: what the dashboard payload should take
LIMIT = 4.0  # seconds: fail above this, so a slow machine doesn't fail the suite
MEETINGS, WINS = 8000, 900
DAY = "2026-11-25"


def seed(teams: list[str]) -> list[str]:
	"""10 Active staff per team (the first is its lead), a month of meetings, wins and report rows.
	Inserted directly: the speed of the reads is what is measured."""
	rng = random.Random(7)
	users, profiles = [], []
	stamp = now_datetime()
	for t in teams:
		for i in range(10):
			email = f"speed.{t.replace(' ', '').lower()}.{i}@vertex-vo.example"
			users.append(email)
			profiles.append((email, stamp, stamp, "Administrator", "Administrator", email, f"Speed {t} {i}", t, "Active"))
		frappe.db.set_value("Team", t, "team_lead", None)
	frappe.db.bulk_insert(
		"User",
		["name", "creation", "modified", "owner", "modified_by", "email", "first_name", "full_name", "enabled",
			"user_type"],
		[(u, stamp, stamp, "Administrator", "Administrator", u, u.split("@")[0], u.split("@")[0], 1, "System User")
			for u in users],
		ignore_duplicates=True,
	)
	frappe.db.bulk_insert("Staff Profile", ["name", "creation", "modified", "owner", "modified_by", "user", "full_name",
		"team", "status"], profiles, ignore_duplicates=True)
	start = date(2026, 11, 1)
	days = [start + timedelta(days=i) for i in range(30)]
	meetings = []
	for n in range(MEETINGS):
		meetings.append((f"SPEED-M-{n}", stamp, stamp, "Administrator", "Administrator", rng.choice(days),
			rng.choice(users), rng.choice(["New", "Second", "Follow-up"]),
			rng.choice(["Held", "Held", "Held", "No-show", "Rescheduled"]), f"Speed Co {n % 900}", 0))
	frappe.db.bulk_insert("Meeting Log", ["name", "creation", "modified", "owner", "modified_by", "meeting_date",
		"staff", "meeting_type", "status", "company", "removed_from_source"], meetings)
	wins = [
		(f"SPEED-W-{n}", stamp, stamp, "Administrator", "Administrator", f"SPEED-LEAD-{n}", f"Speed Co {n}",
			"SLA signed" if n % 3 else "Portal access given", rng.choice(days), rng.choice(users), 0, "Import")
		for n in range(WINS)
	]
	frappe.db.bulk_insert("Partner Win", ["name", "creation", "modified", "owner", "modified_by", "partner", "company",
		"win_type", "win_date", "credited_to", "removed_from_source", "source"], wins)
	rows = [
		(f"SPEED-R-{n}", stamp, stamp, "Administrator", "Administrator", f"SPEED-RI-{n % 120}", n, "Imported",
			days[n % 30], users[n % len(users)])
		for n in range(3000)
	]
	frappe.db.bulk_insert("Report Import Row", ["name", "creation", "modified", "owner", "modified_by",
		"report_import", "row_number", "status", "row_date", "staff"], rows)
	return users


class TestSpeed(GoalsTestCase):
	def test_dashboard_and_goals_apis_are_fast(self):
		teams = goals.active_teams()[:4]
		seed(teams)
		for t in teams:
			self.goal(team=t, metric="slas_signed", target_value=12)
			self.goal(team=t, metric="meetings_held", target_value=60)
		self.goal(scope=goals.EVERY_TEAM, team=None, metric="portal_given", target_value=6)
		self.goal(scope=goals.COMPANY, team=None, metric="slas_signed", target_value=40)
		self.set_today(DAY)
		calls = {
			"dashboard (week)": lambda: dashboard.get_dashboard(date=DAY, period="Week"),
			"dashboard (day)": lambda: dashboard.get_dashboard(date=DAY, period="Day"),
			"dashboard (month)": lambda: dashboard.get_dashboard(date=DAY, period="Month"),
			"standings (week)": lambda: standings.get_standings(period="Week", date=DAY),
			"team panel": lambda: standings.team_panel(teams[0], period="Week", date=DAY),
			"goals page": lambda: goals.get_goals(date=DAY),
			"shell": lambda: shell.get_shell(),
			"records (meetings held, week)": lambda: dashboard.get_records("meetings_held", date=DAY, period="Week"),
		}
		frappe.set_user(self.dina)
		dashboard.get_dashboard(date="2026-11-02", period="Day")  # warm up (imports, first queries)
		times = {}
		for name, call in calls.items():
			metrics.clear_cache()
			started = time.perf_counter()
			call()
			times[name] = time.perf_counter() - started
		dashboard.get_dashboard(date=DAY, period="Week")  # fills the 60 second cache
		cached = time.perf_counter()
		dashboard.get_dashboard(date=DAY, period="Week")
		times["dashboard (week, cached)"] = time.perf_counter() - cached
		frappe.set_user("Administrator")
		print("\nServer time per API (seconds):")
		for name, seconds in times.items():
			print(f"  {name:<32} {seconds:6.3f}")
		self.assertLess(times["dashboard (week, cached)"], 0.2)
		for name, seconds in times.items():
			self.assertLess(seconds, LIMIT, name)
		if times["dashboard (week)"] > TARGET:
			print(f"  warning: the dashboard took over the {TARGET}s target")
