// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// New meetings are entered in the Log Meeting dialog; the form is for changing one.
frappe.ui.form.on("Meeting Log", {
	onload(frm) {
		vertex_outreach.meeting_options().then((options) => {
			const slots = ["", ...options.time_slots];
			// a slot removed from the settings still shows on meetings that have it
			if (frm.doc.time_slot && !slots.includes(frm.doc.time_slot)) {
				slots.push(frm.doc.time_slot);
			}
			frm.set_df_property("time_slot", "options", slots.join("\n"));
			if (frm.is_new()) {
				if (!frm.doc.time_slot) {
					frm.set_value("time_slot", options.default_time_slot);
				}
				if (!frm.doc.contacted_by) {
					frm.set_value("contacted_by", frappe.session.user_fullname);
				}
			}
		});
	},
	onload_post_render(frm) {
		// As on the lead form: don't keep the system country Frappe fills into any "country" field
		if (
			frm.is_new() &&
			frm.doc.country &&
			frm.doc.country === frappe.defaults.get_default("country")
		) {
			frm.set_value("country", "");
		}
	},
});
