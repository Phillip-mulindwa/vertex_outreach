// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Operations Dashboard: per person, meetings held (New / Second / Follow-up), no-shows, SLAs signed and
// portal access given for a day, week or month, with the teams' goals and what needs attention.
// Every number opens the records behind it. All numbers and the team scope come from the server
// (vertex_outreach.operations.dashboard); the look is vertex_ui.bundle.css.

const OPS_API = "vertex_outreach.operations.dashboard";

frappe.pages["ops-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Operations Dashboard"),
		single_column: true,
	});
	const ui = vertex_outreach.ui;
	const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	const state = { date: frappe.datetime.get_today(), team: "", period: "Day", data: null };
	const PERIODS = [
		["Day", __("Day")],
		["Week", __("Week")],
		["Month", __("Month")],
	];
	const PREVIOUS = { Day: __("yesterday"), Week: __("last week"), Month: __("last month") };

	const $page = ui.frame(wrapper, page);
	const $header = ui.header(__("Vertex · Operations")).appendTo($page);
	const $controls = $header.find(".vx-controls");

	const $team = $(`<select class="vx-select" aria-label="${__("Team")}"></select>`)
		.on("change", function () {
			state.team = this.value || "";
			load();
		})
		.appendTo($controls);
	ui.date_control($controls, state.date, (value) => {
		state.date = value;
		load();
	});
	ui.segmented(PERIODS, state.period, (value) => {
		state.period = value;
		load();
	}).appendTo($controls);
	if (frappe.user.has_role(["Operations Director", "Outreach Manager", "System Manager"])) {
		$(`<button type="button" class="vx-btn">${__("Goals")}</button>`)
			.on("click", () => frappe.set_route("vertex-goals"))
			.appendTo($controls);
	}
	$(`<button type="button" class="vx-btn vx-btn-quiet" title="${__("Export to XLSX")}">${__("Export")}</button>`)
		.on("click", () => {
			const args = new URLSearchParams({ date: state.date, team: state.team, period: state.period });
			window.open(`/api/method/${OPS_API}.export_xlsx?${args}`);
		})
		.appendTo($controls);
	$(`<button type="button" class="vx-btn vx-btn-quiet">${__("Refresh")}</button>`)
		.on("click", () => load())
		.appendTo($controls);
	$(`<button type="button" class="vx-btn vx-btn-primary">${__("Upload report")}</button>`)
		.on("click", () => frappe.new_doc("Report Import"))
		.appendTo($controls);

	const $body = $(`<div>
		<section class="vx-section vx-stats" aria-label="${__("Headline figures")}"></section>
		<section class="vx-section vx-cols">
			<div><span class="vx-label">${__("Meetings this week")}</span><div class="vx-week"></div></div>
			<div><span class="vx-label">${__("Partner journey")}</span><div class="vx-journey"></div></div>
		</section>
		<div class="vx-standings-slot"></div>
		<section class="vx-section"><span class="vx-label">${__("Teams")}</span><div class="vx-teams"></div></section>
		<div class="vx-main-cols">
			<section class="vx-section"><span class="vx-label vx-people-label">${__("People")}</span><div class="vx-people"></div></section>
			<section class="vx-section"><span class="vx-label">${__("Needs attention")}</span><ul class="vx-attention"></ul></section>
		</div>
	</div>`).appendTo($page);
	// its own Day / Week / Month switch (Week first); follows the dashboard's date
	const standings = vertex_outreach.standings_card($body.find(".vx-standings-slot"), { date: state.date });

	// A number that opens the records behind it. Report in: "Missing" for Active staff with no
	// report, "On leave" (never missing) for staff on leave with none; otherwise the time of the
	// report for a day, or the number of days with a report.
	function cell(metric, value, user, row, label) {
		let text = label ?? value;
		let extra = value ? "" : "vo-zero";
		if (metric === "report_in" && row) {
			if (row.missing) [text, extra] = [__("Missing"), "vo-missing"];
			else if (!value && row.status === "On leave") [text, extra] = [__("On leave"), "vo-leave"];
			else if (state.period === "Day") [text, extra] = [value ? row.report_at || __("Yes") : __("No"), value ? "vx-muted" : "vo-zero"];
			else text = __("{0} days", [value]);
		}
		return `<a href="#" class="vo-cell ${extra}" data-metric="${metric}" data-user="${esc(user || "")}">${esc(text)}</a>`;
	}

	function compare(now, before, lower_is_better = false) {
		const diff = now - before;
		if (!diff) return `<span class="vx-muted">${__("Same as {0}", [PREVIOUS[state.period]])}</span>`;
		const better = lower_is_better ? diff < 0 : diff > 0;
		const sign = diff > 0 ? "+" : "−";
		return `<span class="${better ? "vx-good" : "vx-warn"}">${sign}${Math.abs(diff)} ${__("vs {0}", [PREVIOUS[state.period]])}</span>`;
	}

	function render_header(data) {
		const range = ui.range_in_words(data.from_date, data.to_date);
		$header.find(".vx-sub").text(`${range} · ${__("{0} of {1} reports in", [data.reports.in, data.reports.expected])}`);
		const options = [
			["", __("All teams")],
			...data.teams.map((t) => [t, t]),
			[data.no_team_filter, __("No team")],
		];
		$team.html(options.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join("")).val(state.team);
	}

	function render_stats(data) {
		const t = data.totals;
		const p = data.previous.totals;
		const sla = data.sla_card;
		const stat = (label, value, note, metric) => `<div class="vx-stat">
			<div class="vx-label">${label}</div>
			<div class="vx-stat-value">${metric ? `<a href="#" class="vo-cell" data-metric="${metric}" data-user="">${value}</a>` : value}</div>
			<div class="vx-stat-note">${note}</div>
		</div>`;
		const reports_pct = data.reports.expected ? (100 * data.reports.in) / data.reports.expected : 0;
		$body.find(".vx-stats").html(
			[
				stat(__("Meetings held"), t.meetings_held, compare(t.meetings_held, p.meetings_held), "meetings_held"),
				stat(
					__("SLAs signed"),
					sla.target ? `${sla.actual} <small>/ ${sla.target}</small>` : t.slas_signed,
					sla.target ? ui.line((100 * sla.actual) / sla.target) : compare(t.slas_signed, p.slas_signed),
					"slas_signed"
				),
				stat(__("Portal given"), t.portal_given, compare(t.portal_given, p.portal_given), "portal_given"),
				stat(__("Reports in"), `${data.reports.in} <small>/ ${data.reports.expected}</small>`, ui.line(reports_pct)),
				stat(__("No-shows"), t.no_shows, compare(t.no_shows, p.no_shows, true), "no_shows"),
			].join("")
		);
	}

	function render_week(data) {
		const max = Math.max(1, ...data.week.map((d) => d.new + d.second + d.follow_up));
		const bars = data.week
			.map((d) => {
				const total = d.new + d.second + d.follow_up;
				const h = (n) => Math.round((130 * n) / max);
				return `<div class="vx-bar" title="${esc(__("{0}: {1} new, {2} second, {3} follow-up", [moment(d.date).format("ddd D MMM"), d.new, d.second, d.follow_up]))}">
					<div class="vx-bar-count">${total || ""}</div>
					<div class="vx-bar-stack">
						<span class="vx-new" style="height:${h(d.new)}px"></span>
						<span class="vx-second" style="height:${h(d.second)}px"></span>
						<span class="vx-follow" style="height:${h(d.follow_up)}px"></span>
					</div>
					<div class="vx-bar-day ${d.date === data.date ? "vx-today" : ""}">${moment(d.date).format("ddd")}</div>
				</div>`;
			})
			.join("");
		$body.find(".vx-week").html(`<div class="vx-bars">${bars}</div>
			<div class="vx-legend">
				<span><span class="vx-swatch vx-new"></span>${__("New")}</span>
				<span><span class="vx-swatch vx-second"></span>${__("Second")}</span>
				<span><span class="vx-swatch vx-follow"></span>${__("Follow-up")}</span>
			</div>`);
	}

	function render_journey(data) {
		const t = data.totals;
		const rate = (a, b) => (b ? `${Math.round((100 * a) / b)}%` : "–");
		const row = (label, value, metric, conversion) => `<div class="vx-journey-row">
			<span class="vx-journey-step">${label}${conversion ? `<span class="vx-journey-rate">${conversion}</span>` : ""}</span>
			<a href="#" class="vo-cell vx-journey-count" data-metric="${metric}" data-user="">${value}</a>
		</div>`;
		const n = data.signed_no_portal;
		$body.find(".vx-journey").html(
			row(__("Meetings held"), t.meetings_held, "meetings_held") +
				row(__("SLA signed"), t.slas_signed, "slas_signed", __("{0} of meetings held", [rate(t.slas_signed, t.meetings_held)])) +
				row(__("Portal active"), t.portal_given, "portal_given", __("{0} of SLAs", [rate(t.portal_given, t.slas_signed)])) +
				`<div class="vx-journey-note ${n ? "vx-warn" : "vx-muted"}">${
					n
						? __("{0} partners signed an SLA but have no portal access yet.", [n])
						: __("Every signed partner has portal access.")
				}</div>`
		);
	}

	function team_state(c) {
		if (c.missing) return `<span class="vx-bad">${__("Missing")}</span>`;
		if (c.sla_status) return ui.status(c.sla_status);
		const statuses = c.goals.map((g) => g.status);
		const order = ["Below concern", "Behind", "Slightly behind", "On pace", "Met"];
		const worst = order.find((s) => statuses.includes(s));
		return worst ? ui.status(worst) : `<span class="vx-faint">${__("No goal")}</span>`;
	}

	function render_teams(data) {
		const html = data.team_cards
			.map((c) => {
				const others = c.goals
					.filter((g) => g.metric !== "slas_signed")
					.map((g) => `<div>${esc(g.metric_label)}: ${g.actual} / ${g.target_value} · ${ui.status(g.status)}</div>`)
					.join("");
				const reports = c.reports_expected
					? __("{0} of {1} reports in", [c.reports_in, c.reports_expected])
					: __("No active staff");
				const goal = c.sla_target
					? `<div class="vx-team-goal">${c.slas_signed} <small>/ ${c.sla_target} ${__("SLAs")}${c.sla_target_source === "setting" ? " · " + __("default") : ""}</small></div>${ui.line((100 * c.slas_signed) / c.sla_target)}`
					: `<div class="vx-team-goal">${c.slas_signed} <small>${__("SLAs")}</small></div>`;
				return `<div class="vx-team">
					<div class="vx-team-name">${esc(c.team)}</div>
					<div class="vx-small">${team_state(c)} · <span class="vx-muted">${reports}</span></div>
					${goal}
					<div class="vx-team-other">${__("Meetings held: {0}", [c.meetings_held])}${others}</div>
				</div>`;
			})
			.join("");
		$body.find(".vx-teams").html(html || `<div class="vx-empty">${__("No teams in view.")}</div>`);
	}

	function mix(r, user) {
		const total = r.new + r.second + r.follow_up;
		const w = (n) => (total ? (100 * n) / total : 0);
		return `<div class="vx-mix" aria-hidden="true">
				<span class="vx-new" style="width:${w(r.new)}%"></span>
				<span class="vx-second" style="width:${w(r.second)}%"></span>
				<span class="vx-follow" style="width:${w(r.follow_up)}%"></span>
			</div>
			<div class="vx-small vx-muted">
				${cell("new", r.new, user, null, __("{0} new", [r.new]))} ·
				${cell("second", r.second, user, null, __("{0} second", [r.second]))} ·
				${cell("follow_up", r.follow_up, user, null, __("{0} follow-up", [r.follow_up]))}
			</div>`;
	}

	function render_people(data) {
		// New, Second and Follow-up are under each name; every other metric has its own column
		const MIXED = ["new", "second", "follow_up"];
		const columns = data.columns.filter((c) => !MIXED.includes(c.metric));
		const head = columns.map((c) => `<th class="vx-num">${esc(c.label)}</th>`).join("");
		const rows = data.rows
			.map((r) => {
				const team = r.team ? esc(r.team) : `<span class="vx-warn">${__("No team")}</span>`;
				const goal = r.goal_status
					? ` · <a href="/app/vertex-goal?scope=Person&user=${encodeURIComponent(r.user)}">${ui.status(r.goal_status)}</a>`
					: "";
				return `<tr>
					<td class="vx-person">
						<a href="/app/staff-profile/${encodeURIComponent(r.user)}">${esc(r.name)}</a>
						<span class="vx-small vx-muted">${team}${goal}</span>
						${mix(r, r.user)}
					</td>
					${columns.map((c) => `<td class="vx-num">${cell(c.metric, r[c.metric], r.user, r)}</td>`).join("")}
				</tr>`;
			})
			.join("");
		const totals = `<tr class="vx-total"><td>${__("Total")}${mix(data.totals, "")}</td>
			${columns.map((c) => `<td class="vx-num">${cell(c.metric, data.totals[c.metric], "")}</td>`).join("")}</tr>`;
		$body.find(".vx-people").html(
			data.rows.length
				? `<div class="vx-table-wrap"><table class="vx-table">
					<thead><tr><th>${__("Name")}</th>${head}</tr></thead>
					<tbody>${rows}${totals}</tbody></table></div>`
				: `<div class="vx-empty">${__("No staff or activity for this period.")}</div>`
		);
	}

	function render_attention(data) {
		const a = data.attention;
		const items = [];
		const item = (cls, head, detail) => items.push(`<li><span class="vx-head ${cls}">${head}</span><span class="vx-detail">${detail}</span></li>`);
		const people = (list) =>
			list.map((s) => `<a href="/app/staff-profile/${encodeURIComponent(s.user)}">${esc(s.name)}</a>`).join(", ");
		if (a.no_report.length) {
			item("vx-bad", __("{0} reports missing for {1}", [a.no_report.length, moment(data.date).format("D MMM")]), people(a.no_report));
		}
		for (const g of a.goals_below_concern) {
			item(
				"vx-bad",
				`<a href="/app/vertex-goal/${encodeURIComponent(g.name)}">${__("Below concern: {0}", [esc(g.title)])}</a>`,
				__("{0} of {1} so far", [g.actual, g.target_value])
			);
		}
		if (a.duplicate_claims) {
			item(
				"vx-warn",
				`<a href="/app/partner-win?review_status=Pending%20review">${__("{0} duplicate claims to review", [a.duplicate_claims])}</a>`,
				__("Approve or reject them in the review list.")
			);
		}
		if (a.warning_rows) {
			const day = encodeURIComponent(JSON.stringify(["=", data.date]));
			item(
				"vx-warn",
				`<a href="/app/report-import-row?status=Warning&row_date=${day}">${__("{0} report rows with warnings", [a.warning_rows])}</a>`,
				__("Imported, but worth a look.")
			);
		}
		if (a.no_team.length) {
			item("vx-warn", __("{0} staff without a team", [a.no_team.length]), people(a.no_team));
		}
		for (const c of data.team_cards) {
			if (!c.missing && ["On pace", "Met"].includes(c.sla_status)) {
				item(
					"vx-good",
					c.sla_status === "Met" ? __("{0} has met its SLA goal", [esc(c.team)]) : __("{0} is on pace", [esc(c.team)]),
					__("{0} of {1} SLAs", [c.slas_signed, c.sla_target])
				);
			}
		}
		if (!items.length) item("vx-good", __("All clear"), __("Every report is in and nothing is waiting."));
		$body.find(".vx-attention").html(items.join(""));
	}

	function render(data) {
		state.data = data;
		render_header(data);
		render_stats(data);
		render_week(data);
		render_journey(data);
		render_teams(data);
		render_people(data);
		render_attention(data);
	}

	function load() {
		standings.set_date(state.date);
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
				const d = ui.dialog(
					new frappe.ui.Dialog({
						title: `${data.label} · ${who} (${data.records.length})`,
						size: "extra-large",
						fields: [{ fieldtype: "HTML", fieldname: "list" }],
					})
				);
				d.fields_dict.list.$wrapper.html(
					data.records.length
						? `<div class="vx-table-wrap"><table class="vx-table">
							<thead><tr><th>${__("Company")}</th><th>${__("Staff")}</th><th>${__("When")}</th>
							<th>${__("Type / status")}</th><th>${__("Outcome")}</th><th>${__("Source")}</th><th>${__("Record")}</th></tr></thead>
							<tbody>${rows}</tbody></table></div>`
						: `<div class="vx-empty">${__("No records.")}</div>`
				);
				d.show();
			},
		});
	}

	$page.on("click", "a.vo-cell", (e) => {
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
