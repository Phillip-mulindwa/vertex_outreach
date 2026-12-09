# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Operations' conflicts in one place: one row per company that has

- been met by more than one team (also_met_by),
- an open Ownership / duplicate / conflict Needs Checking item (including import conflicts, where
  the live data disagreed with the import),
- the ownership-check flag (a team logged a held meeting with a company someone else owns), or
- a duplicate claim waiting for review (two teams claimed the same SLA or portal).

Each row answers in one click: Keep with <owner>, Move to <team>, Give to Operations, Not a
problem; duplicate claims keep the first or give it to the new claim; possible duplicate records
open the company page to be linked as one. Every answer closes the company's ownership items and
flag, is logged on the company with who and why, and moves the company between the teams' numbers
at once (the shared after-change hook)."""

import frappe
from frappe import _
from frappe.utils import getdate, now_datetime

from vertex_outreach import company_groups
from vertex_outreach.central import actions, changes
from vertex_outreach.central.constants import CHECK, CHECK_NOT_A_PROBLEM, CHECK_OPEN, CHECK_RESOLVED, CONTACT
from vertex_outreach.central.owner import is_manager, log_event, owner_line

KEEP, MOVE, TO_OPERATIONS, NOT_A_PROBLEM = "keep_owner", "move", "to_operations", "not_a_problem"
DUPLICATE_WORDS = ("duplicate", "alias")
CACHE_KEY = "vo_conflicts_count"


def _labels():
	from vertex_outreach.operations.setup import team_labels

	return team_labels()


def _only_managers():
	if not is_manager():
		raise frappe.PermissionError(_("Only Operations see conflicts."))


def _also_met(value) -> list[str]:
	return [t.strip() for t in (value or "").split(",") if t.strip()]


def conflict_companies() -> dict[str, dict]:
	"""{main: {"reasons": set, "items": [rows], "claims": [rows]}} for every company in conflict."""
	out: dict[str, dict] = {}

	def add(lead, reason):
		if not lead:
			return None
		main = company_groups.main_of(lead) or lead
		row = out.setdefault(main, {"reasons": set(), "items": [], "claims": []})
		row["reasons"].add(reason)
		return row

	for c in frappe.db.sql(f"""select `name`, `owner_team`, `also_met_by`, `conflict_settled_teams` from `tab{CONTACT}`
		where ifnull(`also_met_by`, '') != '' and ifnull(`not_a_company`, 0) = 0""", as_dict=True):  # noqa: S608
		settled = set(_also_met(c.conflict_settled_teams))
		teams = [t for t in _also_met(c.also_met_by) if t != c.owner_team and t not in settled]
		if teams:
			add(c.name, "met_by_teams")
	for name in frappe.get_all(CONTACT, filters={"ownership_check": 1, "not_a_company": 0}, pluck="name"):
		add(name, "ownership_check")
	for r in actions.open_rows():
		if actions.item_type(r) in actions.OPERATIONS_TYPES:
			row = add(r.lead, "duplicate" if any(w in (r.category or "").lower() for w in DUPLICATE_WORDS)
				else "import_conflict" if "conflict" in actions._text(r) else "ownership_item")
			if row is not None:
				row["items"].append(r)
	for w in frappe.get_all("Partner Win", filters={"review_status": "Pending review", "removed_from_source": 0},
		fields=["name", "partner", "company", "win_type", "win_date", "credited_to", "team", "duplicate_of",
			"claim_reason"]):
		row = add(w.partner, "duplicate_claim")
		if row is not None:
			row["claims"].append(w)
	return out


def count() -> int:
	"""For the Operations Dashboard badge, cached with the totals (cleared by any change)."""
	from vertex_outreach.operations import metrics

	return metrics.cached(metrics.cache_key("conflicts_count"), lambda: len(conflict_companies()))


REASON_TEXT = {
	"met_by_teams": "Met by more than one team",
	"ownership_check": "A team met a company someone else owns",
	"ownership_item": "Ownership question",
	"duplicate": "Possible duplicate record",
	"import_conflict": "The import disagreed with what was here",
	"duplicate_claim": "Two claims for the same win",
}


@frappe.whitelist()
def get_conflicts() -> dict:
	_only_managers()
	found = conflict_companies()
	labels = _labels()
	heads = {c.name: c for c in frappe.get_all(CONTACT, filters={"name": ["in", list(found) or [""]]},
		fields=["name", "vertex_id", "organization", "country", "owner_type", "owner_team", "owner_basis",
			"also_met_by", "ownership_check"])}
	names = frappe._dict()
	users = {w.credited_to for x in found.values() for w in x["claims"]}
	for u in frappe.get_all("User", filters={"name": ["in", list(users) or [""]]}, fields=["name", "full_name"]):
		names[u.name] = u.full_name or u.name
	rows = []
	for main, x in found.items():
		h = heads.get(main)
		if not h:
			continue
		met = [t for t in dict.fromkeys([*( [h.owner_team] if h.owner_team else []), *_also_met(h.also_met_by)])]
		met += [t for t in actions.candidate_teams(frappe._dict(category="", problem="", evidence="",
			recommended_resolution="", owner_team=None), frappe._dict(name=main)) if t not in met]
		met += [w.team for w in x["claims"] if w.team and w.team not in met]
		current = h.owner_team if h.owner_type == "Team" else None
		buttons = []
		if h.owner_type in ("Team", "Operations"):
			buttons.append({"action": KEEP, "label": _("Keep with {0}").format(owner_line(h, labels))})
		buttons += [{"action": MOVE, "value": t, "label": _("Move to {0}").format(labels.get(t, t))}
			for t in met if t != current and frappe.db.exists("Team", t)]
		if h.owner_type != "Operations":
			buttons.append({"action": TO_OPERATIONS, "label": _("Give to Operations")})
		buttons.append({"action": NOT_A_PROBLEM, "label": _("Not a problem")})
		rows.append({
			"id": main,
			"vertex_id": h.vertex_id or "",
			"company": h.organization or "",
			"country": h.country or "",
			"owner": owner_line(h, labels),
			"teams": [labels.get(t, t) for t in met],
			"reasons": [_(REASON_TEXT[r]) for r in sorted(x["reasons"])],
			"duplicate": "duplicate" in x["reasons"],
			"items": [{"name": r.name, "problem": r.problem or "", "category": r.category or "",
				"severity": r.severity} for r in x["items"]],
			"claims": [{"name": w.name, "what": _(w.win_type), "date": str(w.win_date), "by": names.get(w.credited_to,
				w.credited_to), "team": labels.get(w.team, w.team or ""), "reason": w.claim_reason or ""}
				for w in x["claims"]],
			"buttons": buttons,
		})
	rows.sort(key=lambda r: (-len(r["reasons"]), r["company"].lower()))
	return {"rows": rows, "count": len(rows)}


def _close_items(main: str, what: str, status: str, note: str):
	"""Close the company's open ownership items with the same answer."""
	for r in actions.open_rows(leads=company_groups.members(main) or [main]):
		if actions.item_type(r) not in actions.OPERATIONS_TYPES:
			continue
		doc = frappe.get_doc(CHECK, r.name)
		doc.update({"status": status, "resolved_by": frappe.session.user, "resolved_on": now_datetime(),
			"resolution_reason": (what + (f" ({note})" if note else ""))[:1000], "action_taken": "Conflicts"})
		doc.save(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def resolve_conflict(id: str, action: str, team: str | None = None, note: str | None = None) -> dict:  # noqa: A002
	"""One answer for the whole company: owner kept or moved, its ownership items and flag closed."""
	from vertex_outreach.central.constants import BASIS_MANAGER, OPERATIONS, OWNER_TEAM

	_only_managers()
	if action not in (KEEP, MOVE, TO_OPERATIONS, NOT_A_PROBLEM):
		frappe.throw(_("Unknown answer."))
	main = company_groups.main_of(id) or id
	if not frappe.db.exists(CONTACT, main):
		raise frappe.DoesNotExistError
	note = (note or "").strip()
	labels = _labels()
	head = frappe.db.get_value(CONTACT, main, ["owner_type", "owner_team", "owner_basis", "also_met_by",
		"conflict_settled_teams"], as_dict=True)
	if action == MOVE and not (team and frappe.db.exists("Team", team)):
		frappe.throw(_("Choose the team."))
	values = {"ownership_check": 0}
	if action in (KEEP, NOT_A_PROBLEM):
		what = _("Kept with {0}").format(owner_line(head, labels)) if action == KEEP else _("Not a problem")
	else:
		new_type, new_team = (OWNER_TEAM, team) if action == MOVE else (OPERATIONS, None)
		who = frappe.utils.get_fullname(frappe.session.user)
		values.update({"owner_type": new_type, "owner_team": new_team, "owner_basis": BASIS_MANAGER,
			"owner_since": getdate(now_datetime()),
			"owner_evidence": _("changed by {0} on {1}: {2}").format(who, now_datetime().strftime("%d/%m/%Y"),
				note or _("Conflicts"))})
		after = frappe._dict(head, owner_type=new_type, owner_team=new_team)
		what = _("{0} → {1}").format(owner_line(head, labels), owner_line(after, labels))
		# the team it leaves stays on record as having met the company (added, never removed)
		if head.owner_type == "Team" and head.owner_team and head.owner_team != new_team:
			values["also_met_by"] = ", ".join(dict.fromkeys([*_also_met(head.also_met_by), head.owner_team]))
	# every team that met it is now settled: it leaves the list until another team meets it
	met_now = values.get("also_met_by", head.also_met_by)
	values["conflict_settled_teams"] = ", ".join(dict.fromkeys([*_also_met(head.conflict_settled_teams),
		*_also_met(met_now)])) or None
	if action in (KEEP, NOT_A_PROBLEM):
		log_event(main, "Conflict settled", what, note)
	else:
		log_event(main, "Owner changed", what, note or _("Conflicts"))
	frappe.db.set_value(CONTACT, main, values, update_modified=False)
	_close_items(main, what, CHECK_NOT_A_PROBLEM if action == NOT_A_PROBLEM else CHECK_RESOLVED, note)
	changes.touch(main, "owner")
	return {"ok": True, "message": what}


@frappe.whitelist(methods=["POST"])
def decide_claim(name: str, keep_first: int | str = 1, note: str | None = None) -> dict:
	"""A duplicate claim: keep the first win (reject the claim) or give it to the claim (approve)."""
	from vertex_outreach.vertex_outreach.doctype.partner_win.partner_win import review_claim

	_only_managers()
	keep_first = frappe.utils.cint(keep_first)
	reason = (note or "").strip() or (_("Kept the first claim") if keep_first else _("Given to the new claim"))
	result = review_claim(name, "Rejected" if keep_first else "Approved", reason)
	partner = frappe.db.get_value("Partner Win", name, "partner")
	if partner:
		changes.touch(partner, "win")
	return {"ok": True, "message": (result or {}).get("message") or reason}
