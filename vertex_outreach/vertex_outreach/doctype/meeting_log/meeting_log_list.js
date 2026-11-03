// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Columns in this order; the first (Date) opens the meeting
const MEETING_COLUMNS = [
	"meeting_date",
	"time_slot",
	"company",
	"country",
	"email",
	"number",
	"contacted_by",
	"status",
	"follow_up",
	"outcome",
];
const MEETING_COLOURS = {
	status: { Done: "green", "No-show": "red", Rescheduled: "orange", Cancelled: "gray" },
	follow_up: { Pending: "orange", Sent: "blue", Replied: "green", "Not needed": "gray" },
	outcome: { Interested: "blue", Signed: "green" },
};
const FOLLOW_UP_ACTIONS = {
	Pending: __("Mark follow-up sent"),
	Sent: __("Mark replied"),
};

function meeting_pill(fieldname) {
	return (value) => {
		if (!value) {
			return "";
		}
		const colour = MEETING_COLOURS[fieldname][value] || "gray";
		return `<span class="indicator-pill ${colour} ellipsis">${frappe.utils.escape_html(
			__(value)
		)}</span>`;
	};
}

frappe.listview_settings["Meeting Log"] = {
	add_fields: MEETING_COLUMNS,
	hide_name_column: true,
	formatters: {
		status: meeting_pill("status"),
		follow_up: meeting_pill("follow_up"),
		outcome: meeting_pill("outcome"),
	},
	button: {
		show: (doc) => Boolean(FOLLOW_UP_ACTIONS[doc.follow_up]),
		get_label: (doc) => FOLLOW_UP_ACTIONS[doc.follow_up],
		get_description: (doc) => FOLLOW_UP_ACTIONS[doc.follow_up],
		action(doc) {
			frappe
				.xcall("vertex_outreach.meetings.advance_follow_up", { name: doc.name }, "POST")
				.then(() => cur_list.refresh());
		},
	},
	onload(listview) {
		// the time slots, for editing in the report view
		vertex_outreach.meeting_options();
		show_meeting_columns(listview);
		sort_by_time_too(listview);

		// "+ Log Meeting" opens the dialog, in place of the standard new form
		listview.set_primary_action = function () {
			if (this.can_create && !frappe.boot.read_only) {
				this.page.set_primary_action(
					__("Log Meeting"),
					() => vertex_outreach.log_meeting(),
					"add"
				);
			} else {
				this.page.clear_primary_action();
			}
		};
		listview.settings.primary_action = () => vertex_outreach.log_meeting();
		listview.set_primary_action();

		const filter = (filters) =>
			listview.filter_area.clear(false).then(() => listview.filter_area.set(filters));
		listview.page.add_inner_button(__("Today"), () =>
			filter([["Meeting Log", "meeting_date", "=", frappe.datetime.get_today()]])
		);
		listview.page.add_inner_button(__("Follow-up pending"), () =>
			filter([["Meeting Log", "follow_up", "=", "Pending"]])
		);
		listview.page.add_inner_button(__("All"), () => listview.filter_area.clear());

		if (frappe.user.has_role(vertex_outreach.MANAGER_ROLES)) {
			listview.page.add_inner_button(__("Import"), () => import_dialog(listview));
		}
	},
};

// Frappe's list puts the title field first and keeps 4 to 10 columns by screen width: show the ten
// meeting columns, in order, with the date as the link to the meeting
function show_meeting_columns(listview) {
	listview.setup_columns = function () {
		const get_df = (fieldname) => frappe.meta.get_docfield("Meeting Log", fieldname);
		const [first, ...rest] = MEETING_COLUMNS.map(get_df);
		this.columns = [
			{ type: "Subject", df: first },
			{ type: "Tag" },
			...rest.map((df) => ({ type: "Field", df })),
		];
	};
	listview.setup_columns();
	listview.render_header(true);
}

// Newest first by date, then by time within a day
function sort_by_time_too(listview) {
	const sort_selector = listview.sort_selector;
	const get_sql_string = sort_selector.get_sql_string.bind(sort_selector);
	sort_selector.get_sql_string = function () {
		const order = get_sql_string();
		return this.sort_by === "meeting_date"
			? `${order}, \`tabMeeting Log\`.\`time_slot\` ${this.sort_order}`
			: order;
	};
}

function import_dialog(listview) {
	const dialog = new frappe.ui.Dialog({
		title: __("Import the meeting spreadsheet"),
		fields: [
			{
				fieldtype: "HTML",
				options: `<p class="text-muted">${__(
					"An XLSX or CSV with the columns Date, Time, Country, Company Name, Email, Contact Details, Status, Follow Up, Answered and a second Status (the outcome). Other columns are ignored."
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
