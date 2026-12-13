# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The link to vertex_inventory, with no hard dependency.

Outreach works the same without vertex_inventory. Nothing here imports it: whether it is installed
comes from frappe.get_installed_apps(), and its summary is read by name through its whitelisted
vertex_inventory.api.dashboard_summary, whose own rules decide who sees what (inventory managers and
approvers everything, an inventory team lead their own team, everyone else refused). Any failure
or refusal simply hides the inventory parts.
"""

import frappe
from frappe import _

from vertex_outreach.operations.setup import display_team

INVENTORY_APP = "vertex_inventory"
SUMMARY = "vertex_inventory.api.dashboard_summary"
DEVICES_PAGE = "devices"
OVERVIEW_PAGE = "inventory-overview"
TEAM_KIT_PAGE = "team-kit"
# who gets "Devices" in the rail (and only if the desk lets them open the page)
DEVICES_ROLES = (
	"Operations Director", "Team Lead", "System Manager",
	"Inventory Manager", "Inventory Clerk", "Inventory Approver", "Inventory Team Lead",
)


def installed() -> bool:
	return INVENTORY_APP in frappe.get_installed_apps()


def boot(bootinfo):
	"""boot_session: bootinfo["inventory"] tells the pages whether to show the inventory links.

	{"installed": bool, "devices": bool (the rail link), "overview": bool, "team_kit": bool}. Each page
	link is offered only when the desk would open it for this user (page_info)."""
	pages = bootinfo.get("page_info") or {}
	on = installed()
	roles = set(frappe.get_roles())
	bootinfo["inventory"] = {
		"installed": on,
		"devices": on and bool(roles & set(DEVICES_ROLES)) and DEVICES_PAGE in pages,
		"overview": on and OVERVIEW_PAGE in pages,
		"team_kit": on and TEAM_KIT_PAGE in pages,
	}


def summary() -> dict | None:
	"""vertex_inventory's dashboard summary for this user, or None: not installed, refused or failed.
	A refusal leaves no message behind for the browser."""
	if not installed():
		return None
	try:
		data = frappe.get_attr(SUMMARY)()
	except frappe.PermissionError:
		frappe.clear_messages()
		return None
	except Exception:
		# anything else is a fault: the card hides and System health lists it (K1); deferred, as this
		# runs in GET requests
		frappe.clear_messages()
		from vertex_outreach.central.system_health import INVENTORY_TITLE

		frappe.log_error(title=f"{INVENTORY_TITLE}: dashboard summary", defer_insert=True)
		return None
	return data if isinstance(data, dict) else None


def _plural(n: int, word: str) -> str:
	"""6 phones / 1 laptop, from a category name ("Phones", "Laptops", "Mi-Fi")."""
	word = (word or "").strip().lower()
	if n == 1 and word.endswith("s") and not word.endswith("ss"):
		word = word[:-1]
	elif n != 1 and not word.endswith("s"):
		word += "s"
	return f"{n} {word}"


def card_from(data: dict | None) -> dict | None:
	"""The Ops Dashboard's "Gadgets" card from a dashboard_summary answer (None hides the card)."""
	if not data:
		return None
	gadgets = [
		{"label": c.get("category") or "", "total": c.get("total") or 0, "with_people": c.get("with_people") or 0,
			"store": c.get("store") or 0, "missing": c.get("missing") or 0}
		for c in ((data.get("gadgets") or {}).get("categories") or []) if c.get("total")
	]
	missing = data.get("missing") or []
	rate = data.get("block_rate") or {}
	this_month = sum(t.get("this_month") or 0 for t in rate.get("teams") or [])
	last_month = sum(t.get("last_month") or 0 for t in rate.get("teams") or [])
	lines = data.get("lines") or {}
	return {
		"gadgets": gadgets,
		"personal_phones": (data.get("gadgets") or {}).get("personal_phones_with_esims") or 0,
		"missing_count": len(missing),
		"missing": [f"{m.get('person') or _('Office / store')} — {m.get('reason') or ''}".strip(" —") for m in missing[:3]],
		"blocked": lines.get("blocked") or 0,
		"at_risk": lines.get("at_risk") or 0,
		"blocks": {
			"this_month": this_month, "last_month": last_month,
			"this_label": rate.get("this_month") or "", "last_label": rate.get("last_month") or "",
			"trend": "up" if this_month > last_month else "down" if this_month < last_month else "same",
		},
		"links": {"devices": f"/app/{DEVICES_PAGE}", "overview": f"/app/{OVERVIEW_PAGE}"},
	}


@frappe.whitelist()
def gadgets_card() -> dict | None:
	"""The Ops Dashboard's Gadgets card, or None (the card is hidden)."""
	return card_from(summary())


def team_line_from(data: dict | None) -> dict | None:
	"""A team lead's "Your team's devices" line on My Work: only for a summary scoped to one team.

	{"text": "Jude's team · 6 phones · all accounted for", "url": "/app/team-kit"}"""
	if not data or not data.get("team"):
		return None
	cats = [c for c in ((data.get("gadgets") or {}).get("categories") or []) if c.get("total")]
	parts = [display_team(data["team"]) or data["team"]]
	parts += [_plural(c["total"], c.get("category") or _("gadget")) for c in cats] or [_("no gadgets yet")]
	missing = len(data.get("missing") or [])
	parts.append(_("all accounted for") if not missing else _("{0} missing right now").format(missing))
	return {"text": " · ".join(parts), "missing": missing, "url": f"/app/{TEAM_KIT_PAGE}"}


LINE_SECONDS = 30


def team_line() -> dict | None:
	"""My Work's one Devices line. Inventory's summary takes ~0.4 s on the live data, so it is kept 30 s per
	person (a change in inventory shows within 30 s; inventory has no hook into our cache)."""
	if frappe.flags.in_test:
		return team_line_from(summary())
	key = f"vo_inventory_line|{frappe.session.user}|{frappe.local.lang}"
	hit = frappe.cache.get_value(key, expires=True)
	if hit is None:
		hit = {"line": team_line_from(summary())}
		frappe.cache.set_value(key, hit, expires_in_sec=LINE_SECONDS)
	return hit["line"]
