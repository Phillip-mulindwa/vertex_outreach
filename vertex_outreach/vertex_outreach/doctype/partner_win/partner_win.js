// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.ui.form.on("Partner Win", {
	refresh(frm) {
		if (frm.doc.review_status !== "Pending review") return;
		frm.set_intro(__("Another win already credits this partner with this. Review the claim."), "orange");
		frm.add_custom_button(__("Review claim"), () =>
			vertex_outreach.review_partner_win(frm.doc, () => frm.reload_doc())
		);
	},
});
