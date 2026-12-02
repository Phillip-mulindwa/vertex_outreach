# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""One company, several records.

Matching is by email or WhatsApp, so one company can exist as several Outreach Contact records
(one per email). A manager can link them as the same company on the company page: each linked
record's `company_group` names the group's main record; the main record's is empty. Nothing is
merged or deleted, and unlinking puts a record back on its own.

A record that isn't linked is a group of one, named after itself, so every rule below works the
same for linked and unlinked companies. Wins are deduplicated per group: one counted SLA (and one
portal) per company.
"""

import frappe

CONTACT = "Outreach Contact"

# free email providers: a shared domain there says nothing about the company
FREE_DOMAINS = frozenset("""
gmail.com googlemail.com yahoo.com yahoo.fr yahoo.co.uk yahoo.co.in ymail.com rocketmail.com hotmail.com
hotmail.fr hotmail.co.uk outlook.com outlook.fr live.com live.fr live.co.uk msn.com icloud.com me.com mac.com
aol.com mail.com gmx.com gmx.de gmx.net web.de proton.me protonmail.com zoho.com zohomail.com yandex.com
yandex.ru mail.ru inbox.ru bk.ru list.ru rediffmail.com qq.com 163.com 126.com sina.com orange.fr
wanadoo.fr free.fr laposte.net sfr.fr btinternet.com hey.com tutanota.com fastmail.com
""".split())


def is_free_domain(domain: str | None) -> bool:
	return not domain or domain.lower().strip() in FREE_DOMAINS


def main_of(lead: str | None) -> str | None:
	"""The group's main record (the record itself when it isn't linked)."""
	if not lead:
		return None
	return frappe.db.get_value(CONTACT, lead, "company_group") or lead


def members(lead: str | None) -> list[str]:
	"""Every record of the company `lead` belongs to, the main record first."""
	main = main_of(lead)
	if not main:
		return []
	linked = frappe.get_all(CONTACT, filters={"company_group": main}, pluck="name", order_by="creation")
	return [main, *[n for n in linked if n != main]]


def mains_of(leads) -> dict[str, str]:
	"""{lead: its group's main record} for many records in one query."""
	leads = [x for x in dict.fromkeys(leads or []) if x]
	if not leads:
		return {}
	found = dict(frappe.get_all(CONTACT, filters={"name": ["in", leads]}, fields=["name", "company_group"],
		as_list=True))
	return {lead: found.get(lead) or lead for lead in leads}


def groups_of(leads) -> dict[str, list[str]]:
	"""{lead: every record of its company} for many records in two queries."""
	mains = mains_of(leads)
	if not mains:
		return {}
	by_main: dict[str, list[str]] = {m: [m] for m in mains.values()}
	for name, main in frappe.get_all(CONTACT, filters={"company_group": ["in", list(by_main)]},
		fields=["name", "company_group"], order_by="creation", as_list=True):
		if name not in by_main[main]:
			by_main[main].append(name)
	return {lead: by_main[main] for lead, main in mains.items()}


# Possibly the same company
# -------------------------

LAST_DIGITS = 9  # the same rule as matching a number (operations.paste.LOCAL_DIGITS)
MAX_LIKELY = 20


def likely_duplicates(lead: str) -> list[dict]:
	"""Other records that may be the same company as `lead`'s: the same email domain (not a free
	provider), the same organization_key, or a WhatsApp number with the same last 9 digits. One
	entry per other company (its main record), with why: [{"id", "reasons"}]."""
	group = members(lead)
	if not group:
		return []
	rows = frappe.get_all(CONTACT, filters={"name": ["in", group]}, fields=["domain", "organization_key", "whatsapp"])
	domains = sorted({r.domain.lower() for r in rows if r.domain and not is_free_domain(r.domain)})
	keys = sorted({r.organization_key for r in rows if r.organization_key})
	tails = sorted({t for r in rows if len(t := "".join(c for c in (r.whatsapp or "") if c.isdigit())[-LAST_DIGITS:])
		== LAST_DIGITS})
	conditions, values = [], {"group": group, "limit": MAX_LIKELY * 5}
	reasons = []
	if domains:
		conditions.append("`domain` in %(domains)s")
		values["domains"] = domains
		reasons.append(("domain", "lower(`domain`) in %(domains)s"))
	if keys:
		conditions.append("`organization_key` in %(keys)s")
		values["keys"] = keys
		reasons.append(("name", "`organization_key` in %(keys)s"))
	for i, tail in enumerate(tails):
		conditions.append(f"`whatsapp` like %(tail{i})s")
		values[f"tail{i}"] = f"%{tail}"
	if tails:
		reasons.append(("whatsapp", " or ".join(f"`whatsapp` like %(tail{i})s" for i in range(len(tails)))))
	if not conditions:
		return []
	flags = ", ".join(f"({sql}) as `by_{key}`" for key, sql in reasons)
	found = frappe.db.sql(
		f"""select `name`, `company_group`, {flags} from `tab{CONTACT}`
		where `name` not in %(group)s and ({" or ".join(conditions)})
		order by `creation` limit %(limit)s""",  # noqa: S608 - fixed column names only
		values,
		as_dict=True,
	)
	out: dict[str, set] = {}
	for r in found:
		why = out.setdefault(r.company_group or r.name, set())
		why.update(key for key, _sql in reasons if r.get(f"by_{key}"))
	order = ("name", "domain", "whatsapp")
	return [{"id": main, "reasons": [k for k in order if k in why]} for main, why in list(out.items())[:MAX_LIKELY]]


# Linking and unlinking
# ---------------------


def counted_wins(leads) -> list:
	"""The counted wins of these records, oldest first (the rule of distribute.credited_win)."""
	from vertex_outreach.operations.distribute import NOT_COUNTED, PARTNER_WIN

	return frappe.get_all(
		PARTNER_WIN,
		filters={"partner": ["in", list(leads) or [""]], "duplicate_of": ["is", "not set"], "removed_from_source": 0,
			"review_status": ["not in", list(NOT_COUNTED)]},
		fields=["name", "partner", "company", "win_type", "win_date", "credited_to", "team"],
		order_by="win_date asc, creation asc",
	)


def counted_twice(leads) -> dict[str, list]:
	"""{win type: its counted wins} where one company has more than one, e.g. two records that
	each had an SLA counted before they were linked."""
	by_type: dict[str, list] = {}
	for w in counted_wins(leads):
		by_type.setdefault(w.win_type, []).append(w)
	return {t: ws for t, ws in by_type.items() if len(ws) > 1}


def planned_group(main: str, others) -> tuple[str, list[str]]:
	"""(the main record, every record that would be linked under it) for linking `others` to
	`main`'s company: whole companies move, so a record already linked brings its company along."""
	target = main_of(main)
	moving = []
	for other in others or []:
		for name in members(other):
			if name != target and name not in moving and main_of(name) != target:
				moving.append(name)
	return target, moving


def link(main: str, others) -> list[str]:
	"""Link `others` (and the records linked with them) to `main`'s company. Nothing is merged or
	deleted and no win changes: wins already counted stay counted (see counted_twice)."""
	target, moving = planned_group(main, others)
	if not moving:
		return []
	from frappe import _

	label = frappe.db.get_value(CONTACT, target, "organization") or target
	user = frappe.utils.get_fullname(frappe.session.user)
	for name in moving:
		frappe.db.set_value(CONTACT, name, "company_group", target, update_modified=False)
		frappe.get_doc(CONTACT, name).add_comment("Info", _("Linked as the same company as {0} by {1}").format(
			label, user))
	frappe.get_doc(CONTACT, target).add_comment("Info", _("{0} linked as the same company by {1}").format(
		", ".join(frappe.db.get_value(CONTACT, n, "organization") or n for n in moving), user))
	return moving


def unlink(lead: str) -> str | None:
	"""Put `lead` back on its own. When it is the main record, the others stay linked together
	under the oldest of them. Returns the main record the others are under now (if any)."""
	from frappe import _

	group = members(lead)
	if len(group) < 2:
		return None
	user = frappe.utils.get_fullname(frappe.session.user)
	main = group[0]
	if lead == main:
		rest = group[1:]
		main = rest[0]
		frappe.db.set_value(CONTACT, main, "company_group", None, update_modified=False)
		for name in rest[1:]:
			frappe.db.set_value(CONTACT, name, "company_group", main, update_modified=False)
	else:
		frappe.db.set_value(CONTACT, lead, "company_group", None, update_modified=False)
	frappe.get_doc(CONTACT, lead).add_comment("Info", _("Unlinked from {0} by {1}: on its own again").format(
		frappe.db.get_value(CONTACT, main, "organization") or main, user))
	return main
