// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.ui.form.on("Team", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Staff"), () => frappe.set_route("List", "Staff Profile", { team: frm.doc.name }));
		frm.add_custom_button(__("Goals"), () => frappe.set_route("List", "Vertex Goal", { team: frm.doc.name }));
	},
});
