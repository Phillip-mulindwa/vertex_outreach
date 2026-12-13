// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Reports: every uploaded daily report, newest first, with who sent it, for which team and a
// plain status. Selecting a report shows the rows that need a look in a side panel; Upload opens
// in place too (vertex_outreach.operations.manage, public/js/manage.js).
// Correct report opens any team's report for any day in the daily report editor
// (public/js/daily_report.js), with a reason; team leads' requests to correct a report are listed
// on top, and the dashboard's Needs attention links here with the team and date.
// "Meeting or only an SLA?" lists companies with an SLA or portal and a meeting logged the same
// day, met before: likely added only for the SLA, to move to SLAs signed and portals given with
// Correct report. Nothing is changed by itself.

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
	// managers only (data.can_manage): a team user reads their own team's reports
	const $manage = $(`<span class="vx-report-manage" hidden></span>`).appendTo($ctrl);
	ui.button(__("Correct report"), { click: () => pick_report() }).appendTo($manage);
	ui.button(__("Upload report"), { icon: "upload", primary: true, click: () => vertex_outreach.upload_report_panel(reload) }).appendTo($manage);

	const $requests = $(`<section class="vx-row" hidden><div class="vx-panel vx-att vx-requests"></div></section>`).appendTo($main);
	const $sla_only = $(`<section class="vx-row" hidden><div class="vx-panel vx-att vx-sla-only"></div></section>`).appendTo($main);
	const $list = $(`<section class="vx-row"><div class="vx-panel">${ui.skeleton(8)}</div></section>`).appendTo($main);
	const $panel = $list.find(".vx-panel");
	const $editor = $(`<section class="vx-row vx-correct" hidden></section>`).appendTo($main);

	// the daily report editor for one team and day, in place of the list
	function correct(team, date) {
		$requests.prop("hidden", true);
		$sla_only.prop("hidden", true);
		$list.prop("hidden", true);
		$main.find(".vx-top").prop("hidden", true);
		$editor.prop("hidden", false);
		vertex_outreach.daily_report($editor, { team, date, on_back: close_editor, back_label: __("Back to reports") });
	}
	function close_editor() {
		$editor.prop("hidden", true).empty();
		$list.prop("hidden", false);
		$main.find(".vx-top").prop("hidden", false);
		reload();
	}

	function pick_report() {
		const teams = (state.data && state.data.teams) || [];
		const d = new frappe.ui.Dialog({
			title: __("Correct report"),
			fields: [
				{ fieldname: "team", fieldtype: "Select", label: __("Team"), reqd: 1, options: teams.map((t) => ({ value: t.value, label: t.label })), default: state.team || "" },
				{ fieldname: "date", fieldtype: "Date", label: __("Report date"), reqd: 1, default: frappe.datetime.get_today() },
			],
			primary_action_label: __("Open the report"),
			primary_action(v) {
				d.hide();
				correct(v.team, v.date);
			},
		});
		d.show();
	}

	function render_requests() {
		const list = (state.data && state.data.requests) || [];
		$requests.prop("hidden", !list.length || !$editor.prop("hidden"));
		$requests.find(".vx-requests").html(`<div class="vx-ph"><div><h3>${__("Asked to correct")}</h3><p>${
			list.length === 1 ? __("1 request from a team lead") : __("{0} requests from team leads", [list.length])
		}</p></div></div>${list
			.map(
				(q, i) => `<div class="i"><div><div class="a">${esc(q.label)}, ${esc(ui.uk_date(q.date))}${q.win ? ` · ${esc(q.win_text)}` : ""}</div>
					<div class="b">${esc(q.request)}</div><div class="b vx-muted">${__("Asked by {0}", [esc(q.by)])}</div></div>
					<button type="button" class="vx-go vx-linkbtn" data-request="${i}">${q.win ? __("Open the win") : __("Correct report")}</button></div>`
			)
			.join("")}`);
	}

	// likely "added only for the SLA": a meeting the same day as the SLA or portal, met before
	function render_sla_only() {
		const list = (state.data && state.data.sla_only) || [];
		$sla_only.prop("hidden", !list.length || !$editor.prop("hidden"));
		$sla_only.find(".vx-sla-only").html(`<div class="vx-ph"><div><h3>${__("Meeting or only an SLA?")}</h3><p>${__(
			"These companies were met before and have a meeting logged on the day of their SLA or portal. If there was no meeting that day, open Correct report and move them to SLAs signed and portals given."
		)}</p></div></div>${list
			.map(
				(q, i) => `<div class="i"><div><div class="a">${q.company_vertex_id ? `<span class="tn vx-id">${esc(q.company_vertex_id)}</span> ` : ""}${vertex_outreach.company_link(q.company, q.partner)} · ${esc(q.label)}, ${esc(ui.uk_date(q.date))}</div>
					<div class="b">${esc(__("Logged as {0}{1} · {2}", [q.status, q.type ? ` (${q.type})` : "", q.wins]))}</div>
					<div class="b vx-muted">${esc(__("Met before on {0}", [ui.uk_date(q.earlier)]))}</div></div>
					<button type="button" class="vx-go vx-linkbtn" data-sla-only="${i}">${__("Correct report")}</button></div>`
			)
			.join("")}`);
	}

	function render() {
		const d = state.data;
		$manage.prop("hidden", !d.can_manage);
		$team.prop("hidden", !d.can_manage);
		render_requests();
		render_sla_only();
		if ($team.children().length === 1) for (const t of d.teams) $team.append(`<option value="${esc(t.value)}">${esc(t.label)}</option>`);
		$when.text(d.total === 1 ? __("1 report") : __("{0} reports", [d.total]));
		const rows = state.rows
			.map(
				(r, i) => `<tr>
					<td><div class="n">${esc(r.by)}</div><div class="s vx-muted">${esc(r.team)}</div></td>
					<td class="tn">${esc(`${ui.uk_date(r.at)} ${r.at_time}`)}</td>
					<td class="vx-muted">${esc(r.file)}</td>
					<td class="r tn">${r.counted} / ${r.rows}</td>
					<td><span class="vx-pill ${r.ok ? "in" : r.errors ? "miss" : "warn"}">${esc(r.status)}</span>${
						r.warnings ? ` <small class="vx-muted">${__("{0} worth a look", [r.warnings])}</small>` : ""
					}</td>
					<td class="r">${r.errors || r.warnings ? `<button type="button" class="vx-link" data-rows="${i}">${__("See rows")}</button>` : ""}${
						r.correct ? ` <button type="button" class="vx-link" data-correct="${i}">${__("Correct")}</button>` : ""
					}</td>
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
		vertex_outreach.report_rows_panel({ report: r.id }, __("{0}'s report, {1}", [r.by, ui.uk_date(r.at)]));
	});
	$panel.on("click", "[data-correct]", function () {
		const r = state.rows[Number(this.dataset.correct)];
		correct(r.correct.team, r.correct.date);
	});
	$sla_only.on("click", "[data-sla-only]", function () {
		const q = state.data.sla_only[Number(this.dataset.slaOnly)];
		correct(q.team, q.date);
	});
	$requests.on("click", "[data-request]", function () {
		const q = state.data.requests[Number(this.dataset.request)];
		if (q.win) {
			frappe.route_options = { win: q.win };
			return frappe.set_route("vertex-wins");
		}
		correct(q.team, q.date);
	});
	// from Needs attention: frappe.route_options = {team, date}
	wrapper.vo_open = (o) => correct(o.team, o.date);
	wrapper.vo_reload = () => state.data && $editor.prop("hidden") && reload();
	reload();
};

frappe.pages["vertex-reports"].on_page_show = function (wrapper) {
	const o = frappe.route_options;
	if (o && o.team && o.date && wrapper.vo_open) {
		frappe.route_options = null;
		return wrapper.vo_open(o);
	}
	if (wrapper.vo_reload) wrapper.vo_reload();
};
