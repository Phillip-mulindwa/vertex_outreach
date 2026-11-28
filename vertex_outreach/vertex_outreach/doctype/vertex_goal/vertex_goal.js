// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.ui.form.on("Vertex Goal", {
	setup(frm) {
		frm.set_query("team", () => ({ filters: { active: 1 } }));
	},
	onload(frm) {
		// the stored values are the metrics.py keys; show their names
		frm.set_df_property("metric", "options", vertex_outreach.goal_metric_options());
	},
	refresh(frm) {
		if (!frm.is_new() && frappe.user.has_role(["Operations Director", "Outreach Manager", "System Manager"])) {
			frm.add_custom_button(__("Goals page"), () => frappe.set_route("vertex-goals"));
		}
	},
});
