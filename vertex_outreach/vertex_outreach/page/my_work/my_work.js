// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// My Work: the team race with where I stand in my team, my goals, my team's goals (with what I
// contributed), buttons to record what I did, and my entries of the last 14 days. Everything is
// the current user's own and comes from vertex_outreach.operations.my_work and .standings.

frappe.pages["my-work"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("My Work"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const state = { data: null, period: "Week" };

	const $main = ui.shell(wrapper, page, "my-work");
	const { $when, $ctrl } = ui.top($main);
	const $period = ui.segmented(ui.PERIODS, state.period, (value) => {
		state.period = value;
		race.set({ period: value });
	});
	const $actions = $(`<div class="vx-ctrl"></div>`);
	$ctrl.append($period, $actions);

	// Staff see team standings and only their own position in their team
	const race = vertex_outreach.race_panel($main, {
		period: state.period,
		show_me: true,
		head(data, $race) {
			const mine = data.rows.find((r) => r.mine);
			const ranked = data.rows.filter((r) => r.position).length;
			$race.find(".vx-race-title").html(
				mine && mine.position
					? `<h2>${__("{0} {1}", [esc(mine.team), ui.THIS[data.period]])}</h2>
						<div class="vx-big tn">${esc(mine.position_label)}<span> ${__("of {0} teams", [ranked])}</span></div>`
					: `<h2>${__("Team standings {0}", [ui.THIS[data.period]])}</h2>
						<div class="vx-big tn">${ranked}<span> ${__("teams racing")}</span></div>`
			);
			$race.find(".vx-race-meta").html(
				mine && mine.position
					? `<div><div class="k">${__("Team progress")}</div><div class="v tn">${mine.progress}%</div></div>
						<div><div class="k">${__("Expected by today")}</div><div class="v tn">${data.pace}%</div></div>
						<div><div class="k">${__("Pace score")}</div><div class="v tn ${mine.zone === "red" ? "warn" : ""}">${mine.score}%</div></div>`
					: `<div><div class="k">${__("Expected by today")}</div><div class="v tn">${data.pace}%</div></div>`
			);
		},
	});

	const $body = $(`<div>
		<section class="vx-row vx-r2-even">
			<div class="vx-panel vx-mine"></div>
			<div class="vx-panel vx-team-goals"></div>
		</section>
		<section class="vx-row"><div class="vx-panel vx-recent"></div></section>
	</div>`).appendTo($main);

	const ACTIONS = [
		{ key: "record_wins", label: __("Record SLA signed"), run: () => vertex_outreach.record_win("SLA signed", load) },
		{ key: "record_wins", label: __("Record portal given"), run: () => vertex_outreach.record_win("Portal access given", load) },
		{ key: "log_meeting", label: __("Log a meeting"), run: () => vertex_outreach.log_meeting({}, load) },
		{ key: "upload_report", label: __("Upload report"), icon: "upload", primary: true, run: () => frappe.new_doc("Report Import") },
	];

	// a checker's route guard (frappe.boot.checker_routes) decides what they may open
	const can_open = (doctype) => {
		const allowed = frappe.boot.checker_routes;
		return !allowed || allowed.includes(frappe.router.slug(doctype));
	};

	function goal_rows(goals, team) {
		const rows = goals
			.map((g) => {
				const left = g.status === "Met" ? __("Met") : __("{0} to go, {1} a working day", [g.left, g.needed_per_day]);
				return `<tr>
					<td><div style="font-weight:600;color:var(--vx-ink)">${esc(g.metric_label)}</div>
						<div class="vx-small vx-muted">${__("Per {0}", [__(g.period).toLowerCase()])}${team ? ` · ${__("you did {0}", [g.contributed])}` : ""}</div></td>
					<td>${ui.goal_bar(g.actual, g.target_value, ui.status_bar_class(g.status))}<div class="vx-small vx-muted" style="margin-top:6px">${esc(left)}</div></td>
					<td class="r">${ui.status_pill(g.status)}</td>
				</tr>`;
			})
			.join("");
		return `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("Goal")}</th><th>${__("Progress")}</th><th class="r">${__("Status")}</th></tr></thead><tbody>${rows}</tbody></table></div>`;
	}

	const STATUS_PILL = { Counted: "in", "Duplicate under review": "warn", Rejected: "miss" };

	function render(data) {
		state.data = data;
		$when.text([ui.date_in_words(data.date), data.team || __("Not in a team yet")].join(" · "));
		$actions.empty();
		for (const a of ACTIONS) {
			if (data.can[a.key]) ui.button(a.label, { icon: a.icon, primary: a.primary, click: a.run }).appendTo($actions);
		}

		$body.find(".vx-mine").html(`<div class="vx-ph"><div><h3>${__("My goals")}</h3><p>${__("Set for you by your manager")}</p></div></div>
			${data.my_goals.length ? goal_rows(data.my_goals, false) : `<div class="vx-empty">${__("No goals set for you right now.")}</div>`}`);
		$body.find(".vx-team-goals").html(`<div class="vx-ph"><div><h3>${data.team ? __("{0}'s goals", [esc(data.team)]) : __("My team's goals")}</h3>
			<p>${__("The whole team's total, with what you contributed")}</p></div></div>
			${
				!data.team
					? `<div class="vx-empty">${esc(data.labels.no_team)}</div>`
					: data.team_goals.length
						? goal_rows(data.team_goals, true)
						: `<div class="vx-empty">${__("No team goals right now.")}</div>`
			}`);

		const rows = data.recent
			.map(
				(e, i) => `<tr>
				<td class="vx-muted tn">${esc(moment(e.date).format("ddd D MMM"))}</td>
				<td style="font-weight:600;color:var(--vx-ink)">${esc(e.kind)}</td>
				<td>${esc(e.company || "")}<div class="vx-small vx-muted">${esc(e.detail || "")}</div></td>
				<td><span class="vx-pill ${STATUS_PILL[e.status] || "off"}">${esc(__(e.status))}</span></td>
				<td class="r"><span class="vx-links">
					${e.can_change ? `<button type="button" class="vx-link vx-change" data-index="${i}">${__("Change")}</button>` : ""}
					${can_open(e.doctype) ? `<a class="vx-link" href="/app/${frappe.router.slug(e.doctype)}/${encodeURIComponent(e.name)}">${__("Open")}</a>` : ""}
				</span></td>
			</tr>`
			)
			.join("");
		$body.find(".vx-recent").html(`<div class="vx-ph"><div><h3>${__("My entries")}</h3><p>${__("The last {0} days", [data.recent_days])}</p></div></div>
			${
				rows
					? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("Date")}</th><th>${__("What")}</th>
						<th>${__("Company")}</th><th>${__("Status")}</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
					: `<div class="vx-empty">${__("Nothing recorded in the last {0} days.", [data.recent_days])}</div>`
			}`);
	}

	$main.on("click", ".vx-change", (e) => vertex_outreach.edit_manual_win(state.data.recent[Number(e.currentTarget.dataset.index)], load));

	function load() {
		race.load();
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
