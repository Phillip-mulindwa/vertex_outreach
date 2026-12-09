# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The full recalculation check: count everything again straight from the records, with plain SQL
written separately from the shared helpers, and compare it with what the pages show (the
Operations Dashboard, the Teams/Goals totals, Team portfolio, the open checks and Conflicts).

    bench --site <site> execute vertex_outreach.central.recount.check
    bench --site <site> execute vertex_outreach.central.recount.check --kwargs "{'date': '2026-12-09', 'period': 'Month'}"

Read only: it changes nothing. Returns {"ok": bool, "checked": n, "differences": [...]}."""

from collections import Counter, defaultdict

import frappe
from frappe.utils import getdate, today

HIDDEN = "select `name` from `tabOutreach Contact` where `not_a_company` = 1"
WIN_OK = ("`removed_from_source` = 0 and `is_imported` = 0 and ifnull(`duplicate_of`, '') = '' "
	"and ifnull(`review_status`, '') not in ('Rejected', 'Superseded', 'Cancelled') "
	f"and ifnull(`partner`, '') not in ({HIDDEN})")
MEETING_OK = f"`removed_from_source` = 0 and `is_imported` = 0 and ifnull(`lead`, '') not in ({HIDDEN})"


def _from_records(from_date, to_date, key: str) -> dict[str, Counter]:
	"""{key value: Counter(metric)} for meetings held/booked and wins, key 'team' or the person."""
	out: dict[str, Counter] = defaultdict(Counter)
	who = "ifnull(`team`, '')" if key == "team" else "`staff`"
	for r in frappe.db.sql(f"""select {who} as k, `status` from `tabMeeting Log`
		where {MEETING_OK} and `staff` is not null and `meeting_date` between %s and %s""",  # noqa: S608
		(from_date, to_date), as_dict=True):
		out[r.k]["meetings_held"] += r.status == "Done"
		out[r.k]["meetings_booked"] += r.status != "Cancelled"
	who = "ifnull(`team`, '')" if key == "team" else "`credited_to`"
	for r in frappe.db.sql(f"""select {who} as k, `win_type` from `tabPartner Win`
		where {WIN_OK} and `credited_to` is not null and `win_date` between %s and %s""",  # noqa: S608
		(from_date, to_date), as_dict=True):
		out[r.k][{"SLA signed": "slas_signed", "Portal access given": "portal_given"}.get(r.win_type, "other")] += 1
	return out


@frappe.whitelist()
def check(date: str | None = None, period: str = "Week") -> dict:
	from vertex_outreach.central import conflicts
	from vertex_outreach.central.constants import CHECK, CHECK_OPEN
	from vertex_outreach.operations import dashboard, metrics

	frappe.only_for(("System Manager", "Operations Director"))
	day = getdate(date or today())
	from_date, to_date = metrics.period_range(day, period)
	wanted = ("meetings_held", "meetings_booked", "slas_signed", "portal_given")
	diffs, checked = [], 0

	def compare(where, label, shown, counted):
		nonlocal checked
		checked += 1
		if int(shown or 0) != int(counted or 0):
			diffs.append({"where": where, "what": label, "shown": int(shown or 0), "from_records": int(counted or 0)})

	# Operations Dashboard: the totals row and each person's row (what the page shows, cache and all)
	data = dashboard.get_dashboard(date=str(day), period=period)
	by_user = _from_records(from_date, to_date, "user")
	users = [r["user"] for r in data["rows"]]
	for m in wanted:
		compare("Operations Dashboard", f"Total {m}", data["totals"][m], sum(by_user[u][m] for u in users))
	for r in data["rows"]:
		for m in wanted:
			compare("Operations Dashboard", f"{r['name']} {m}", r[m], by_user[r["user"]][m])
	# Teams / Goals / ranking: per team
	by_team = _from_records(from_date, to_date, "team")
	shown_teams = metrics.per_team(from_date, to_date)
	for team in set(by_team) | set(shown_teams):
		for m in wanted:
			compare("Teams and Goals", f"{team or 'No team'} {m}", shown_teams.get(team, {}).get(m), by_team[team][m])
	# Team portfolio: companies owned, each counted once
	owned = Counter(r.owner for r in frappe.db.sql("""select if(`owner_type` = 'Team', `owner_team`, 'Operations')
		as owner from `tabOutreach Contact` where `owner_type` in ('Team', 'Operations')
		and ifnull(`company_group`, '') = '' and ifnull(`not_a_company`, 0) = 0""", as_dict=True))
	shown = metrics.portfolio()
	for owner in set(owned) | {o for o in shown if o != metrics.TOTAL_KEY}:
		compare("Team portfolio", f"{owner} owned", shown.get(owner, {}).get("owned"), owned[owner])
	compare("Team portfolio", "Total owned", shown.get(metrics.TOTAL_KEY, {}).get("owned"), sum(owned.values()))
	# Needs Checking open (dashboard flag) and Conflicts (badge, cached) against a fresh count
	from vertex_outreach.central import lists

	flags = lists.dashboard_flags()
	compare("Operations Dashboard", "Needs checking open", flags["checks_open"],
		frappe.db.count(CHECK, {"status": CHECK_OPEN}))
	compare("Operations Dashboard", "Conflicts", flags["conflicts"], len(conflicts.conflict_companies()))
	return {"ok": not diffs, "checked": checked, "differences": diffs, "from_date": str(from_date),
		"to_date": str(to_date)}
