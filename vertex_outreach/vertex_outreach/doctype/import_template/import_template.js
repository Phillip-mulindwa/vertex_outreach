// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.ui.form.on("Import Template", {
	setup(frm) {
		frm.set_query("default_team", () => ({ filters: { active: 1 } }));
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
