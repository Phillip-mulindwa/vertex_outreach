// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Operations Dashboard: per person, meetings held (New / Second / Follow-up), no-shows, SLAs signed and
// portal access given for a day, week or month. Every number opens the records behind it. All
// numbers and the team scope come from the server (vertex_outreach.operations.dashboard).

const OPS_API = "vertex_outreach.operations.dashboard";

frappe.pages["ops-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Operations Dashboard"),
		single_column: true,
	});
	const state = { date: frappe.datetime.get_today(), team: "", period: "Day", data: null };

	page.add_field({
		fieldname: "date",
		label: __("Date"),
		fieldtype: "Date",
		default: state.date,
		change() {
			state.date = this.get_value() || frappe.datetime.get_today();
			load();
		},
	});
	page.add_field({
		fieldname: "period",
		label: __("Period"),
		fieldtype: "Select",
		options: [
			{ value: "Day", label: __("Day") },
			{ value: "Week", label: __("Week") },
			{ value: "Month", label: __("Month") },
		],
		default: "Day",
		change() {
			state.period = this.get_value() || "Day";
			load();
		},
	});
	const team_field = page.add_field({
		fieldname: "team",
		label: __("Team"),
		fieldtype: "Select",
		options: [{ value: "", label: __("All teams") }],
		change() {
			state.team = this.get_value() || "";
			load();
		},
	});

	page.set_primary_action(__("Export to XLSX"), () => {
		const args = new URLSearchParams({ date: state.date, team: state.team, period: state.period });
		window.open(`/api/method/${OPS_API}.export_xlsx?${args}`);
	});
	page.add_inner_button(__("Upload a daily report"), () => frappe.new_doc("Report Import"));
	page.add_inner_button(__("Refresh"), () => load());

	const $body = $(`<div class="vo-ops">
		<div style="margin-bottom: var(--margin-sm)">
			<span class="vo-ops-reports h6"></span>
			<span class="vo-ops-range text-muted small" style="margin-left: var(--margin-sm)"></span>
		</div>
		<div class="vo-ops-cards row" style="margin-bottom: var(--margin-md)"></div>
		<div class="row">
			<div class="col-lg-9 vo-ops-table"></div>
			<div class="col-lg-3 vo-ops-attention"></div>
		</div>
	</div>`).appendTo(page.body);
	$("<style>").text(`
		.vo-ops table td.vo-num, .vo-ops table th.vo-num { text-align: right; }
		.vo-ops a.vo-cell { font-variant-numeric: tabular-nums; }
		.vo-ops a.vo-cell.vo-zero { color: var(--text-light); }
		.vo-ops tr.vo-total td { font-weight: 600; border-top: 2px solid var(--border-color); }
		.vo-ops .vo-table-wrap { overflow-x: auto; }
		.vo-ops a.vo-cell.vo-missing { color: var(--red-600); font-weight: 600; }
		.vo-ops a.vo-cell.vo-leave { color: var(--text-muted); font-style: italic; }
		.vo-ops .vo-card { padding: var(--padding-sm) var(--padding-md); height: 100%; }
		.vo-ops .vo-card .vo-big { font-size: var(--text-2xl); font-weight: 600; font-variant-numeric: tabular-nums; }
		${vertex_outreach.goal_styles}
	`).appendTo($body);

	// The SLA card and one card per team: SLAs against the team's real goals (or the settings
	// default when a team has none for this period), meetings held, and the team's other goals.
	function sla_line(actual, target) {
		return target ? `${actual} <span class="text-muted" style="font-size: var(--text-md)">/ ${target}</span>` : `${actual}`;
	}
	function render_cards(data) {
		const esc = frappe.utils.escape_html;
		const sla = data.sla_card;
		const source = sla.target
			? sla.from_setting
				? __("Target from goals ({0}) and the default ({1})", [sla.from_goals, sla.from_setting])
				: __("Target from goals")
			: __("No SLA target for this period");
		const cards = [`<div class="col-md-3 col-sm-6" style="margin-bottom: var(--margin-sm)"><div class="frappe-card vo-card">
			<div class="small text-muted">${__("SLAs signed")}</div>
			<div class="vo-big">${sla_line(sla.actual, sla.target)}</div>
			<div class="small text-muted">${source}</div></div></div>`];
		for (const c of data.team_cards) {
			const from = c.sla_target_source === "setting" ? ` <span class="text-muted small">(${__("default")})</span>` : "";
			const others = c.goals
				.filter((g) => g.metric !== "slas_signed")
				.map((g) => `<div class="small" style="margin-top:4px">${esc(g.metric_label)}: ${g.actual} / ${g.target_value} ${vertex_outreach.goal_pill(g.status)}</div>`)
				.join("");
			cards.push(`<div class="col-md-3 col-sm-6" style="margin-bottom: var(--margin-sm)"><div class="frappe-card vo-card">
				<div class="flex justify-between"><b>${esc(c.team)}</b>${vertex_outreach.goal_pill(c.sla_status)}</div>
				<div class="small text-muted">${__("SLAs")}${from}</div>
				<div class="vo-big">${sla_line(c.slas_signed, c.sla_target)}</div>
				<div class="small text-muted">${__("Meetings held: {0}", [c.meetings_held])}</div>
				${others}</div></div>`);
		}
		$body.find(".vo-ops-cards").html(cards.join(""));
	}

	// Report in: "Missing" for Active staff with no report, "On leave" (never missing) for staff on
	// leave with none; otherwise Yes for a day, or the number of days with a report.
	function cell(metric, value, user, row) {
		let label = value;
		let extra = value ? "" : "vo-zero";
		if (metric === "report_in" && row) {
			if (row.missing) [label, extra] = [__("Missing"), "vo-missing"];
			else if (!value && row.status === "On leave") [label, extra] = [__("On leave"), "vo-leave"];
			else if (state.period === "Day") label = value ? __("Yes") : __("No");
		}
		return `<a href="#" class="vo-cell ${extra}" data-metric="${metric}"
			data-user="${frappe.utils.escape_html(user || "")}">${label}</a>`;
	}

	function render(data) {
		state.data = data;
		const options = [
			{ value: "", label: __("All teams") },
			...data.teams.map((t) => ({ value: t, label: t })),
			{ value: data.no_team_filter, label: __("No team") },
		];
		team_field.df.options = options;
		team_field.refresh();
		team_field.set_input(state.team);

		const range =
			data.from_date === data.to_date
				? frappe.datetime.str_to_user(data.from_date)
				: `${frappe.datetime.str_to_user(data.from_date)} – ${frappe.datetime.str_to_user(data.to_date)}`;
		$body.find(".vo-ops-range").text(range);
		$body.find(".vo-ops-reports").text(__("Reports in: {0} of {1}", [data.reports.in, data.reports.expected]));
		render_cards(data);

		const head = data.columns.map((c) => `<th class="vo-num">${frappe.utils.escape_html(c.label)}</th>`).join("");
		const rows = data.rows
			.map(
				(r) => `<tr>
				<td><a href="/app/staff-profile/${encodeURIComponent(r.user)}">${frappe.utils.escape_html(r.name)}</a>
					${r.goal_status ? `<a href="/app/vertex-goal?scope=Person&user=${encodeURIComponent(r.user)}" title="${__("Goals")}">${vertex_outreach.goal_pill(r.goal_status)}</a>` : ""}</td>
				<td>${r.team ? frappe.utils.escape_html(r.team) : `<span class="text-warning">${__("No team")}</span>`}</td>
				${data.columns.map((c) => `<td class="vo-num">${cell(c.metric, r[c.metric], r.user, r)}</td>`).join("")}
			</tr>`
			)
			.join("");
		const totals = `<tr class="vo-total"><td>${__("Total")}</td><td></td>
			${data.columns.map((c) => `<td class="vo-num">${cell(c.metric, data.totals[c.metric], "")}</td>`).join("")}</tr>`;
		$body.find(".vo-ops-table").html(
			data.rows.length
				? `<div class="vo-table-wrap"><table class="table table-bordered table-hover">
					<thead><tr><th>${__("Name")}</th><th>${__("Team")}</th>${head}</tr></thead>
					<tbody>${rows}${totals}</tbody></table></div>`
				: `<div class="text-muted">${__("No staff or activity for this period.")}</div>`
		);

		const a = data.attention;
		const no_report = a.no_report.length
			? a.no_report.map((s) => `<li>${frappe.utils.escape_html(s.name)}</li>`).join("")
			: `<li class="text-muted">${__("Everyone has reported.")}</li>`;
		const day_filter = encodeURIComponent(JSON.stringify(["=", data.date]));
		$body.find(".vo-ops-attention").html(`<div class="frappe-card" style="padding: var(--padding-md)">
			<h6>${__("Needs attention")}</h6>
			<div class="small text-muted">${__("No report for {0}", [frappe.datetime.str_to_user(data.date)])}</div>
			<ul class="small" style="padding-left: 18px">${no_report}</ul>
			${a.no_team.length ? `<div class="small text-muted">${__("No team yet")}</div>
			<ul class="small" style="padding-left: 18px">${a.no_team
				.map((s) => `<li><a href="/app/staff-profile/${encodeURIComponent(s.user)}">${frappe.utils.escape_html(s.name)}</a></li>`)
				.join("")}</ul>` : ""}
			<div class="small"><a href="/app/report-import-row?status=Warning&row_date=${day_filter}">
				${__("Rows with warnings")}: <b>${a.warning_rows}</b></a></div>
			<div class="small"><a href="/app/partner-win?review_status=Pending%20review">
				${__("Open duplicate claims")}: <b>${a.duplicate_claims}</b></a></div>
			<div class="small text-muted" style="margin-top: var(--margin-sm)">${__("Goals below concern")}: <b>${a.goals_below_concern.length}</b></div>
			<ul class="small" style="padding-left: 18px">${a.goals_below_concern
				.map((g) => `<li><a href="/app/vertex-goal/${encodeURIComponent(g.name)}">${frappe.utils.escape_html(g.title)}</a>
					<span class="text-muted">${g.actual} / ${g.target_value}</span></li>`)
				.join("")}</ul>
		</div>`);
	}

	function load() {
		frappe.call({
			method: `${OPS_API}.get_dashboard`,
			args: { date: state.date, team: state.team, period: state.period },
			freeze: !state.data,
			callback: (r) => r.message && render(r.message),
		});
	}

	function show_records(metric, user) {
		frappe.call({
			method: `${OPS_API}.get_records`,
			args: { metric, user, date: state.date, team: state.team, period: state.period },
			callback: (r) => {
				const data = r.message;
				const esc = frappe.utils.escape_html;
				const rows = data.records
					.map((rec) => {
						const source = rec.report_import
							? `<a href="/app/report-import/${rec.report_import}">${esc((rec.file || rec.report_import).split("/").pop())}</a>, ${__("row {0}", [rec.row_number])}`
							: __("Entered by hand");
						return `<tr>
							<td>${esc(rec.company || "")}</td>
							<td>${esc(rec.staff || "")}</td>
							<td>${rec.day ? frappe.datetime.str_to_user(rec.day) : ""} ${esc(rec.time || "")}</td>
							<td>${esc([rec.meeting_type, rec.status].filter(Boolean).join(" · "))}</td>
							<td>${esc(rec.notes || rec.outcome || "")}</td>
							<td>${source}</td>
							<td><a href="/app/${frappe.router.slug(rec.doctype)}/${encodeURIComponent(rec.name)}">${esc(rec.name)}</a></td>
						</tr>`;
					})
					.join("");
				const who = user ? (state.data.rows.find((x) => x.user === user) || {}).name || user : __("Everyone");
				const d = new frappe.ui.Dialog({
					title: `${data.label} · ${who} (${data.records.length})`,
					size: "extra-large",
					fields: [{ fieldtype: "HTML", fieldname: "list" }],
				});
				d.fields_dict.list.$wrapper.html(
					data.records.length
						? `<div style="overflow-x:auto"><table class="table table-sm table-bordered">
							<thead><tr><th>${__("Company")}</th><th>${__("Staff")}</th><th>${__("When")}</th>
							<th>${__("Type / status")}</th><th>${__("Outcome")}</th><th>${__("Source")}</th><th>${__("Record")}</th></tr></thead>
							<tbody>${rows}</tbody></table></div>`
						: `<div class="text-muted">${__("No records.")}</div>`
				);
				d.show();
			},
		});
	}

	$body.on("click", "a.vo-cell", (e) => {
		e.preventDefault();
		show_records(e.currentTarget.dataset.metric, e.currentTarget.dataset.user || null);
	});

	frappe.realtime.on("vo_operations_refresh", () => load());
	wrapper.vo_ops_reload = () => state.data && load();
	load();
};

frappe.pages["ops-dashboard"].on_page_show = function (wrapper) {
	if (wrapper.vo_ops_reload) wrapper.vo_ops_reload();
};
