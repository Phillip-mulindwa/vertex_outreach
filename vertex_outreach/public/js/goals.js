// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Shared by the Goals page, My Work, the Vertex Goal form and list, and the Operations Dashboard.
frappe.provide("vertex_outreach");

vertex_outreach.GOAL_METRICS = {
	meetings_held: __("Meetings held"),
	new: __("New meetings"),
	second: __("Second meetings"),
	follow_up: __("Follow-up meetings"),
	slas_signed: __("SLAs signed"),
	portal_given: __("Portal given"),
	reports_submitted: __("Reports submitted"),
	whatsapp_groups_created: __("WhatsApp groups created"),
	follow_up_emails_sent: __("Follow-up emails sent"),
	whatsapp_cleared: __("Days with WhatsApp chats cleared"),
};

vertex_outreach.goal_metric_options = function () {
	return Object.entries(vertex_outreach.GOAL_METRICS).map(([value, label]) => ({ value, label }));
};

vertex_outreach.GOAL_STATUS_COLOURS = {
	Met: "green",
	"On pace": "blue",
	"Slightly behind": "yellow",
	Behind: "orange",
	"Below concern": "red",
};

vertex_outreach.goal_pill = function (status) {
	if (!status) return "";
	const colour = vertex_outreach.GOAL_STATUS_COLOURS[status] || "gray";
	return `<span class="indicator-pill ${colour} no-indicator-dot">${frappe.utils.escape_html(__(status))}</span>`;
};

// A progress bar with the expected-by-today mark.
vertex_outreach.goal_bar = function (g) {
	const colour = vertex_outreach.GOAL_STATUS_COLOURS[g.status] || "gray";
	const pct = Math.min(100, g.percent || 0);
	const mark = g.target_value ? Math.min(100, (100 * g.expected) / g.target_value) : 0;
	return `<div class="vo-goal-bar" title="${__("{0} of {1}, {2} expected by today", [g.actual, g.target_value, g.expected])}">
		<div class="vo-goal-fill" style="width:${pct}%; background: var(--${colour}-500)"></div>
		<div class="vo-goal-mark" style="left:${mark}%"></div>
	</div>`;
};

vertex_outreach.goal_styles = `
	.vo-goal-bar { position: relative; height: 8px; border-radius: 4px; background: var(--gray-200); min-width: 120px; }
	.vo-goal-fill { height: 100%; border-radius: 4px; }
	.vo-goal-mark { position: absolute; top: -3px; width: 2px; height: 14px; background: var(--text-color); opacity: .55; }
`;

vertex_outreach.copy_last_period_goals = function (done) {
	const d = new frappe.ui.Dialog({
		title: __("Copy last period's goals"),
		fields: [
			{
				fieldname: "help",
				fieldtype: "HTML",
				options: `<p class="vx-small vx-muted">${__(
					"Goals that ran last period and have ended are copied into this period. Ongoing goals carry on by themselves."
				)}</p>`,
			},
			{
				fieldname: "period",
				fieldtype: "Select",
				label: __("Which goals"),
				options: [
					{ value: "", label: __("Daily, weekly and monthly") },
					{ value: "Day", label: __("Daily (from yesterday)") },
					{ value: "Week", label: __("Weekly (from last week)") },
					{ value: "Month", label: __("Monthly (from last month)") },
				],
			},
		],
		primary_action_label: __("Copy"),
		primary_action(values) {
			frappe
				.call({
					method: "vertex_outreach.operations.goals.copy_last_period",
					args: { period: values.period || "" },
				})
				.then((r) => {
					d.hide();
					const { created, skipped } = r.message;
					let msg = created.length
						? __("Copied {0} goals.", [created.length])
						: __("Nothing to copy: every goal from last period is already running.");
					if (skipped) msg += " " + __("{0} you can't set were left out.", [skipped]);
					frappe.show_alert({ message: msg, indicator: created.length ? "green" : "blue" });
					done && done();
				});
		},
	});
	vertex_outreach.ui.dialog(d);
	d.show();
};
