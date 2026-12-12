# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from vertex_outreach.meetings import only_for
from vertex_outreach.operations import metrics
from vertex_outreach.operations.distribute import APPROVED, PENDING_REVIEW, REJECTED, SUPERSEDED
from vertex_outreach.operations.scope import REVIEW_ROLES


class PartnerWin(Document):
	def before_save(self):
		from vertex_outreach.vertex_outreach.doctype.team.team import stamp_team

		from vertex_outreach.vertex_outreach.doctype.team.team import team_of_user

		# the team it is recorded for stays with it (Team: stamp_team). Someone with no team (Operations, an
		# admin) records it for the team that owns the company at the time (P5); Operations' own stays without
		fallback = None
		if self.is_new() and not frappe.flags.get("vo_record_team") and not team_of_user(self.credited_to):
			owner = frappe.db.get_value("Outreach Contact", self.partner, ["owner_type", "owner_team"], as_dict=True)
			if owner and owner.owner_type == "Team":
				fallback = owner.owner_team
		stamp_team(self, "credited_to", fallback)

	def validate(self):
		from vertex_outreach.operations import wins

		# imported wins often name only the team (they count for it); every other win names its person
		if not self.is_imported and not self.credited_to and not self.flags.ignore_mandatory:
			frappe.throw(_("Choose who this win is credited to."), title=_("Credited to"))

		if self.is_imported:
			from vertex_outreach.central import company

			company.validate_imported_win(self)
		elif self.source in wins.HAND:
			wins.validate_manual(self)
		else:
			wins.guard_import_wins(self)
		wins.claim_dedupe_key(self)

	def show_unique_validation_message(self, e):
		"""The unique index on dedupe_key caught a second counted win (a race the lock missed)."""
		if "dedupe_key" in str(e):
			from vertex_outreach.operations import wins

			frappe.throw(_("Already recorded: {0} for {1} is already counted.").format(
				_(self.win_type), self.company or self.partner), wins.AlreadyCreditedError, title=_("Already recorded"))
		super().show_unique_validation_message(e)

	def on_update(self):
		metrics.clear_cache()
		from vertex_outreach.central.owner import on_live_win

		on_live_win(self)

	def on_trash(self):
		from vertex_outreach.operations import wins

		if self.is_imported or self.flags.get("vo_undo"):
			pass  # vo_undo: a Needs Checking answer taken back within 10 minutes (central/actions.py)
		elif self.source in wins.HAND:
			wins.check_can_change(self)
		else:
			wins.guard_import_wins(self)
		metrics.clear_cache()


@frappe.whitelist(methods=["POST"])
def review_claim(name: str, decision: str, reason: str | None = None) -> dict:
	"""Approve or reject a duplicate claim, recording who decided, when and why.

	Approve: this claim takes the credit and the win it duplicated stops counting (Superseded),
	so a partner is still credited once per win type. Reject: it stays out of the totals.
	Every change is saved through the document with a Version, so it is in the history (even in
	tests, where Frappe otherwise skips versions)."""
	only_for(REVIEW_ROLES)
	if decision not in (APPROVED, REJECTED):
		frappe.throw(_("Decide Approved or Rejected."))
	doc = frappe.get_doc("Partner Win", name)
	if doc.review_status != PENDING_REVIEW:
		frappe.throw(_("{0} is not waiting for review.").format(name))
	decided = {
		"decided_by": frappe.session.user,
		"decided_on": now_datetime(),
		"decision_reason": (reason or "").strip() or None,
	}
	if decision == APPROVED:
		original = doc.duplicate_of
		if original:
			superseded = frappe.get_doc("Partner Win", original)
			superseded.update({"duplicate_of": doc.name, "review_status": SUPERSEDED, **decided})
			superseded.save(ignore_permissions=True, ignore_version=False)
		# other pending claims for the same partner now duplicate this one
		for other in frappe.get_all(
			"Partner Win",
			filters={"duplicate_of": original, "name": ["!=", doc.name], "review_status": PENDING_REVIEW},
			pluck="name",
		):
			pending = frappe.get_doc("Partner Win", other)
			pending.duplicate_of = doc.name
			pending.save(ignore_permissions=True, ignore_version=False)
		doc.duplicate_of = None
	doc.update({"review_status": decision, **decided})
	doc.save(ignore_permissions=True, ignore_version=False)
	return {"name": doc.name, "review_status": doc.review_status, **decided}


def on_doctype_update():
	frappe.db.add_index("Partner Win", ["partner", "win_type"])
	frappe.db.add_index("Partner Win", ["credited_to", "win_date"])
