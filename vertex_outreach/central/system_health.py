# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""System health (J1, J2): what went wrong in the last day, for System Managers.

- Errors: the Error Log of the last 24 hours, grouped by title (page errors from the teams' browsers, J2, and
  vertex_inventory failures, K1, are Error Logs too).
- Slow calls: every request over 1 second (P11), kept in Redis (the last 500; nothing is written to the database
  on a normal request). A cache clear or a deploy empties it.
- Failed background jobs: Scheduled Job Logs marked Failed in the last 2 days.
- The last nightly numbers check and the last re-check (Outreach Settings)."""

import hashlib
import json
import time

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, now_datetime

SLOW_KEY = "vo_slow_calls"
SLOW_SECONDS = 1.0
SLOW_KEEP = 500
CLIENT_TITLE = "Vertex page error"
INVENTORY_TITLE = "Vertex inventory link"
CLIENT_PER_HOUR = 30  # per person: a page stuck in a loop can't fill the Error Log
CLIENT_BATCH = 10


# Slow calls (P11)
# ----------------


def start_timer():
	"""before_request"""
	frappe.local.vo_started = time.monotonic()


def note_slow(response=None, request=None):
	"""after_request: a call that took over a second goes on the list (Redis only)."""
	started = getattr(frappe.local, "vo_started", None)
	if started is None or not request:
		return
	seconds = time.monotonic() - started
	if seconds < SLOW_SECONDS:
		return
	path = request.path or ""
	what = path.removeprefix("/api/method/") if path.startswith("/api/method/") else path
	try:
		frappe.cache.lpush(SLOW_KEY, json.dumps({"what": what[:140], "seconds": round(seconds, 2),
			"at": str(now_datetime())[:19], "user": getattr(frappe.session, "user", "")}))
		frappe.cache.ltrim(SLOW_KEY, 0, SLOW_KEEP - 1)
	except Exception:
		pass  # never fail a request over the list


def slow_calls(hours: int = 24) -> list[dict]:
	since = str(add_to_date(now_datetime(), hours=-hours))[:19]
	rows = []
	for raw in frappe.cache.lrange(SLOW_KEY, 0, SLOW_KEEP - 1) or []:
		try:
			row = json.loads(raw)
		except (TypeError, ValueError):
			continue
		if row.get("at", "") >= since:
			rows.append(row)
	groups = {}
	for r in rows:
		g = groups.setdefault(r["what"], {"what": r["what"], "count": 0, "worst": 0, "total": 0, "last": ""})
		g["count"] += 1
		g["total"] += r["seconds"]
		g["worst"] = max(g["worst"], r["seconds"])
		g["last"] = max(g["last"], r["at"])
	out = [g | {"average": round(g.pop("total") / g["count"], 2)} for g in groups.values()]
	return sorted(out, key=lambda g: (-g["count"], -g["worst"], g["what"]))


# Page errors from the browser (J2)
# ---------------------------------


@frappe.whitelist(methods=["POST"])
def report_client_errors(errors: str | list | None = None) -> dict:
	"""The pages send unhandled errors and failed calls here in small batches (public/js/errors.js). Each
	becomes an Error Log titled "Vertex page error: <message>"; the same error from the same person is kept
	once an hour, and at most CLIENT_PER_HOUR an hour per person."""
	user = frappe.session.user
	if user == "Guest":
		return {"kept": 0}
	if isinstance(errors, str):
		try:
			errors = json.loads(errors)
		except ValueError:
			return {"kept": 0}
	kept = 0
	budget_key = f"vo_client_errors|{user}"
	for e in (errors or [])[:CLIENT_BATCH]:
		if not isinstance(e, dict):
			continue
		message = str(e.get("message") or "")[:300].strip()
		if not message:
			continue
		seen = "vo_client_error|" + hashlib.sha1(f"{user}|{message}|{e.get('route')}".encode()).hexdigest()
		if frappe.cache.get_value(seen, expires=True):
			continue
		if cint(frappe.cache.get_value(budget_key, expires=True)) >= CLIENT_PER_HOUR:
			break
		frappe.cache.set_value(seen, 1, expires_in_sec=3600)
		frappe.cache.set_value(budget_key, cint(frappe.cache.get_value(budget_key, expires=True)) + 1, expires_in_sec=3600)
		detail = "\n".join(f"{k}: {str(e.get(k) or '')[:2000]}" for k in
			("kind", "message", "route", "source", "status", "stack", "agent"))
		frappe.log_error(title=f"{CLIENT_TITLE}: {message[:100]}", message=f"user: {user}\n{detail}")
		kept += 1
	return {"kept": kept}


# The page (J1)
# -------------


def _errors(hours: int = 24) -> list[dict]:
	return frappe.db.sql(
		"""select `method` as title, count(*) as count, max(`creation`) as last, max(`name`) as example
		from `tabError Log` where `creation` >= %(since)s group by `method` order by count(*) desc, max(`creation`) desc
		limit 30""",
		{"since": add_to_date(now_datetime(), hours=-hours)}, as_dict=True)


def _failed_jobs(hours: int = 48) -> dict:
	rows = frappe.db.sql(
		"""select `scheduled_job_type` as job, count(*) as count, max(`creation`) as last
		from `tabScheduled Job Log` where `status` = 'Failed' and `creation` >= %(since)s
		group by `scheduled_job_type` order by max(`creation`) desc""",
		{"since": add_to_date(now_datetime(), hours=-hours)}, as_dict=True)
	queued_failed = None
	try:
		from frappe.utils.background_jobs import get_queues
		from rq.registry import FailedJobRegistry

		queued_failed = sum(FailedJobRegistry(queue=q).count for q in get_queues())
	except Exception:
		pass  # redis queue down: the page says "unknown"
	return {"scheduled": rows, "queued_failed": queued_failed}


@frappe.whitelist()
def get_system_health() -> dict:
	if "System Manager" not in frappe.get_roles():  # frappe.only_for lets everyone through under tests
		frappe.throw(_("System health is for System Managers."), frappe.PermissionError)
	s = frappe.db.get_value("Outreach Settings", None, ["last_numbers_check_on", "last_numbers_check_differences",
		"last_recheck_on", "last_recheck_result"], as_dict=True) or {}
	errors = _errors()
	return {
		"errors": errors,
		"page_errors": sum(e.count for e in errors if (e.title or "").startswith(CLIENT_TITLE)),
		"inventory_errors": sum(e.count for e in errors if (e.title or "").startswith(INVENTORY_TITLE)),
		"slow": slow_calls(),
		"jobs": _failed_jobs(),
		"numbers": {"on": s.get("last_numbers_check_on"), "differences": s.get("last_numbers_check_differences")},
		"recheck": {"on": s.get("last_recheck_on"), "result": s.get("last_recheck_result")},
		"scheduler_paused": bool(cint(frappe.conf.get("pause_scheduler"))),
		"inventory": "vertex_inventory" in frappe.get_installed_apps(),
	}
