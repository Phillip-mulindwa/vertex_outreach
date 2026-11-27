# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from vertex_outreach.meetings import only_for
from vertex_outreach.operations import metrics
from vertex_outreach.operations.distribute import APPROVED, PENDING_REVIEW, REJECTED, SUPERSEDED
from vertex_outreach.operations.scope import REVIEW_ROLES


class PartnerWin(Document):
	def on_update(self):
		metrics.clear_cache()

	def on_trash(self):
		metrics.clear_cache()


@frappe.whitelist(methods=["POST"])
def review_claim(name: str, decision: str) -> dict:
	"""Approve or reject a duplicate claim.

	Approve: this claim takes the credit and the win it duplicated stops counting (Superseded),
	so a partner is still credited once per win type. Reject: it stays out of the totals."""
	only_for(REVIEW_ROLES)
	if decision not in (APPROVED, REJECTED):
		frappe.throw(_("Decide Approved or Rejected."))
	doc = frappe.get_doc("Partner Win", name)
	if doc.review_status != PENDING_REVIEW:
		frappe.throw(_("{0} is not waiting for review.").format(name))
	if decision == APPROVED:
		original = doc.duplicate_of
		if original:
			frappe.db.set_value(
				"Partner Win",
				original,
				{"duplicate_of": doc.name, "review_status": SUPERSEDED, "reviewed_by": frappe.session.user},
			)
		# other pending claims for the same partner now duplicate this one
		for other in frappe.get_all(
			"Partner Win",
			filters={"duplicate_of": original, "name": ["!=", doc.name], "review_status": PENDING_REVIEW},
			pluck="name",
		):
			frappe.db.set_value("Partner Win", other, "duplicate_of", doc.name)
		doc.duplicate_of = None
	doc.review_status = decision
	doc.reviewed_by = frappe.session.user
	doc.save(ignore_permissions=True)
	return {"name": doc.name, "review_status": doc.review_status}


def on_doctype_update():
	frappe.db.add_index("Partner Win", ["partner", "win_type"])
	frappe.db.add_index("Partner Win", ["credited_to", "win_date"])
