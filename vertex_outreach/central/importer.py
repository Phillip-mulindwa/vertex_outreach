# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Import the cleaned partner data export (CSV files 00-14) into the central company database.

    bench --site <site> execute vertex_outreach.central.import_v2 \\
        --kwargs "{'path': '/home/frappe/vertex_data/v2', 'dry_run': True}"

or from the Import data page (an uploaded export zip, run as a background job).

Rules
- Idempotent: every record is upserted by its export ID (CMP-, CON-, MTG-, INT-, SLA-, PRT-, FUP-,
  DQI-, and the archive's emails). Running it twice changes nothing the second time.
- Existing Outreach Contacts are matched by email or WhatsApp number, the same rule as Check
  Leads (contacts.find_leads). A matched record keeps everything teams entered: only blank fields
  are filled. Live meetings, wins, corrections and owners win over the export; a disagreement is
  reported, and an owner conflict goes on the Ownership check list.
- Nothing is merged or deleted. An export company whose emails and numbers are on two different
  records is matched to one and the conflict is reported (and kept as a Needs-checking item), for
  Operations to link them as the same company.
- A dry run runs exactly the same code inside a savepoint and rolls it all back, so its report is
  what the real import will do. Nothing can commit while it runs.
"""

import csv
import io
import os
import re
import zipfile
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import time

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime

from vertex_outreach import company_groups
from vertex_outreach.central.company import normalize_point
from vertex_outreach.central.constants import (
	BASIS_ASSIGNED,
	BASIS_MET,
	BASIS_OPERATIONS,
	BASIS_UNASSIGNED,
	CHECK,
	COMPANY_SERIES,
	CONTACT,
	DNC,
	EVENT,
	EVENT_SERIES,
	HELD,
	LEGAL_LABEL,
	LEGAL_TEAM_ID,
	MEETING_LOG,
	MEETING_SERIES,
	NEEDS_FOLLOW_UP,
	NEW,
	NOT_RECORDED,
	OPERATIONS,
	OPERATIONS_LABEL,
	OPS_FOLLOW_UP_EXPORT,
	OPS_TEAM_ID,
	OUTCOME_LABELS,
	OUTCOME_MAP,
	OWNER_TEAM,
	PARTNER_WIN,
	STATUS_MAP,
	STATUS_MAP_NOTES,
	UNASSIGNED,
)
from vertex_outreach.central.ids import number_of, raise_series

FILES = {
	"sources": "00_SOURCE_FILES.csv",
	"teams": "01_TEAMS.csv",
	"employees": "02_EMPLOYEES.csv",
	"companies": "03_MASTER_COMPANIES.csv",
	"contacts": "04_COMPANY_CONTACTS.csv",
	"relationships": "05_COMPANY_TEAM_RELATIONSHIPS.csv",
	"interactions": "06_INTERACTION_HISTORY.csv",
	"meetings": "07_MEETING_HISTORY.csv",
	"slas": "08_SLA_TRACKER.csv",
	"portals": "09_PARTNER_PORTAL_TRACKER.csv",
	"follow_ups": "10_FOLLOW_UP_TRACKER.csv",
	"issues": "11_DATA_QUALITY_ISSUES.csv",
	"archive": "12_ARCHIVE_REMOVED_JUNK.csv",
	"dictionary": "13_DATA_DICTIONARY.csv",
	"changes": "14_CHANGES_SINCE_v1.csv",
}
REQUIRED = ("sources", "companies", "contacts", "meetings", "interactions", "slas", "portals", "follow_ups", "issues",
	"archive")
SKIP_LIST_LIMIT = 300
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
TIME_RE = re.compile(r"(\d{1,2})[:.](\d{2})\s*(am|pm)?", re.I)
# export spellings -> ISO code (the Country names differ between Frappe versions)
COUNTRY_ALIASES = {
	"drc": "cd", "dr congo": "cd", "d.r. congo": "cd", "democratic republic of the congo": "cd",
	"côte d'ivoire": "ci", "cote d'ivoire": "ci", "côte d’ivoire": "ci", "ivory coast": "ci", "ivory cost": "ci",
	"uk": "gb", "usa": "us", "uae": "ae", "dubai": "ae", "russia": "ru", "viet nam": "vn", "south korea": "kr",
	"bolivia": "bo", "eswatini": "sz", "laos": "la", "venezuela": "ve", "cabo verde": "cv", "bali": "id",
	"guayana": "gy", "argrntina": "ar", "tajiskistan": "tj", "bangladseh": "bd", "bangladish": "bd",
	"sri-lanka": "lk",
}
COUNTRY_NOISE = re.compile(r"\b(first\s+meet\w*|meeting|time\)?)\b|[():]", re.I)
OLD_STATUS = {  # the dedupe status a company's record gets (Check Leads verdicts)
	"SLA signed": "Signed Partner",
	"Portal active": "Signed Partner",
	"Active partner": "Signed Partner",
	"Declined": "Not Interested",
	"Replied": "Replied",
}


class DryRunCommitError(Exception):
	pass


# Reading the export
# ------------------


def read_export(path: str) -> dict[str, list[dict]]:
	"""{key: rows} from a folder of the CSV files or a zip of them."""
	contents: dict[str, str] = {}
	if os.path.isdir(path):
		for key, filename in FILES.items():
			full = os.path.join(path, filename)
			if os.path.exists(full):
				with open(full, encoding="utf-8-sig") as f:
					contents[key] = f.read()
	elif zipfile.is_zipfile(path):
		with zipfile.ZipFile(path) as z:
			by_base = {os.path.basename(n): n for n in z.namelist() if not n.endswith("/")}
			for key, filename in FILES.items():
				if filename in by_base:
					contents[key] = z.read(by_base[filename]).decode("utf-8-sig")
	else:
		frappe.throw(_("{0} is neither a folder nor a zip file.").format(path))
	missing = [FILES[k] for k in REQUIRED if k not in contents]
	if missing:
		frappe.throw(_("The export is missing: {0}").format(", ".join(missing)), title=_("Incomplete export"))
	return {k: list(csv.DictReader(io.StringIO(v))) for k, v in contents.items()}


def clean(value) -> str:
	return (value or "").strip()


def date_or_none(value):
	value = clean(value)
	return getdate(value) if DATE_RE.fullmatch(value) else None


def parse_slot(text: str):
	"""The start of a slot written in UK time ("15:00–15:30", "07:30:8:00 AM"), or None. Hours
	before 07:00 without AM/PM are ambiguous and left unparsed."""
	m = TIME_RE.search(text or "")
	if not m:
		return None
	hour, minute, ampm = int(m.group(1)), int(m.group(2)), (m.group(3) or "").lower()
	if ampm == "pm" and hour < 12:
		hour += 12
	if ampm == "am" and hour == 12:
		hour = 0
	if not ampm and hour < 7:
		return None
	if hour > 23 or minute > 59:
		return None
	return time(hour, minute)


def split_pipes(text: str) -> list[str]:
	return [x.strip() for x in (text or "").split("|") if x.strip()]


# The import
# ----------


class Importer:
	def __init__(self, data: dict[str, list[dict]], dry_run: bool):
		self.data = data
		self.dry_run = dry_run
		self.report: dict = {"dry_run": dry_run, "tables": {}, "skipped": [], "conflicts": [], "notes": []}
		self.skipped_count: Counter = Counter()
		self.leads: dict[str, str] = {}  # CMP id -> Outreach Contact name
		self.companies = {r["company_id"]: r for r in data["companies"]}
		self.planned_owner: dict[str, tuple] = {}
		self.sources = {r["source_id"]: r for r in data.get("sources", [])}
		self.employees = {r["employee_id"]: r for r in data.get("employees", [])}

	# bookkeeping
	def table(self, key: str) -> Counter:
		return self.report["tables"].setdefault(key, Counter())

	def skip(self, table: str, record: str, why: str):
		self.table(table)["skipped"] += 1
		self.skipped_count[(table, why)] += 1
		if len(self.report["skipped"]) < SKIP_LIST_LIMIT:
			self.report["skipped"].append({"table": table, "record": record, "why": why})

	def conflict(self, kind: str, record: str, text: str, **extra):
		self.report["conflicts"].append({"kind": kind, "record": record, "text": text, **extra})

	# teams
	def load_teams(self):
		self.team_of = dict(frappe.get_all("Team", filters={"export_team_id": ["is", "set"]},
			fields=["export_team_id", "name"], as_list=True))
		self.va_of = dict(frappe.get_all("Team", fields=["name", "va_team"], as_list=True))
		needed = sorted({clean(r.get("owner_team_id")) for r in self.data["companies"]} - {"", OPS_TEAM_ID,
			LEGAL_TEAM_ID})
		missing = [t for t in needed if t not in self.team_of]
		if missing:
			frappe.throw(_("No Team has the export code {0}. Set it on the Team (Export team code) first.").format(
				", ".join(missing)), title=_("Teams not mapped"))
		from vertex_outreach.operations.setup import team_labels

		self.labels = team_labels()
		self.report["team_mapping"] = [
			{"export": code, "team": team, "label": self.labels.get(team, team), "va_team": self.va_of.get(team) or ""}
			for code, team in sorted(self.team_of.items())
		] + [{"export": OPS_TEAM_ID, "team": "", "label": "Operations (owner, Mercedes)", "va_team": ""},
			{"export": LEGAL_TEAM_ID, "team": "", "label": "Never an owner: kept as 'sent by Legal' on SLAs",
				"va_team": ""}]

	def team(self, team_id: str) -> str | None:
		return self.team_of.get(clean(team_id))

	def team_text(self, team_id: str) -> str:
		team_id = clean(team_id)
		if team_id == OPS_TEAM_ID:
			return OPERATIONS
		if team_id == LEGAL_TEAM_ID:
			return LEGAL_LABEL
		team = self.team(team_id)
		return self.labels.get(team, team) if team else team_id

	def as_of(self, sources: str):
		dates = [date_or_none(self.sources.get(s, {}).get("as_of")) for s in re.findall(r"SRC-\d+", sources or "")]
		dates = [d for d in dates if d]
		return max(dates) if dates else None

	# countries
	def country(self, name: str) -> str | None:
		"""The Country for the export's text, or None (the text is kept as country_as_written)."""
		name = clean(name)
		if not name:
			return None
		if not hasattr(self, "_country_cache"):
			self._country_cache = {}
			self._countries = {n.lower(): n for n in frappe.get_all("Country", pluck="name")}
			self._by_code = {c.lower(): n for n, c in frappe.get_all("Country", fields=["name", "code"], as_list=True)
				if c}
		if name in self._country_cache:
			return self._country_cache[name]
		found = None
		for text in [name, COUNTRY_NOISE.sub(" ", name), *re.split(r"[/,(]", name)]:
			text = re.sub(r"\s+", " ", text).strip(" .:-").lower()
			if not text:
				continue
			found = self._countries.get(text) or self._by_code.get(COUNTRY_ALIASES.get(text, ""))
			if not found:
				import difflib

				close = difflib.get_close_matches(text, list(self._countries), n=1, cutoff=0.88)
				found = self._countries[close[0]] if close else None
			if found:
				break
		self._country_cache[name] = found
		if not found:
			self.report.setdefault("unknown_countries", Counter())[name] += 1
		return found

	# Companies
	# ---------

	def points_of(self) -> dict[str, list[dict]]:
		points = defaultdict(list)
		for r in self.data["contacts"]:
			points[clean(r["company_id"])].append(r)
		return points

	def match_existing(self, points: dict[str, list[dict]]):
		"""{CMP: [existing records]} by email or WhatsApp (contacts.find_leads), before anything is
		written. Records already carrying a CMP ID are found by it."""
		from vertex_outreach.contacts import find_leads

		self.by_id = dict(frappe.get_all(CONTACT, filters={"vertex_id": ["like", "CMP-%"]},
			fields=["vertex_id", "name"], as_list=True))
		values: dict[str, tuple[set, set]] = {}
		for cid, row in self.companies.items():
			country = self.country(row.get("country"))
			emails, phones = set(), set()
			for kind, value in [("Email", row.get("main_email")), ("Phone", row.get("main_phone"))] + [
				(p["contact_type"], p["value"]) for p in points.get(cid, [])]:
				n = normalize_point(kind, value, country)
				if not n:
					continue
				(emails if kind == "Email" else phones).add(n)
			values[cid] = (emails, {p for p in phones if p.startswith("+")})
		all_emails = sorted({e for v in values.values() for e in v[0]})
		all_phones = sorted({p for v in values.values() for p in v[1]})
		by_email, by_phone = find_leads(all_emails, all_phones, fields=["name", "email", "whatsapp", "vertex_id", "is_imported"])
		self.values = values
		self.matches = {}
		self.email_hits: dict[str, set] = {}
		for cid, (emails, phones) in values.items():
			found = [by_email[e] for e in emails if e in by_email] + [by_phone[p] for p in phones if p in by_phone]
			self.matches[cid] = list({r.name: r for r in found}.values())
			self.email_hits[cid] = {company_groups.main_of(by_email[e].name) for e in emails if e in by_email}
		# a value seen on more than one export company is a main identifier of none but the first
		seen: dict[str, str] = {}
		self.shared = set()
		for cid in self.companies:
			for v in values[cid][0] | values[cid][1]:
				if v in seen and seen[v] != cid:
					self.shared.add(v)
				seen.setdefault(v, cid)

	def plan_owner(self, row) -> tuple[str, str | None, str, str]:
		"""(owner_type, team, basis, evidence) from the export."""
		team_id, basis_text = clean(row["owner_team_id"]), clean(row["owner_basis"])
		if team_id == OPS_TEAM_ID:
			slot = date_or_none((DATE_RE.findall(basis_text) or [""])[0])
			ev = _("only Operations (Mercedes) has met or booked them")
			if slot:
				ev += _(", first slot {0}").format(slot.strftime("%d/%m/%Y"))
			elif "Met = Yes" in basis_text:
				ev += _(" (22 Nov list: Met = Yes)")
			return OPERATIONS, None, BASIS_OPERATIONS, ev
		team = self.team(team_id)
		if team and basis_text.startswith("First held meeting"):
			day = date_or_none((DATE_RE.findall(basis_text) or [""])[0])
			mtg = (re.findall(r"MTG-\d+", basis_text) or [""])[0]
			return OWNER_TEAM, team, BASIS_MET, _("first meeting held {0} ({1})").format(
				day.strftime("%d/%m/%Y") if day else "?", mtg)
		if team:
			lst = (re.findall(r"\(([^)]*)\)", basis_text) or [basis_text])[0]
			return OWNER_TEAM, team, BASIS_ASSIGNED, _("assigned on the {0}").format(lst)
		return UNASSIGNED, None, BASIS_UNASSIGNED, _("not assigned to a team in the export")

	def pool_reason(self, row) -> str:
		teams = [t for t in split_pipes(row.get("teams_involved")) if t not in (LEGAL_TEAM_ID,)]
		if cint(row.get("meetings_booked")):
			return _("Booked by {0} but no meeting held, and on no team list").format(
				", ".join(self.team_text(t) for t in teams) or _("a team"))
		return _("Never met, booked or given to a team")

	def live_first_held(self, lead: str):
		group = company_groups.members(lead)
		return frappe.db.get_value(MEETING_LOG, {"lead": ["in", group or [""]], "is_imported": 0,
			"removed_from_source": 0, "status": HELD, "team": ["is", "set"]},
			["name", "vertex_id", "team", "meeting_date"], as_dict=True, order_by="meeting_date asc, creation asc")

	def company_values(self, row, owner) -> dict:
		cid = row["company_id"]
		export_status = clean(row["relationship_status"])
		status = STATUS_MAP.get(export_status, NEW)
		if owner[0] == UNASSIGNED:
			status = NEEDS_FOLLOW_UP
		return {
			"organization": clean(row["company_name"]) or None,
			"country": self.country(row["country"]),
			"country_as_written": clean(row["country"]) if clean(row["country"]) and (
				not self.country(row["country"]) or self.country(row["country"]).lower() != clean(row["country"]).lower())
				else None,
			"alternative_names": "\n".join(split_pipes(row.get("alternative_names"))) or None,
			"partner_type": clean(row.get("partner_type")) or None,
			"excluded_country": 1 if clean(row.get("excluded_country")) == "Yes" else 0,
			"main_contact": clean(row.get("main_contact")) or None,
			"legacy_cc_no": clean(row.get("legacy_cc_no")) or None,
			"whatsapp_group_note": clean(row.get("whatsapp_group")) or None,
			"first_contact_date": date_or_none(row.get("first_contact_date")),
			"last_activity_date": date_or_none(row.get("last_activity_date")),
			"company_status": status,
			"export_status": export_status or None,
			"sla_status": clean(row.get("sla_status")) or None,
			"portal_status": clean(row.get("portal_status")) or None,
			"verification_status": clean(row.get("verification_status")) or None,
			"name_source": clean(row.get("name_source")) or None,
			"import_source": clean(row.get("sources")) or None,
			"is_imported": 1,
			"status": OLD_STATUS.get(status, "Contacted"),
			# the dates the dedupe status shows: the export's, never the day of the import
			"last_contacted_on": date_or_none(row.get("last_activity_date")) or date_or_none(
				row.get("first_contact_date")),
			"replied_on": date_or_none(row.get("last_activity_date")) if OLD_STATUS.get(status) == "Replied" else None,
			"signed_on": date_or_none(row.get("last_activity_date")) if OLD_STATUS.get(status) == "Signed Partner"
				else None,
			"pool_reason": self.pool_reason(row) if owner[0] == UNASSIGNED else None,
			"_cid": cid,
		}

	def import_companies(self):
		t = self.table("companies")
		points = self.points_of()
		self.match_existing(points)
		claimed: dict[str, str] = {}  # existing record -> CMP that took it
		order = sorted(self.companies, key=number_of)
		for cid in order:
			row = self.companies[cid]
			t["rows"] += 1
			owner = self.plan_owner(row)
			values = self.company_values(row, owner)
			if cid in self.by_id:
				lead = self.by_id[cid]
				self.leads[cid] = lead
				t["already imported"] += 1
				changed = self.fill_blanks(lead, values, points.get(cid, []))
				t["updated" if changed else "unchanged"] += 1
				self.planned_owner[cid] = tuple(frappe.db.get_value(CONTACT, lead,
					["owner_type", "owner_team", "owner_basis"]))
				continue
			matches = [m for m in self.matches.get(cid, []) if not (m.vertex_id and m.vertex_id.startswith("CMP-")
				and m.vertex_id != cid and m.is_imported)]
			mains = list(dict.fromkeys(company_groups.main_of(m.name) for m in matches))
			mains = [m for m in mains if claimed.get(m) in (None, cid)]
			if len(mains) > 1:
				mains = self.order_mains(cid, mains)
				by_email = [m for m in mains[1:] if self.email_match(cid, m)]
				by_phone_only = [m for m in mains[1:] if m not in by_email]
				self.links.append((cid, mains[0], by_email))
				for m in by_email:
					claimed[m] = cid
				if by_phone_only:
					self.conflict("phone only", cid, _("{0} ({1}) shares only a phone number with {2}; not linked."
						).format(row["company_name"], cid, ", ".join(by_phone_only)), records=by_phone_only)
					self.extra_checks.append((cid, _("Shares a phone number with another record"), _(
						"Records {0} have this company's phone number but none of its emails. Link them as the same "
						"company if they are.").format(", ".join(by_phone_only))))
				mains = [mains[0]]
			elif self.matches.get(cid) and not mains:
				self.conflict("record taken", cid, _("{0} ({1}) matches a record another export company already "
					"took; created as its own company").format(row["company_name"], cid))
			if mains:
				lead = mains[0]
				claimed[lead] = cid
				self.leads[cid] = lead
				t["matched existing"] += 1
				self.adopt_existing(lead, cid, row, values, owner, points.get(cid, []))
			else:
				t["new"] += 1
				self.leads[cid] = self.create_company(cid, row, values, owner, points.get(cid, []))
		self.report["owner_basis"] = dict(Counter(o[2] for o in self.planned_owner.values()))
		self.report["owner_type"] = dict(Counter(o[0] for o in self.planned_owner.values()))

	def email_match(self, cid: str, lead: str) -> bool:
		"""Whether one of the export company's emails is on `lead`'s company (any of its records)."""
		return lead in self.email_hits.get(cid, set())

	def order_mains(self, cid: str, mains: list[str]) -> list[str]:
		"""The record holding the export's main email first, then the oldest."""
		main_email = normalize_point("Email", self.companies[cid].get("main_email"))
		first = next((company_groups.main_of(m.name) for m in self.matches.get(cid, []) if main_email
			and m.get("email") == main_email), None)
		rest = sorted((m for m in mains if m != first), key=lambda m: frappe.db.get_value(CONTACT, m, "creation"))
		return [first, *rest] if first in mains else rest

	def link_matches(self):
		"""Records an export company's emails are spread over are linked as the same company
		(company_groups: nothing merged, unlinkable from the company page). Logged."""
		t = self.table("companies")
		for cid, main, others in self.links:
			others = [o for o in others if company_groups.main_of(o) != main]
			if not others:
				continue
			linked = company_groups.link(main, others)
			t["records linked as the same company"] += len(linked)
			from vertex_outreach.central.owner import log_event

			log_event(main, "Linked as the same company", _("Records {0} share this company's emails in the partner "
				"data export ({1}).").format(", ".join(linked), cid), _("Import matching by email"))

	def contact_rows(self, cid: str, rows: list[dict], have: set) -> list[dict]:
		out = []
		for p in rows:
			if p["contact_id"] in have:
				continue
			out.append({
				"contact_type": clean(p["contact_type"]) or "Person",
				"value": clean(p["value"]) or "-",
				"is_primary": 1 if clean(p.get("is_primary")) == "Yes" else 0,
				"domain_type": clean(p.get("domain_type")) or None,
				"vertex_id": p["contact_id"],
				"source": clean(p.get("first_seen_in"))[:140] or None,
			})
		self.table("contacts")["added"] += len(out)
		self.table("contacts")["unchanged"] += len(rows) - len(out)
		return out

	def main_identifiers(self, cid: str, row) -> tuple[str | None, str | None]:
		"""The main email and WhatsApp for a new record, when no other record (or export company) has
		them."""
		from vertex_outreach.contacts import find_leads

		country = self.country(row.get("country"))
		email = normalize_point("Email", row.get("main_email"), country)
		phone = normalize_point("Phone", row.get("main_phone"), country)
		phone = phone if phone and phone.startswith("+") else None
		if email in self.shared:
			email = None
		if phone in self.shared:
			phone = None
		by_email, by_phone = find_leads([email], [phone])
		if email and email in by_email:
			email = None
		if phone and phone in by_phone:
			phone = None
		if not email:
			for v in sorted(self.values[cid][0]):
				if v not in self.shared and not find_leads([v], [])[0]:
					email = v
					break
		return email, phone

	def create_company(self, cid, row, values, owner, points) -> str:
		email, phone = self.main_identifiers(cid, row)
		owner_type, team, basis, evidence = owner
		values = {k: v for k, v in values.items() if not k.startswith("_")}
		doc = frappe.get_doc({
			"doctype": CONTACT,
			"vertex_id": cid,
			"email": email,
			"whatsapp": phone,
			"source": _("Partner data export"),
			"owner_type": owner_type,
			"owner_team": team,
			"owner_basis": basis,
			"owner_evidence": evidence,
			"owner_since": date_or_none(row.get("first_meeting_date")) or getdate(now_datetime()),
			**values,
			"contact_points": self.contact_rows(cid, points, set()),
		})
		doc.flags.vo_import = True
		doc.flags.ignore_permissions = True
		doc.insert()
		self.planned_owner[cid] = (owner_type, team, basis)
		self.after_owner(doc.name, cid, row, owner_type)
		return doc.name

	def adopt_existing(self, lead, cid, row, values, owner, points):
		"""A live record matched to an export company: it takes the company's ID; only blanks are
		filled; live owners and meetings win."""
		doc = frappe.get_doc(CONTACT, lead)
		if doc.vertex_id and doc.vertex_id != cid:
			doc.previous_vertex_ids = "\n".join(filter(None, [doc.previous_vertex_ids, doc.vertex_id]))
			self.conflict("id replaced", cid, _("Record {0} had ID {1}; it takes the export's {2} (the old ID is "
				"kept).").format(lead, doc.vertex_id, cid))
		doc.vertex_id = cid
		live_owner_set = (doc.owner_type or UNASSIGNED) != UNASSIGNED
		owner_type, team, basis, evidence = owner
		live = self.live_first_held(lead)
		if live_owner_set:
			self.planned_owner[cid] = (doc.owner_type, doc.owner_team, doc.owner_basis)
			if (doc.owner_type, doc.owner_team) != (owner_type, team):
				self.owner_conflict(cid, row, doc.name, _("live owner {0}").format(
					self.labels.get(doc.owner_team, doc.owner_type)), owner)
				doc.ownership_check = 1
				doc.ownership_check_reason = _("The export says {0}; the live system says {1}.").format(
					self.owner_text(owner), self.labels.get(doc.owner_team, doc.owner_type))
		elif live and (owner_type, team) != (OWNER_TEAM, live.team):
			doc.update({"owner_type": OWNER_TEAM, "owner_team": live.team, "owner_basis": BASIS_MET,
				"owner_evidence": _("first meeting held {0} ({1}), recorded live").format(
					getdate(live.meeting_date).strftime("%d/%m/%Y"), live.vertex_id or live.name),
				"owner_since": live.meeting_date, "ownership_check": 1,
				"ownership_check_reason": _("The export says {0}; a live meeting ({1}) says {2}.").format(
					self.owner_text(owner), live.vertex_id or live.name, self.labels.get(live.team, live.team))})
			self.planned_owner[cid] = (OWNER_TEAM, live.team, BASIS_MET)
			self.owner_conflict(cid, row, doc.name, _("live first held meeting {0} by {1}").format(
				live.vertex_id or live.name, self.labels.get(live.team, live.team)), owner)
		else:
			doc.update({"owner_type": owner_type, "owner_team": team, "owner_basis": basis,
				"owner_evidence": evidence,
				"owner_since": date_or_none(row.get("first_meeting_date")) or getdate(now_datetime())})
			self.planned_owner[cid] = (owner_type, team, basis)
		for key, value in values.items():
			if key.startswith("_") or value in (None, ""):
				continue
			if key in ("is_imported", "import_source", "export_status", "pool_reason"):
				doc.set(key, value)
			elif key == "company_status":
				if (doc.company_status or NEW) == NEW:
					doc.company_status = value
			elif key == "status":
				continue  # the record's dedupe status is the live one
			elif not doc.get(key):
				doc.set(key, value)
		have = {p.vertex_id for p in doc.contact_points if p.vertex_id}
		for p in self.contact_rows(cid, points, have):
			doc.append("contact_points", p)
		doc.flags.vo_import = True
		doc.flags.ignore_permissions = True
		doc.save()
		self.after_owner(doc.name, cid, row, doc.owner_type)

	def owner_text(self, owner) -> str:
		owner_type, team = owner[0], owner[1]
		return self.labels.get(team, team) if owner_type == OWNER_TEAM else _(owner_type)

	def owner_conflict(self, cid, row, lead, live_text, owner):
		self.report.setdefault("owner_conflicts", []).append({"company": cid, "name": row["company_name"],
			"record": lead, "export": self.owner_text(owner), "live": live_text})

	def fill_blanks(self, lead, values, points) -> bool:
		"""Re-run on an imported company: only fields still blank, and contact points not there yet."""
		doc = frappe.get_doc(CONTACT, lead)
		changed = False
		for key, value in values.items():
			if key.startswith("_") or key in ("status", "company_status", "pool_reason") or value in (None, "", 0):
				continue
			if doc.get(key) in (None, "", 0):
				doc.set(key, value)
				changed = True
		have = {p.vertex_id for p in doc.contact_points if p.vertex_id}
		new = self.contact_rows(values["_cid"], points, have)
		for p in new:
			doc.append("contact_points", p)
		if changed or new:
			doc.flags.vo_import = True
			doc.flags.ignore_permissions = True
			doc.save()
			return True
		return False

	def after_owner(self, lead, cid, row, owner_type):
		"""Ownership check list: Operations companies a VA team also booked a meeting with."""
		if owner_type != OPERATIONS:
			return
		team_meetings = [m for m in self.meetings_by_company.get(cid, []) if clean(m["team_id"]) != OPS_TEAM_ID]
		if not team_meetings:
			return
		outcomes = Counter(clean(m["outcome"]) for m in team_meetings)
		reason = _("Operations own this company; {0} also booked {1} meeting(s): {2}.").format(
			", ".join(sorted({self.team_text(m["team_id"]) for m in team_meetings})), len(team_meetings),
			", ".join(f"{k} {v}" for k, v in outcomes.most_common()))
		frappe.db.set_value(CONTACT, lead, {"ownership_check": 1, "ownership_check_reason": reason},
			update_modified=False)
		self.report.setdefault("ownership_check", {"companies": 0, "team_meetings": Counter()})
		self.report["ownership_check"]["companies"] += 1
		self.report["ownership_check"]["team_meetings"].update(outcomes)

	# Meetings
	# --------

	def meeting_type(self, m) -> str:
		label = clean(m.get("label_in_sheet"))
		if label == "First":
			return "New"
		if label == "Second":
			return "Second"
		if label in ("Third", "Fourth", "Final"):
			return "Follow-up"
		seq = cint(m.get("booking_sequence"))
		return "New" if seq <= 1 else "Second" if seq == 2 else "Follow-up"

	def import_meetings(self):
		t = self.table("meetings")
		existing = dict(frappe.get_all(MEETING_LOG, filters={"vertex_id": ["like", "MTG-%"]},
			fields=["vertex_id", "name"], as_list=True))
		self.meeting_names = dict(existing)
		for m in sorted(self.data["meetings"], key=lambda r: number_of(r["meeting_id"])):
			t["rows"] += 1
			mid = m["meeting_id"]
			if mid in existing:
				t["unchanged"] += 1
				continue
			lead = self.leads.get(clean(m["company_id"]))
			if not lead:
				self.skip("meetings", mid, _("its company {0} was not imported").format(m["company_id"]))
				continue
			day = date_or_none(m["meeting_date"])
			if not day:
				self.skip("meetings", mid, _("no meeting date"))
				continue
			group = company_groups.members(lead)
			live = frappe.db.get_value(MEETING_LOG, {"lead": ["in", group], "is_imported": 0, "meeting_date": day,
				"removed_from_source": 0}, ["name", "vertex_id"], as_dict=True)
			if live:
				self.skip("meetings", mid, _("already recorded live as {0}").format(live.vertex_id or live.name))
				self.conflict("live meeting", mid, _("{0} on {1}: the live meeting {2} wins over the export").format(
					m["company_id"], day, live.vertex_id or live.name))
				continue
			team_id = clean(m["team_id"])
			ops = team_id == OPS_TEAM_ID
			team = None if ops else self.team(team_id)
			status = OUTCOME_MAP.get(clean(m["outcome"]))
			if not status:
				self.skip("meetings", mid, _("outcome {0} not recognised").format(m["outcome"]))
				continue
			slot = clean(m["time_slot"])
			at = parse_slot(slot)
			if slot and not at:
				t["time not parsed"] += 1
			doc = frappe.get_doc({
				"doctype": MEETING_LOG,
				"vertex_id": mid,
				"is_imported": 1,
				"lead": lead,
				"company": clean(m.get("company_name_in_sheet")) or self.companies.get(clean(m["company_id"]), {}).get(
					"company_name"),
				"meeting_date": day,
				"meeting_time_uk": at,
				"slot_text": slot or None,
				"team": team,
				"operations_meeting": 1 if ops else 0,
				"held_by_va": OPERATIONS_LABEL if ops else (self.va_of.get(team) or None),
				"status": status,
				"original_outcome": clean(m["outcome"]),
				"outcome_confidence": clean(m.get("outcome_confidence")) or None,
				"outcome_basis": clean(m.get("outcome_basis")) or None,
				"meeting_number": cint(m.get("booking_sequence")) or None,
				"held_number": cint(m.get("held_sequence")) or None,
				"label_in_sheet": clean(m.get("label_in_sheet")) or None,
				"meeting_type": self.meeting_type(m),
				"participants": clean(m.get("participants"))[:140] or None,
				"follow_up_requested": clean(m.get("follow_up_requested")) or None,
				"notes": clean(m.get("notes")) or None,
				"sequence_check": clean(m.get("sequence_check")) or None,
				"import_source": "; ".join(filter(None, [clean(m.get("source")), clean(m.get("link_basis"))])) or None,
			})
			doc.flags.vo_import = True
			doc.flags.ignore_permissions = True
			doc.flags.ignore_mandatory = True
			doc.insert()
			self.meeting_names[mid] = doc.name
			t["new"] += 1
		self.report["meeting_outcomes"] = dict(Counter(OUTCOME_LABELS[OUTCOME_MAP[clean(m["outcome"])]]
			for m in self.data["meetings"] if clean(m["outcome"]) in OUTCOME_MAP))

	# Interaction history -> timeline events
	# --------------------------------------

	def import_events(self):
		t = self.table("interactions")
		existing = set(frappe.get_all(EVENT, filters={"is_imported": 1}, pluck="name"))
		live = set(frappe.get_all(EVENT, filters={"is_imported": 0}, pluck="name"))
		for e in self.data["interactions"]:
			t["rows"] += 1
			iid = e["interaction_id"]
			if iid in existing:
				t["unchanged"] += 1
				continue
			lead = self.leads.get(clean(e["company_id"]))
			if not lead:
				self.skip("interactions", iid, _("its company {0} was not imported").format(e["company_id"]))
				continue
			emp = self.employees.get(clean(e.get("employee_id")), {})
			mid = clean(e.get("meeting_id"))
			doc = frappe.get_doc({
				"doctype": EVENT,
				"lead": lead,
				"company_vertex_id": clean(e["company_id"]),
				"event_date": date_or_none(e.get("event_date")),
				"event_type": clean(e.get("event_type")) or _("Event"),
				"channel": clean(e.get("channel")) or None,
				"direction": clean(e.get("direction")) or None,
				"team": self.team(e.get("team_id")),
				"team_text": self.team_text(e.get("team_id")) or None,
				"person_text": clean(emp.get("name")) or None,
				"meeting": self.meeting_names.get(mid),
				"meeting_vertex_id": mid or None,
				"description": clean(e.get("description")) or None,
				"outcome": clean(e.get("outcome")) or None,
				"date_basis": clean(e.get("date_basis")) or None,
				"source": clean(e.get("source")) or None,
				"also_recorded_in": clean(e.get("also_recorded_in")) or None,
				"is_imported": 1,
			})
			if iid in live:  # a live event took this number before the import: renumber it
				self.renumber_live_event(iid)
			# plain rows (no hooks to run): 7,000+ events in seconds
			now = now_datetime()
			doc.update({"name": iid, "owner": frappe.session.user, "modified_by": frappe.session.user, "creation": now,
				"modified": now})
			doc.db_insert()
			t["new"] += 1

	def renumber_live_event(self, iid):
		"""Give a live timeline event that holds an export interaction ID the next free number."""
		from vertex_outreach.central.ids import next_ids

		new = next_ids(EVENT_SERIES)[0]
		frappe.db.sql(f"update `tab{EVENT}` set name = %s where name = %s", (new, iid))  # noqa: S608
		self.table("interactions")["live events renumbered"] += 1

	# SLA and portal
	# --------------

	def win_date(self, evidence: str, sources: str, fallback=None):
		dates = sorted(getdate(d) for d in DATE_RE.findall(evidence or ""))
		return (dates[0] if dates else None) or fallback or self.as_of(sources)

	def import_win(self, table, rid, lead, win_type, day, source, note) -> str | None:
		from vertex_outreach.operations.distribute import credited_win

		t = self.table(table)
		if frappe.db.exists(PARTNER_WIN, {"vertex_id": rid}):
			t["wins unchanged"] += 1
			return None
		live = credited_win(lead, win_type)
		if live:
			self.skip(table, rid, _("{0} is already counted live ({1})").format(_(win_type), live.name))
			self.conflict("live win", rid, _("{0}: the live win {1} wins over the export").format(rid, live.name))
			return None
		if not day:
			self.skip(table, rid, _("no date for the win in the export or its sources"))
			return None
		cid = frappe.db.get_value(CONTACT, lead, "vertex_id")
		doc = frappe.get_doc({
			"doctype": PARTNER_WIN,
			"partner": lead,
			"company": frappe.db.get_value(CONTACT, lead, "organization"),
			"win_type": win_type,
			"win_date": day,
			"team": self.owner_team_of(lead),
			"source": "Vertex export",
			"vertex_id": rid,
			"company_vertex_id": cid,
			"is_imported": 1,
			"import_source": source,
			"note": note,
			"review_status": "",
		})
		doc.flags.vo_import = True
		doc.flags.ignore_permissions = True
		doc.flags.ignore_mandatory = True
		doc.insert()
		t["wins new"] += 1
		return doc.name

	def owner_team_of(self, lead):
		return frappe.db.get_value(CONTACT, lead, "owner_team")

	def set_blank(self, lead, values: dict) -> bool:
		current = frappe.db.get_value(CONTACT, lead, list(values), as_dict=True)
		todo = {k: v for k, v in values.items() if v not in (None, "") and not current.get(k)}
		if todo:
			frappe.db.set_value(CONTACT, lead, todo, update_modified=False)
		return bool(todo)

	def import_slas(self):
		t = self.table("slas")
		for s in self.data["slas"]:
			t["rows"] += 1
			sid = s["sla_id"]
			lead = self.leads.get(clean(s["company_id"]))
			if not lead:
				self.skip("slas", sid, _("its company {0} was not imported").format(s["company_id"]))
				continue
			status = clean(s["status"])
			sent_by = LEGAL_LABEL if clean(s.get("sent_by_team_id")) == LEGAL_TEAM_ID else None
			changed = self.set_blank(lead, {
				"sla_status": status,
				"sla_sub_status": clean(s.get("sub_status"))[:140] or None,
				"sla_record_id": sid,
				"sla_sent_by": sent_by,
				"sla_first_sent": date_or_none(s.get("first_sent_date")),
				"sla_last_sent": date_or_none(s.get("last_sent_date")),
				"sla_source": "; ".join(filter(None, [clean(s.get("sources")), clean(s.get("sent_evidence"))[:400]])),
			})
			t["company updated" if changed else "company unchanged"] += 1
			t[f"status {status}"] += 1
			if status == "Signed":
				evidence = clean(s.get("signed_evidence"))
				if not evidence:
					self.skip("slas", sid, _("Signed without recorded evidence"))
					continue
				day = date_or_none(s.get("signed_date"))
				note = _("Signed copy evidence: {0}").format(evidence[:500])
				if not day:
					day = self.win_date(evidence, s.get("sources"))
					note += _(" (signed date not stated: date of the evidence or its source)")
				self.import_win("slas", sid, lead, "SLA signed", day, clean(s.get("sources")), note)
			elif status.startswith("Unclear"):
				self.add_check(sid, lead, "SLA unclear", "SLA", "Medium",
					_("SLA status unclear: {0}").format(clean(s.get("sub_status")) or _("requires verification")),
					clean(s.get("signed_evidence")) or clean(s.get("sent_evidence")),
					_("Confirm whether a signed copy exists and record its date."), clean(s.get("sources")), table="slas")

	def import_portals(self):
		t = self.table("portals")
		for p in self.data["portals"]:
			t["rows"] += 1
			pid = p["portal_id"]
			lead = self.leads.get(clean(p["company_id"]))
			if not lead:
				self.skip("portals", pid, _("its company {0} was not imported").format(p["company_id"]))
				continue
			status = clean(p["status"])
			changed = self.set_blank(lead, {
				"portal_status": status,
				"portal_record_id": pid,
				"portal_evidence": "; ".join(filter(None, [clean(p.get("evidence")),
					clean(p.get("access_requested_or_promised"))])) or None,
				"portal_source": clean(p.get("sources")) or None,
			})
			t["company updated" if changed else "company unchanged"] += 1
			t[f"status {status}"] += 1
			if status == "Account activated":
				day = date_or_none(p.get("activated_date")) or self.as_of(p.get("sources"))
				self.import_win("portals", pid, lead, "Portal access given", day, clean(p.get("sources")),
					_("{0} (no activation date recorded: date of the portal list)").format(clean(p.get("evidence"))))

	# Needs checking, follow-ups, archive
	# -----------------------------------

	def add_check(self, vid, lead, kind, category, severity, problem, evidence, recommended, source, *,
		owner_type=None, owner_team=None, for_whom=None, confirm=0, table="issues"):
		t = self.table(table)
		if frappe.db.exists(CHECK, {"vertex_id": vid}):
			t["checks unchanged"] += 1
			return
		c = frappe.db.get_value(CONTACT, lead, ["organization", "vertex_id", "owner_type", "owner_team"],
			as_dict=True) if lead else frappe._dict()
		doc = frappe.get_doc({
			"doctype": CHECK,
			"vertex_id": vid,
			"lead": lead,
			"company": c.organization,
			"company_vertex_id": c.vertex_id,
			"kind": kind,
			"category": category,
			"severity": severity if severity in ("High", "Medium", "Low") else "Medium",
			"problem": problem or "-",
			"evidence": evidence or None,
			"recommended_resolution": recommended or None,
			"needs_human_confirmation": confirm,
			"owner_type": owner_type or c.owner_type or UNASSIGNED,
			"owner_team": owner_team if owner_type else c.owner_team,
			"for_whom": for_whom,
			"status": "Open",
			"is_imported": 1,
			"source": source or None,
		})
		doc.flags.ignore_permissions = True
		doc.insert()
		t["checks new"] += 1

	def import_issues(self):
		t = self.table("issues")
		for r in self.data["issues"]:
			t["rows"] += 1
			lead = self.leads.get(clean(r["company_id"]))
			if clean(r["company_id"]) and not lead:
				self.skip("issues", r["issue_id"], _("its company {0} was not imported").format(r["company_id"]))
				continue
			self.add_check(r["issue_id"], lead, "Data problem", clean(r.get("category")), clean(r.get("severity")),
				clean(r.get("problem")), clean(r.get("evidence")), clean(r.get("recommended_resolution")),
				clean(r.get("sources")), confirm=1 if clean(r.get("needs_human_confirmation")) == "Yes" else 0)

	def import_follow_ups(self):
		t = self.table("follow_ups")
		for r in self.data["follow_ups"]:
			t["rows"] += 1
			lead = self.leads.get(clean(r["company_id"]))
			if not lead:
				self.skip("follow_ups", r["followup_id"], _("its company {0} was not imported").format(r["company_id"]))
				continue
			team_id = clean(r.get("owner_team_id"))
			team = self.team(team_id)
			owner_type = OWNER_TEAM if team else OPERATIONS if team_id in (OPS_TEAM_ID, LEGAL_TEAM_ID) else None
			self.add_check(r["followup_id"], lead, "Follow-up", _("Follow-up"), clean(r.get("priority")),
				clean(r.get("action")), clean(r.get("origin")), clean(r.get("status")),
				_("10_FOLLOW_UP_TRACKER (requested by {0})").format(self.team_text(r.get("requested_by_team")) or "-"),
				owner_type=owner_type, owner_team=team, for_whom=self.team_text(team_id) or None, table="follow_ups")

	def import_extra_checks(self):
		for cid, problem, evidence in self.extra_checks:
			lead = self.leads.get(cid)
			if lead:
				self.add_check(f"IMP-{cid}", lead, "Data problem", _("Duplicate record"), "High", problem, evidence,
					_("Link them as the same company on the company page if they are."), _("Import matching"),
					confirm=1, table="companies")

	def import_archive(self):
		from vertex_outreach.identifiers import normalize_email

		t = self.table("archive")
		have = set(frappe.get_all(DNC, pluck="email"))
		for r in self.data["archive"]:
			t["rows"] += 1
			emails = [normalize_email(e) for e in re.split(r"[;,\s]+", clean(r.get("emails"))) if e]
			emails = [e for e in emails if e]
			if not emails:
				self.skip("archive", r["archive_id"], _("no valid email"))
				continue
			for email in emails:
				if email in have:
					t["emails unchanged"] += 1
					continue
				doc = frappe.get_doc({"doctype": DNC, "email": email, "organization": clean(r.get("name")) or None,
					"reason": clean(r.get("reason")) or None, "vertex_id": r["archive_id"],
					"first_contact": date_or_none(r.get("first_contact")),
					"last_contact": date_or_none(r.get("last_contact")), "is_imported": 1,
					"source": clean(r.get("source")) or None})
				doc.flags.ignore_permissions = True
				doc.insert()
				have.add(email)
				t["emails new"] += 1

	# Summary
	# -------

	def summarise(self):
		r = self.report
		cids = list(self.leads)
		owners = self.planned_owner
		r["pool"] = sum(1 for c in cids if owners.get(c, ("",))[0] == UNASSIGNED)
		r["operations_follow_ups"] = sum(
			1 for c in cids if owners.get(c, ("",))[0] == OPERATIONS and (
				clean(self.companies[c]["relationship_status"]) in OPS_FOLLOW_UP_EXPORT))
		oc = r.get("ownership_check") or {"companies": 0, "team_meetings": Counter()}
		flagged = frappe.db.count(CONTACT, {"ownership_check": 1, "vertex_id": ["in", cids or [""]]})
		r["ownership_check"] = {"companies_flagged_now": flagged, "companies_this_run": oc["companies"],
			"team_meetings": dict(oc["team_meetings"])}
		mapping = Counter()
		for c in cids:
			row = self.companies[c]
			export_status = clean(row["relationship_status"])
			mapped = NEEDS_FOLLOW_UP if owners.get(c, ("",))[0] == UNASSIGNED else STATUS_MAP.get(export_status, NEW)
			mapping[(export_status, mapped)] += 1
		r["status_mapping"] = [
			{"export": k, "status": v, "meaning": STATUS_MAP_NOTES.get(k, ""),
				"companies": sum(n for (e, s), n in mapping.items() if e == k and s == v)}
			for k, v in STATUS_MAP.items()
		]
		r["status_mapping_pool_override"] = sum(n for (e, s), n in mapping.items()
			if s == NEEDS_FOLLOW_UP and STATUS_MAP.get(e) != NEEDS_FOLLOW_UP)
		not_recorded = Counter()
		for team, ops, n in frappe.db.sql(f"""select `team`, `operations_meeting`, count(*) from `tab{MEETING_LOG}`
			where `is_imported` = 1 and `status` = %s group by `team`, `operations_meeting`""", NOT_RECORDED):
			not_recorded[_("Operations") if ops else self.labels.get(team, team or _("No team"))] += n
		r["not_recorded_by_team"] = dict(not_recorded)
		r["outcome_mapping"] = [{"export": k, "outcome": OUTCOME_LABELS[v]} for k, v in OUTCOME_MAP.items()]
		r["skipped_summary"] = [{"table": t, "why": w, "count": n} for (t, w), n in self.skipped_count.most_common()]
		r["tables"] = {k: dict(v) for k, v in r["tables"].items()}
		if "unknown_countries" in r:
			r["unknown_countries"] = dict(r["unknown_countries"])
		r["conflict_counts"] = dict(Counter(c["kind"] for c in r["conflicts"]))
		r["files"] = {k: len(v) for k, v in self.data.items()}
		r["not_loaded"] = {
			"02_EMPLOYEES": _("no users created; names only used as 'person as recorded' on events"),
			"05_COMPANY_TEAM_RELATIONSHIPS": _("not stored: owners come from 03 owner_team_id/owner_basis"),
			"13_DATA_DICTIONARY": _("read for the mapping only"),
			"14_CHANGES_SINCE_v1": _("not stored: a change log of the export itself"),
		}

	def run(self) -> dict:
		self.extra_checks = []
		self.load_teams()
		self.meetings_by_company = defaultdict(list)
		for m in self.data["meetings"]:
			self.meetings_by_company[clean(m["company_id"])].append(m)
		# first: every ID the system gives from here on comes after the export's
		self.raise_series()
		self.links = []
		self.import_companies()
		self.link_matches()
		self.import_meetings()
		self.import_events()
		self.import_slas()
		self.import_portals()
		self.import_issues()
		self.import_follow_ups()
		self.import_extra_checks()
		self.import_archive()
		self.backfill_ids()
		self.summarise()
		return self.report

	def raise_series(self):
		raise_series(COMPANY_SERIES, max((number_of(c) for c in self.companies), default=0))
		raise_series(MEETING_SERIES, max((number_of(m["meeting_id"]) for m in self.data["meetings"]), default=0))
		raise_series(EVENT_SERIES, max((number_of(e["interaction_id"]) for e in self.data["interactions"]), default=0))

	def backfill_ids(self):
		"""Live records with no ID yet take the next CMP numbers (after the export's)."""
		from vertex_outreach.central.ids import next_ids

		names = frappe.get_all(CONTACT, filters={"vertex_id": ["is", "not set"]}, pluck="name", order_by="creation asc")
		for name, vid in zip(names, next_ids(COMPANY_SERIES, len(names)), strict=True):
			frappe.db.set_value(CONTACT, name, "vertex_id", vid, update_modified=False)
		self.table("companies")["live records given an ID"] = len(names)


@contextmanager
def no_commits():
	"""While a dry run runs, any commit is an error (it would keep part of the dry run)."""
	original = frappe.db.commit

	def refuse(*args, **kwargs):
		raise DryRunCommitError("A dry run tried to commit")

	frappe.db.commit = refuse
	try:
		yield
	finally:
		frappe.db.commit = original


def run(path: str, dry_run: bool = True) -> dict:
	"""Import (or dry-run) the export at `path` (a folder or a zip). Returns the report."""
	data = read_export(path)
	importer = Importer(data, bool(dry_run))
	if not dry_run:
		frappe.flags.vo_central_import = True
		try:
			report = importer.run()
		finally:
			frappe.flags.vo_central_import = False
		# the rows skipped the after-change hook: work every company out once, at the end
		from vertex_outreach.central.recompute import recompute_all

		recompute_all(log=False)
		return report
	savepoint = "vo_central_dry_run"
	frappe.db.savepoint(savepoint)
	try:
		with no_commits():
			report = importer.run()
	finally:
		frappe.db.rollback(save_point=savepoint)
	from vertex_outreach.operations import metrics

	metrics.clear_cache()
	report["notes"].append(_("Dry run: everything above was rolled back, nothing was saved."))
	return report
