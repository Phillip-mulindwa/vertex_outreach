// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// "Duplicate claims": filter Review = Pending review and approve or reject from each row.
frappe.listview_settings["Partner Win"] = {
	add_fields: ["review_status", "duplicate_of", "removed_from_source"],
	get_indicator(doc) {
		if (doc.removed_from_source) return [__("Removed from source"), "grey", "removed_from_source,=,1"];
		if (doc.review_status === "Pending review") return [__("Duplicate claim"), "orange", "review_status,=,Pending review"];
		if (doc.duplicate_of) return [__("Not counted"), "grey", "duplicate_of,is,set"];
		return [__("Counted"), "green", "duplicate_of,is,not set"];
	},
	button: {
		show: (doc) => doc.review_status === "Pending review",
		get_label: () => __("Review"),
		get_description: () => __("Approve or reject this duplicate claim"),
		action(doc) {
			vertex_outreach.review_partner_win(doc, () => cur_list && cur_list.refresh());
		},
	},
};
