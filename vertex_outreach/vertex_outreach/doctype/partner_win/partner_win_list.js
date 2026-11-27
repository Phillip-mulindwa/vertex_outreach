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
			frappe.confirm(
				__("Approve {0}? It takes the credit from {1}. Choose No to reject it.", [doc.name, doc.duplicate_of]),
				() => vo_review(doc.name, "Approved"),
				() => vo_review(doc.name, "Rejected")
			);
		},
	},
};

function vo_review(name, decision) {
	frappe
		.call({
			method: "vertex_outreach.vertex_outreach.doctype.partner_win.partner_win.review_claim",
			args: { name, decision },
		})
		.then(() => cur_list && cur_list.refresh());
}
