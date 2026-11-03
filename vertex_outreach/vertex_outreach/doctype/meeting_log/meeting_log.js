// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.ui.form.on("Meeting Log", {
	setup(frm) {
		// Set on save from the email or contact details (found or created), so not asked for
		frm.toggle_reqd("lead", false);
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
	onload(frm) {
		vertex_outreach.meeting_options().then((options) => {
			vertex_outreach.set_meeting_options(frm, options);
		});
	},
	email(frm) {
		find_lead(frm);
	},
	contact_details(frm) {
		find_lead(frm);
	},
	follow_up_sent(frm) {
		frm.set_value(
			"follow_up_sent_on",
			frm.doc.follow_up_sent ? frappe.datetime.get_today() : ""
		);
	},
});

function find_lead(frm) {
	const { email, contact_details, country } = frm.doc;
	if (!email && !contact_details) {
		return;
	}
	frappe
		.xcall("vertex_outreach.meetings.find_lead", { email, contact_details, country })
		.then((r) => {
			if (r.error) {
				frappe.show_alert({ message: r.error, indicator: "orange" }, 7);
				return;
			}
			frm.set_value("lead", r.lead || "");
			// keep what was typed; fill only what is still empty
			for (const [field, value] of Object.entries(r.values || {})) {
				if (value && !frm.doc[field]) {
					frm.set_value(field, value);
				}
			}
			if (r.lead) {
				frappe.show_alert({ message: __("Lead {0} found", [r.lead]), indicator: "green" });
			}
		});
}
