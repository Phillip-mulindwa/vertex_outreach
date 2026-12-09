// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The company name opens the company panel (company_panel.js)
frappe.listview_settings["Needs Checking"] = {
	add_fields: ["lead", "company", "status", "severity"],
	formatters: {
		lead(value, _df, doc) {
			const name = doc.company || doc.company_vertex_id || value || "";
			return vertex_outreach.panel_name ? vertex_outreach.panel_name(name, value) : frappe.utils.escape_html(name);
		},
	},
	get_indicator(doc) {
		const colours = { Open: "orange", Resolved: "green", "Not a problem": "gray" };
		return [__(doc.status), colours[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
