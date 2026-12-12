# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Identity clean-up (P4): normalise what is stored, and list the companies that are likely the same.

- normalise(dry_run): the stored email, WhatsApp number, name, name key, domain and contact points in the
  form every lookup compares (vertex_outreach/matcher.py). A value that doesn't normalise, or whose
  normal form another company already holds, is left as it is and listed. Writes with db.set_value in
  batches; a dry run only counts.
- likely_duplicates(): groups of different companies sharing an email, a phone, a business domain or a
  name. Nothing is merged: Operations decide with the Merge tool (operations/company.link_records).

`bench --site <site> vertex-identity` previews both; `--apply` normalises."""

from __future__ import annotations

from collections import Counter, defaultdict

import frappe

from vertex_outreach import company_groups
from vertex_outreach.central.company import normalize_point
from vertex_outreach.contacts import country_region
from vertex_outreach.identifiers import normalize_email, normalize_phone, organization_key

CONTACT = "Outreach Contact"
POINT = "Company Contact Point"
BATCH = 500
KINDS = ("email", "phone", "domain", "name")


def _normal(row) -> dict:
	"""{field: normal form} of one company row (None where it can't be worked out)."""
	out = {}
	name = (row.organization or "").strip() or None
	out["organization"] = name
	out["organization_key"] = organization_key(name)
	if row.email:
		email = normalize_email(row.email.strip())
		out["email"] = email or row.email
		out["domain"] = email.rsplit("@", 1)[1] if email else row.domain
	if row.whatsapp:
		region = country_region(row.whatsapp_country) or country_region(row.country)
		out["whatsapp"] = normalize_phone(row.whatsapp, region).e164 or row.whatsapp
	return out


def normalise(dry_run: bool = True) -> dict:
	"""{"companies": n, "changed": n, "by_field": {...}, "left": [(company, field, value, why)],
	"points": n}"""
	rows = frappe.get_all(CONTACT, fields=["name", "organization", "organization_key", "email", "domain", "whatsapp",
		"whatsapp_country", "country"], order_by="name")
	taken = {f: {r[f]: r.name for r in rows if r[f]} for f in ("email", "whatsapp")}
	by_field, left, changed = Counter(), [], 0
	for i, r in enumerate(rows, 1):
		new = _normal(r)
		diff = {}
		for field, value in new.items():
			if (value or None) == (r.get(field) or None):
				continue
			if field in taken and value and taken[field].get(value, r.name) != r.name:
				left.append((r.name, field, r.get(field), f"{value} is already on {taken[field][value]}"))
				continue
			diff[field] = value
		if diff:
			changed += 1
			by_field.update(diff.keys())
			if not dry_run:
				frappe.db.set_value(CONTACT, r.name, diff, update_modified=False)
		if not dry_run and i % BATCH == 0 and not frappe.flags.in_test:
			frappe.db.commit()  # noqa: nosemgrep - batches keep the server light
	points = _normalise_points(dry_run)
	return {"companies": len(rows), "changed": changed, "by_field": dict(by_field), "left": left, "points": points}


def _normalise_points(dry_run: bool) -> int:
	n = 0
	countries = dict(frappe.get_all(CONTACT, fields=["name", "country"], as_list=True))
	for p in frappe.get_all(POINT, fields=["name", "parent", "contact_type", "value", "normalized"]):
		value = normalize_point(p.contact_type, p.value, countries.get(p.parent))
		if (value or None) != (p.normalized or None):
			n += 1
			if not dry_run:
				frappe.db.set_value(POINT, p.name, "normalized", value, update_modified=False)
	return n


def likely_duplicates(limit: int = 200) -> dict:
	"""{"groups": [{"by", "value", "companies": [{id, name, owner}]}], "by_kind": {...}, "companies": n}:
	different companies (main records, "Not a company" left out) sharing an identifier."""
	from vertex_outreach.operations.company import is_placeholder

	rows = frappe.get_all(CONTACT, filters={"not_a_company": 0}, fields=["name", "company_group", "organization",
		"organization_key", "email", "domain", "whatsapp", "owner_type", "owner_team"])
	info = {r.name: r for r in rows}
	shared: dict[tuple, set] = defaultdict(set)
	for r in rows:
		main = r.company_group or r.name
		if r.email:
			shared[("email", r.email)].add(main)
		if r.whatsapp:
			shared[("phone", r.whatsapp)].add(main)
		if r.domain and not company_groups.is_free_domain(r.domain):
			shared[("domain", r.domain)].add(main)
		if r.organization_key and not is_placeholder(r.organization):  # "(no name recorded)" is no name
			shared[("name", r.organization_key)].add(main)
	for p in frappe.get_all(POINT, filters={"normalized": ["is", "set"]}, fields=["parent", "contact_type", "normalized"]):
		parent = info.get(p.parent)
		if parent and p.contact_type in ("Email", "Phone"):
			shared[("email" if p.contact_type == "Email" else "phone", p.normalized)].add(parent.company_group or p.parent)
	groups = [(k, mains) for k, mains in shared.items() if len(mains) > 1]
	groups.sort(key=lambda g: (KINDS.index(g[0][0]), -len(g[1]), str(g[0][1])))
	by_kind = Counter(k[0] for k, _m in groups)
	involved = {m for _k, mains in groups for m in mains}
	out = []
	for (kind, value), mains in groups[:limit]:
		out.append({"by": kind, "value": value, "companies": [{"id": m, "name": (info.get(m) or {}).get("organization") or m,
			"owner": (info.get(m) or {}).get("owner_team") or (info.get(m) or {}).get("owner_type") or ""} for m in sorted(mains)]})
	return {"groups": out, "by_kind": dict(by_kind), "companies": len(involved), "total_groups": len(groups)}
