// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// My Work: my goals, my team's goals (with what I contributed), buttons to record what I did, and
// my entries of the last 14 days. Everything comes from vertex_outreach.operations.my_work.

frappe.pages["my-work"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("My Work"), single_column: true });
	const esc = frappe.utils.escape_html;
	const state = { data: null };

	const $body = $(`<div class="vo-my-work">
		<div class="vo-actions" style="margin-bottom: var(--margin-lg); display:flex; gap: 8px; flex-wrap: wrap"></div>
		<div class="row">
			<div class="col-md-6"><div class="frappe-card vo-card"><h5>${__("My goals")}</h5><div class="vo-mine"></div></div></div>
			<div class="col-md-6"><div class="frappe-card vo-card"><h5 class="vo-team-title">${__("My team's goals")}</h5><div class="vo-team"></div></div></div>
		</div>
		<div class="frappe-card vo-card"><h5 class="vo-recent-title"></h5><div class="vo-recent"></div></div>
	</div>`).appendTo(page.body);
	$(`<style>${vertex_outreach.goal_styles}
		.vo-my-work .vo-card { padding: var(--padding-md); margin-bottom: var(--margin-lg); }
		.vo-my-work .vo-goal { margin-bottom: var(--margin-md); }
		.vo-my-work .vo-goal-head { display:flex; justify-content: space-between; align-items: center; margin-bottom: 4px; }
	</style>`).appendTo($body);

	const ACTIONS = [
		{ key: "record_wins", label: __("Record SLA signed"), run: () => vertex_outreach.record_win("SLA signed", load) },
		{ key: "record_wins", label: __("Record portal given"), run: () => vertex_outreach.record_win("Portal access given", load) },
		{ key: "log_meeting", label: __("Log a meeting"), run: () => vertex_outreach.log_meeting({}, load) },
		{ key: "upload_report", label: __("Upload daily report"), run: () => frappe.new_doc("Report Import") },
	];

	function goal_html(g, team) {
		const left = g.status === "Met"
			? __("Met")
			: __("{0} to go: {1} a working day", [g.left, g.needed_per_day]);
		const contributed = team ? ` · <b>${__("you contributed {0}", [g.contributed])}</b>` : "";
		return `<div class="vo-goal">
			<div class="vo-goal-head">
				<span>${esc(g.metric_label)} <span class="text-muted small">${__("per {0}", [__(g.period).toLowerCase()])}</span></span>
				${vertex_outreach.goal_pill(g.status)}
			</div>
			${vertex_outreach.goal_bar(g)}
			<div class="small text-muted" style="margin-top: 4px">
				${__("{0} of {1}", [g.actual, g.target_value])}${team ? " " + __("(team total)") : ""}${contributed}
				· ${left}
			</div>
		</div>`;
	}

	// a checker's route guard (frappe.boot.checker_routes) decides what they may open
	const can_open = (doctype) => {
		const allowed = frappe.boot.checker_routes;
		return !allowed || allowed.includes(frappe.router.slug(doctype));
	};

	function render(data) {
		state.data = data;
		$body.find(".vo-actions").html(
			ACTIONS.map((a, i) => (data.can[a.key]
				? `<button class="btn btn-${i < 2 ? "primary" : "default"} btn-sm vo-action" data-index="${i}">${a.label}</button>`
				: "")).join("")
		);
		$body.find(".vo-mine").html(
			data.my_goals.length
				? data.my_goals.map((g) => goal_html(g, false)).join("")
				: `<div class="text-muted small">${__("No goals set for you right now.")}</div>`
		);
		$body.find(".vo-team-title").text(data.team ? __("{0}'s goals", [data.team]) : __("My team's goals"));
		$body.find(".vo-team").html(
			!data.team
				? `<div class="text-muted small">${esc(data.labels.no_team)}</div>`
				: data.team_goals.length
					? data.team_goals.map((g) => goal_html(g, true)).join("")
					: `<div class="text-muted small">${__("No team goals right now.")}</div>`
		);
		$body.find(".vo-recent-title").text(__("My entries, last {0} days", [data.recent_days]));
		const STATUS_COLOURS = { Counted: "green", "Duplicate under review": "orange", Rejected: "red" };
		const rows = data.recent
			.map((e, i) => `<tr>
				<td>${frappe.datetime.str_to_user(e.date)}</td>
				<td>${esc(e.kind)}</td>
				<td>${esc(e.company || "")}<div class="small text-muted">${esc(e.detail || "")}</div></td>
				<td><span class="indicator-pill ${STATUS_COLOURS[e.status] || "gray"} no-indicator-dot">${esc(__(e.status))}</span></td>
				<td class="text-right">
					${e.can_change ? `<button class="btn btn-xs btn-default vo-change" data-index="${i}">${__("Change")}</button>` : ""}
					${can_open(e.doctype) ? `<a class="btn btn-xs btn-link" href="/app/${frappe.router.slug(e.doctype)}/${encodeURIComponent(e.name)}">${__("Open")}</a>` : ""}
				</td>
			</tr>`)
			.join("");
		$body.find(".vo-recent").html(
			rows
				? `<table class="table table-sm"><thead><tr><th>${__("Date")}</th><th>${__("What")}</th><th>${__("Company")}</th><th>${__("Status")}</th><th></th></tr></thead><tbody>${rows}</tbody></table>`
				: `<div class="text-muted small">${__("Nothing recorded in the last {0} days.", [data.recent_days])}</div>`
		);
	}

	$body.on("click", ".vo-action", (e) => ACTIONS[Number(e.currentTarget.dataset.index)].run());
	$body.on("click", ".vo-change", (e) => vertex_outreach.edit_manual_win(state.data.recent[Number(e.currentTarget.dataset.index)], load));

	function load() {
		frappe.call({
			method: "vertex_outreach.operations.my_work.get_my_work",
			freeze: !state.data,
			callback: (r) => r.message && render(r.message),
		});
	}
	page.add_inner_button(__("Refresh"), load);
	wrapper.vo_my_work_reload = () => state.data && load();
	load();
};

frappe.pages["my-work"].on_page_show = function (wrapper) {
	if (wrapper.vo_my_work_reload) wrapper.vo_my_work_reload();
};
