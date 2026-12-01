# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Double submissions counted twice (two counted wins for the same partner and win type, like
PW-00003 and PW-00004): the earliest keeps counting, each later one becomes its duplicate,
Rejected with the reason "Automatic: double submission". Nothing is deleted and every change is
in the win's version history. Then every counted win gets its dedupe_key, so the unique index
keeps it that way."""

import frappe
from frappe.utils import now_datetime

from vertex_outreach.operations.distribute import PARTNER_WIN, REJECTED
from vertex_outreach.operations.metrics import BASE, WIN

REASON = "Automatic: double submission"


def execute():
	frappe.reload_doc("vertex_outreach", "doctype", "partner_win")
	fix_double_submissions()
	backfill_keys()


def counted_wins() -> list[dict]:
	return frappe.db.sql(
		f"""select `name`, `partner`, `win_type` from `tabPartner Win`
		where {BASE[WIN]} and ifnull(`partner`, '') != ''
		order by `partner`, `win_type`, `win_date`, `creation`, `name`""",  # noqa: S608
		as_dict=True,
	)


def fix_double_submissions() -> int:
	first: dict[tuple[str, str], str] = {}
	fixed = 0
	for win in counted_wins():
		key = (win.partner, win.win_type)
		if key not in first:
			first[key] = win.name  # the earliest (the same order as distribute.credited_win)
			continue
		doc = frappe.get_doc(PARTNER_WIN, win.name)
		doc.update(
			{
				"duplicate_of": first[key],
				"review_status": REJECTED,
				"decided_by": "Administrator",
				"decided_on": now_datetime(),
				"decision_reason": REASON,
				"dedupe_key": None,
			}
		)
		doc.flags.ignore_permissions = True
		doc.save(ignore_version=False)  # kept in the version history
		fixed += 1
	return fixed


def backfill_keys():
	frappe.db.sql("update `tabPartner Win` set `dedupe_key` = null")
	frappe.db.sql(
		f"""update `tabPartner Win` set `dedupe_key` = concat(`partner`, '|', `win_type`)
		where {BASE[WIN]} and ifnull(`partner`, '') != '' and ifnull(`win_type`, '') != ''"""  # noqa: S608
	)
