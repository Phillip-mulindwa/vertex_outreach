// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// My Work: my goals, my team's goals (with what I contributed), buttons to record what I did, and
// my entries of the last 14 days. Everything comes from vertex_outreach.operations.my_work; the
// look is vertex_ui.bundle.css.

frappe.pages["my-work"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("My Work"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	const state = { data: null };

	const $page = ui.frame(wrapper, page);
	const $header = ui.header(__("Vertex · My Work")).appendTo($page);
	const $controls = $header.find(".vx-controls");
	// team standings for everyone, with only the viewer's own position in their team
	const standings = vertex_outreach.standings_card($page, { show_me: true });
	const $body = $(`<div>
		<section class="vx-section vx-cols">
			<div><span class="vx-label">${__("My goals")}</span><div class="vx-mine"></div></div>
			<div><span class="vx-label vx-team-title">${__("My team's goals")}</span><div class="vx-team-goals"></div></div>
		</section>
		<section class="vx-section"><span class="vx-label vx-recent-title"></span><div class="vx-recent"></div></section>
	</div>`).appendTo($page);

	// One green primary (Upload report); the rest are plain buttons.
	const ACTIONS = [
		{ key: "record_wins", label: __("Record SLA signed"), run: () => vertex_outreach.record_win("SLA signed", load) },
		{ key: "record_wins", label: __("Record portal given"), run: () => vertex_outreach.record_win("Portal access given", load) },
		{ key: "log_meeting", label: __("Log a meeting"), run: () => vertex_outreach.log_meeting({}, load) },
		{ key: "upload_report", label: __("Upload report"), run: () => frappe.new_doc("Report Import"), primary: true },
	];

	// a checker's route guard (frappe.boot.checker_routes) decides what they may open
	const can_open = (doctype) => {
		const allowed = frappe.boot.checker_routes;
		return !allowed || allowed.includes(frappe.router.slug(doctype));
	};

	function goal_html(g, team) {
		const left = g.status === "Met"
			? `<span class="vx-good">${__("Met")}</span>`
			: __("{0} to go · {1} a working day", [g.left, g.needed_per_day]);
		const mark = g.target_value ? (100 * g.expected) / g.target_value : null;
		const contributed = team ? `<div class="vx-small vx-strong">${__("You contributed {0}", [g.contributed])}</div>` : "";
		return `<div class="vx-goal">
			<div>
				<div class="vx-goal-title">${esc(g.metric_label)}</div>
				<div class="vx-small vx-muted">${__("Per {0}", [__(g.period).toLowerCase()])}${team ? " · " + __("team total") : ""}</div>
			</div>
			<div>
				<div class="vx-goal-figure">${g.actual} <small>/ ${g.target_value}</small></div>
				${ui.line(g.percent, mark)}
				<div class="vx-small vx-muted">${left}</div>
				${contributed}
			</div>
			<div class="vx-goal-actions">${ui.status(g.status)}</div>
		</div>`;
	}

	const STATUS_CLASS = { Counted: "vx-good", "Duplicate under review": "vx-warn", Rejected: "vx-bad" };

	function render(data) {
		state.data = data;
		$header
			.find(".vx-sub")
			.text([ui.date_in_words(data.date), data.team || __("Not in a team yet")].join(" · "));
		$controls.html("");
		ACTIONS.forEach((a, i) => {
			if (!data.can[a.key]) return;
			$(`<button type="button" class="vx-btn ${a.primary ? "vx-btn-primary" : ""}" data-index="${i}">${a.label}</button>`)
				.on("click", () => a.run())
				.appendTo($controls);
		});
		$(`<button type="button" class="vx-btn vx-btn-quiet">${__("Refresh")}</button>`).on("click", load).appendTo($controls);

		$body.find(".vx-mine").html(
			data.my_goals.length
				? data.my_goals.map((g) => goal_html(g, false)).join("")
				: `<div class="vx-empty">${__("No goals set for you right now.")}</div>`
		);
		$body.find(".vx-team-title").text(data.team ? __("{0}'s goals", [data.team]) : __("My team's goals"));
		$body.find(".vx-team-goals").html(
			!data.team
				? `<div class="vx-empty">${esc(data.labels.no_team)}</div>`
				: data.team_goals.length
					? data.team_goals.map((g) => goal_html(g, true)).join("")
					: `<div class="vx-empty">${__("No team goals right now.")}</div>`
		);

		$body.find(".vx-recent-title").text(__("My entries, last {0} days", [data.recent_days]));
		const rows = data.recent
			.map((e, i) => `<tr>
				<td class="vx-muted">${esc(moment(e.date).format("ddd D MMM"))}</td>
				<td>${esc(e.kind)}</td>
				<td>${esc(e.company || "")}<div class="vx-small vx-muted">${esc(e.detail || "")}</div></td>
				<td><span class="${STATUS_CLASS[e.status] || "vx-muted"}">${esc(__(e.status))}</span></td>
				<td class="vx-num">
					${e.can_change ? `<button type="button" class="vx-link vx-change" data-index="${i}">${__("Change")}</button>` : ""}
					${can_open(e.doctype) ? `<a class="vx-link" style="margin-left: 10px" href="/app/${frappe.router.slug(e.doctype)}/${encodeURIComponent(e.name)}">${__("Open")}</a>` : ""}
				</td>
			</tr>`)
			.join("");
		$body.find(".vx-recent").html(
			rows
				? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("Date")}</th><th>${__("What")}</th>
					<th>${__("Company")}</th><th>${__("Status")}</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
				: `<div class="vx-empty">${__("Nothing recorded in the last {0} days.", [data.recent_days])}</div>`
		);
	}

	$page.on("click", ".vx-change", (e) =>
		vertex_outreach.edit_manual_win(state.data.recent[Number(e.currentTarget.dataset.index)], load)
	);

	function load() {
		standings.load();
		frappe.call({
			method: "vertex_outreach.operations.my_work.get_my_work",
			freeze: !state.data,
			callback: (r) => r.message && render(r.message),
		});
	}
	wrapper.vo_my_work_reload = () => state.data && load();
	load();
};

frappe.pages["my-work"].on_page_show = function (wrapper) {
	if (wrapper.vo_my_work_reload) wrapper.vo_my_work_reload();
};
