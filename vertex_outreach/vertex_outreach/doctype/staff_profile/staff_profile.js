// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.ui.form.on("Staff Profile", {
	setup(frm) {
		frm.set_query("team", () => ({ filters: { active: 1 } }));
	},
});
