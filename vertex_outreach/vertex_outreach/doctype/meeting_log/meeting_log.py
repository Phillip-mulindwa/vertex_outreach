# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import escape_html

from vertex_outreach.contacts import country_region, drop_inherited_countries
from vertex_outreach.identifiers import normalize_phone
from vertex_outreach.operations.importer import match_staff_quietly
from vertex_outreach.operations.metrics import clear_cache as clear_metrics_cache
from vertex_outreach.meetings import (
	apply_to_lead,
	clean_email,
	clean_number,
	create_lead,
	current_time_slot,
	match_lead,
	time_slots,
)


class MeetingLog(Document):
	def before_save(self):
		from vertex_outreach.vertex_outreach.doctype.team.team import stamp_team

		# the team it is recorded for stays with it (Team: stamp_team)
		if not self.is_imported:
			stamp_team(self, "staff")
		from vertex_outreach.central import company

		company.stamp_meeting_va(self)

	def before_insert(self):
		from vertex_outreach.central import company

		company.stamp_new_meeting(self)
		# keep a country the number is from, even when it is the system default
		region = normalize_phone(self.number).region if self.number else None
		if not (region and country_region(self.country) == region):
			drop_inherited_countries(self)

	def before_validate(self):
		# a daily-report row without a time keeps an empty slot
		if self.is_new() and not self.time_slot and not self.import_row_key and not self.is_imported:
			self.time_slot = current_time_slot()

	def validate(self):
		if self.is_imported:
			from vertex_outreach.central import company

			# from the partner data export: linked to its company by ID, no lead matching
			return company.validate_imported_meeting(self)
		self._validate_time_slot()
		self.company = (self.company or "").strip() or None
		self.contacted_by = (self.contacted_by or "").strip() or None
		if not self.staff and self.contacted_by:
			self.staff = match_staff_quietly(self.contacted_by)
		self.email = clean_email(self.email)
		self.number, whatsapp = clean_number(self.number, self.country)
		if not self.email and not self.number:
			frappe.throw(_("Enter an email, a number, or both."), title=_("Missing contact"))
		if not self.company:
			# before any lead is found or created
			frappe.throw(_("Enter the company."), frappe.MandatoryError, title=_("Missing company"))

		# The lead is whichever has this email or WhatsApp number, never one picked by company name
		lead = match_lead(self.email, whatsapp)
		if not lead and not self.email and not whatsapp:
			frappe.throw(
				_(
					"{0} is not a full phone number, so no lead can be found or added for it. "
					"Add the country code (like +256) or pick the Country, or enter an email."
				).format(escape_html(self.number)),
				title=_("No lead"),
			)
		self.flags.matched_lead = bool(lead)
		self.lead = lead.name if lead else create_lead(self, whatsapp)

	def on_update(self):
		if not self.is_imported:
			apply_to_lead(self)
			from vertex_outreach.central.owner import on_live_meeting

			on_live_meeting(self)
		clear_metrics_cache()

	def on_trash(self):
		clear_metrics_cache()

	def _validate_time_slot(self):
		"""Time takes the slots listed in Outreach Settings; one removed since stays on old meetings."""
		if not self.time_slot or self.time_slot in time_slots():
			return
		if not self.is_new() and self.time_slot == self.get_db_value("time_slot"):
			return
		frappe.throw(
			_("{0} is not one of the time slots. They are set in Outreach Settings.").format(
				escape_html(self.time_slot)
			),
			title=_("Not a time slot"),
		)


def on_doctype_update():
	frappe.db.add_index("Meeting Log", ["staff", "meeting_date"])
