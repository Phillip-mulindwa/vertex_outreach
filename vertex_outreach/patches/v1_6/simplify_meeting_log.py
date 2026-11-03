# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Meeting Log's simpler design: map the old fields onto the new ones, drop the old columns,
and delete what only the old design used. Idempotent."""

import frappe

MEETING_LOG = "Meeting Log"
OLD_COLUMNS = (
	"company_name",
	"contact_person",
	"contacted_via",
	"contact_details",
	"note",
	"meeting_round",
	"follow_up_date",
	"follow_up_sent",
	"follow_up_sent_on",
	"answered",
	"from_email",
)
OLD_RECORDS = (
	("Page", "meeting-sheet"),
	("Report", "Meeting Sheet"),
	("Report", "Meeting Log Report"),
	("Number Card", "Meetings This Week"),
	("Number Card", "Follow-ups Overdue"),
	("Number Card", "Awaiting Answer"),
)
OLD_OPTION_TABLES = ("contacted_via_options", "mailbox_options")


def execute():
	columns = table_columns()
	map_old_values(columns)
	for column in OLD_COLUMNS:
		if column in columns:
			frappe.db.sql_ddl(f"alter table `tabMeeting Log` drop column `{column}`")
	table_columns()
	for doctype, name in OLD_RECORDS:
		if frappe.db.exists(doctype, name):
			frappe.delete_doc(doctype, name, ignore_permissions=True, force=True)
	frappe.db.delete(
		"Meeting Log Option", {"parenttype": "Outreach Settings", "parentfield": ["in", OLD_OPTION_TABLES]}
	)
	frappe.db.delete("Singles", {"doctype": "Outreach Settings", "field": "send_followup_reminders"})


def table_columns() -> set[str]:
	"""The table's columns as they are now, not as Frappe last cached them."""
	frappe.cache.hdel("table_columns", f"tab{MEETING_LOG}")
	return set(frappe.db.get_table_columns(MEETING_LOG))


def map_old_values(columns: set[str]):
	"""contact_details -> number, company_name -> company, and follow_up from follow_up_sent and
	answered: Replied if sent and answered Yes, Sent if sent, else Pending. A meeting whose new
	field already has a value keeps it."""
	if "contact_details" in columns:
		frappe.db.sql(
			"""update `tabMeeting Log` set number = contact_details
			where ifnull(number, '') = '' and ifnull(contact_details, '') != ''"""
		)
	if "company_name" in columns:
		frappe.db.sql(
			"""update `tabMeeting Log` set company = company_name
			where ifnull(company, '') = '' and ifnull(company_name, '') != ''"""
		)
	if "follow_up_sent" in columns:
		answered = "answered = 'Yes'" if "answered" in columns else "0"
		frappe.db.sql(
			f"""update `tabMeeting Log` set follow_up = case
				when follow_up_sent = 1 and {answered} then 'Replied'
				when follow_up_sent = 1 then 'Sent'
				else 'Pending' end
			where ifnull(follow_up, '') in ('', 'Pending')"""
		)
	frappe.db.sql("update `tabMeeting Log` set follow_up = 'Pending' where ifnull(follow_up, '') = ''")
	frappe.db.sql("update `tabMeeting Log` set outcome = 'Undecided' where ifnull(outcome, '') = ''")
