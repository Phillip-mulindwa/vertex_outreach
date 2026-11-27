# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from vertex_outreach.operations.importer import REQUIRED_TARGETS


class ImportTemplate(Document):
	def validate(self):
		targets = [c.target_field for c in self.columns]
		repeated = sorted({t for t in targets if targets.count(t) > 1})
		if repeated:
			frappe.throw(_("Each target field may appear once: {0}").format(", ".join(repeated)))
		missing = [t for t in REQUIRED_TARGETS if t not in targets]
		if "email" not in targets and "whatsapp" not in targets:
			missing.append("email or whatsapp")
		if missing:
			frappe.throw(_("The template needs these target fields: {0}").format(", ".join(missing)))
		if self.source_kind != "Upload":
			frappe.msgprint(
				_("Only Upload works for now. Google Sheet and SharePoint Excel come in a later phase."),
				indicator="orange",
			)
