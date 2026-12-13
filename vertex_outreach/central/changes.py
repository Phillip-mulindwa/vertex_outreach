# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Every change updates every number, in one place.

Each total on every page is worked out from the records themselves (Outreach Contact, Meeting Log,
Partner Win, Company Event, Needs Checking); no page keeps its own count. These doc_events run
after any of those records changes, whether by a button, a form, Log Meeting, an import or an
undo, and:

- clear the cached totals and the changed company's panel cache;
- close any open Needs Checking item the change has answered (central/actions.py), each with a
  Company Event saying it was closed automatically and why;
- once the change is committed, do it again, so nothing cached while it was saving survives, and
  send one realtime event ("vo_numbers_changed") with only the teams involved and what changed,
  so open pages refresh their numbers by themselves (public/js/live.js). One event per commit;
  the pages debounce bursts.

Bulk imports skip it per row and call recompute.recompute_many once at the end."""

import frappe

from vertex_outreach import company_groups

PANEL_CACHE = "vo_panel"  # one redis hash per company: {user: {"at", "data"}}
REALTIME_EVENT = "vo_numbers_changed"


def panel_key(main: str) -> str:
	return f"{PANEL_CACHE}:{main}"


def clear_panel(main: str):
	frappe.cache.delete_value(panel_key(main))


def _bulk() -> bool:
	return bool(frappe.flags.vo_central_import or frappe.flags.in_import or frappe.flags.in_migrate
		or frappe.flags.in_install)


def touch(lead: str | None, what: str = "", recompute: bool = True):
	"""Record that `lead`'s company changed: work its derived fields out again (central/recompute.py),
	and clear what depends on it now and after the commit."""
	if not lead or _bulk():
		return
	if recompute:
		from vertex_outreach.central.recompute import recompute_company

		recompute_company(lead)
	from vertex_outreach.operations import metrics

	changed = getattr(frappe.local, "vo_changed", None)
	if changed is None:
		changed = frappe.local.vo_changed = {}
		frappe.db.after_commit.add(_after_commit)
		frappe.db.after_rollback.add(_forget)
	metrics.clear_cache()
	bump_todo()
	main = company_groups.main_of(lead) or lead
	clear_panel(main)
	if lead != main:
		clear_panel(lead)
	changed.setdefault(main, set())
	if what:
		changed[main].add(what)


def _forget():
	frappe.local.vo_changed = None


def _after_commit():
	from vertex_outreach.operations import metrics

	changed = getattr(frappe.local, "vo_changed", None) or {}
	frappe.local.vo_changed = None
	if not changed:
		return
	metrics.clear_cache()
	bump_todo()
	for main in changed:
		clear_panel(main)
	notify(changed)


TODO_GEN = "vo_todo_gen"


def bump_todo():
	"""Every cached To do (central/todo.py) is stale from now: any change to any company moves the generation
	on, so the next request works the cards out again (P3)."""
	try:
		frappe.cache.incrby(TODO_GEN, 1)
	except Exception:
		frappe.cache.delete_value(TODO_GEN)


def todo_gen() -> int:
	try:
		return int(frappe.cache.get(TODO_GEN) or 0)
	except Exception:
		return 0


def notify(changed: dict[str, set]):
	"""The open pages' cue to refresh: team names and kinds of change only, never a company,
	person, email or phone (every signed-in user gets it; each page then asks the server, which
	checks what that user may see)."""
	try:
		teams = {t for t in frappe.get_all("Outreach Contact", filters={"name": ["in", list(changed)]},
			pluck="owner_team") if t}
		what = sorted({w for ws in changed.values() for w in ws} or {"company"})
		frappe.publish_realtime(REALTIME_EVENT, {"teams": sorted(teams), "what": what}, after_commit=False)
	except Exception:
		# numbers still refresh on the 60-second fallback; a lost socket never breaks a save
		frappe.log_error(title="vertex_outreach realtime")


# doc_events
# ----------


def _answered(doctype: str, doc, method):
	"""Close the open needs-checking items this change has answered (central/actions.py)."""
	if method in ("on_trash", "after_delete") or _bulk():
		return
	from vertex_outreach.central import actions

	actions.on_change(doctype, doc)


def on_company(doc, method=None):
	if method != "after_delete" and not _bulk():
		from vertex_outreach.central.recompute import recompute_company

		# keep the caller's copy in step, so a second save doesn't write old values back
		for field, value in recompute_company(doc.name).items():
			doc.set(field, value)
	touch(doc.name, "company", recompute=method == "after_delete")
	if doc.get("company_group"):
		touch(doc.company_group, "company")
	_answered("Outreach Contact", doc, method)


def on_meeting(doc, method=None):
	touch(doc.get("lead"), "meeting")
	_answered("Meeting Log", doc, method)


def on_win(doc, method=None):
	touch(doc.get("partner"), "win")
	_answered("Partner Win", doc, method)


def on_event(doc, method=None):
	touch(doc.get("lead"), "event")
	_answered("Company Event", doc, method)


def on_check(doc, method=None):
	# an item opened or answered changes counts, not the company: a new item is never closed on the spot
	touch(doc.get("lead"), "check", recompute=False)
