# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""One change of a company's owner (P5): who, when, why, from -> to. Written only by
central/owner.set_owner, the one place an owner changes; never edited afterwards."""

from frappe.model.document import Document


class CompanyOwnerChange(Document):
	pass
