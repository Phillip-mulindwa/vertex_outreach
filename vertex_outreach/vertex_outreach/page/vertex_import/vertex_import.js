// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Import data (System Manager, Operations Director): upload the partner data export zip or a team
// sheet update (.xlsx), both kept as private files; run a Dry run (a background job; nothing is
// saved) and read its report, then Run import / Apply (a background job). The file is deleted
// after it succeeds; the report stays. A running job shows how far it has got; a team sheet apply
// that failed or stopped can be applied again, and resumes where it stopped.
// Server side: vertex_outreach.central.upload, .importer and .team_sheet.

frappe.pages["vertex-import"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Import data"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const U = "vertex_outreach.central.upload.";
	const state = { rows: [], timer: null };
	const RUNNING = ["Dry run queued", "Dry run running", "Import queued", "Importing"];
	const TEAM_SHEET = "Team sheet update";

	const $main = ui.shell(wrapper, page, "vertex-import");
	const { $when, $ctrl } = ui.top($main, __("Import data"));
	ui.button(__("Upload the export zip"), { click: () => upload("Partner data export", ".zip") }).appendTo($ctrl);
	ui.button(__("Team sheet update"), { click: () => upload(TEAM_SHEET, ".xlsx") }).appendTo($ctrl);
	const $list = $(`<section class="vx-row"><div class="vx-panel">${ui.skeleton(4)}</div></section>`).appendTo($main).find(".vx-panel");
	const $report = $(`<section class="vx-row"><div class="vx-panel vx-report" hidden></div></section>`).appendTo($main).find(".vx-panel");

	function upload(kind, ext) {
		frappe.call({ method: U + "new_import", args: { kind } }).then((r) => {
			if (!r) return;
			const name = r.message.name;
			new frappe.ui.FileUploader({
				doctype: "Vertex Data Import",
				docname: name,
				fieldname: "file",
				folder: "Home/Attachments",
				make_attachments_public: false,
				allow_multiple: false,
				restrictions: { allowed_file_types: [ext] },
				on_success(file) {
					frappe.db.set_value("Vertex Data Import", name, "file", file.file_url).then(load);
				},
			});
		});
	}

	function load() {
		frappe.call({ method: U + "list_imports", type: "GET" }).then((r) => {
			if (!r) return;
			state.rows = r.message;
			render();
			clearTimeout(state.timer);
			if (state.rows.some((x) => RUNNING.includes(x.status))) state.timer = setTimeout(load, 5000);
		});
	}

	function progress(x) {
		const p = x.progress;
		if (!p || !p.total) return "";
		const pct = Math.round((100 * p.done) / p.total);
		return `<div class="s vx-muted">${esc(__("{0} of {1} companies ({2}%)", [p.done, p.total, pct]))}</div>
			<progress max="${p.total}" value="${p.done}" aria-label="${esc(__("Progress"))}"></progress>`;
	}

	function render() {
		$when.text(__("Upload the export zip or a team sheet, run a dry run, read the report, then run it."));
		if (!state.rows.length) return $list.html(`<div class="vx-empty">${__("Nothing uploaded yet.")}</div>`);
		$list.html(`<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("Upload")}</th><th>${__("Kind")}</th><th>${__("Status")}</th><th>${__("Dry run")}</th><th>${__("Import")}</th><th></th></tr></thead><tbody>
			${state.rows
				.map(
					(x) => `<tr><td class="tn">${esc(x.name)}<div class="s vx-muted">${x.file ? esc(__("File kept privately")) : x.file_deleted ? esc(__("File deleted after import")) : esc(__("No file yet"))}</div></td>
						<td class="s">${esc(__(x.kind || "Partner data export"))}</td>
					<td><span class="vx-pill ${x.status === "Failed" || x.stale ? "miss" : x.status === "Imported" ? "in" : "off"}">${esc(x.stale ? __("Stopped") : __(x.status))}</span>${progress(x)}</td>
					<td class="s">${x.dry_run_on ? esc(ui.uk_date(x.dry_run_on.slice(0, 10))) : "—"} ${x.has_dry_run ? `<button type="button" class="vx-link" data-report="${esc(x.name)}" data-which="dry_run">${__("Read the report")}</button>` : ""}</td>
					<td class="s">${x.imported_on ? esc(ui.uk_date(x.imported_on.slice(0, 10))) : "—"} ${x.has_import ? `<button type="button" class="vx-link" data-report="${esc(x.name)}" data-which="import">${__("Read the report")}</button>` : ""}</td>
					<td class="r">${x.file && !RUNNING.includes(x.status) && x.status !== "Imported" ? `<button type="button" class="vx-btn sm ghost" data-run="${esc(x.name)}" data-dry="1">${__("Dry run")}</button>` : ""}
						${x.can_apply ? `<button type="button" class="vx-btn sm" data-run="${esc(x.name)}" data-dry="0" data-kind="${esc(x.kind || "")}" data-resume="${x.resume ? 1 : ""}">${x.resume ? __("Resume apply") : x.kind === TEAM_SHEET ? __("Apply") : __("Run import")}</button>` : ""}
						${x.status === "Failed" && x.error_log ? `<details><summary>${__("Error")}</summary><pre>${esc(x.error_log)}</pre></details>` : ""}</td></tr>`
				)
				.join("")}</tbody></table></div>`);
	}

	$list.on("click", "[data-run]", function () {
		const name = this.dataset.run;
		const dry = this.dataset.dry === "1";
		const go = () => ui.busy(this, () => frappe.call({ method: U + "start", args: { name, dry_run: dry ? 1 : 0 } })).then((r) => r && load());
		if (dry) return go();
		frappe.confirm(
			this.dataset.resume
				? __("Resume applying the team sheet? What the stopped run did is kept and is not done twice.")
				: this.dataset.kind === TEAM_SHEET
				? __("Apply the team sheet now? It updates the companies as the dry run showed. Applying the same sheet again changes nothing.")
				: __("Run the import now? It writes the export into the system. Running it again later changes nothing."),
			go
		);
	});
	$list.on("click", "[data-report]", function () {
		frappe.call({ method: U + "get_report", args: { name: this.dataset.report, which: this.dataset.which }, type: "GET" }).then((r) => r && show_report(r.message));
	});

	const table = (head, rows) =>
		`<div class="vx-table-wrap"><table class="vx-table"><thead><tr>${head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows
			.map((row) => `<tr>${row.map((c) => `<td>${esc(c == null ? "" : c)}</td>`).join("")}</tr>`)
			.join("")}</tbody></table></div>`;
	const pairs = (obj) => Object.entries(obj || {}).map(([k, v]) => [k, typeof v === "object" ? JSON.stringify(v) : v]);

	function show_report(r) {
		if (r.kind === TEAM_SHEET) return show_team_sheet(r);
		const oc = r.ownership_check || {};
		$report.prop("hidden", false).html(`<div class="vx-ph"><div><h3>${r.dry_run ? __("Dry run report") : __("Import report")}</h3>
			<p>${esc((r.notes || []).join(" "))}</p></div></div>
			<h4>${__("Counts per table")}</h4>${table([__("Table"), __("Counts")], pairs(r.tables))}
			<h4>${__("Owners")}</h4>${table([__("Owner basis"), __("Companies")], pairs(r.owner_basis))}
			${table([__("Owner"), __("Companies")], pairs(r.owner_type))}
			<p>${esc(__("Follow-up pool: {0} · Operations follow-ups: {1} · Ownership check list: {2} companies", [r.pool, r.operations_follow_ups, oc.companies_flagged_now]))}</p>
			${table([__("Team meeting outcome (ownership check)"), __("Meetings")], pairs(oc.team_meetings))}
			<h4>${__("Not recorded meetings per team")}</h4>${table([__("Team"), __("Meetings")], pairs(r.not_recorded_by_team))}
			<h4>${__("Status mapping")}</h4>${table([__("Export status"), __("Status"), __("Meaning"), __("Companies")], (r.status_mapping || []).map((m) => [m.export, m.status, m.meaning, m.companies]))}
			<p>${esc(__("Unassigned companies get Needs follow-up whatever their export status ({0} companies).", [r.status_mapping_pool_override]))}</p>
			${table([__("Export outcome"), __("Outcome")], (r.outcome_mapping || []).map((m) => [m.export, m.outcome]))}
			<h4>${__("Owner conflicts with live data")}</h4>${(r.owner_conflicts || []).length ? table([__("Company"), __("Name"), __("Record"), __("Export says"), __("Live says")], r.owner_conflicts.map((c) => [c.company, c.name, c.record, c.export, c.live])) : `<p>${__("None")}</p>`}
			<h4>${__("Conflicts")}</h4>${table([__("Kind"), __("Count")], pairs(r.conflict_counts))}
			<h4>${__("Skipped and why")}</h4>${table([__("Table"), __("Why"), __("Count")], (r.skipped_summary || []).map((s) => [s.table, s.why, s.count]))}`);
		$report[0].scrollIntoView({ behavior: "smooth" });
	}

	const CATS = [
		["newly_signed", __("Newly signed")],
		["portal_given", __("Portal given")],
		["updated", __("Updated")],
		["assigned", __("Assigned")],
		["conflicts", __("Conflicts")],
		["not_found", __("Not found")],
		["ownership_checks", __("Ownership checks")],
		["legal_checks", __("Legal checks (signed, no SLA ref)")],
		["needs_checking", __("Needs checking (phone only, portal with no SLA)")],
		["match_notes", __("How matched (email from the Company/Contact cell, phone only)")],
		["also_met", __("Also met by (information, no decision)")],
	];

	function show_team_sheet(r) {
		const teams = Object.entries(r.teams || {});
		const totals = r.totals || {};
		const list = (rows) =>
			rows.length
				? table([__("Row"), __("Company"), __("ID"), __("What")], rows.map((x) => [x.row, x.company, x.vertex_id || "", x.detail]))
				: `<p class="vx-muted">${__("None")}</p>`;
		$report.prop("hidden", false).html(`<div class="vx-ph"><div><h3>${r.dry_run ? __("Team sheet dry run") : __("Team sheet applied")}</h3>
			<p>${esc(__("Source: {0}", [r.source]))} ${esc((r.notes || []).join(" "))}</p></div></div>
			${table([__("Team"), __("Tab"), __("Rows"), ...CATS.map((c) => c[1])], teams.map(([team, t]) => [t.label || team, t.tab, t.rows, ...CATS.map((c) => (t[c[0]] || []).length)]))}
			<p>${esc(__("Companies in total: {0}", [CATS.map((c) => `${c[1]} ${totals[c[0]] || 0}`).join(" · ")]))}</p>
			${(r.skipped_tabs || []).length ? `<h4>${__("Tabs not read")}</h4>${table([__("Tab"), __("Why")], r.skipped_tabs.map((x) => [x.tab, x.why]))}` : ""}
			${teams
				.map(
					([team, t]) => `<h4>${esc(t.label || team)} · ${esc(t.tab)}</h4>
				${CATS.map((c) => `<details ${(t[c[0]] || []).length && ["conflicts", "not_found"].includes(c[0]) ? "open" : ""}><summary>${esc(c[1])} (${(t[c[0]] || []).length})</summary>${list(t[c[0]] || [])}</details>`).join("")}`
				)
				.join("")}`);
		$report[0].scrollIntoView({ behavior: "smooth" });
	}

	load();
};
