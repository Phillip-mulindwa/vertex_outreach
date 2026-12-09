# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Chunked lookups and duplicate-safe bulk writes for Outreach Contact (labelled Outreach Lead).

A lead is identified by its email or its WhatsApp number, both unique-indexed. Never by its
name (LEAD-##### for new leads, the email for leads made before that) and never by its
organization, which is not unique. Shared by uploads, Check Leads and the lead form so they
all agree on what "already in the system" means.
"""

import frappe
from frappe import _
from frappe.model.create_new import get_new_doc
from frappe.utils import add_days, getdate, now, now_datetime
from frappe.utils.caching import request_cache

from vertex_outreach.identifiers import (
	EMAIL,
	WHATSAPP,
	LeadInput,
	email_domain,
	main_company_word,
	normalize_phone,
	organization_key,
)

CONTACT = "Outreach Contact"
SETTINGS = "Outreach Settings"
SIGNED_PARTNER_DOCTYPE = "Signed Partner"
NAME_PREFIX = "LEAD-"
PARTNER_NAME_PREFIX = "SP-"
NAME_DIGITS = 5
CHUNK_SIZE = 1000
INSERT_CHUNK_SIZE = 5000

CLAIMED = "Claimed"
CONTACTED = "Contacted"
REPLIED = "Replied"
SIGNED = "Signed Partner"
DO_NOT_CONTACT_STATUSES = ("Unsubscribed", "Bounced")

# Columns written by insert_leads
CONTACT_FIELDS = [
	"name",
	"email",
	"domain",
	"whatsapp",
	"organization",
	"organization_key",
	"country",
	"whatsapp_country",
	"status",
	"source",
	"uploaded_by",
	"email_upload",
	"claimed_on",
	"last_contacted_on",
	"signed_on",
	"owner",
	"modified_by",
	"creation",
	"modified",
	"vertex_id",
]
LEAD_FIELDS = [
	"name",
	"email",
	"whatsapp",
	"organization",
	"status",
	"uploaded_by",
	"owner",
	"claimed_on",
	"last_contacted_on",
	"creation",
	"source",
	"email_upload",
]

FRESH = "FRESH"
ALREADY_CONTACTED = "ALREADY CONTACTED"
SIGNED_PARTNER = "SIGNED PARTNER"
DO_NOT_CONTACT = "DO NOT CONTACT"
CONFLICT = "CONFLICT"
EXCLUDED_COUNTRY = "EXCLUDED COUNTRY"
INVALID = "INVALID"

COUNTRY_ALIASES = {"uk": "GB", "usa": "US", "uae": "AE"}


def chunks(items: list, size: int = CHUNK_SIZE):
	for i in range(0, len(items), size):
		yield items[i : i + size]


@request_cache
def countries() -> dict[str, str]:
	"""ISO alpha-2 code -> Country name."""
	return {
		code.upper(): name
		for name, code in frappe.get_all("Country", fields=["name", "code"], as_list=True)
		if code
	}


@request_cache
def _regions_by_name() -> dict[str, str]:
	return {name.lower(): code for code, name in countries().items()}


def country_name(region: str | None) -> str | None:
	return countries().get(region.upper()) if region else None


COUNTRY_FIELDS = ("country", "whatsapp_country", "default_country")


def drop_inherited_countries(doc):
	"""New records never keep a country Frappe filled in from the system or user default.

	frappe.new_doc (which Data Import uses) fills any field named "country" with the system
	country, an excluded one on this site. A country field still holding the value Frappe would
	fill in is cleared, unless the record's WhatsApp number is from that country.
	"""
	inherited = get_new_doc(doc.doctype)
	fields = [f for f in COUNTRY_FIELDS if doc.get(f) and doc.get(f) == inherited.get(f)]
	if not fields:
		return
	for field in fields:
		doc.set(field, None)
	if doc.get("whatsapp"):
		backed = country_name(
			normalize_phone(doc.whatsapp, country_region(doc.get("whatsapp_country"))).region
		)
		for field in fields:
			if backed == inherited.get(field):
				doc.set(field, backed)


def country_region(value: str | None) -> str | None:
	"""ISO alpha-2 code for a Country name, a two-letter code or a common alias ("UK")."""
	value = (value or "").strip().lower()
	if not value:
		return None
	if value in COUNTRY_ALIASES:
		return COUNTRY_ALIASES[value]
	if len(value) == 2 and value.upper() in countries():
		return value.upper()
	return _regions_by_name().get(value)


def excluded_regions() -> set[str]:
	settings = frappe.get_cached_doc(SETTINGS)
	return {r for r in (country_region(row.country) for row in settings.excluded_countries) if r}


def find_leads(emails, whatsapps, fields: list[str] = LEAD_FIELDS) -> tuple[dict, dict]:
	"""({email: lead}, {whatsapp: lead}) for existing leads, using chunked indexed lookups only.

	The one rule for "already in the system", used by Check Leads, uploads and the lead and
	partner forms. Pass normalized values (or None). Only non-blank values are looked up, and a
	row counts only when its stored value is exactly the value asked for: NULL and '' never match
	anything, and the columns' case- and accent-insensitive collation can't match another string.
	"""
	by_email, by_whatsapp = {}, {}
	for field, values, found in (("email", emails, by_email), ("whatsapp", whatsapps, by_whatsapp)):
		wanted = {v for v in values if v and v.strip()}
		for chunk in chunks(sorted(wanted)):
			for row in frappe.get_all(CONTACT, filters={field: ["in", chunk]}, fields=fields):
				if row[field] in wanted:
					found[row[field]] = row
		# every email and phone kept on a company (its contact points) matches it too
		missing = wanted - set(found)
		if missing:
			from vertex_outreach.central.company import find_by_points

			for value, row in find_by_points(missing, "Email" if field == "email" else "Phone", fields).items():
				found[value] = row
	return by_email, by_whatsapp


def classify_rows(items: list[LeadInput]) -> list[dict]:
	"""Verdict plus who/when details for each item, in order.

	An item matches a lead when its email OR its WhatsApp number does (find_leads). If the email
	matches one lead and the number a different one, it is a CONFLICT for a manager to review.
	Every match carries its "proof": what matched, which lead, who has it and since when.
	Unmatched items in an excluded country are EXCLUDED COUNTRY; other unmatched items are FRESH,
	with a note when other leads share their organization name. The organization never matches.
	"""
	leads = [i for i in items if not i.error]
	by_email, by_whatsapp = find_leads([i.email for i in leads], [i.whatsapp for i in leads])
	names = full_names({r.uploaded_by or r.owner for r in (*by_email.values(), *by_whatsapp.values())})
	excluded = excluded_regions()
	from vertex_outreach.central.company import do_not_contact

	blocked = do_not_contact([i.email for i in leads if i.email and i.email not in by_email])

	results, fresh = [], []
	for item in items:
		if item.error:
			results.append({"verdict": INVALID, "note": _(item.error)})
			continue

		email_lead = by_email.get(item.email) if item.email else None
		whatsapp_lead = by_whatsapp.get(item.whatsapp) if item.whatsapp else None
		if email_lead and whatsapp_lead and email_lead.name != whatsapp_lead.name:
			by_email_details = lead_details(email_lead, names)
			by_whatsapp_details = lead_details(whatsapp_lead, names)
			info = {
				"verdict": CONFLICT,
				"matched_on": f"{EMAIL} + {WHATSAPP}",
				"conflict": [by_email_details, by_whatsapp_details],
				"note": _(
					"The email and the WhatsApp number are on two different leads. A manager needs to review this."
				),
				**proof_fields(
					[
						lead_proof([(EMAIL, item.email)], by_email_details),
						lead_proof([(WHATSAPP, item.whatsapp)], by_whatsapp_details),
					]
				),
			}
		elif lead := email_lead or whatsapp_lead:
			matched = [
				(t, value)
				for t, value, found in (
					(EMAIL, item.email, email_lead),
					(WHATSAPP, item.whatsapp, whatsapp_lead),
				)
				if found
			]
			details = lead_details(lead, names)
			info = {
				"verdict": verdict_for_status(lead.status),
				"matched_on": " + ".join(t for t, _value in matched),
				**details,
				**proof_fields([lead_proof(matched, details)]),
			}
			if item.email and lead.email and lead.email != item.email:
				info["note"] = _("The lead has a different email: {0}").format(lead.email)
			elif item.whatsapp and lead.whatsapp and lead.whatsapp != item.whatsapp:
				info["note"] = _("The lead has a different WhatsApp number: {0}").format(lead.whatsapp)
		elif item.email and (dnc := blocked.get(item.email)):
			# archived on the do-not-contact list (bounced, junk, not a partner)
			info = {
				"verdict": DO_NOT_CONTACT,
				"matched_on": EMAIL,
				"note": _("On the do-not-contact list ({0}): {1}").format(dnc.vertex_id or dnc.name, dnc.reason or ""),
			}
		elif in_excluded := sorted(item.regions & excluded):
			info = {
				"verdict": EXCLUDED_COUNTRY,
				"note": _("{0}: excluded in Outreach Settings, cannot be claimed").format(
					", ".join(country_name(r) or r for r in in_excluded)
				),
			}
		else:
			info = {"verdict": FRESH}
			if item.organization:
				fresh.append((item.organization, info))
		results.append(info)

	_add_organization_notes(fresh)
	return results


def verdict_for_status(status: str) -> str:
	if status in DO_NOT_CONTACT_STATUSES:
		return DO_NOT_CONTACT
	if status == SIGNED:
		return SIGNED_PARTNER
	return ALREADY_CONTACTED


def lead_details(lead, names: dict[str, str]) -> dict:
	user = lead.uploaded_by or lead.owner
	return {
		"lead": lead.name,
		"status": lead.status,
		"organization": lead.organization,
		"email": lead.email,
		"whatsapp": lead.whatsapp,
		"contacted_by": user,
		"contacted_by_name": names.get(user, user),
		"contacted_on": lead.last_contacted_on or lead.claimed_on or lead.creation,
		"source": lead.source,
		"email_upload": lead.email_upload,
	}


def describe_lead(details: dict) -> str:
	"""e.g. 'LEAD-00012 (Acme Ltd), claimed by Grace Achieng on 3 Nov 2026'"""
	return details["lead"] + _lead_tail(details)


def _lead_tail(details: dict) -> str:
	"""Everything describe_lead says after the lead's name: ' (Acme Ltd), claimed by ... on ...'"""
	text = ""
	if details.get("organization"):
		text += f" ({details['organization']})"
	verb = {CLAIMED: _("claimed"), SIGNED: _("signed partner, recorded")}.get(
		details["status"], _("contacted")
	)
	text += ", " + _("{0} by {1}").format(verb, details["contacted_by_name"])
	if details.get("contacted_on"):
		text += " " + _("on {0}").format(getdate(details["contacted_on"]).strftime("%-d %b %Y"))
	return text


def lead_proof(matched: list[tuple[str, str]], details: dict) -> dict:
	"""Why an item matched a lead, in parts so the desk can link the lead for managers only.

	{"matched_on": [["Email", "x@y.com"]], "lead": "LEAD-00123", "details": " (Acme), claimed by ..."}
	"""
	return {
		"matched_on": [[kind, value] for kind, value in matched],
		"lead": details["lead"],
		"details": _lead_tail(details),
	}


def proof_text(proof: dict) -> str:
	"""e.g. 'Matched on Email: x@y.com → LEAD-00123 (Acme), claimed by Damalie on 2 Nov 2026'"""
	matched = " + ".join(f"{_(kind)}: {value}" for kind, value in proof["matched_on"])
	return _("Matched on {0} → {1}").format(matched, proof["lead"]) + proof["details"]


def proof_fields(proofs: list[dict]) -> dict:
	return {"proof": proofs, "proof_text": "; ".join(proof_text(p) for p in proofs)}


def _add_organization_notes(fresh: list[tuple[str, dict]]):
	"""Note on each FRESH item how many leads share its organization name (case-insensitive, trimmed)."""
	if not fresh:
		return
	counts: dict[str, list] = {}
	for chunk in chunks(sorted({org for org, _info in fresh})):
		# The column's collation is case-insensitive, so `in` finds every casing; count in Python,
		# naming the organization as its oldest lead spells it
		for org in frappe.get_all(
			CONTACT, filters={"organization": ["in", chunk]}, pluck="organization", order_by="creation asc"
		):
			entry = counts.setdefault(org.strip().lower(), [0, org.strip()])
			entry[0] += 1
	for org, info in fresh:
		if entry := counts.get(org.strip().lower()):
			count, display = entry
			info["note"] = (
				_("1 other lead named {0}").format(display)
				if count == 1
				else _("{0} other leads named {1}").format(count, display)
			)


def full_names(users) -> dict[str, str]:
	users = sorted(u for u in users if u)
	names = {}
	for chunk in chunks(users):
		for name, full_name in frappe.get_all(
			"User", filters={"name": ["in", chunk]}, fields=["name", "full_name"], as_list=True
		):
			names[name] = full_name or name
	return names


def new_names(prefix: str, count: int) -> list[str]:
	"""Reserve `count` consecutive PREFIX##### names from the same series the forms use."""
	if not count:
		return []
	current = frappe.db.sql("SELECT `current` FROM `tabSeries` WHERE `name` = %s FOR UPDATE", prefix)
	if current and current[0][0] is not None:
		start = int(current[0][0])
		frappe.db.sql("UPDATE `tabSeries` SET `current` = `current` + %s WHERE `name` = %s", (count, prefix))
	else:
		start = 0
		frappe.db.sql("INSERT INTO `tabSeries` (`name`, `current`) VALUES (%s, %s)", (prefix, count))
	return [f"{prefix}{n:0{NAME_DIGITS}d}" for n in range(start + 1, start + count + 1)]


def new_lead_names(count: int) -> list[str]:
	return new_names(NAME_PREFIX, count)


def insert_leads(
	items: list[LeadInput],
	status: str,
	*,
	user: str,
	source: str | None = None,
	email_upload: str | None = None,
	last_contacted_on=None,
	timestamp=None,
) -> list[str | None]:
	"""Insert a lead per item; returns the new lead's name per item, or None where it was not inserted.

	An item is skipped when its email or WhatsApp number already belongs to a lead - one that
	existed before, one another user inserted a moment ago, or an earlier item in `items`.
	The unique indexes decide, so the result is only what this call actually inserted.
	"""
	if not items:
		return []
	ts = timestamp or now()
	names = new_lead_names(len(items))
	from vertex_outreach.central.constants import COMPANY_SERIES

	# every record gets its permanent company ID (a skipped row leaves a gap, never a reuse)
	vertex_ids = new_names(COMPANY_SERIES, len(items))
	rows = (
		(
			name,
			item.email,
			email_domain(item.email) if item.email else None,
			item.whatsapp,
			item.organization,
			organization_key(item.organization),
			country_name(item.country or item.region),
			country_name(item.region),
			status,
			source,
			user,
			email_upload,
			ts if status == CLAIMED else None,
			last_contacted_on,
			ts if status == SIGNED else None,
			user,
			user,
			ts,
			ts,
			vertex_id,
		)
		for name, vertex_id, item in zip(names, vertex_ids, items, strict=True)
	)
	bulk_insert_ignore(CONTACT, CONTACT_FIELDS, rows)

	inserted = set()
	for chunk in chunks(names):
		inserted.update(frappe.get_all(CONTACT, filters={"name": ["in", chunk]}, pluck="name"))
	return [name if name in inserted else None for name in names]


def claim_fresh(
	items: list[LeadInput], infos: list[dict], *, user: str, source=None, email_upload=None
) -> list[str]:
	"""Claim every FRESH item as a Claimed lead, updating `infos` in place. Returns the new lead names.

	Items someone else claimed between the check and the insert are classified again, so they
	report who has them instead of being reported as claimed.
	"""
	fresh = [i for i, info in enumerate(infos) if info["verdict"] == FRESH]
	ts = now()
	names = insert_leads(
		[items[i] for i in fresh], CLAIMED, user=user, source=source, email_upload=email_upload, timestamp=ts
	)

	lost = []
	for i, name in zip(fresh, names, strict=True):
		if name:
			infos[i].update(claimed=1, lead=name, status=CLAIMED, contacted_by=user, contacted_on=ts)
		else:
			lost.append(i)
	for i, info in zip(lost, classify_rows([items[i] for i in lost]), strict=True):
		infos[i] = info
	return [n for n in names if n]


def mark_contacted(names: list[str], *, last_contacted_on=None):
	"""Claimed leads become Contacted; with `last_contacted_on`, every lead also gets that date.

	Leads further along (Replied, Signed Partner, ...) keep their status.
	"""
	ts, user = now(), frappe.session.user
	for chunk in chunks(list(names)):
		sets = "`status` = CASE WHEN `status` = %s THEN %s ELSE `status` END, `modified` = %s, `modified_by` = %s"
		set_params = [CLAIMED, CONTACTED, ts, user]
		where = f"`name` IN ({', '.join(['%s'] * len(chunk))})"
		where_params = list(chunk)
		if last_contacted_on:
			sets += ", `last_contacted_on` = %s"
			set_params.append(last_contacted_on)
		else:
			where += " AND `status` = %s"
			where_params.append(CLAIMED)
		frappe.db.sql(f"UPDATE `tab{CONTACT}` SET {sets} WHERE {where}", set_params + where_params)


def mark_leads_signed(
	items: list[LeadInput], *, user: str, source: str | None = None, email_upload: str | None = None
) -> tuple[list[str], list[str], list[LeadInput]]:
	"""Make the lead of every item a Signed Partner, creating it when there is none.

	Existing leads are upgraded whatever their status, keeping their organization when the item
	has none. CONFLICT items are left for a manager. Returns (inserted, upgraded, conflict items).
	"""
	upgrade: dict[str, str | None] = {}
	conflicts: list[LeadInput] = []

	def unmatched(batch: list[LeadInput]) -> list[LeadInput]:
		"""Record matched items in `upgrade`; return the items with no lead."""
		rest = []
		for item, info in zip(batch, classify_rows(batch), strict=True):
			if info["verdict"] == CONFLICT:
				conflicts.append(item)
			elif info.get("lead"):
				upgrade[info["lead"]] = item.organization or upgrade.get(info["lead"])
			elif info["verdict"] != INVALID:
				rest.append(item)
		return rest

	new = unmatched(items)
	names = insert_leads(new, SIGNED, user=user, source=source, email_upload=email_upload)
	inserted = [name for name in names if name]
	# Someone else inserted these between the check and our insert: upgrade their lead instead
	unmatched([item for item, name in zip(new, names, strict=True) if not name])

	upgraded = list(upgrade)
	bulk_update_with_organization(CONTACT, upgraded, upgrade, {"status": SIGNED})
	ts = now()
	for chunk in chunks(upgraded):
		frappe.db.sql(
			f"UPDATE `tab{CONTACT}` SET `signed_on` = %s WHERE `signed_on` IS NULL "
			f"AND `name` IN ({', '.join(['%s'] * len(chunk))})",
			[ts, *chunk],
		)
	return inserted, upgraded, conflicts


def lead_conflict_message(email_lead, whatsapp_lead) -> str:
	"""Plain text explaining that an email and a number belong to two different leads."""
	names = full_names({lead.uploaded_by or lead.owner for lead in (email_lead, whatsapp_lead)})
	return _(
		"The email is on {0} and the WhatsApp number is on {1}. A manager needs to review this conflict."
	).format(
		describe_lead(lead_details(email_lead, names)), describe_lead(lead_details(whatsapp_lead, names))
	)


def upsert_partner_lead(item: LeadInput, *, user: str, source: str | None = None) -> list[str]:
	"""Put a signed partner's email and WhatsApp number on Signed Partner leads. Returns the lead names.

	The lead matched by either identifier is upgraded, and gets the organization and any identifier
	it lacks. An identifier it already holds a different value for goes on a new lead of its own,
	so every identifier of the partner is blocked. Throws when the email and number belong to two
	different leads.
	"""
	by_email, by_whatsapp = find_leads([item.email], [item.whatsapp], fields=[*LEAD_FIELDS, "signed_on"])
	email_lead, whatsapp_lead = by_email.get(item.email), by_whatsapp.get(item.whatsapp)
	if email_lead and whatsapp_lead and email_lead.name != whatsapp_lead.name:
		frappe.throw(lead_conflict_message(email_lead, whatsapp_lead), title=_("Conflict"))

	lead = email_lead or whatsapp_lead
	if not lead:
		names = [n for n in insert_leads([item], SIGNED, user=user, source=source) if n]
		if not names:
			frappe.throw(_("Someone added this email or number a moment ago. Please save again."))
		return names

	values = {"status": SIGNED, "signed_on": lead.signed_on or now()}
	if item.organization:
		values["organization"] = item.organization
		values["organization_key"] = organization_key(item.organization)
	extra = []
	if item.email and not lead.email:
		values.update(email=item.email, domain=email_domain(item.email))
	elif item.email and lead.email != item.email:
		extra.append(LeadInput(input=item.email, email=item.email, organization=item.organization))
	if item.whatsapp and not lead.whatsapp:
		values.update(whatsapp=item.whatsapp, whatsapp_country=country_name(item.region))
	elif item.whatsapp and lead.whatsapp != item.whatsapp:
		extra.append(
			LeadInput(
				input=item.whatsapp,
				whatsapp=item.whatsapp,
				region=item.region,
				organization=item.organization,
			)
		)
	frappe.db.set_value(CONTACT, lead.name, values)
	return [lead.name, *(n for n in insert_leads(extra, SIGNED, user=user, source=source) if n)]


def find_partner_records(emails, whatsapps) -> tuple[dict, dict]:
	"""({email: record}, {whatsapp: record}) for existing Signed Partner records, in chunks."""
	by_email, by_whatsapp = {}, {}
	fields = ["name", "email", "whatsapp", "organization"]
	for field, values, found in (("email", emails, by_email), ("whatsapp", whatsapps, by_whatsapp)):
		wanted = {v for v in values if v and v.strip()}
		for chunk in chunks(sorted(wanted)):
			for row in frappe.get_all(SIGNED_PARTNER_DOCTYPE, filters={field: ["in", chunk]}, fields=fields):
				# exact, as in find_leads
				if row[field] in wanted:
					found[row[field]] = row
	return by_email, by_whatsapp


def upsert_signed_partner_records(
	items: list[LeadInput], *, user: str
) -> tuple[list[str], list[str], list[LeadInput]]:
	"""Create a Signed Partner record per item, matched by email OR WhatsApp, or update its organization.

	Returns (created, updated, items whose email and number are on two different records).
	"""
	by_email, by_whatsapp = find_partner_records([i.email for i in items], [i.whatsapp for i in items])
	organizations: dict[str, str | None] = {}
	new, conflicts = [], []
	for item in items:
		by_e, by_w = by_email.get(item.email), by_whatsapp.get(item.whatsapp)
		if by_e and by_w and by_e.name != by_w.name:
			conflicts.append(item)
		elif record := by_e or by_w:
			organizations[record.name] = item.organization or organizations.get(record.name)
		else:
			new.append(item)

	ts = now()
	names = new_names(PARTNER_NAME_PREFIX, len(new))
	bulk_insert_ignore(
		SIGNED_PARTNER_DOCTYPE,
		[
			"name",
			"email",
			"whatsapp",
			"whatsapp_country",
			"organization",
			"signed_on",
			"owner",
			"modified_by",
			"creation",
			"modified",
		],
		(
			(n, i.email, i.whatsapp, country_name(i.region), i.organization, getdate(ts), user, user, ts, ts)
			for n, i in zip(names, new, strict=True)
		),
	)
	created = set()
	for chunk in chunks(names):
		created.update(frappe.get_all(SIGNED_PARTNER_DOCTYPE, filters={"name": ["in", chunk]}, pluck="name"))

	updated = list(organizations)
	bulk_update_with_organization(
		SIGNED_PARTNER_DOCTYPE, [n for n in updated if organizations[n]], organizations, {}
	)
	return [n for n in names if n in created], updated, conflicts


def bulk_update_with_organization(doctype: str, names: list[str], organizations: dict, values: dict):
	"""UPDATE in chunks: set `values` on every row, and organization per row where one is given."""
	ts, user = now(), frappe.session.user
	for chunk in chunks(names):
		sets, params = [], []
		for field, value in values.items():
			sets.append(f"`{field}` = %s")
			params.append(value)
		with_org = [n for n in chunk if organizations.get(n)]
		if with_org:
			sets.append(
				"`organization` = CASE `name` "
				+ " ".join(["WHEN %s THEN %s"] * len(with_org))
				+ " ELSE `organization` END"
			)
			for n in with_org:
				params += [n, organizations[n]]
			if doctype == CONTACT:
				sets.append(
					"`organization_key` = CASE `name` "
					+ " ".join(["WHEN %s THEN %s"] * len(with_org))
					+ " ELSE `organization_key` END"
				)
				for n in with_org:
					params += [n, organization_key(organizations[n])]
		sets += ["`modified` = %s", "`modified_by` = %s"]
		params += [ts, user]
		frappe.db.sql(
			f"UPDATE `tab{doctype}` SET {', '.join(sets)} WHERE `name` IN ({', '.join(['%s'] * len(chunk))})",
			params + chunk,
		)


MIN_COMPANY_SEARCH = 3
MAX_COMPANY_MATCHES = 20


def search_companies(company: str, limit: int = MAX_COMPANY_MATCHES) -> dict:
	"""Leads whose company name looks like `company`, for a checker to look at before contacting.

	Information only: never a verdict, never a claim. Names are compared by organization_key
	(case, punctuation, extra spaces and suffixes like Ltd ignored). The same name ranks first,
	then names containing every word, then names containing the main word; at most `limit`.
	One query: the inner part reads only the indexed organization_key (with the primary key it
	carries), the outer part fetches the shown columns of those few rows.

	Returns {"query", "key", "matches": [...], "total"} or {"query", "error"} when too short.
	"""
	found = company_rows(company, limit)
	if "error" in found:
		return found
	rows = found["rows"]
	names = full_names({r.uploaded_by or r.owner for r in rows})
	matches = [
		{
			"lead": r.name,
			"organization": r.organization,
			"country": r.country,
			"email": r.email,
			"whatsapp": r.whatsapp,
			"status": r.status,
			"claimed_by": r.uploaded_by or r.owner,
			"claimed_by_name": names.get(r.uploaded_by or r.owner, r.uploaded_by or r.owner),
			"claimed_on": r.claimed_on or r.creation,
		}
		for r in rows
	]
	return {"query": found["query"], "key": found["key"], "matches": matches, "total": rows[0].total if rows else 0}


def company_rows(company: str, limit: int = MAX_COMPANY_MATCHES) -> dict:
	"""The leads search_companies ranks for `company`, as rows with their names:
	{"query", "key", "rows"} or {"query", "error"}. Also used by Record SLA signed."""
	query = (company or "").strip()
	key = organization_key(query)
	if not key or len(key) < MIN_COMPANY_SEARCH:
		return {
			"query": query,
			"error": _("Type at least {0} letters of the company name (not counting words like Ltd).").format(
				MIN_COMPANY_SEARCH
			),
		}

	words = sorted(set(key.split()))
	main = main_company_word(key)
	params = {"key": key, "main": f"%{main}%", "main_start": f"{main}%", "main_word": f"% {main}%"}
	all_words = " AND ".join(f"`organization_key` LIKE %(w{i})s" for i in range(len(words)))
	params.update({f"w{i}": f"%{w}%" for i, w in enumerate(words)})
	rows = frappe.db.sql(
		f"""
		SELECT c.`name`, c.`organization`, c.`country`, c.`email`, c.`whatsapp`, c.`status`,
			c.`uploaded_by`, c.`owner`, c.`claimed_on`, c.`creation`, m.`total`
		FROM (
			SELECT `name`, `organization_key`,
				CASE WHEN `organization_key` = %(key)s THEN 0 WHEN {all_words} THEN 1 ELSE 2 END AS `tier`,
				(`organization_key` LIKE %(main_start)s OR `organization_key` LIKE %(main_word)s) AS `word_start`,
				COUNT(*) OVER () AS `total`
			FROM `tab{CONTACT}`
			WHERE `organization_key` LIKE %(main)s
			ORDER BY `tier`, `word_start` DESC, CHAR_LENGTH(`organization_key`), `organization_key`, `name`
			LIMIT {int(limit)}
		) m
		JOIN `tab{CONTACT}` c ON c.`name` = m.`name`
		ORDER BY m.`tier`, m.`word_start` DESC, CHAR_LENGTH(m.`organization_key`), m.`organization_key`, c.`name`
		""",
		params,
		as_dict=True,
	)
	return {"query": query, "key": key, "rows": rows}


def update_organization_keys(names: list[str] | None = None):
	"""Recompute organization_key for the given leads (every lead when None), in chunks."""
	if names is None:
		names = frappe.db.sql_list(f"SELECT `name` FROM `tab{CONTACT}`")
	for chunk in chunks(list(names)):
		rows = frappe.db.sql(
			f"SELECT `name`, `organization`, `organization_key` FROM `tab{CONTACT}` "
			f"WHERE `name` IN ({', '.join(['%s'] * len(chunk))})",
			chunk,
		)
		changed = [(name, organization_key(org)) for name, org, key in rows if organization_key(org) != key]
		if not changed:
			continue
		frappe.db.sql(
			f"UPDATE `tab{CONTACT}` SET `organization_key` = CASE `name` "
			+ " ".join(["WHEN %s THEN %s"] * len(changed))
			+ f" END WHERE `name` IN ({', '.join(['%s'] * len(changed))})",
			[v for pair in changed for v in pair] + [name for name, _key in changed],
		)


def release_stale_claims() -> int:
	"""Daily: delete Claimed leads never contacted within the configured days, so they can be claimed again."""
	days = frappe.db.get_single_value(SETTINGS, "release_claimed_after_days")
	if not days or days <= 0:
		return 0
	cutoff = add_days(now_datetime(), -days)
	names = frappe.db.sql_list(
		f"SELECT `name` FROM `tab{CONTACT}` WHERE `status` = %s AND `last_contacted_on` IS NULL "
		"AND COALESCE(`claimed_on`, `creation`) < %s",
		(CLAIMED, cutoff),
	)
	for chunk in chunks(names):
		frappe.db.delete(CONTACT, {"name": ["in", chunk]})
	return len(names)


def bulk_insert_ignore(doctype: str, fields: list[str], rows):
	"""Insert rows, silently skipping any that would duplicate a primary or unique key.

	frappe.db.bulk_insert(ignore_duplicates=True) is correct but builds every statement
	value-by-value through pypika (~16s for 50k contacts). On MariaDB a parameterized
	multi-row INSERT IGNORE does the same in ~4s.
	"""
	if frappe.db.db_type != "mariadb":
		frappe.db.bulk_insert(doctype, fields, rows, ignore_duplicates=True)
		return

	columns = ", ".join(f"`{f}`" for f in fields)
	placeholder = "(" + ", ".join(["%s"] * len(fields)) + ")"
	rows = list(rows)
	for chunk in chunks(rows, INSERT_CHUNK_SIZE):
		frappe.db.sql(
			f"INSERT IGNORE INTO `tab{doctype}` ({columns}) VALUES " + ", ".join([placeholder] * len(chunk)),
			[value for row in chunk for value in row],
		)
