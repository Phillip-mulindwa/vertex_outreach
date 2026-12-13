// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Goals: Whole company and Every team goals first, then each team's (person goals under their
// team), with progress for the period around the chosen date. Everything opens in place. Numbers and statuses come from vertex_outreach.operations.goals;
// the look is design/ops-dashboard-reference.html (vertex_ui.bundle.css).

const GOALS_API = "vertex_outreach.operations.goals";

frappe.pages["vertex-goals"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Goals"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const state = { date: frappe.datetime.get_today(), period: "", data: null };

	const $main = ui.shell(wrapper, page, "vertex-goals");
	const { $when, $ctrl } = ui.top($main, __("Goals"));
	ui.date_control($ctrl, state.date, (value) => {
		state.date = value;
		load();
	});
	ui.segmented(
		[
			["", __("All")],
			["Day", __("Daily")],
			["Week", __("Weekly")],
			["Month", __("Monthly")],
		],
		state.period,
		(value) => {
			state.period = value;
			load();
		},
		__("Goal period")
	).appendTo($ctrl);
	// managers only (data.can_edit): team users read their team's goals
	const $edit = $(`<span class="vx-goal-edit" hidden></span>`).appendTo($ctrl);
	ui.button(__("Copy last period"), { click: () => vertex_outreach.copy_last_period_goals(load) })
		.attr("title", __("Copy last period's goals"))
		.appendTo($edit);
	ui.button(__("Add goal"), { icon: "plus", primary: true, click: () => edit_goal({}) }).appendTo($edit);

	const $list = $(`<div><section class="vx-row"><div class="vx-panel">${ui.skeleton(6)}</div></section></div>`).appendTo($main);

	// An Every team goal: who it applies to, naming the teams that have their own goal instead
	function every_team_row(g) {
		// teams by Team.display_name, as everywhere
		const own = Object.keys(g.overridden_by || {}).map((t) => (state.data.team_labels || {})[t] || t);
		const total = g.applies_to.length + own.length;
		let applies = total === 1 ? __("Applies to 1 team") : __("Applies to {0} teams", [total]);
		if (own.length) {
			applies += " " + (own.length === 1
				? __("({0} has its own goal: {1})", [1, esc(own[0])])
				: __("({0} have their own goal: {1})", [own.length, esc(own.join(", "))]));
		}
		return `<tr>
			<td><div class="vx-tm"><div class="vx-av" aria-hidden="true">${ui.ICONS.teams}</div>
				<div><div class="n">${esc(g.metric_label)}</div><div class="s">${esc(__(g.period))} · ${__("target {0} for each team", [g.target_value])}</div></div></div></td>
			<td colspan="4" class="vx-muted">${applies}</td>
			<td class="r"><span class="vx-links">
				<button type="button" class="vx-link vo-edit" data-name="${esc(g.name)}">${__("Edit")}</button>
			</span></td>
		</tr>`;
	}

	function goal_row(g) {
		if (g.scope === "Every team" && !g.team) return every_team_row(g);
		const range = ui.range_in_words(g.from_date, g.to_date);
		const for_label =
			g.scope === "Team" ? __("Whole team") : g.scope === "Whole company" ? __("All teams combined") : g.inherited_from ? __("From the Every team goal") : g.who;
		const edit_name = g.inherited_from || g.name;
		return `<tr>
			<td><div class="vx-tm"><div class="vx-av" aria-hidden="true">${esc(ui.initials(g.scope === "Person" ? g.who : g.who || g.scope))}</div>
				<div><div class="n">${esc(for_label)}</div><div class="s">${esc(g.metric_label)} · ${esc(__(g.period))}</div></div></div></td>
			<td class="vx-muted">${esc(range)}</td>
			<td>${ui.goal_bar(g.actual, g.target_value, ui.status_bar_class(g.status))}</td>
			<td class="r tn">${g.expected}${g.concern_value ? `<div class="vx-small vx-muted">${__("concern {0}", [g.concern_value])}</div>` : ""}</td>
			<td>${ui.status_pill(g.status)}</td>
			<td class="r"><span class="vx-links">
				<button type="button" class="vx-link vo-edit" data-name="${esc(edit_name)}">${__("Edit")}</button>
			</span></td>
		</tr>`;
	}

	const GROUP_TITLE = { "Whole company": __("Whole company"), "Every team": __("Every team") };
	const GROUP_NOTE = {
		"Whole company": __("One target for all teams combined"),
		"Every team": __("The same goal for each team, unless a team has its own"),
	};

	function render(data) {
		state.data = data;
		state.can_set_universal = data.can_set_universal;
		state.can_edit = !!data.can_edit;
		$edit.prop("hidden", !state.can_edit);
		$main.toggleClass("vx-read-only", !state.can_edit); // no Edit or Add on each goal either
		const count = data.groups.reduce((n, g) => n + g.goals.filter((x) => !x.inherited_from).length, 0);
		$when.text(`${ui.date_in_words(data.date)} · ${count === 1 ? __("1 current goal") : __("{0} current goals", [count])}`);
		const groups = data.groups
			.map(
				(group) => `<section class="vx-row"><div class="vx-panel">
					<div class="vx-ph"><div><h3>${esc(GROUP_TITLE[group.kind] || group.label || group.team || __("Not in a team"))}</h3>
						<p>${GROUP_NOTE[group.kind] || (group.goals.length === 1 ? __("1 goal") : __("{0} goals", [group.goals.length]))}</p></div>
						${group.team ? `<button type="button" class="vx-btn sm vo-add" data-team="${esc(group.team)}">${ui.ICONS.plus}${__("Add goal")}</button>` : ""}
					</div>
					${
						group.goals.length
							? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("For")}</th><th>${__("Period")}</th><th>${__("Progress")}</th>
								<th class="r">${__("Expected by today")}</th><th>${__("Status")}</th><th></th></tr></thead><tbody>${group.goals.map(goal_row).join("")}</tbody></table></div>`
							: `<div class="vx-empty">${__("No goals for this period.")}</div>`
					}
				</div></section>`
			)
			.join("");
		$list.html(groups || `<section class="vx-row"><div class="vx-panel vx-empty">${__("No teams yet.")}</div></section>`);
	}

	function find(name) {
		for (const group of state.data.groups) {
			const g = group.goals.find((x) => x.name === name && !x.inherited_from);
			if (g) return g;
		}
		return {};
	}

	// Quick add and edit. The server applies every rule; the full form has the rest.
	function edit_goal(goal) {
		const d = vertex_outreach.ui.dialog(new frappe.ui.Dialog({
			title: goal.name ? __("Edit goal") : __("Add goal"),
			fields: [
				{ fieldname: "scope", fieldtype: "Select", label: __("Who is it for?"), reqd: 1, default: goal.scope || "Team",
					options: [
						// only the Operations Director and Outreach Managers set goals for every team or the whole company
						...(state.can_set_universal || ["Every team", "Whole company"].includes(goal.scope)
							? [{ value: "Whole company", label: __("Whole company") }, { value: "Every team", label: __("Every team") }]
							: []),
						{ value: "Team", label: __("One team") },
						{ value: "Person", label: __("One person") },
					],
					description: __("Whole company: one target for all teams combined. Every team: the same target for each team separately.") },
				{ fieldname: "team", fieldtype: "Link", options: "Team", label: __("Team"), default: goal.team,
					depends_on: "eval:doc.scope=='Team'", mandatory_depends_on: "eval:doc.scope=='Team'",
					get_query: () => ({ filters: { active: 1 } }) },
				{ fieldname: "user", fieldtype: "Link", options: "User", label: __("Person"), default: goal.user,
					depends_on: "eval:doc.scope=='Person'", mandatory_depends_on: "eval:doc.scope=='Person'" },
				{ fieldname: "metric", fieldtype: "Select", label: __("Metric"), options: vertex_outreach.goal_metric_options(),
					default: goal.metric || "slas_signed", reqd: 1 },
				{ fieldname: "col", fieldtype: "Column Break" },
				{ fieldname: "period", fieldtype: "Select", label: __("Per"), options: ["Day", "Week", "Month"], default: goal.period || "Week", reqd: 1 },
				{ fieldname: "target_value", fieldtype: "Int", label: __("Target"), default: goal.target_value, reqd: 1 },
				{ fieldname: "concern_value", fieldtype: "Int", label: __("Concern level (optional)"), default: goal.concern_value },
				{ fieldname: "dates", fieldtype: "Section Break" },
				{ fieldname: "start_date", fieldtype: "Date", label: __("Start date"), default: goal.start_date || frappe.datetime.get_today(), reqd: 1 },
				{ fieldname: "col2", fieldtype: "Column Break" },
				{ fieldname: "end_date", fieldtype: "Date", label: __("End date (blank: ongoing)"), default: goal.end_date },
				{ fieldname: "notes_section", fieldtype: "Section Break" },
				{ fieldname: "notes", fieldtype: "Small Text", label: __("Notes"), default: goal.notes },
			],
			primary_action_label: __("Save"),
			primary_action(values) {
				frappe
					.call({ method: `${GOALS_API}.save_goal`, args: { values: { ...values, name: goal.name } } })
					.then(() => {
						d.hide();
						frappe.show_alert({ message: __("Goal saved"), indicator: "green" });
						load();
					});
			},
		}));
		d.show();
	}

	$main.on("click", ".vo-edit", (e) => edit_goal(find(e.currentTarget.dataset.name)));
	$main.on("click", ".vo-add", (e) => edit_goal({ scope: "Team", team: e.currentTarget.dataset.team }));

	function load() {
		frappe.call({
			method: `${GOALS_API}.get_goals`,
			args: { date: state.date, period: state.period },
			callback: (r) => r.message && vertex_outreach.live.keep(() => render(r.message)),
		});
	}
	wrapper.vo_goals_reload = () => state.data && load();
	vertex_outreach.live.watch("vertex-goals", () => state.data && load());
	load();
};

frappe.pages["vertex-goals"].on_page_show = function (wrapper) {
	if (wrapper.vo_goals_reload) wrapper.vo_goals_reload();
};
