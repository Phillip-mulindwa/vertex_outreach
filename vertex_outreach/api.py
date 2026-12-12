# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cint, now

from vertex_outreach import contacts
from vertex_outreach.contacts import (
	CONFLICT,
	CONTACT,
	FRESH,
	claim_fresh,
	classify_rows,
	country_name,
	country_region,
)
from vertex_outreach.identifiers import (
	NEEDS_COUNTRY_CODE,
	LeadInput,
	group_duplicates,
	normalize_email,
	normalize_phone,
	parse_email_box,
	parse_text,
	parse_whatsapp_box,
)

ROLES = ("Outreach User", "Outreach Manager", "System Manager")
VA_MANAGER = "VA Manager"
# the VA Manager may look things up, read only: no claims, and no contact details but their own input
LOOKUP_ROLES = (*ROLES, VA_MANAGER)
MANUAL_SOURCE = "Manual check"
MAX_ITEMS_PER_CHECK = 5000
MAX_COMPANY_LINES = 100
TEMPLATE_COLUMNS = ["Company", "Email", "WhatsApp", "Country"]


@frappe.whitelist(methods=["POST"])
def check_leads(
	text: str | None = None,
	claim: int = 0,
	default_country: str | None = None,
	emails: str | None = None,
	whatsapps: str | None = None,
	companies: str | None = None,
):
	"""Check pasted emails and WhatsApp numbers against existing leads; optionally claim the fresh ones.

	The desk sends three boxes: `emails` (only emails are read from it), `whatsapps` (only
	numbers) and `companies` (company names, searched for information only). `text`, one box
	holding both kinds, is still accepted for existing API users. `default_country` (a Country)
	is used for numbers without a country code, only when picked for this check.

	Entries that normalize to the same value are checked (and claimed) once, with every variant
	as typed. Returns {"results": [{input, type, verdict, proof, count, variants, ...}],
	"summary": {verdict: count}, "duplicates", "claimed": [new lead names], "companies": [...]}.
	"""
	claim = cint(claim)
	# Checkers may claim without create on Outreach Lead and see who has any lead, so the role
	# is the gate and the lookups and inserts don't apply doctype permissions
	read_only = _lookup_only(claim)
	region = _country_region(default_country)

	if emails is None and whatsapps is None and companies is None:
		groups = [(item, [item.input]) for item in parse_text(text or "", region)]
	else:
		groups = group_duplicates(parse_email_box(emails or "")) + group_duplicates(
			parse_whatsapp_box(whatsapps or "", region)
		)
	company_lines = _company_lines(companies)
	if not groups and not company_lines:
		frappe.throw(_("Paste some emails or WhatsApp numbers first."))
	if len(groups) > MAX_ITEMS_PER_CHECK:
		frappe.throw(
			_("Too many leads ({0}). Check at most {1} at a time, or use an Email Upload.").format(
				len(groups), MAX_ITEMS_PER_CHECK
			)
		)

	items = [item for item, _variants in groups]
	infos = classify_rows(items)
	claimed = claim_fresh(items, infos, user=frappe.session.user, source=MANUAL_SOURCE) if claim else []

	results = [
		{
			"input": item.input,
			"type": item.type,
			"email": item.email,
			"whatsapp": item.whatsapp,
			**info,
			"organization": info.get("organization") or item.organization,
			"count": len(variants),
			"variants": list(dict.fromkeys(variants)),
		}
		for (item, variants), info in zip(groups, infos, strict=True)
	]
	_add_same_lead_notes(results)
	from vertex_outreach.central.take import mark_takeable

	mark_takeable([r for r in results if r["verdict"] != CONFLICT])
	summary = {}
	for row in results:
		summary[row["verdict"]] = summary.get(row["verdict"], 0) + 1

	out = {
		"results": results,
		"summary": summary,
		"duplicates": sum(row["count"] - 1 for row in results),
		"claimed": claimed,
		"companies": [contacts.search_companies(line) for line in company_lines],
	}
	if read_only:
		for row, (item, variants) in zip(results, groups, strict=True):
			row.update(_typed_only(row, [item.email, item.whatsapp, item.input, *variants]))
			row["email"], row["whatsapp"] = item.email, item.whatsapp
		out["companies"] = [_without_contacts(c) for c in out["companies"]]
		out["read_only"] = True
	return out


def _lookup_only(claim) -> bool:
	"""Check the role. True for the VA Manager's read-only lookup, who may never claim."""
	from vertex_outreach.meetings import only_for
	from vertex_outreach.operations.panel import is_va_reader

	only_for(LOOKUP_ROLES)
	if not is_va_reader():
		return False
	if cint(claim):
		raise frappe.PermissionError(_("You can look leads up, not claim them."))
	return True


def _typed_only(row: dict, typed: list) -> dict:
	"""The row with every email and phone number hidden but what was typed in."""
	from vertex_outreach.operations.panel import scrub

	allow = {str(t) for t in typed if t}
	return scrub({k: v for k, v in row.items() if k not in ("input", "variants")}, set(), allow)


def _without_contacts(found: dict) -> dict:
	found = dict(found)
	found["matches"] = [{**m, "email": None, "whatsapp": None} for m in found.get("matches") or []]
	return found


def _add_same_lead_notes(results: list[dict]):
	"""When an email and a number in one paste are on the same existing lead, say so on both rows."""
	by_lead: dict[str, list[dict]] = {}
	for row in results:
		if row.get("lead") and not row.get("claimed") and row["verdict"] != CONFLICT:
			by_lead.setdefault(row["lead"], []).append(row)
	for rows in by_lead.values():
		if len(rows) < 2:
			continue
		for row in rows:
			others = [other["input"] for other in rows if other is not row]
			row["same_lead_as"] = others
			note = _("Same lead as {0}").format(", ".join(others))
			row["note"] = f"{row['note']}. {note}" if row.get("note") else note


def _company_lines(companies: str | None) -> list[str]:
	"""Distinct non-blank lines of the Company names box, in order."""
	seen, lines = set(), []
	for line in (companies or "").splitlines():
		line = " ".join(line.split())
		if line and line.lower() not in seen:
			seen.add(line.lower())
			lines.append(line)
	if len(lines) > MAX_COMPANY_LINES:
		frappe.throw(
			_("Too many company names ({0}). Search at most {1} at a time.").format(
				len(lines), MAX_COMPANY_LINES
			)
		)
	return lines


@frappe.whitelist()
def search_company(company: str):
	"""Possible matches by company name, for information only: never a verdict, never a claim.

	Returns {"query", "matches": [{organization, country, email, whatsapp, status, claimed_by_name,
	claimed_on}], "total"}, best matches first and at most 20, or {"query", "error"}.
	"""
	# see check_leads
	if _lookup_only(0):
		return _without_contacts(contacts.search_companies(company))
	return contacts.search_companies(company)


@frappe.whitelist(methods=["POST"])
def check_one(
	company: str | None = None,
	email: str | None = None,
	whatsapp: str | None = None,
	whatsapp_country: str | None = None,
	claim: int = 0,
):
	"""Check one lead given as separate fields; with `claim`, claim it as ONE lead if it is fresh.

	An email or number that doesn't normalize is left out of the check (with a note), never
	matched; if nothing valid is left, the check is refused. The company is never matched.
	Returns the classification details plus "summary" (one sentence for the result card),
	"checked" (the normalized values actually looked up) and "claimed" (the new lead's name, if any).
	"""
	claim = cint(claim)
	# see check_leads
	read_only = _lookup_only(claim)

	region = _country_region(whatsapp_country)
	email, whatsapp = (email or "").strip(), (whatsapp or "").strip()
	item = LeadInput(input="", organization=(company or "").strip() or None)
	item.email = normalize_email(email) if email else None
	phone = normalize_phone(whatsapp, region) if whatsapp else None
	if phone:
		item.whatsapp, item.region = phone.e164, phone.region

	email_error = _("That email doesn't look right. Check it for typos, e.g. name@company.com.")
	whatsapp_error = whatsapp_error_message(phone.error, whatsapp_country) if phone and phone.error else None
	if not item.email and not item.whatsapp:
		frappe.throw(email_error if email else whatsapp_error or _("Enter an email or a WhatsApp number."))
	ignored = []
	if email and not item.email:
		ignored.append(_("Email {0} was not checked: {1}").format(email, email_error))
	if whatsapp_error:
		ignored.append(_("WhatsApp {0} was not checked: {1}").format(whatsapp, whatsapp_error))
	item.input = " ".join(v for v in (item.organization, item.email, item.whatsapp) if v)

	infos = classify_rows([item])
	claimed = claim_fresh([item], infos, user=frappe.session.user, source=MANUAL_SOURCE) if claim else []
	info = infos[0]
	out = {
		**info,
		"type": item.type,
		"email": item.email,
		"whatsapp": item.whatsapp,
		"organization": info.get("organization") or item.organization,
		"note": " ".join(n for n in (*ignored, info.get("note")) if n) or None,
		"checked": {"company": item.organization, "email": item.email, "whatsapp": item.whatsapp},
		"summary": single_check_summary(info),
		"claimed": claimed[0] if claimed else None,
	}
	from vertex_outreach.central.take import mark_takeable

	mark_takeable([out])
	if read_only:
		out = {**_typed_only(out, [item.email, item.whatsapp, email, whatsapp]), "email": item.email,
			"whatsapp": item.whatsapp, "read_only": True}
	return out


@frappe.whitelist()
def validate_whatsapp(whatsapp: str, whatsapp_country: str | None = None):
	"""The shared normalizer, for checking a number as it is typed: {whatsapp, country} or {error}."""
	frappe.only_for(LOOKUP_ROLES)
	phone = normalize_phone(whatsapp or "", country_region(whatsapp_country))
	if not phone.e164:
		return {"error": whatsapp_error_message(phone.error, whatsapp_country)}
	return {"whatsapp": phone.e164, "country": country_name(phone.region)}


def whatsapp_error_message(error: str, whatsapp_country: str | None) -> str:
	if error == NEEDS_COUNTRY_CODE:
		return _("Add the country code (like +256) or pick the WhatsApp country.")
	if whatsapp_country:
		return _("That isn't a valid {0} WhatsApp number. Check the digits and the country.").format(
			_(whatsapp_country)
		)
	return _("That isn't a valid WhatsApp number. Check the digits and the country code.")


def single_check_summary(info: dict) -> str:
	"""e.g. 'ALREADY CONTACTED — Matched on WhatsApp: +256772123456 → LEAD-00123 (Acme Travel),
	contacted by Grace Achieng on 12 Oct 2026'"""
	verdict = _(info["verdict"])
	if info["verdict"] == FRESH:
		if info.get("claimed"):
			return _("FRESH: no match. Claimed by you as {0}.").format(info["lead"])
		return _("FRESH: no match")
	if info.get("proof_text"):
		return f"{verdict} — {info['proof_text']}"
	return f"{verdict}: {info.get('note') or ''}".rstrip(": ")


def _country_region(country: str | None) -> str | None:
	"""ISO code of the Country picked for this check. Nothing is remembered or filled in for the
	next check: a number is only read in a country someone chose for it."""
	region = country_region(country)
	if country and not region:
		frappe.throw(_("Unknown country {0}").format(country))
	return region


@frappe.whitelist(methods=["POST"])
def check_emails(emails: str, claim: int = 0):
	"""Old name of check_leads, kept for existing API users."""
	return check_leads(emails, claim)


@frappe.whitelist(methods=["POST"])
def mark_contacted(names):
	"""Set Claimed leads to Contacted and stamp last_contacted_on on every given lead."""
	names = frappe.parse_json(names)
	if isinstance(names, str):
		names = [names]
	frappe.only_for(ROLES)
	# per lead: an Outreach User may only write their own
	for name in names:
		frappe.has_permission(CONTACT, "write", doc=name, throw=True)
	contacts.mark_contacted(names, last_contacted_on=now())
	return len(names)


@frappe.whitelist()
def download_template():
	"""An empty XLSX with the columns Email Upload reads."""
	from frappe.utils.xlsxutils import make_xlsx

	frappe.only_for(ROLES)
	frappe.response["filename"] = "outreach-leads-template.xlsx"
	frappe.response["filecontent"] = make_xlsx([TEMPLATE_COLUMNS], "Leads").getvalue()
	frappe.response["type"] = "binary"


@frappe.whitelist()
def get_vertex_home() -> dict:
	"""Each person's own page (access.get_vertex_home), for vertex_inventory's "Back to Operations" link (K3):
	{"route": "/app/my-work"}; "/app" for the normal desk."""
	from vertex_outreach.access import get_vertex_home as home

	return {"route": home() or "/app"}
