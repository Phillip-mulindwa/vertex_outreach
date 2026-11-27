// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.ui.form.on("Import Template", {
	onload(frm) {
		frappe.call("vertex_outreach.operations.setup.get_teams").then((r) =>
			frm.set_df_property("default_team", "options", ["", ...(r.message || [])].join("\n"))
		);
	},
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Download XLSX template"), () =>
			window.open(
				"/api/method/vertex_outreach.operations.setup.download_template?template=" +
					encodeURIComponent(frm.doc.name)
			)
		);
	},
});
