// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Goals: every current goal grouped by team (person goals under their team), with progress for the
// period around the chosen date. Numbers and statuses come from vertex_outreach.operations.goals;
// the look is design/ops-dashboard-reference.html (vertex_ui.bundle.css).

const GOALS_API = "vertex_outreach.operations.goals";

frappe.pages["vertex-goals"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Goals"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const state = { date: frappe.datetime.get_today(), period: "", data: null };

	const $main = ui.shell(wrapper, page, "vertex-goals");
	const { $when, $ctrl } = ui.top($main, `${__("Goals")}, <b>${esc(ui.first_name())}</b>`);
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
	ui.button(__("Copy last period"), { click: () => vertex_outreach.copy_last_period_goals(load) })
		.attr("title", __("Copy last period's goals"))
		.appendTo($ctrl);
	ui.button(__("All goals"), { click: () => frappe.set_route("List", "Vertex Goal") }).appendTo($ctrl);
	ui.button(__("Add goal"), { icon: "plus", primary: true, click: () => edit_goal({}) }).appendTo($ctrl);

	const $list = $(`<div></div>`).appendTo($main);

	function goal_row(g) {
		const range = ui.range_in_words(g.from_date, g.to_date);
		return `<tr>
			<td><div class="vx-tm"><div class="vx-av" aria-hidden="true">${esc(ui.initials(g.scope === "Team" ? g.team : g.who))}</div>
				<div><div class="n">${esc(g.scope === "Team" ? __("Whole team") : g.who)}</div><div class="s">${esc(g.metric_label)} · ${esc(__(g.period))}</div></div></div></td>
			<td class="vx-muted">${esc(range)}</td>
			<td>${ui.goal_bar(g.actual, g.target_value, ui.status_bar_class(g.status))}</td>
			<td class="r tn">${g.expected}${g.concern_value ? `<div class="vx-small vx-muted">${__("concern {0}", [g.concern_value])}</div>` : ""}</td>
			<td>${ui.status_pill(g.status)}</td>
			<td class="r"><span class="vx-links">
				<button type="button" class="vx-link vo-edit" data-name="${esc(g.name)}">${__("Edit")}</button>
				<a class="vx-link" href="/app/vertex-goal/${encodeURIComponent(g.name)}">${__("Open")}</a>
			</span></td>
		</tr>`;
	}

	function render(data) {
		state.data = data;
		const count = data.groups.reduce((n, g) => n + g.goals.length, 0);
		$when.text(`${ui.date_in_words(data.date)} · ${count === 1 ? __("1 current goal") : __("{0} current goals", [count])}`);
		const groups = data.groups
			.map(
				(group) => `<section class="vx-row"><div class="vx-panel">
					<div class="vx-ph"><div><h3>${esc(group.team || __("Not in a team"))}</h3>
						<p>${group.goals.length === 1 ? __("1 goal") : __("{0} goals", [group.goals.length])}</p></div>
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
			const g = group.goals.find((x) => x.name === name);
			if (g) return g;
		}
		return {};
	}

	// Quick add and edit. The server applies every rule; the full form has the rest.
	function edit_goal(goal) {
		const d = vertex_outreach.ui.dialog(new frappe.ui.Dialog({
			title: goal.name ? __("Edit goal") : __("Add goal"),
			fields: [
				{ fieldname: "scope", fieldtype: "Select", label: __("For"), options: ["Team", "Person"], default: goal.scope || "Team", reqd: 1 },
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
			freeze: !state.data,
			callback: (r) => r.message && render(r.message),
		});
	}
	wrapper.vo_goals_reload = () => state.data && load();
	load();
};

frappe.pages["vertex-goals"].on_page_show = function (wrapper) {
	if (wrapper.vo_goals_reload) wrapper.vo_goals_reload();
};
