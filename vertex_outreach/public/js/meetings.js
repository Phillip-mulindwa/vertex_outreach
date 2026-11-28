// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The Log Meeting dialog, the main way meetings are entered, and Meeting Log helpers shared by its
// form, list and report view, the Log Meeting page and the lead form.

frappe.provide("vertex_outreach");
frappe.provide("frappe.ui.form");

vertex_outreach.MEETING_ROLES = ["Meeting Logger", "Outreach Manager", "System Manager", "Daily Reporter", "Team Lead"];
const MEETING_LOG = "Meeting Log";
// Picked with one click in the dialog, rather than from a dropdown
const CHOICE_FIELDS = ["status", "follow_up", "outcome"];
const SEARCH_FIELDS = ["email", "number"];

// The time slots and the current one, from Outreach Settings and London's clock. Also written into
// the Meeting Log meta, so editing in the report view offers the slots too.
vertex_outreach.meeting_options = function () {
	return frappe.model
		.with_doctype(MEETING_LOG)
		.then(() => frappe.xcall("vertex_outreach.meetings.get_options"))
		.then((options) => {
			const df = frappe.meta.get_docfield(MEETING_LOG, "time_slot");
			if (df) {
				df.options = ["", ...options.time_slots].join("\n");
			}
			return options;
		});
};

// The dialog's fields: the form's ten in its order and rows, a Search button right after Email and
// Number, the search result line above Company, and Status, Follow-up and Outcome as button groups.
// `get_df(fieldname)` gives a Meeting Log docfield.
vertex_outreach.meeting_dialog_fields = function (get_df, options, values) {
	const field = (fieldname, extra) => {
		const df = get_df(fieldname);
		return {
			fieldname,
			fieldtype: df.fieldtype,
			label: __(df.label),
			options: df.options,
			reqd: df.reqd,
			default: values[fieldname] ?? df.default,
			...extra,
		};
	};
	const row = (name) => ({
		fieldname: `row_${name}`,
		fieldtype: "Section Break",
		hide_border: 1,
	});
	const column = (name) => ({ fieldname: `column_break_${name}`, fieldtype: "Column Break" });
	const search = (fieldname) => ({
		fieldname: `search_${fieldname}`,
		fieldtype: "Button",
		label: __("Search"),
		btn_size: "sm",
	});
	const html = (fieldname) => ({ fieldname, fieldtype: "HTML", options: "" });
	return [
		row("date"),
		field("meeting_date"),
		column("date"),
		field("time_slot", {
			options: ["", ...options.time_slots].join("\n"),
			default: values.time_slot || options.default_time_slot,
		}),
		row("contact"),
		field("email"),
		search("email"),
		column("contact"),
		field("number"),
		search("number"),
		row("lookup"),
		html("lookup"),
		row("company"),
		field("company"),
		column("company"),
		field("country"),
		row("contacted_by"),
		field("contacted_by", { default: values.contacted_by ?? frappe.session.user_fullname }),
		column("contacted_by"),
		row("result"),
		...CHOICE_FIELDS.map((fieldname) => html(fieldname)),
		row("error"),
		html("error"),
	];
};

// One button per option, one of them selected: a radio group for screen readers and the keyboard
vertex_outreach.choice_html = function (df, selected) {
	const escape = frappe.utils.escape_html;
	const buttons = df.options
		.split("\n")
		.filter(Boolean)
		.map((option) => {
			const on = option === selected;
			return `<button type="button" role="radio" aria-checked="${on}" tabindex="${
				on ? 0 : -1
			}"
				class="btn btn-sm ${on ? "btn-primary" : "btn-default"}" data-value="${escape(option)}"
				>${escape(__(option))}</button>`;
		})
		.join("");
	const label = escape(__(df.label));
	return `<div class="form-group">
		<div class="clearfix"><label class="control-label">${label}</label></div>
		<div class="btn-group vo-choice" style="flex-wrap: wrap" role="radiogroup" aria-label="${label}"
			data-fieldname="${df.fieldname}">${buttons}</div>
	</div>`;
};

// `values` prefills the dialog (a lead's email, number, company and country). Resolves with the
// dialog once it is shown.
vertex_outreach.log_meeting = function (values = {}, after_insert = null) {
	return vertex_outreach.meeting_options().then((options) => {
		const get_df = (fieldname) => frappe.meta.get_docfield(MEETING_LOG, fieldname);
		const choices = {};
		for (const fieldname of CHOICE_FIELDS) {
			choices[fieldname] = values[fieldname] || get_df(fieldname).default;
		}

		const dialog = new frappe.ui.Dialog({
			title: __("Log Meeting"),
			size: "large",
			fields: vertex_outreach.meeting_dialog_fields(get_df, options, values),
			no_submit_on_enter: true,
			primary_action_label: __("Save"),
			primary_action: () => save(),
		});

		const set_line = (fieldname, text, colour) => {
			dialog.fields_dict[fieldname].$wrapper.html(
				text
					? `<p class="${colour}" role="status">${frappe.utils.escape_html(text)}</p>`
					: ""
			);
		};

		const render_choice = (fieldname) => {
			dialog.fields_dict[fieldname].$wrapper.html(
				vertex_outreach.choice_html(get_df(fieldname), choices[fieldname])
			);
		};
		CHOICE_FIELDS.forEach(render_choice);
		dialog.$wrapper.on("click", ".vo-choice button", function () {
			const fieldname = $(this).closest(".vo-choice").data("fieldname");
			choices[fieldname] = $(this).data("value");
			render_choice(fieldname);
			dialog.fields_dict[fieldname].$wrapper.find("[aria-checked=true]").trigger("focus");
		});
		// arrow keys move the selection, as in any radio group
		dialog.$wrapper.on("keydown", ".vo-choice button", function (e) {
			const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
			if (!step) {
				return;
			}
			e.preventDefault();
			const buttons = $(this).parent().children().toArray();
			const next = buttons[(buttons.indexOf(this) + step + buttons.length) % buttons.length];
			$(next).trigger("click");
		});

		const search = (fieldname) => {
			const value = dialog.get_value(fieldname);
			if (!value) {
				dialog.fields_dict[fieldname].$input.trigger("focus");
				return;
			}
			frappe
				.xcall("vertex_outreach.meetings.search", {
					[fieldname]: value,
					country: dialog.get_value("country"),
				})
				.then((r) => {
					if (r.error) {
						set_line("lookup", r.error, "text-danger");
						return;
					}
					const updates = {};
					if (r.cleaned[fieldname] && r.cleaned[fieldname] !== value) {
						updates[fieldname] = r.cleaned[fieldname];
					}
					// keep what was typed; fill only what is still empty
					for (const [field, found] of Object.entries(r.values || {})) {
						if (found && !dialog.get_value(field)) {
							updates[field] = found;
						}
					}
					dialog.set_values(updates);
					set_line("lookup", r.message, r.found ? "text-success" : "text-muted");
				});
		};
		for (const fieldname of SEARCH_FIELDS) {
			const control = dialog.fields_dict[fieldname];
			const button = dialog.fields_dict[`search_${fieldname}`];
			button.df.click = () => search(fieldname);
			// the button sits beside its input
			control.$wrapper
				.find(".control-input")
				.addClass("vo-searchable")
				.append(button.$input);
			button.$wrapper.addClass("hidden");
			control.$input.on("keydown", (e) => {
				if (e.key === "Enter") {
					e.preventDefault();
					search(fieldname);
				}
			});
		}

		const save = () => {
			set_line("error", "");
			const doc = { ...dialog.get_values(true), ...choices };
			dialog.disable_primary_action();
			frappe
				.xcall("vertex_outreach.meetings.log_meeting", { values: doc }, "POST")
				.then((r) => {
					if (r.error) {
						set_line("error", r.error, "text-danger");
						return;
					}
					dialog.hide();
					frappe.show_alert({
						message: __("Meeting logged: {0}", [doc.company || r.name]),
						indicator: "green",
					});
					if (window.cur_list && cur_list.doctype === MEETING_LOG) {
						cur_list.refresh();
					}
					if (after_insert) {
						after_insert({ doctype: MEETING_LOG, name: r.name });
					}
				})
				.finally(() => dialog.enable_primary_action());
		};

		dialog.$wrapper.find(".vo-searchable").css({ display: "flex", gap: "var(--margin-sm)" });
		dialog.show();
		return dialog;
	});
};

// frappe.new_doc("Meeting Log") (Ctrl+B, "New Meeting Log" in the awesome bar) opens the dialog
// instead of a form
frappe.ui.form.MeetingLogQuickEntryForm = class MeetingLogQuickEntryForm {
	constructor(doctype, after_insert) {
		this.after_insert = after_insert;
	}
	setup() {
		const values = frappe.route_options || {};
		frappe.route_options = null;
		return vertex_outreach.log_meeting(values, this.after_insert).then(() => this);
	}
};
