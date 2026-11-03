// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

const MEETING_VIEWS = [
	["today", __("Today")],
	["needs_follow_up", __("Needs follow-up")],
	["awaiting_answer", __("Awaiting answer")],
	["this_week", __("This week")],
];

frappe.listview_settings["Meeting Log"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colours = {
			Done: "green",
			"No-show": "red",
			Rescheduled: "orange",
			Cancelled: "gray",
		};
		return [__(doc.status), colours[doc.status] || "gray", `status,=,${doc.status}`];
	},
	onload(listview) {
		vertex_outreach.meeting_options();

		// the filters are defined on the server, with the workspace and number cards
		frappe.xcall("vertex_outreach.meetings.list_filters").then((views) => {
			for (const [key, label] of MEETING_VIEWS) {
				listview.page.add_inner_button(
					label,
					() => {
						const filters = Object.entries(views[key]).map(([field, value]) =>
							Array.isArray(value)
								? ["Meeting Log", field, value[0], value[1]]
								: ["Meeting Log", field, "=", value]
						);
						listview.filter_area
							.clear(false)
							.then(() => listview.filter_area.set(filters));
					},
					__("Views")
				);
			}
		});

		if (frappe.user.has_role(vertex_outreach.MANAGER_ROLES)) {
			listview.page.add_inner_button(__("Import"), () => import_dialog(listview));
		}
	},
};

function import_dialog(listview) {
	const dialog = new frappe.ui.Dialog({
		title: __("Import the meeting spreadsheet"),
		fields: [
			{
				fieldtype: "HTML",
				options: `<p class="text-muted">${__(
					"An XLSX or CSV with the columns Date, Time, Country, Company Name, Email, Contact Person, Contacted via, Contact Details, Note, Status, Follow Up, Answered, Status, From email."
				)}</p>`,
			},
			{
				fieldname: "file",
				fieldtype: "Attach",
				label: __("File"),
				reqd: 1,
				options: { restrictions: { allowed_file_types: [".xlsx", ".csv"] } },
			},
		],
		primary_action_label: __("Import"),
		primary_action({ file }) {
			dialog.disable_primary_action();
			frappe
				.xcall("vertex_outreach.meetings.import_meeting_log", { file_url: file }, "POST", {
					freeze: true,
					freeze_message: __("Importing..."),
				})
				.then((r) => {
					dialog.hide();
					listview.refresh();
					show_import_result(r);
				})
				.finally(() => dialog.enable_primary_action());
		},
	});
	dialog.show();
}

function show_import_result(r) {
	let message = __(
		"{0} created with a new lead, {1} matched to an existing lead, {2} skipped, {3} problems.",
		[r.created, r.matched, r.skipped, r.problem]
	);
	if (r.problems.length) {
		message += "<ul>";
		for (const p of r.problems.slice(0, 20)) {
			message += `<li>${__("Row {0}", [p.row])}: ${frappe.utils.escape_html(p.error)}</li>`;
		}
		message += "</ul>";
		message += `<a href="${encodeURI(r.problems_file)}" target="_blank">${__(
			"Download the problem rows (CSV)"
		)}</a>`;
	}
	frappe.msgprint({
		title: __("Import finished"),
		message,
		indicator: r.problem ? "orange" : "green",
	});
}
