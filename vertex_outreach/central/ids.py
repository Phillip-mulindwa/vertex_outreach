# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Permanent IDs. Companies keep the export's CMP-xxxxx and meetings its MTG-xxxxx; records made
in the system take the next number of the same series (tabSeries "CMP-" and "MTG-"), so an ID is
never reused. An ID, once given, is never changed silently: when a live record is matched to an
export company, its own ID is kept in previous_vertex_ids."""

import re

import frappe

from vertex_outreach.central.constants import COMPANY_SERIES, EVENT_SERIES, ID_DIGITS, MEETING_SERIES

ID_RE = re.compile(r"^(CMP|MTG|INT|SLA|PRT|DQI|FUP|ARC|CON)-\d+$", re.I)


def next_ids(series: str, count: int = 1, digits: int = ID_DIGITS) -> list[str]:
	"""Reserve `count` consecutive IDs of `series`."""
	from vertex_outreach.contacts import new_names

	if not count:
		return []
	if digits == ID_DIGITS:
		return new_names(series, count)
	names = new_names(series, count)
	return [f"{series}{int(n[len(series):]):0{digits}d}" for n in names]


def number_of(vertex_id: str | None) -> int:
	m = re.search(r"(\d+)$", vertex_id or "")
	return int(m.group(1)) if m else 0


def raise_series(series: str, at_least: int):
	"""Make the series' next number come after `at_least` (never lowers it)."""
	current = frappe.db.sql("select `current` from `tabSeries` where `name` = %s for update", series)
	if not current:
		frappe.db.sql("insert into `tabSeries` (`name`, `current`) values (%s, %s)", (series, at_least))
	elif (current[0][0] or 0) < at_least:
		frappe.db.sql("update `tabSeries` set `current` = %s where `name` = %s", (at_least, series))


def series_current(series: str) -> int:
	row = frappe.db.sql("select `current` from `tabSeries` where `name` = %s", series)
	return int(row[0][0] or 0) if row else 0


def stamp_company(doc):
	if not doc.get("vertex_id"):
		doc.vertex_id = next_ids(COMPANY_SERIES)[0]


def stamp_meeting(doc):
	if not doc.get("vertex_id"):
		doc.vertex_id = next_ids(MEETING_SERIES)[0]


def company_ids(names) -> dict[str, str]:
	"""{record: the Vertex ID of its company (the group's main record's)}."""
	from vertex_outreach import company_groups
	from vertex_outreach.central.constants import CONTACT

	mains = company_groups.mains_of(names)
	if not mains:
		return {}
	ids = dict(frappe.get_all(CONTACT, filters={"name": ["in", sorted(set(mains.values()) | set(mains))]},
		fields=["name", "vertex_id"], as_list=True))
	return {n: ids.get(m) or ids.get(n) or "" for n, m in mains.items()}


def find_by_vertex_id(text: str) -> str | None:
	"""The Outreach Contact a typed ID points to: a company ID, or the company of a meeting,
	win, event or check."""
	from vertex_outreach.central.constants import CHECK, CONTACT, EVENT, MEETING_LOG, PARTNER_WIN

	text = (text or "").strip().upper()
	if not ID_RE.match(text):
		return None
	prefix = text.split("-")[0]
	if prefix == "CMP":
		return frappe.db.get_value(CONTACT, {"vertex_id": text}, "name") or frappe.db.get_value(
			CONTACT, {"previous_vertex_ids": ["like", f"%{text}%"]}, "name")
	if prefix == "MTG":
		return frappe.db.get_value(MEETING_LOG, {"vertex_id": text}, "lead")
	if prefix in ("SLA", "PRT"):
		return frappe.db.get_value(PARTNER_WIN, {"vertex_id": text}, "partner") or frappe.db.get_value(
			CONTACT, {"sla_record_id" if prefix == "SLA" else "portal_record_id": text}, "name")
	if prefix == "INT":
		return frappe.db.get_value(EVENT, text, "lead")
	if prefix in ("DQI", "FUP"):
		return frappe.db.get_value(CHECK, {"vertex_id": text}, "lead")
	if prefix == "CON":
		return frappe.db.get_value("Company Contact Point", {"vertex_id": text}, "parent")
	return None


__all__ = ["EVENT_SERIES", "next_ids", "raise_series", "stamp_company", "stamp_meeting"]
