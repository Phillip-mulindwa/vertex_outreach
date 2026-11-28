// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.listview_settings["Vertex Goal"] = {
	add_fields: ["scope", "team", "user", "active"],
	get_indicator(doc) {
		return doc.active ? [__("Active"), "green", "active,=,1"] : [__("Inactive"), "gray", "active,=,0"];
	},
	onload(listview) {
		if (!frappe.user.has_role(["Operations Director", "Outreach Manager", "System Manager", "Team Lead"])) return;
		listview.page.add_inner_button(__("Copy last period's goals"), () =>
			vertex_outreach.copy_last_period_goals(() => listview.refresh())
		);
	},
};
