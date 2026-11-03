# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import escape_html, today

from vertex_outreach.contacts import drop_inherited_countries
from vertex_outreach.meetings import (
	apply_to_lead,
	clean_contact_details,
	clean_email,
	create_lead,
	match_lead,
	options,
)


class MeetingLog(Document):
	def before_insert(self):
		drop_inherited_countries(self)

	def validate(self):
		self._validate_options()
		self.company_name = (self.company_name or "").strip() or None
		self.email = clean_email(self.email)
		self.contact_details, whatsapp = clean_contact_details(self.contact_details, self.country)
		if not self.email and not self.contact_details:
			frappe.throw(_("Enter an email, the contact details, or both."), title=_("Missing contact"))

		# The lead is whichever has this email or WhatsApp number, never one picked by company name
		lead = match_lead(self.email, whatsapp)
		if not lead and not self.email and not whatsapp:
			frappe.throw(
				_(
					"{0} is not a full phone number, so no lead can be found or added for it. "
					"Add the country code (like +256) or pick the Country, or enter an email."
				).format(escape_html(self.contact_details)),
				title=_("No lead"),
			)
		self.flags.matched_lead = bool(lead)
		self.lead = lead.name if lead else create_lead(self, whatsapp)

		if not self.follow_up_sent:
			self.follow_up_sent_on = None
		elif not self.follow_up_sent_on:
			self.follow_up_sent_on = today()

	def on_update(self):
		apply_to_lead(self)

	def _validate_options(self):
		"""Time, Contacted via and From email take the options listed in Outreach Settings."""
		for field, allowed in options().items():
			value = self.get(field)
			if value and value not in allowed:
				frappe.throw(
					_("{0} is not an option for {1}. The options are set in Outreach Settings.").format(
						escape_html(value), _(self.meta.get_label(field))
					),
					title=_("Not an option"),
				)
