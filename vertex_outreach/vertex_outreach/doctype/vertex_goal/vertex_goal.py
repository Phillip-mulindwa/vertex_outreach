# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, getdate

from vertex_outreach.operations import goals, metrics


class VertexGoal(Document):
	def validate(self):
		if self.scope not in goals.SCOPES:
			frappe.throw(_("Pick who this goal is for."))
		if self.scope in goals.UNIVERSAL:
			# every team, or all teams combined: no team or person
			self.team = self.user = None
		elif self.scope == goals.TEAM:
			self.user = None
			if not self.team:
				frappe.throw(_("Pick the team this goal is for."), frappe.MandatoryError)
		else:
			self.team = None
			if not self.user:
				frappe.throw(_("Pick the person this goal is for."), frappe.MandatoryError)
		if self.metric not in metrics.GOAL_METRICS:
			frappe.throw(_("{0} is not a metric goals can measure.").format(self.metric))
		if cint(self.target_value) <= 0:
			frappe.throw(_("The target must be more than 0."))
		if self.concern_value is not None and cint(self.concern_value) < 0:
			frappe.throw(_("The concern level can't be negative."))
		if cint(self.concern_value) and cint(self.concern_value) >= cint(self.target_value):
			frappe.throw(_("The concern level must be below the target."))
		if self.end_date and getdate(self.end_date) < getdate(self.start_date):
			frappe.throw(_("The end date is before the start date."))
		if self.team and self.has_value_changed("team") and not frappe.db.get_value("Team", self.team, "active"):
			frappe.throw(_("{0} is not an active team.").format(frappe.utils.escape_html(self.team)))
		self._set_title()
		goals.check_can_edit(self)

	def _set_title(self):
		"""Blank, or still the automatic title of what it was before: write it for what it is now."""
		self.title = (self.title or "").strip()
		before = None if self.is_new() else self.get_doc_before_save()
		if not self.title or (before and self.title == goals.auto_title(before)):
			self.title = goals.auto_title(self)

	def on_update(self):
		metrics.clear_cache()
		before = self.get_doc_before_save()
		if before is None:
			goals.notify(self, changed=False)
		elif cint(before.target_value) != cint(self.target_value):
			goals.notify(self, changed=True)

	def on_trash(self):
		if problem := goals.edit_problem(self):
			raise frappe.PermissionError(problem)
		metrics.clear_cache()
