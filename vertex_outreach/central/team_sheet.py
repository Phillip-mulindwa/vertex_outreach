# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Team sheet update: the "Partner list by group" workbook the VA pairs keep (a Summary tab and
one tab per VA pair, header on row 2) brought into the companies the system already has.

Each tab belongs to the team whose VA pair (Team.va_team) has the tab's name. A row finds its
company by any email in its Email cell, then by a phone in its Phone cell; a row that finds
nothing is listed as not found, and no company is ever created. Matched companies get the
sheet's SLA sent / Signed / Portal, SLA ref, MCL No., meeting figures, next meeting and latest
note, only ever moving forward: a sheet that says less than the system is a conflict, never a
change. Signed with no SLA ref is accepted, marked "Confirmed by team, no SLA ref" and checked by
Legal. Owners: an unassigned company on exactly one tab goes to that tab's team; any other
company keeps its owner, and the other teams are recorded as "also met by" with an ownership
check for Operations.

Every change is stamped "Team sheet <date>" and logged on the company's timeline. Signed and
portal wins from a sheet are imported wins: they never count towards goals, standings or today's
targets. A dry run does everything and rolls it back; running the same sheet twice changes
nothing.
"""

import re
from collections import defaultdict
from datetime import date, datetime

import frappe
from frappe import _
from frappe.utils import cint, getdate

from vertex_outreach import company_groups
from vertex_outreach.central.constants import (
	ACTIVE_PARTNER,
	BASIS_MET,
	CHECK,
	CONTACT,
	MET,
	OPERATIONS,
	OWNER_TEAM,
	PARTNER_WIN,
	PORTAL_ACTIVE_STATUS,
	SLA_SENT,
	SLA_SIGNED_STATUS,
	STATUS_PATH,
	UNASSIGNED,
)
from vertex_outreach.central.owner import advance_status, log_event, owner_label, set_owner

SLA_WIN, PORTAL_WIN = "SLA signed", "Portal access given"
WIN_SOURCE = "Team sheet"
NO_REF = "Confirmed by team, no SLA ref"
PORTAL_ACTIVE = "Account activated"
SLA_LEVEL = {"Sent": 1, "Rejected": 1, "Signed": 2}
REQUIRED_COLUMNS = ("Company", "Email", "Phone", "SLA sent", "Signed", "Portal")
DATE_RE = re.compile(r"updated\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})", re.IGNORECASE)
EMAIL_RE = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"\+?\(?\+?\d[\d\s().-]{5,}\d")
CATEGORIES = ("newly_signed", "portal_given", "updated", "assigned", "conflicts", "not_found", "ownership_checks",
	"legal_checks")
LEAD_FIELDS = ["name", "company_group", "email", "whatsapp"]
COMPANY_FIELDS = ["name", "organization", "vertex_id", "owner_type", "owner_team", "company_status", "sla_status",
	"portal_status", "sla_ref", "sla_confirmation", "mcl_no", "legacy_cc_no", "also_met_by", "ownership_check",
	"ownership_check_reason", "sheet_meetings", "sheet_no_shows", "sheet_first_meeting", "sheet_last_meeting",
	"sheet_last_meeting_type", "sheet_next_meeting", "latest_note"]


# Reading the workbook
# --------------------


def text(value) -> str:
	if value is None:
		return ""
	if isinstance(value, float) and value.is_integer():
		value = int(value)
	return re.sub(r"\s+", " ", str(value)).strip()


def yes_no(value) -> bool | None:
	"""True for Yes, False for No, None for a blank (nothing known)."""
	v = text(value).lower()
	if v in ("yes", "y", "true", "1", "✓"):
		return True
	if v in ("no", "n", "false", "0"):
		return False
	return None


def to_date(value) -> date | None:
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	v = text(value)
	if not v:
		return None
	for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y", "%d %B %Y"):
		try:
			return datetime.strptime(v, fmt).date()
		except ValueError:
			continue
	return None


def to_int(value) -> int | None:
	v = text(value)
	return cint(v) if re.fullmatch(r"\d+", v) else None


def norm_tab(name: str) -> str:
	return re.sub(r"\s+", " ", (name or "").lower().replace(" and ", " & ")).strip()


def read_sheet(path: str) -> dict:
	"""{"date", "tabs": {tab: [row]}, "skipped_tabs": [...]} from the workbook."""
	import openpyxl

	try:
		wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
	except Exception:
		frappe.throw(_("This is not an Excel workbook (.xlsx)."), title=_("Wrong file"))
	sheet_date, tabs, skipped = None, {}, []
	for ws in wb.worksheets:
		rows = list(ws.iter_rows(values_only=True))
		for r in rows[:3]:
			for cell in r or ():
				if not sheet_date and (m := DATE_RE.search(text(cell))):
					sheet_date = to_date(m.group(1))
		header_at = next((i for i, r in enumerate(rows[:6]) if r and {"Company", "Email"} <= {text(c) for c in r}), None)
		if header_at is None:
			if norm_tab(ws.title) != "summary":
				skipped.append({"tab": ws.title, "why": _("no header row with Company and Email")})
			continue
		header = [text(c) for c in rows[header_at]]
		missing = [c for c in REQUIRED_COLUMNS if c not in header]
		if missing:
			skipped.append({"tab": ws.title, "why": _("missing columns: {0}").format(", ".join(missing))})
			continue
		data = []
		for n, r in enumerate(rows[header_at + 1:], start=header_at + 2):
			if not r or not any(text(c) for c in r):
				continue
			row = {h: r[i] if i < len(r) else None for i, h in enumerate(header) if h}
			row["_row"] = n
			row["_tab"] = ws.title
			data.append(row)
		tabs[ws.title] = data
	wb.close()
	return {"date": sheet_date, "tabs": tabs, "skipped_tabs": skipped}


def sheet_label(day: date) -> str:
	return f"{day.day} {day.strftime('%b %Y')}"


# The update
# ----------


class TeamSheet:
	def __init__(self, sheet: dict, dry_run: bool):
		self.dry_run = dry_run
		self.date = sheet["date"] or getdate()
		self.source = _("Team sheet {0}").format(sheet_label(self.date))
		self.tabs = sheet["tabs"]
		self.teams = {norm_tab(t.va_team): t.name for t in frappe.get_all("Team", filters={"va_team": ["is", "set"]},
			fields=["name", "va_team"])}
		from vertex_outreach.operations.setup import team_labels

		self.labels = team_labels()
		self.report = {
			"kind": "Team sheet update",
			"dry_run": dry_run,
			"sheet_date": str(self.date),
			"source": self.source,
			"tabs": [],
			"skipped_tabs": list(sheet["skipped_tabs"]),
			"teams": {},
			"totals": {},
			"notes": [] if sheet["date"] else [_("No date found in the workbook: today's date is used.")],
		}

	# report
	def team_report(self, team: str, tab: str) -> dict:
		if team not in self.report["teams"]:
			self.report["teams"][team] = {"tab": tab, "label": self.labels.get(team, team), "rows": 0,
				**{c: [] for c in CATEGORIES}}
		return self.report["teams"][team]

	def add(self, teams, category: str, company, detail: str, row=None):
		entry = {"company": company.get("organization") if company else (row or {}).get("company"),
			"vertex_id": company.get("vertex_id") if company else None, "detail": detail}
		if row:
			entry["row"] = row.get("row")
			entry["tab"] = row.get("tab")
		for team in teams:
			self.team_report(team, "")[category].append(entry)
		self.totals[category].add((entry["vertex_id"] or entry["company"] or "", detail if category in (
			"conflicts", "not_found") else ""))

	def team_label(self, team: str) -> str:
		va = frappe.get_cached_value("Team", team, "va_team")
		return f"{self.labels.get(team, team)} ({va})" if va else self.labels.get(team, team)

	# matching
	def phones_of(self, row) -> list[str]:
		from vertex_outreach.central.company import normalize_point

		out = []
		for m in PHONE_RE.findall(text(row.get("Phone"))):
			if p := normalize_point("Phone", m, text(row.get("Country")) or None):
				out.append(p)
		return list(dict.fromkeys(out))

	def emails_of(self, row) -> list[str]:
		from vertex_outreach.identifiers import normalize_email

		return list(dict.fromkeys(e for e in (normalize_email(m) for m in EMAIL_RE.findall(text(row.get("Email"))))
			if e))

	def match_all(self, rows):
		from vertex_outreach.contacts import find_leads

		emails = {e for r in rows for e in r["_emails"]}
		phones = {p for r in rows for p in r["_phones"]}
		by_email, by_phone = find_leads(sorted(emails), sorted(phones), fields=LEAD_FIELDS)
		mains = {}

		def main(lead):
			return lead.company_group or lead.name

		for r in rows:
			by_e = {main(by_email[e]) for e in r["_emails"] if e in by_email}
			by_p = {main(by_phone[p]) for p in r["_phones"] if p in by_phone}
			found = by_e or by_p
			r["_basis"] = "email" if by_e else "phone" if by_p else None
			if len(found) == 1:
				r["_main"] = next(iter(found))
			elif len(found) > 1:
				r["_several"] = sorted(found)
			for m in found:
				mains[m] = None
		return mains

	# run
	def run(self) -> dict:
		self.totals = {c: set() for c in CATEGORIES}
		rows = []
		for tab, data in self.tabs.items():
			team = self.teams.get(norm_tab(tab))
			self.report["tabs"].append({"tab": tab, "team": team, "label": self.labels.get(team, team) if team else "",
				"rows": len(data)})
			if not team:
				self.report["skipped_tabs"].append({"tab": tab, "why": _("no team has this VA pair")})
				continue
			self.team_report(team, tab)["rows"] = len(data)
			for r in data:
				r["_team"] = team
				r["_emails"] = self.emails_of(r)
				r["_phones"] = self.phones_of(r)
				rows.append(r)
		self.match_all(rows)
		by_company = defaultdict(list)
		for r in rows:
			where = {"company": text(r.get("Company")), "row": r["_row"], "tab": r["_tab"]}
			if r.get("_several"):
				names = frappe.get_all(CONTACT, filters={"name": ["in", r["_several"]]}, fields=["vertex_id",
					"organization"])
				self.add([r["_team"]], "conflicts", None, _("Matches more than one company, not linked as the same "
					"company: {0}. Not applied.").format(", ".join(f"{n.organization} ({n.vertex_id or '?'})"
					for n in names)), where)
			elif r.get("_main"):
				by_company[r["_main"]].append(r)
			else:
				why = _("no email or phone on the row") if not (r["_emails"] or r["_phones"]) else _(
					"no company has {0}").format(", ".join(r["_emails"] + r["_phones"]))
				self.add([r["_team"]], "not_found", None, why, where)
		for main in sorted(by_company, key=lambda m: by_company[m][0]["_row"]):
			self.apply(main, by_company[main])
		self.report["totals"] = {c: len(v) for c, v in self.totals.items()}
		return self.report

	# one company
	def combine(self, rows) -> dict:
		"""The company's figures from all its rows: per team the largest, then summed over teams."""
		per_team = defaultdict(list)
		for r in rows:
			per_team[r["_team"]].append(r)

		def summed(col):
			vals = [max((v for v in (to_int(r.get(col)) for r in rs) if v is not None), default=None)
				for rs in per_team.values()]
			vals = [v for v in vals if v is not None]
			return sum(vals) if vals else None

		def flag(col):
			got = [yes_no(r.get(col)) for r in rows]
			return True if True in got else False if False in got else None

		dated = [r for r in rows if to_date(r.get("Last meeting"))]
		latest = max(dated, key=lambda r: to_date(r.get("Last meeting"))) if dated else None
		noted = sorted((r for r in rows if text(r.get("Latest note"))),
			key=lambda r: to_date(r.get("Last meeting")) or date.min, reverse=True)
		firsts = [d for d in (to_date(r.get("First meeting")) for r in rows) if d]
		nexts = [d for d in (to_date(r.get("Next meeting")) for r in rows) if d]
		refs = list(dict.fromkeys(text(r.get("SLA ref")) for r in rows if text(r.get("SLA ref"))))
		mcls = list(dict.fromkeys(text(r.get("MCL No.")) for r in rows if text(r.get("MCL No."))))
		return {
			"teams": list(dict.fromkeys(r["_team"] for r in rows)),
			"sent": flag("SLA sent"),
			"signed": flag("Signed"),
			"portal": flag("Portal"),
			"refs": refs,
			"mcls": mcls,
			"meetings": summed("Meetings"),
			"no_shows": summed("No-shows"),
			"first": min(firsts) if firsts else None,
			"last": to_date(latest.get("Last meeting")) if latest else None,
			"last_type": text(latest.get("Last meeting type")) if latest else "",
			"next": min(nexts) if nexts else None,
			"note": text(noted[0].get("Latest note"))[:1000] if noted else "",
			"mcl_team": sorted({text(r.get("Team in Master Client List")) for r in rows
				if text(r.get("Team in Master Client List"))}),
		}

	def apply(self, main: str, rows):
		from vertex_outreach.operations.distribute import credited_win

		s = self.combine(rows)
		teams = s["teams"]
		c = frappe.db.get_value(CONTACT, main, COMPANY_FIELDS, as_dict=True)
		where = {"company": c.organization, "row": rows[0]["_row"], "tab": rows[0]["_tab"]}
		updates, changes = {}, []
		touched = set()

		def conflict(detail):
			self.add(teams, "conflicts", c, detail, where)

		# owner first: a win made below is credited to the company's team
		self.ownership(main, c, s, where)
		c = frappe.db.get_value(CONTACT, main, COMPANY_FIELDS, as_dict=True)

		# SLA
		sla_win = credited_win(main, SLA_WIN)
		level = max(SLA_LEVEL.get(c.sla_status or "", 0), 2 if sla_win else 0)
		sheet_level = 2 if s["signed"] else 1 if s["sent"] else 0
		if sheet_level > level:
			new_status = "Signed" if sheet_level == 2 else "Sent"
			updates.update({"sla_status": new_status, "sla_source": self.source})
			changes.append(_("SLA: {0} → {1}").format(c.sla_status or _("none"), new_status))
			if sheet_level == 2:
				self.add(teams, "newly_signed", c, _("SLA signed{0}").format(
					f" ({s['refs'][0]})" if s["refs"] else _(" (no SLA ref)")), where)
				if not sla_win:
					self.win(main, SLA_WIN, teams, c)
			else:
				touched.add("SLA sent")
		if s["signed"] is False and level == 2:
			conflict(_("The sheet says not signed; the system has the SLA signed{0}. Kept.").format(
				f" ({sla_win.name})" if sla_win else ""))
		elif s["sent"] is False and level >= 1:
			conflict(_("The sheet says the SLA was not sent; the system has it {0}. Kept.").format(
				_(c.sla_status or "signed")))

		# SLA ref
		if len(s["refs"]) > 1:
			conflict(_("Several SLA refs on the sheet: {0}. None applied.").format(", ".join(s["refs"])))
		elif s["refs"]:
			ref = s["refs"][0]
			if not c.sla_ref:
				updates["sla_ref"] = ref
				changes.append(_("SLA ref: {0}").format(ref))
				if c.sla_confirmation == NO_REF:
					updates["sla_confirmation"] = None
				touched.add("SLA ref")
			elif norm_tab(c.sla_ref) != norm_tab(ref):
				conflict(_("SLA ref: the sheet has {0}, the system {1}. Kept.").format(ref, c.sla_ref))
		elif s["signed"] and not c.sla_ref:
			if c.sla_confirmation != NO_REF:
				updates["sla_confirmation"] = NO_REF
				changes.append(_("SLA: {0}").format(NO_REF))
			if self.legal_check(main, c, s, where):
				touched.add("SLA confirmation")

		# portal
		portal_win = credited_win(main, PORTAL_WIN)
		portal_now = c.portal_status == PORTAL_ACTIVE or bool(portal_win)
		if s["portal"] and not portal_now:
			updates.update({"portal_status": PORTAL_ACTIVE, "portal_source": self.source})
			changes.append(_("Portal: {0} → {1}").format(c.portal_status or _("none"), PORTAL_ACTIVE))
			self.add(teams, "portal_given", c, _("Portal access given"), where)
			if not portal_win:
				self.win(main, PORTAL_WIN, teams, c)
		elif s["portal"] is False and portal_now:
			conflict(_("The sheet says no portal; the system has portal access ({0}). Kept.").format(
				portal_win.name if portal_win else c.portal_status))

		# MCL No.
		if len(s["mcls"]) == 1:
			mcl = s["mcls"][0]
			if not c.mcl_no:
				updates["mcl_no"] = mcl
				changes.append(_("MCL No.: {0}").format(mcl))
				touched.add("MCL No.")
			elif c.mcl_no != mcl:
				conflict(_("MCL No.: the sheet has {0}, the system {1}. Kept.").format(mcl, c.mcl_no))
			# the export's CC number may hold several, e.g. "36 | 87": one of them is enough
			if c.legacy_cc_no and mcl not in re.split(r"\s*[|,;/]\s*", text(c.legacy_cc_no)):
				conflict(_("MCL No. {0} differs from the export's CC number {1} (both kept).").format(mcl,
					c.legacy_cc_no))
		elif len(s["mcls"]) > 1:
			conflict(_("Several MCL numbers on the sheet: {0}. None applied.").format(", ".join(s["mcls"])))

		# meeting figures: never backwards
		self.figure(c, "sheet_meetings", s["meetings"], _("Meetings"), updates, changes, touched, conflict, up=True)
		self.figure(c, "sheet_no_shows", s["no_shows"], _("No-shows"), updates, changes, touched, conflict, up=True)
		self.figure(c, "sheet_first_meeting", s["first"], _("First meeting"), updates, changes, touched, conflict,
			up=False)
		if s["last"]:
			current = getdate(c.sheet_last_meeting) if c.sheet_last_meeting else None
			if not current or s["last"] > current:
				updates.update({"sheet_last_meeting": s["last"], "sheet_last_meeting_type": s["last_type"] or None})
				changes.append(_("Last meeting: {0}{1}").format(s["last"].strftime("%d/%m/%Y"),
					f" ({s['last_type']})" if s["last_type"] else ""))
				touched.add(_("Last meeting"))
			elif s["last"] < current:
				conflict(_("Last meeting: the sheet has {0}, the system {1}. Kept.").format(
					s["last"].strftime("%d/%m/%Y"), current.strftime("%d/%m/%Y")))
			elif s["last_type"] and s["last_type"] != (c.sheet_last_meeting_type or ""):
				updates["sheet_last_meeting_type"] = s["last_type"]
				changes.append(_("Last meeting type: {0}").format(s["last_type"]))
				touched.add(_("Last meeting type"))
		if s["next"] and (not c.sheet_next_meeting or getdate(c.sheet_next_meeting) != s["next"]):
			updates["sheet_next_meeting"] = s["next"]
			changes.append(_("Next meeting: {0}").format(s["next"].strftime("%d/%m/%Y")))
			touched.add(_("Next meeting"))
		if s["note"] and s["note"] != (c.latest_note or ""):
			updates["latest_note"] = s["note"]
			changes.append(_("Latest note: {0}").format(s["note"]))
			touched.add(_("Latest note"))

		if updates:
			updates["team_sheet_source"] = self.source
			frappe.db.set_value(CONTACT, main, updates)

		# status: forward only
		status_before = c.company_status
		signed_now = sheet_level == 2 or level == 2
		portal_after = portal_now or bool(s["portal"])
		target = None
		if portal_after:
			target = ACTIVE_PARTNER if signed_now else PORTAL_ACTIVE_STATUS
		elif signed_now:
			target = SLA_SIGNED_STATUS
		elif sheet_level == 1 or level == 1:
			target = SLA_SENT
		elif s["meetings"]:
			target = MET
		if target:
			advance_status(main, target, self.source)
			status_after = frappe.db.get_value(CONTACT, main, "company_status")
			if status_after != status_before:
				changes.append(_("Status: {0} → {1}").format(_(status_before or STATUS_PATH[0]), _(status_after)))
				touched.add(_("Status"))

		if changes:
			log_event(main, "Team sheet update", "\n".join(changes), source=self.source, team=teams[0],
				team_text=", ".join(self.team_label(t) for t in teams))
		if touched:
			self.add(teams, "updated", c, ", ".join(sorted(touched)), where)

	def figure(self, c, field, value, label, updates, changes, touched, conflict, up: bool):
		"""A count (up=True: only grows) or a first date (up=False: only moves earlier)."""
		if value is None:
			return
		current = c.get(field)
		if isinstance(value, date):
			current = getdate(current) if current else None
			show = lambda v: v.strftime("%d/%m/%Y")  # noqa: E731
		else:
			current = cint(current) if current not in (None, "") else None
			show = str
		if current == value:
			return
		if current is None or (value > current if up else value < current):
			updates[field] = value
			changes.append(_("{0}: {1}").format(label, show(value)))
			touched.add(label)
		else:
			conflict(_("{0}: the sheet has {1}, the system {2}. Kept.").format(label, show(value), show(current)))

	def win(self, main, win_type, teams, c):
		team = c.owner_team if c.owner_type == OWNER_TEAM else teams[0]
		doc = frappe.get_doc({
			"doctype": PARTNER_WIN,
			"partner": main,
			"company": c.organization,
			"win_type": win_type,
			"win_date": self.date,
			"team": team,
			"source": WIN_SOURCE,
			"company_vertex_id": c.vertex_id,
			"is_imported": 1,
			"import_source": self.source,
			"note": _("From the team sheet of {0}. The date is the sheet's: the sheet has no date for it.").format(
				", ".join(self.team_label(t) for t in teams)),
			"review_status": "",
		})
		doc.flags.vo_import = True
		doc.flags.ignore_permissions = True
		doc.flags.ignore_mandatory = True
		doc.insert()

	def legal_check(self, main, c, s, where) -> bool:
		vid = f"TS-{c.vertex_id or main}-SLA-REF"
		if frappe.db.exists(CHECK, {"vertex_id": vid}):
			return False
		teams = s["teams"]
		doc = frappe.get_doc({
			"doctype": CHECK,
			"vertex_id": vid,
			"lead": main,
			"company": c.organization,
			"company_vertex_id": c.vertex_id,
			"kind": "SLA unclear",
			"category": _("Signed, no SLA ref"),
			"severity": "Medium",
			"problem": _("{0} marked the SLA signed on the team sheet, with no SLA ref.").format(
				", ".join(self.team_label(t) for t in teams)),
			"evidence": _("Row {0} of the {1} tab").format(where["row"], where["tab"]),
			"recommended_resolution": _("Find the signed SLA and record its ref, or say it isn't signed."),
			"owner_type": OPERATIONS,
			"for_whom": "Legal",
			"status": "Open",
			"is_imported": 1,
			"source": self.source,
		})
		doc.flags.ignore_permissions = True
		doc.insert()
		self.add(teams, "legal_checks", c, _("Signed with no SLA ref: Legal to check"), where)
		return True

	def ownership(self, main, c, s, where):
		teams = s["teams"]
		names = ", ".join(self.team_label(t) for t in teams)
		mcl = f" {_('Master Client List team')}: {', '.join(s['mcl_team'])}." if s["mcl_team"] else ""
		if c.owner_type in (None, "", UNASSIGNED):
			if len(teams) == 1:
				team = teams[0]
				set_owner(main, OWNER_TEAM, team, BASIS_MET,
					_("assigned from team sheet {0}: met by {1}").format(sheet_label(self.date), names),
					event="Assigned from team sheet", reason=self.source,
					extra={"pool_assigned_on": None, "pool_assigned_by": None, "returned_to_pool_on": None,
						"pool_reason": None})
				self.add(teams, "assigned", c, _("Unassigned → {0}").format(self.team_label(team)), where)
				return
			self.flag(main, c, teams, _("Unassigned, and on the team sheet of {0} ({1}): Operations to choose the "
				"owner.").format(names, sheet_label(self.date)) + mcl, where, also=teams)
			return
		others = [t for t in teams if not (c.owner_type == OWNER_TEAM and t == c.owner_team)]
		if others:
			self.flag(main, c, teams, _("Owned by {0}; also met by {1} on the team sheet ({2}).").format(
				owner_label(c, self.labels), ", ".join(self.team_label(t) for t in others), sheet_label(self.date))
				+ mcl, where, also=others)

	def flag(self, main, c, teams, reason, where, also):
		current = [t.strip() for t in (c.also_met_by or "").split(",") if t.strip()]
		merged = list(dict.fromkeys([*current, *also]))
		updates = {}
		if merged != current:
			updates["also_met_by"] = ", ".join(merged)
		had = c.ownership_check_reason or ""
		if not (cint(c.ownership_check) and reason in had):
			updates.update({"ownership_check": 1, "ownership_check_reason": f"{had}\n{reason}".strip() if reason not in
				had else had})
		if not updates:
			return
		frappe.db.set_value(CONTACT, main, {**updates, "team_sheet_source": self.source})
		if "ownership_check" in updates:
			log_event(main, "Added to the ownership check list", reason, source=self.source)
		self.add(teams, "ownership_checks", c, reason, where)


def run(path: str, dry_run: bool = True) -> dict:
	"""Apply (or dry-run) the team sheet at `path`. Returns the report."""
	from vertex_outreach.central.importer import no_commits
	from vertex_outreach.operations import metrics

	update = TeamSheet(read_sheet(path), bool(dry_run))
	if not dry_run:
		report = update.run()
		metrics.clear_cache()
		return report
	savepoint = "vo_team_sheet_dry_run"
	frappe.db.savepoint(savepoint)
	try:
		with no_commits():
			report = update.run()
	finally:
		frappe.db.rollback(save_point=savepoint)
	metrics.clear_cache()
	report["notes"].append(_("Dry run: everything above was rolled back, nothing was saved."))
	return report
