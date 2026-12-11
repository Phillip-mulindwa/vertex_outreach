# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The one company matcher (P4): which company is this email, phone, website or name?

Used by search, imports, the daily report pipeline, Take and Check Leads' company lookups. In priority
order:

1. email: the company's email or any email kept on it (contact points), exactly, after normalising
2. phone: its WhatsApp number or any phone on it, in E.164. A number typed without a country code
   ("07…", "0772 …") is tried for the given country first, then Uganda and the UK (the teams' two
   countries); it matches only when exactly one company has one of those forms.
3. domain: a business domain (never gmail.com and the like) held by exactly one company, from an email
   or a website ("https://www.acme.co.uk/about" -> "acme.co.uk")
4. name: the same normalised name (organization_key). Always only "possible", never automatic.

Every match is reported as the company's main record (records grouped as one company count once), with
how it matched and whether it is certain. contacts.find_leads stays the exact email/phone lookup
underneath, so Check Leads, uploads and this agree."""

from __future__ import annotations

import re
from collections import defaultdict

import frappe

from vertex_outreach import company_groups
from vertex_outreach.identifiers import normalize_email, normalize_phone, organization_key

CONTACT = "Outreach Contact"
EMAIL, PHONE, DOMAIN, NAME = "email", "phone", "domain", "name"
FALLBACK_REGIONS = ("UG", "GB")  # where the teams' partners' local numbers come from
URL_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*://)?(?:[^@/]*@)?(?P<host>[^/:?#\s]+)", re.I)


def domain_of(text: str | None) -> str | None:
	"""A website or an email reduced to its domain: "https://www.Acme.co.uk/about" -> "acme.co.uk".
	None for a free email domain (gmail.com…) or anything that isn't a domain."""
	text = (text or "").strip().lower()
	if not text:
		return None
	if "@" in text and "://" not in text:
		text = text.rsplit("@", 1)[1]
	m = URL_RE.match(text)
	host = (m.group("host") if m else "").strip(".")
	if host.startswith("www."):
		host = host[4:]
	if "." not in host or " " in host or company_groups.is_free_domain(host):
		return None
	return host


def phone_forms(raw: str | None, country_region: str | None = None) -> list[str]:
	"""Every E.164 form the number could be: its own country code if it has one (with or without the
	"+"), else the given country's, then Uganda's and the UK's."""
	raw = (raw or "").strip()
	if not raw:
		return []
	own = normalize_phone(raw)
	if own.e164:
		return [own.e164]
	forms = []
	digits = re.sub(r"\D", "", raw)
	if digits and not digits.startswith("0") and len(digits) >= 10:
		# an international number typed without its "+": "254712345678"
		plus = normalize_phone("+" + digits)
		if plus.e164:
			forms.append(plus.e164)
	for region in dict.fromkeys(filter(None, (country_region, *FALLBACK_REGIONS))):
		p = normalize_phone(raw, region)
		if p.e164 and p.e164 not in forms:
			forms.append(p.e164)
	return forms


def _mains(rows: dict) -> dict:
	"""{value: main record} from {value: lead row}."""
	main_of = company_groups.mains_of([r.name for r in rows.values()])
	return {v: main_of.get(r.name, r.name) for v, r in rows.items()}


def match_many(rows: list[dict]) -> list[dict]:
	"""For each {"email", "phone", "website", "name", "country_region"}: {"main", "by", "certain",
	"possible": [mains]}. main is None when nothing matched for certain. Reads in a handful of queries."""
	from vertex_outreach.contacts import find_leads

	emails, phones, domains, keys = set(), set(), set(), set()
	prepared = []
	for r in rows:
		email = normalize_email((r.get("email") or "").strip()) if r.get("email") else None
		forms = phone_forms(r.get("phone"), r.get("country_region"))
		domain = domain_of(r.get("website")) or (domain_of(email) if email else None)
		key = organization_key(r.get("name"))
		prepared.append((email, forms, domain, key))
		emails.add(email)
		phones.update(forms)
		domains.add(domain)
		keys.add(key)

	by_email, by_phone = find_leads(sorted(filter(None, emails)), sorted(phones))
	by_email, by_phone = _mains(by_email), _mains(by_phone)
	by_domain = _owners_of("domain", domains)
	by_key = _owners_of("organization_key", keys)

	out = []
	for email, forms, domain, key in prepared:
		found = {"main": None, "by": None, "certain": False, "possible": []}
		phone_hits = {by_phone[f] for f in forms if f in by_phone}
		if email and email in by_email:
			found.update(main=by_email[email], by=EMAIL, certain=True)
		elif len(phone_hits) == 1:
			found.update(main=phone_hits.pop(), by=PHONE, certain=True)
		elif domain and len(by_domain.get(domain, ())) == 1:
			found.update(main=next(iter(by_domain[domain])), by=DOMAIN, certain=True)
		possible = set(phone_hits) | set(by_domain.get(domain, ()) if domain else ()) | set(
			by_key.get(key, ()) if key else ())
		possible.discard(found["main"])
		found["possible"] = sorted(possible)
		if not found["main"] and found["possible"]:
			found["by"] = PHONE if phone_hits else DOMAIN if domain and by_domain.get(domain) else NAME
		out.append(found)
	return out


def match(email=None, phone=None, website=None, name=None, country_region=None) -> dict:
	"""One company: {"main", "by", "certain", "possible"}."""
	return match_many([{"email": email, "phone": phone, "website": website, "name": name,
		"country_region": country_region}])[0]


def _owners_of(field: str, values) -> dict[str, set]:
	"""{value: {main records}} of the companies whose `field` is one of `values` (hidden "Not a
	company" records excluded)."""
	values = sorted(v for v in values if v)
	out: dict[str, set] = defaultdict(set)
	if not values:
		return out
	from vertex_outreach.contacts import chunks

	for chunk in chunks(values):
		for r in frappe.get_all(CONTACT, filters={field: ["in", chunk], "not_a_company": 0},
			fields=["name", "company_group", field]):
			out[r[field]].add(r.company_group or r.name)
	return out
