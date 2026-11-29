// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Reports: every uploaded daily report, newest first, with who sent it, for which team and a
// plain status. Selecting a report shows the rows that need a look in a side panel; Upload opens
// in place too (vertex_outreach.operations.manage, public/js/manage.js).

frappe.pages["vertex-reports"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Reports"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const state = { team: "", status: "", start: 0, rows: [], data: null };

	const $main = ui.shell(wrapper, page, "vertex-reports");
	const { $when, $ctrl } = ui.top($main, __("Reports"));
	const $team = $(`<select class="vx-select" aria-label="${__("Team")}"><option value="">${__("All teams")}</option></select>`)
		.on("change", function () {
			state.team = this.value;
			reload();
		})
		.appendTo($ctrl);
	ui.segmented(
		[
			["", __("All")],
			["problems", __("Need a look")],
		],
		state.status,
		(value) => {
			state.status = value;
			reload();
		},
		__("Which reports")
	).appendTo($ctrl);
	ui.button(__("Upload report"), { icon: "upload", primary: true, click: () => vertex_outreach.upload_report_panel(reload) }).appendTo($ctrl);

	const $panel = $(`<section class="vx-row"><div class="vx-panel">${ui.skeleton(8)}</div></section>`).appendTo($main).find(".vx-panel");

	function render() {
		const d = state.data;
		if ($team.children().length === 1) for (const t of d.teams) $team.append(`<option value="${esc(t.value)}">${esc(t.label)}</option>`);
		$when.text(d.total === 1 ? __("1 report") : __("{0} reports", [d.total]));
		const rows = state.rows
			.map(
				(r, i) => `<tr>
					<td><div class="n">${esc(r.by)}</div><div class="s vx-muted">${esc(r.team)}</div></td>
					<td class="tn">${esc(moment(r.at).format("ddd D MMM, HH:mm"))}</td>
					<td class="vx-muted">${esc(r.file)}</td>
					<td class="r tn">${r.counted} / ${r.rows}</td>
					<td><span class="vx-pill ${r.ok ? "in" : r.errors ? "miss" : "warn"}">${esc(r.status)}</span>${
						r.warnings ? ` <small class="vx-muted">${__("{0} worth a look", [r.warnings])}</small>` : ""
					}</td>
					<td class="r">${r.errors || r.warnings ? `<button type="button" class="vx-link" data-rows="${i}">${__("See rows")}</button>` : ""}</td>
				</tr>`
			)
			.join("");
		$panel.html(
			state.rows.length
				? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("Sent by")}</th><th>${__("When")}</th><th>${__("File")}</th>
					<th class="r">${__("Rows counted")}</th><th>${__("Status")}</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
					${state.rows.length < d.total ? `<button type="button" class="vx-btn vx-more">${__("Show more")}</button>` : ""}`
				: `<div class="vx-empty">${__("No reports yet.")}</div>`
		);
	}

	function load(append) {
		frappe
			.call({
				method: "vertex_outreach.operations.manage.get_reports",
				args: { team: state.team, status: state.status, start: state.start },
			})
			.then((r) => {
				if (!r || !r.message) return;
				state.data = r.message;
				state.rows = append ? state.rows.concat(r.message.reports) : r.message.reports;
				render();
			});
	}
	function reload() {
		state.start = 0;
		load(false);
	}

	$panel.on("click", ".vx-more", () => {
		state.start = state.rows.length;
		load(true);
	});
	$panel.on("click", "[data-rows]", function () {
		const r = state.rows[Number(this.dataset.rows)];
		vertex_outreach.report_rows_panel({ report: r.id }, __("{0}'s report, {1}", [r.by, moment(r.at).format("D MMM")]));
	});
	wrapper.vo_reload = () => state.data && reload();
	reload();
};

frappe.pages["vertex-reports"].on_page_show = function (wrapper) {
	if (wrapper.vo_reload) wrapper.vo_reload();
};
