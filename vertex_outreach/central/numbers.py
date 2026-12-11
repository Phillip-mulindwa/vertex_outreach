# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The numbers check: every total worked out again from the records, compared with what is shown.

Run by Operations ("Check numbers" on the Ops Dashboard), by `bench --site <site> vertex-check-numbers`
and every night. It changes nothing; it lists each difference with where it shows and a link to the
records behind it:

1. Companies whose stored lifecycle fields (stage, WhatsApp group, last met, next step) differ from
   what their records say now (recompute_company, dry run). Fields that change with the date alone
   (due, To do group, responding) are left out: the nightly recompute moves those.
2. The Ops Dashboard as it is cached for the pages against the same figures built again, and the
   portfolio's signed counts per owner against the companies whose stored stage is signed.
3. Per team, the open Needs Checking count on the Ops Dashboard against the count My Work shows.

The last result is kept on Outreach Settings; any difference shows on the Ops Dashboard."""

from __future__ import annotations

import json
from collections import Counter

import frappe
from frappe import _
from frappe.utils import now_datetime

from vertex_outreach import lifecycle as L
from vertex_outreach.central import recompute
from vertex_outreach.central.constants import CONTACT

RECORD_FIELDS = ("lifecycle_stage", "whatsapp_group", "met_on", "next_step", "replied_on",
	"last_contacted_on")
LIMIT = 50  # rows listed per kind of difference
SIGNED_STAGES = (L.SLA_SIGNED, L.PORTAL_ACTIVE)


def _diff(kind: str, where: str, shown, records, link: str = "", note: str = "") -> dict:
	return {"kind": kind, "where": where, "shown": shown, "records": records, "link": link, "note": note}


def stored_fields(day=None) -> list[dict]:
	"""1. Companies whose stored fields are out of step with their records."""
	out = []
	mains = recompute.all_mains()
	for start in range(0, len(mains), recompute.BATCH):
		found = recompute.recompute_many(mains[start:start + recompute.BATCH], day=day, dry_run=True)
		for main, diff in found.items():
			fields = {k: v for k, v in diff.items() if k in RECORD_FIELDS}
			if not fields:
				continue
			current = frappe.db.get_value(CONTACT, main, list(fields), as_dict=True) or {}
			for field, value in fields.items():
				out.append(_diff(_("Company field out of step"), main, str(current.get(field) or ""), str(value or ""),
					f"/app/outreach-contact/{main}", field))
	return out


def dashboard_counts(day=None) -> list[dict]:
	"""2a. What the Ops Dashboard shows now (its cached payload, if a page has loaded it) against the
	same figures built again from the records."""
	from vertex_outreach.operations import dashboard, metrics

	day = day or recompute.today()
	key = metrics.cache_key("dashboard", day, None, "Day", None)
	shown = frappe.cache.get_value(key, expires=True)
	if not shown:
		return []  # nothing cached: the page builds it fresh on its next load
	fresh = dashboard._build(day, None, "Day", None)
	out = []
	for metric, value in (shown.get("totals") or {}).items():
		if value != (fresh.get("totals") or {}).get(metric):
			out.append(_diff(_("Ops Dashboard total"), metric, value, fresh["totals"].get(metric), "/app/ops-dashboard"))
	if shown.get("signed_no_portal") != fresh.get("signed_no_portal"):
		out.append(_diff(_("Ops Dashboard total"), _("Signed, no portal"), shown.get("signed_no_portal"),
			fresh.get("signed_no_portal"), "/app/ops-dashboard"))
	fresh_cards = {c["team"]: c for c in fresh.get("team_cards") or []}
	for card in shown.get("team_cards") or []:
		other = fresh_cards.get(card["team"]) or {}
		for k in ("checks_open", "reports_in"):
			if card.get(k) != other.get(k):
				out.append(_diff(_("Ops Dashboard team card"), f"{card.get('label') or card['team']}: {k}", card.get(k),
					other.get(k), "/app/ops-dashboard"))
	return out


def portfolio_counts(day=None) -> list[dict]:
	"""2b. The portfolio's signed counts per owner against the companies whose stored stage is signed."""
	from vertex_outreach.operations import metrics

	out = []
	fresh = metrics.portfolio(None, day)
	stages = Counter()
	for owner_type, team, n in frappe.db.sql(
		"""select `owner_type`, `owner_team`, count(*) from `tabOutreach Contact`
		where ifnull(`company_group`, '') = '' and ifnull(`not_a_company`, 0) = 0
		and `lifecycle_stage` in %(signed)s and `owner_type` in ('Team', 'Operations')
		group by `owner_type`, `owner_team`""", {"signed": SIGNED_STAGES}):
		stages[team if owner_type == "Team" else metrics.OPERATIONS_OWNER] += n
	for owner in sorted(set(stages) | {o for o in fresh if o != metrics.TOTAL_KEY}, key=str):
		if owner is None:
			continue
		card = fresh.get(owner) or {}
		signed = card.get(metrics.SIGNED_PORTAL, 0) + card.get(metrics.SIGNED_PENDING, 0)
		if signed != stages.get(owner, 0):
			out.append(_diff(_("Signed companies"), str(owner), signed, stages.get(owner, 0),
				f"/app/outreach-contact?lifecycle_stage=%5B%22in%22%2C%5B%22SLA%20signed%22%2C%22Portal%20active%22%5D%5D",
				_("portfolio count vs companies whose stage is signed")))
	return out


def checking_counts() -> list[dict]:
	"""3. Open Needs Checking per team: the Ops Dashboard's count against My Work's."""
	from vertex_outreach.central import actions
	from vertex_outreach.operations.dashboard import checks_by_team

	out = []
	dashboard = checks_by_team()
	teams = frappe.get_all("Team", pluck="name")
	for team in teams:
		shown = (dashboard.get(team) or {}).get("checks_open", 0)
		mine = len(actions.open_rows(teams=[team], limit=100_000))
		if shown != mine:
			out.append(_diff(_("Open Needs Checking"), team, shown, mine,
				f"/app/needs-checking?status=Open&owner_team={team}", _("Ops Dashboard vs My Work")))
	return out


def check(day=None) -> dict:
	"""Every comparison; {"at", "differences": n, "by_kind": {...}, "rows": [...]}. Changes nothing."""
	rows = stored_fields(day) + dashboard_counts(day) + portfolio_counts(day) + checking_counts()
	by_kind = Counter(r["kind"] for r in rows)
	listed, seen = [], Counter()
	for r in rows:
		seen[r["kind"]] += 1
		if seen[r["kind"]] <= LIMIT:
			listed.append(r)
	return {"at": str(now_datetime()), "differences": len(rows), "by_kind": dict(by_kind), "rows": listed}


def remember(result: dict):
	frappe.db.set_single_value("Outreach Settings", {
		"last_numbers_check_on": now_datetime(),
		"last_numbers_check_differences": result["differences"],
		"last_numbers_check_result": json.dumps(result, default=str),
	})


def last() -> dict | None:
	raw = frappe.db.get_single_value("Outreach Settings", "last_numbers_check_result")
	return json.loads(raw) if raw else None


@frappe.whitelist(methods=["POST"])
def check_numbers() -> dict:
	"""The Ops Dashboard's "Check numbers" button (Operations only)."""
	from vertex_outreach.central.owner import only_managers

	only_managers()
	result = check()
	remember(result)
	return result


def nightly():
	"""scheduler: check the numbers, then work every company out again for the new day (the To do
	groups and due dates move with the date). Items are closed only while Auto re-check is on."""
	from vertex_outreach.central.recheck import auto_on

	result = check()
	remember(result)
	if not frappe.flags.in_test:
		frappe.db.commit()  # noqa: nosemgrep - keep the result even if the recompute stops
	recompute.recompute_all(log=False, close_items=auto_on())
