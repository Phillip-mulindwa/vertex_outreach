// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

const VO_IMPORTER = "vertex_outreach.operations.importer";

frappe.ui.form.on("Report Import", {
	onload(frm) {
		if (frm.is_new() && !frm.doc.template) frm.set_value("template", "Daily Meetings v1");
	},
	refresh(frm) {
		frm.add_custom_button(__("Download template"), () => {
			const template = frm.doc.template || "Daily Meetings v1";
			window.open(
				"/api/method/vertex_outreach.operations.setup.download_template?template=" +
					encodeURIComponent(template)
			);
		});
		if (frm.is_new()) {
			frm.set_intro(__("Attach your daily report (XLSX or CSV) and save. It is processed in the background."), "blue");
			return;
		}
		clearTimeout(frm.vo_poll);
		const status = frm.doc.status;
		if (["Queued", "Processing"].includes(status)) {
			frm.set_intro(__("Processing in the background. This form refreshes when it finishes."), "blue");
			frm.vo_poll = setTimeout(() => frm.reload_doc(), 3000);
		} else if (status === "Failed") {
			frm.set_intro(__("The import failed: see the Error log under Details."), "red");
			frm.add_custom_button(__("Process again"), () =>
				frappe.call({ method: VO_IMPORTER + ".process_again", args: { name: frm.doc.name } }).then(() =>
					frm.reload_doc()
				)
			);
		} else if (status === "Skipped") {
			frm.set_intro(__("This exact file was already imported as {0}, so nothing was imported again.", [frm.doc.identical_to]), "orange");
		} else if (status === "Done with errors") {
			frm.set_intro(__("Imported, but some rows have errors and were skipped. Fix them in the sheet and upload it again."), "orange");
		} else {
			frm.set_intro(__("Imported."), "green");
		}
		frm.add_custom_button(__("All rows"), () => frappe.set_route("List", "Report Import Row", { report_import: frm.doc.name }));
		vo_render_problems(frm);
	},
});

function vo_render_problems(frm) {
	const wrapper = frm.fields_dict.problems_html.$wrapper;
	if (!frm.doc.errors && !frm.doc.warnings && !frm.doc.skipped) {
		wrapper.empty();
		return;
	}
	frappe.call({ method: VO_IMPORTER + ".problem_rows", args: { name: frm.doc.name } }).then((r) => {
		const esc = frappe.utils.escape_html;
		const colour = { Error: "red", Warning: "orange", Duplicate: "grey" };
		const rows = (r.message || [])
			.map(
				(row) => `<tr>
				<td><a href="/app/report-import-row/${row.name}">${row.row_number}</a></td>
				<td><span class="indicator-pill ${colour[row.status] || "grey"}">${esc(__(row.status))}</span></td>
				<td>${esc(row.company || "")}</td>
				<td>${esc(row.messages || "").replace(/\n/g, "<br>")}</td>
			</tr>`
			)
			.join("");
		wrapper.html(
			rows
				? `<table class="table table-sm table-bordered"><thead><tr><th>${__("Row")}</th><th>${__("Status")}</th>
					<th>${__("Company")}</th><th>${__("Reason")}</th></tr></thead><tbody>${rows}</tbody></table>`
				: ""
		);
	});
}
