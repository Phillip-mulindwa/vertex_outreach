# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Records that are not partner companies at all: a Zoom invite, a Wise or Worldpay payment
notice, a "company" called Gmail. Nothing is ever deleted or hidden by itself: each one becomes a
Needs Checking question, "This doesn't look like a partner company", answered with
"Not a company, hide it" (sets not_a_company, which keeps it out of every count, list and search;
undo brings it back) or "It is a real partner".

Run it by hand, when wanted (it changes no record but adds the questions):

    bench --site <site> execute vertex_outreach.central.junk.flag_junk_companies
    bench --site <site> execute vertex_outreach.central.junk.flag_junk_companies --kwargs "{'dry_run': 1}"

Safe to run any number of times: a company is asked about once, ever (the question's ID is fixed
per company), and companies already hidden or already answered are left alone."""

import re

import frappe
from frappe.utils import cint

from vertex_outreach.central.actions import JUNK_CATEGORY
from vertex_outreach.central.constants import CHECK, CONTACT
from vertex_outreach.company_groups import FREE_DOMAINS

# services that send email but are never partner companies
SERVICE_DOMAINS = frozenset("""
zoom.us zoom.com zoomgov.com wise.com transferwise.com worldpay.com paypal.com stripe.com
calendly.com docusign.net docusign.com
""".split())
QUESTION = "This doesn't look like a partner company"


def _plain(text: str | None) -> str:
	return re.sub(r"[^a-z0-9]", "", (text or "").lower())


BRANDS = {_plain(d.split(".")[0]) for d in SERVICE_DOMAINS | FREE_DOMAINS} | {_plain(d) for d in SERVICE_DOMAINS | FREE_DOMAINS}


def reason(organization: str | None, domain: str | None) -> str | None:
	"""Why this record looks like a service rather than a partner, or None.

	A partner writing from a Gmail address is normal; only a record named after the provider
	itself ("Gmail", "outlook.com") or sent from a service's own domain (zoom.us) is asked about."""
	domain = (domain or "").lower().strip()
	if domain in SERVICE_DOMAINS:
		return f"Its email comes from {domain}, a service, not a partner company."
	name = _plain(organization)
	if name and name in BRANDS:
		return f"It is named \"{organization}\", which is an email or payment service, not a partner company."
	return None


def vertex_id_for(name: str) -> str:
	return f"JNK-{name}"


@frappe.whitelist()
def flag_junk_companies(dry_run: int | str = 0) -> dict:
	"""Ask once about every company that looks like a service. Returns what it found."""
	frappe.only_for(("System Manager", "Operations Director"))
	dry_run = cint(dry_run)
	asked = set(frappe.get_all(CHECK, filters={"vertex_id": ["like", "JNK-%"]}, pluck="vertex_id"))
	found, created = [], 0
	for c in frappe.get_all(CONTACT, filters={"not_a_company": 0, "company_group": ["in", ["", None]]},
		fields=["name", "vertex_id", "organization", "domain", "owner_type", "owner_team"]):
		why = reason(c.organization, c.domain)
		if not why or vertex_id_for(c.name) in asked:
			continue
		found.append({"id": c.name, "company": c.organization, "domain": c.domain, "why": why})
		if dry_run:
			continue
		team = c.owner_team if c.owner_type == "Team" else None
		frappe.get_doc({
			"doctype": CHECK, "vertex_id": vertex_id_for(c.name), "lead": c.name, "company": c.organization,
			"company_vertex_id": c.vertex_id, "kind": "Data problem", "category": JUNK_CATEGORY,
			"severity": "Low", "owner_type": "Team" if team else "Operations", "owner_team": team, "status": "Open",
			"problem": QUESTION, "evidence": why, "source": "vertex_outreach.central.junk",
		}).insert(ignore_permissions=True)
		created += 1
	return {"found": len(found), "created": created, "dry_run": bool(dry_run), "companies": found[:200]}
