// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Approve or reject a duplicate claim, with an optional reason. Used by the Partner Win form and list.
frappe.provide("vertex_outreach");

vertex_outreach.review_partner_win = function (doc, done) {
	const d = new frappe.ui.Dialog({
		title: __("Review {0}", [doc.name]),
		fields: [
			{
				fieldtype: "HTML",
				options: `<p>${__("Approve to move the credit to this claim (the win it duplicates, {0}, stops counting), or reject it.", [frappe.utils.escape_html(doc.duplicate_of || "")])}</p>`,
			},
			{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason (optional)") },
		],
		primary_action_label: __("Approve claim"),
		primary_action: (values) => decide("Approved", values),
		secondary_action_label: __("Reject claim"),
		secondary_action: () => decide("Rejected", d.get_values(true)),
	});
	function decide(decision, values) {
		frappe
			.call({
				method: "vertex_outreach.vertex_outreach.doctype.partner_win.partner_win.review_claim",
				args: { name: doc.name, decision, reason: (values && values.reason) || "" },
			})
			.then(() => {
				d.hide();
				done && done();
			});
	}
	vertex_outreach.ui.dialog(d);
	d.show();
};

