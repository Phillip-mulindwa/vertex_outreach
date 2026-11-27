// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.ui.form.on("Staff Profile", {
	onload(frm) {
		frappe.call("vertex_outreach.operations.setup.get_teams").then((r) => {
			const teams = r.message || [];
			if (frm.doc.team && !teams.includes(frm.doc.team)) teams.push(frm.doc.team);
			frm.set_df_property("team", "options", ["", ...teams].join("\n"));
		});
	},
});
