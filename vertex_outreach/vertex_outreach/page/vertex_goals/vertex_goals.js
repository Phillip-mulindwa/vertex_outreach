// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Goals: every current goal grouped by team (person goals under their team), with progress for the
// period around the chosen date. Numbers and statuses come from vertex_outreach.operations.goals.

const GOALS_API = "vertex_outreach.operations.goals";

frappe.pages["vertex-goals"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Goals"), single_column: true });
	const esc = frappe.utils.escape_html;
	const state = { date: frappe.datetime.get_today(), period: "", data: null };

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
			{ value: "", label: __("All periods") },
			{ value: "Day", label: __("Daily") },
			{ value: "Week", label: __("Weekly") },
			{ value: "Month", label: __("Monthly") },
		],
		change() {
			state.period = this.get_value() || "";
			load();
		},
	});
	page.set_primary_action(__("Add goal"), () => edit_goal({}), "add");
	page.add_inner_button(__("Copy last period's goals"), () => vertex_outreach.copy_last_period_goals(load));
	page.add_inner_button(__("All goals"), () => frappe.set_route("List", "Vertex Goal"));

	const $body = $(`<div class="vo-goals"></div>`).appendTo(page.body);
	$(`<style>${vertex_outreach.goal_styles}
		.vo-goals .vo-team { margin-bottom: var(--margin-lg); padding: var(--padding-md); }
		.vo-goals table td { vertical-align: middle; }
		.vo-goals .vo-goal-team td:first-child { font-weight: 600; }
	</style>`).appendTo($body);
	const $list = $(`<div></div>`).appendTo($body);

	function goal_row(g) {
		const period = g.from_date === g.to_date
			? frappe.datetime.str_to_user(g.from_date)
			: `${frappe.datetime.str_to_user(g.from_date)} – ${frappe.datetime.str_to_user(g.to_date)}`;
		return `<tr class="${g.scope === "Team" ? "vo-goal-team" : ""}">
			<td>${esc(g.scope === "Team" ? __("Whole team") : g.who)}</td>
			<td>${esc(g.metric_label)}<div class="small text-muted">${__(g.period)} · ${period}</div></td>
			<td style="width: 28%">${vertex_outreach.goal_bar(g)}
				<div class="small text-muted">${__("{0} of {1} ({2}%), {3} expected by today", [g.actual, g.target_value, g.percent, g.expected])}
				${g.concern_value ? " · " + __("concern {0}", [g.concern_value]) : ""}</div></td>
			<td>${vertex_outreach.goal_pill(g.status)}</td>
			<td class="text-right">
				<button class="btn btn-xs btn-default vo-edit" data-name="${esc(g.name)}">${__("Edit")}</button>
				<a class="btn btn-xs btn-link" href="/app/vertex-goal/${encodeURIComponent(g.name)}">${__("Open")}</a>
			</td>
		</tr>`;
	}

	function render(data) {
		state.data = data;
		const groups = data.groups
			.map((group) => {
				const rows = group.goals.map(goal_row).join("");
				return `<div class="frappe-card vo-team">
					<div class="flex justify-between align-center" style="margin-bottom: var(--margin-sm)">
						<h5 style="margin:0">${esc(group.team || __("Not in a team"))}</h5>
						${group.team ? `<button class="btn btn-xs btn-default vo-add" data-team="${esc(group.team)}">${__("Add goal")}</button>` : ""}
					</div>
					${rows
						? `<table class="table table-sm" style="margin:0"><tbody>${rows}</tbody></table>`
						: `<div class="text-muted small">${__("No goals for this period.")}</div>`}
				</div>`;
			})
			.join("");
		$list.html(groups || `<div class="text-muted">${__("No teams yet.")}</div>`);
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
		const d = new frappe.ui.Dialog({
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
		});
		d.show();
	}

	$body.on("click", ".vo-edit", (e) => edit_goal(find(e.currentTarget.dataset.name)));
	$body.on("click", ".vo-add", (e) => edit_goal({ scope: "Team", team: e.currentTarget.dataset.team }));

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
