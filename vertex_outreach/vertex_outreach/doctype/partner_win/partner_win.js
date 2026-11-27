// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.ui.form.on("Partner Win", {
	refresh(frm) {
		if (frm.doc.review_status !== "Pending review") return;
		frm.set_intro(__("Another win already credits this partner with this. Approve to move the credit to this claim, or reject it."), "orange");
		for (const [label, decision] of [[__("Approve claim"), "Approved"], [__("Reject claim"), "Rejected"]]) {
			frm.add_custom_button(label, () =>
				frappe
					.call({
						method: "vertex_outreach.vertex_outreach.doctype.partner_win.partner_win.review_claim",
						args: { name: frm.doc.name, decision },
					})
					.then(() => frm.reload_doc()),
				__("Review")
			);
		}
	},
});
