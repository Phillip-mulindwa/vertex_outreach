// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Meeting Log helpers shared by its form, quick entry, list and report view, and the lead form.

frappe.provide("vertex_outreach");

vertex_outreach.MEETING_ROLES = ["Meeting Logger", "Outreach Manager", "System Manager"];

let meeting_options;

// The Select options of Time, Contacted via and From email, from Outreach Settings. Also written
// into the Meeting Log meta, so quick entry and editing in the report view offer them too.
vertex_outreach.meeting_options = function () {
	if (!meeting_options) {
		meeting_options = frappe.model
			.with_doctype("Meeting Log")
			.then(() => frappe.xcall("vertex_outreach.meetings.get_options"))
			.then((options) => {
				for (const [field, values] of Object.entries(options)) {
					const df = frappe.meta.get_docfield("Meeting Log", field);
					if (df) {
						df.options = ["", ...values].join("\n");
					}
				}
				return options;
			})
			.catch((e) => {
				meeting_options = null;
				throw e;
			});
	}
	return meeting_options;
};

// `target` is a form or a dialog
vertex_outreach.set_meeting_options = function (target, options) {
	const doc = target.doc || {};
	for (const [field, values] of Object.entries(options)) {
		const list = ["", ...values];
		// an option removed from the settings still shows on meetings that have it
		if (doc[field] && !list.includes(doc[field])) {
			list.push(doc[field]);
		}
		target.set_df_property(field, "options", list.join("\n"));
	}
};

// "Log Meeting" on a lead: a new Meeting Log filled in from the lead, in the full form
vertex_outreach.log_meeting = function (lead) {
	return frappe.xcall("vertex_outreach.meetings.new_meeting_values", { lead }).then((values) => {
		const doc = frappe.model.get_new_doc("Meeting Log");
		for (const [field, value] of Object.entries(values)) {
			if (value) {
				doc[field] = value;
			}
		}
		frappe.set_route("Form", "Meeting Log", doc.name);
	});
};

if (frappe.ui.form.QuickEntryForm) {
	frappe.ui.form.MeetingLogQuickEntryForm = class MeetingLogQuickEntryForm extends (
		frappe.ui.form.QuickEntryForm
	) {
		setup() {
			// the options must be in the meta before the dialog is built from it
			return vertex_outreach.meeting_options().then(() => super.setup());
		}
	};
}
