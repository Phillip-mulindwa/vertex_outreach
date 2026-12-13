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


JOB_LABELS = {
	"vertex_outreach.central.numbers.nightly": "Nightly numbers check",
	"vertex_outreach.central.recheck.daily": "Re-check of Needs Checking",
	"vertex_outreach.central.pool.daily": "Follow-up pool",
	"vertex_outreach.contacts.release_stale_claims": "Release stale claims",
	"vertex_outreach.central.status.clean_search_log": "Search log clean-up",
	"vertex_outreach.operations.daily_report.clear_sent_drafts": "Sent report drafts clean-up",
}


def scheduler() -> dict:
	"""Is the scheduler on, and each Vertex job: registered, its last run, how that run ended and when it is next
	due (live, 13 Dec: the numbers check showed "never")."""
	from frappe.utils.scheduler import is_scheduler_disabled

	jobs = frappe.get_all("Scheduled Job Type", filters={"method": ["like", "vertex_outreach.%"]},
		fields=["name", "method", "frequency", "stopped", "last_execution"], order_by="method")
	logs = {}
	if jobs:
		for name, status, at in frappe.db.sql("""select l.`scheduled_job_type`, l.`status`, l.`creation`
			from `tabScheduled Job Log` l join (select `scheduled_job_type`, max(`creation`) as `latest`
				from `tabScheduled Job Log` where `scheduled_job_type` in %(jobs)s group by `scheduled_job_type`) m
			on m.`scheduled_job_type` = l.`scheduled_job_type` and m.`latest` = l.`creation`""",
			{"jobs": tuple(j.name for j in jobs)}):
			logs[name] = {"status": status, "at": str(at)}
	out = []
	for j in jobs:
		try:
			next_due = str(frappe.get_doc("Scheduled Job Type", j.name).get_next_execution())
		except Exception:
			next_due = None
		out.append({"job": j.name, "label": _(JOB_LABELS.get(j.method, j.method.rsplit(".", 2)[-2])),
			"frequency": j.frequency, "stopped": bool(j.stopped), "last_run": str(j.last_execution or "") or None,
			"last_status": (logs.get(j.name) or {}).get("status"), "next_due": None if j.stopped else next_due})
	missing = sorted(set(JOB_LABELS) - {j.method for j in jobs})
	return {"on": not is_scheduler_disabled(verbose=False), "paused": bool(cint(frappe.conf.get("pause_scheduler"))),
		"jobs": out, "not_registered": [_(JOB_LABELS[m]) for m in missing]}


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
		"scheduler": scheduler(),
		"inventory": "vertex_inventory" in frappe.get_installed_apps(),
	}
