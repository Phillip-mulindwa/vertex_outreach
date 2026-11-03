// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The Meeting Sheet page: the Meeting Log entered like the bosses' spreadsheet, one row per time
// slot. Every cell is always an input, so Tab / Shift+Tab move across cells as in a spreadsheet.
// A row is saved through vertex_outreach.meeting_sheet.save_rows when focus leaves it.
//
// The rendering functions build HTML strings and touch no DOM, so tests/js/meeting_sheet.test.js
// can run them in Node.

frappe.provide("vertex_outreach.meeting_sheet");

(function () {
	const ms = vertex_outreach.meeting_sheet;
	const METHOD = "vertex_outreach.meeting_sheet.";

	// The spreadsheet's columns, in its order (meeting_sheet.SHEET_COLUMNS on the server)
	ms.DAY_COLUMNS = [
		{ fieldname: "time_slot", label: __("Time"), type: "slot" },
		{ fieldname: "country", label: __("Country"), type: "country", width: 140 },
		{ fieldname: "company_name", label: __("Company Name"), type: "text", width: 190 },
		{ fieldname: "email", label: __("Email"), type: "text", width: 210 },
		{ fieldname: "contact_person", label: __("Contact Person"), type: "text", width: 150 },
		{ fieldname: "contacted_via", label: __("Contacted via"), type: "select", width: 120 },
		{ fieldname: "contact_details", label: __("Contact Details"), type: "text", width: 160 },
		{ fieldname: "note", label: __("Note"), type: "text", width: 230 },
		{ fieldname: "status", label: __("Status"), type: "select", width: 115 },
		{ fieldname: "follow_up_date", label: __("Follow Up"), type: "date", width: 135 },
		{ fieldname: "follow_up_sent", label: __("Follow-up sent"), type: "check", width: 70 },
		{ fieldname: "answered", label: __("Answered"), type: "select", width: 95 },
		{ fieldname: "outcome", label: __("Status 2"), type: "select", width: 125 },
		{ fieldname: "from_email", label: __("From email"), type: "select", width: 110 },
	];

	// Follow-ups due and Awaiting answer: what the meeting was, then what to do about it
	ms.FOLLOW_UP_COLUMNS = [
		{ fieldname: "meeting_date", label: __("Date"), type: "date", read_only: 1 },
		{ fieldname: "time_slot", label: __("Time"), type: "text", read_only: 1 },
		{ fieldname: "company_name", label: __("Company Name"), type: "text", read_only: 1 },
		{ fieldname: "contact_person", label: __("Contact Person"), type: "text", read_only: 1 },
		{ fieldname: "email", label: __("Email"), type: "text", read_only: 1 },
		{ fieldname: "contact_details", label: __("Contact Details"), type: "text", read_only: 1 },
		{ fieldname: "follow_up_date", label: __("Follow Up"), type: "date", read_only: 1 },
		{ fieldname: "follow_up_sent", label: __("Follow-up sent"), type: "check", width: 70 },
		{ fieldname: "answered", label: __("Answered"), type: "select", width: 95 },
		{ fieldname: "note", label: __("Note"), type: "text", width: 260 },
		{ fieldname: "outcome", label: __("Status 2"), type: "select", width: 125 },
	];

	ms.TABS = [
		["day", __("Day")],
		["follow_ups_due", __("Follow-ups due")],
		["awaiting_answer", __("Awaiting answer")],
	];
	ms.MAX_PASTE_ROWS = 50;
	// The DocType's defaults, shown as soon as something is typed into an empty row
	ms.DEFAULTS = { status: "Done", answered: "Pending" };
	ms.LOOKUP_FIELDS = ["email", "contact_details"];
	// filled in from the lead, never over what was typed
	ms.FILL_FIELDS = ["country", "company_name", "contact_person", "contact_details"];
	ms.PASTE_DATE_FORMATS = [
		"YYYY-MM-DD",
		"D-MMM-YY",
		"D-MMM-YYYY",
		"D/M/YYYY",
		"D/M/YY",
		"D.M.YYYY",
	];
	const YES = ["1", "yes", "y", "true", "x", "sent", "✓", "✔"];

	// fieldname -> column, for normalizing what the server sends back on either tab
	const COLUMN_BY_FIELD = Object.fromEntries(
		[...ms.FOLLOW_UP_COLUMNS, ...ms.DAY_COLUMNS].map((c) => [c.fieldname, c])
	);

	const esc = (value) => frappe.utils.escape_html(value == null ? "" : String(value));

	// One form for every value, so a cell compares equal to what the server sent back
	ms.normalize = function (column, value) {
		if (column.type === "check") {
			return value && value !== "0" ? 1 : 0;
		}
		return value == null ? "" : String(value);
	};

	let next_key = 0;
	ms.make_row = function (columns, data, slot) {
		data = data || {};
		const values = {};
		for (const column of columns) {
			if (column.type !== "slot") {
				values[column.fieldname] = ms.normalize(column, data[column.fieldname]);
			}
		}
		return {
			key: data.name || `new-${++next_key}`,
			name: data.name || null,
			slot: slot || data.time_slot || "",
			// a new row keeps the day it was made on, whatever the sheet shows when it saves
			meeting_date: data.meeting_date || null,
			values,
			saved: { ...values },
			lead: data.lead || null,
			lead_status: data.lead_status || null,
			state: "",
			error: "",
		};
	};

	// One row per meeting, and one empty row for each slot without a meeting
	ms.day_rows = function (day) {
		const rows = [];
		for (const slot of day.slots) {
			const meetings = slot.meetings.length ? slot.meetings : [null];
			meetings.forEach((meeting, i) => {
				const row = ms.make_row(ms.DAY_COLUMNS, meeting, slot.time_slot);
				row.meeting_date = row.meeting_date || day.date;
				row.first_in_slot = i === 0;
				rows.push(row);
			});
		}
		return rows;
	};

	ms.is_empty = function (row) {
		return (
			!row.name &&
			Object.entries(row.values).every(([field, v]) => !v || v === ms.DEFAULTS[field])
		);
	};

	// Fill the defaults into a row that was empty before an edit
	ms.apply_defaults = function (row) {
		for (const [field, value] of Object.entries(ms.DEFAULTS)) {
			if (field in row.values && !row.values[field]) row.values[field] = value;
		}
	};

	ms.is_dirty = function (row) {
		return Object.keys(row.values).some((f) => row.values[f] !== row.saved[f]);
	};

	ms.row_class = function (row, today) {
		const v = row.values;
		if (row.state === "error") return "ms-error";
		if (ms.is_empty(row)) return "";
		if (["No-show", "Cancelled"].includes(v.status)) return "ms-muted";
		if (v.follow_up_sent && v.answered === "Pending") return "ms-awaiting";
		const done = v.status === "Done";
		if (done && !v.follow_up_sent && v.follow_up_date && v.follow_up_date < today) {
			return "ms-overdue";
		}
		return done ? "ms-done" : "";
	};

	ms.select_options = function (options, value) {
		const list = ["", ...(options || [])];
		// a value from a paste or an option since removed from the settings still shows
		if (value && !list.includes(value)) list.push(value);
		return list
			.map(
				(o) =>
					`<option value="${esc(o)}"${o === value ? " selected" : ""}>${esc(
						__(o)
					)}</option>`
			)
			.join("");
	};

	ms.state_html = function (row) {
		if (row.state === "saving") return `<span class="ms-state text-muted">…</span>`;
		if (row.state === "saved")
			return `<span class="ms-state ms-saved" title="${esc(__("Saved"))}">✓</span>`;
		if (row.state === "error")
			return `<span class="ms-state ms-failed" title="${esc(row.error)}">!</span>`;
		return `<span class="ms-state"></span>`;
	};

	ms.lead_html = function (row, ctx) {
		if (!row.lead) return "";
		const label = esc(__(row.lead_status || row.lead));
		if (ctx.can_open_leads) {
			return `<a class="ms-lead" href="/app/outreach-contact/${encodeURIComponent(
				row.lead
			)}" target="_blank" title="${esc(row.lead)}">${label}</a>`;
		}
		return `<span class="ms-lead">${label}</span>`;
	};

	ms.cell_html = function (column, row, ctx) {
		const field = column.fieldname;
		const value = row.values[field];
		if (column.type === "slot") {
			const add = row.first_in_slot
				? `<button class="btn btn-xs btn-default ms-add" data-slot="${esc(
						row.slot
				  )}" title="${esc(__("Another meeting in this slot"))}" tabindex="-1">+</button>`
				: "";
			return `<td class="ms-slot"><span class="${
				row.first_in_slot ? "" : "text-muted"
			}">${esc(row.slot)}</span>${add}${ms.state_html(row)}</td>`;
		}
		if (column.read_only) {
			const shown =
				column.type === "date" && value ? frappe.datetime.str_to_user(value) : value;
			return `<td class="ms-ro">${esc(shown)}</td>`;
		}
		const attrs = `class="ms-cell" data-field="${field}" aria-label="${esc(column.label)}"`;
		let input;
		if (column.type === "select") {
			input = `<select ${attrs}>${ms.select_options(ctx.options[field], value)}</select>`;
		} else if (column.type === "check") {
			input = `<input type="checkbox" ${attrs}${value ? " checked" : ""}>`;
		} else if (column.type === "date") {
			input = `<input type="date" ${attrs} value="${esc(value)}">`;
		} else {
			const list = column.type === "country" ? ` list="ms-countries"` : "";
			input = `<input type="text" ${attrs}${list} value="${esc(value)}" autocomplete="off">`;
		}
		const extra = field === "company_name" ? ms.lead_html(row, ctx) : "";
		return `<td>${input}${extra}</td>`;
	};

	ms.row_html = function (columns, row, ctx) {
		const title = row.state === "error" ? ` title="${esc(row.error)}"` : "";
		return `<tr data-key="${esc(row.key)}" class="${ms.row_class(
			row,
			ctx.today
		)}"${title}>${columns.map((column) => ms.cell_html(column, row, ctx)).join("")}</tr>`;
	};

	ms.table_html = function (columns, rows, ctx) {
		const head = columns
			.map(
				(c) =>
					`<th${c.width ? ` style="min-width: ${c.width}px"` : ""}>${esc(c.label)}</th>`
			)
			.join("");
		const body = rows.length
			? rows.map((row) => ms.row_html(columns, row, ctx)).join("")
			: `<tr><td colspan="${columns.length}" class="text-muted ms-ro">${esc(
					__("Nothing here.")
			  )}</td></tr>`;
		return `<table class="ms-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
	};

	// Excel's clipboard: tab-separated, a cell with a tab, newline or quote is "quoted"
	ms.parse_tsv = function (text) {
		const rows = [];
		let row = [];
		let cell = "";
		let quoted = false;
		text = text.replace(/\r\n?/g, "\n");
		for (let i = 0; i < text.length; i++) {
			const c = text[i];
			if (quoted) {
				if (c === '"' && text[i + 1] === '"') {
					cell += '"';
					i++;
				} else if (c === '"') {
					quoted = false;
				} else {
					cell += c;
				}
			} else if (c === '"' && cell === "") {
				quoted = true;
			} else if (c === "\t") {
				row.push(cell);
				cell = "";
			} else if (c === "\n") {
				row.push(cell);
				rows.push(row);
				row = [];
				cell = "";
			} else {
				cell += c;
			}
		}
		if (cell !== "" || row.length) {
			row.push(cell);
			rows.push(row);
		}
		return rows;
	};

	// A pasted cell as the column's value; null when it can't be one (a date that isn't)
	ms.paste_value = function (column, text, options) {
		text = text.trim();
		if (column.type === "check") return YES.includes(text.toLowerCase()) ? 1 : 0;
		if (column.type === "select") {
			const match = (options || []).find((o) => o.toLowerCase() === text.toLowerCase());
			// kept as typed when it isn't an option, so saving says why
			return match || text;
		}
		if (column.type === "date") {
			if (!text) return "";
			const date = moment(text, ms.PASTE_DATE_FORMATS, true);
			return date.isValid() ? date.format("YYYY-MM-DD") : null;
		}
		return text;
	};

	ms.STYLE = `
		.ms-toolbar { display: flex; flex-wrap: wrap; gap: var(--margin-sm); align-items: center; margin-bottom: var(--margin-sm); }
		.ms-toolbar .ms-date { width: 160px; }
		.ms-toolbar .ms-date .form-group { margin: 0; }
		.ms-legend { display: flex; flex-wrap: wrap; gap: var(--margin-sm); font-size: var(--text-xs); color: var(--text-muted); margin-bottom: var(--margin-sm); }
		.ms-legend span { padding: 0 6px; border-radius: var(--border-radius-sm); border: 1px solid var(--border-color); }
		.ms-wrap { overflow: auto; max-height: calc(100vh - 250px); border: 1px solid var(--border-color); border-radius: var(--border-radius-md); }
		.ms-table { border-collapse: separate; border-spacing: 0; width: 100%; font-size: var(--text-sm); }
		.ms-table th { position: sticky; top: 0; z-index: 2; background: var(--subtle-fg); color: var(--text-color); font-weight: 600; white-space: nowrap; padding: 6px 8px; border-bottom: 1px solid var(--border-color); border-right: 1px solid var(--border-color); text-align: left; }
		.ms-table td { padding: 0; border-bottom: 1px solid var(--border-color); border-right: 1px solid var(--border-color); vertical-align: middle; background: var(--fg-color); }
		.ms-table td.ms-slot, .ms-table td.ms-ro { padding: 4px 8px; white-space: nowrap; }
		.ms-table .ms-cell { display: block; width: 100%; min-height: 32px; border: 0; padding: 4px 8px; background: transparent; color: var(--text-color); font-size: var(--text-sm); }
		.ms-table input[type="checkbox"].ms-cell { width: 16px; min-height: 16px; margin: 8px auto; }
		.ms-table .ms-cell:focus { outline: 2px solid var(--primary); outline-offset: -2px; background: var(--fg-color); }
		.ms-table .ms-add { margin-left: 6px; padding: 0 6px; line-height: 1.3; }
		.ms-state { display: inline-block; min-width: 14px; margin-left: 6px; font-weight: 600; }
		.ms-saved { color: var(--green-600); }
		.ms-failed { color: var(--red-600); cursor: help; }
		.ms-lead { display: inline-block; margin: 0 8px 4px; padding: 0 6px; font-size: var(--text-xs); border-radius: var(--border-radius-full); background: var(--bg-blue); color: var(--text-color); }
		.ms-table tr.ms-done td, .ms-legend .ms-done { background: var(--bg-green); }
		.ms-table tr.ms-muted td, .ms-legend .ms-muted { background: var(--bg-gray); }
		.ms-table tr.ms-overdue td, .ms-legend .ms-overdue { background: var(--bg-orange); }
		.ms-table tr.ms-awaiting td, .ms-legend .ms-awaiting { background: var(--bg-blue); }
		.ms-table tr.ms-error td, .ms-legend .ms-error { background: var(--bg-red); }
	`;

	ms.MeetingSheet = class MeetingSheet {
		constructor(page) {
			this.page = page;
			this.tab = "day";
			this.rows = [];
			this.saving = Promise.resolve();
			frappe.dom.set_style(ms.STYLE, "meeting-sheet-style");
			this.make();
			frappe.xcall(METHOD + "get_setup").then((setup) => {
				this.setup = setup;
				this.ctx = {
					options: setup.options,
					today: setup.today,
					can_open_leads: frappe.user.has_role(["Outreach Manager", "System Manager"]),
				};
				this.$countries.html(
					setup.countries.map((c) => `<option value="${esc(c)}">`).join("")
				);
				this.set_date(setup.today);
			});
		}

		make() {
			const $body = $(this.page.body);
			this.$tabs = $(
				`<ul class="nav nav-tabs" style="margin-bottom: var(--margin-md);">${ms.TABS.map(
					([tab, label]) =>
						`<li class="nav-item"><a class="nav-link" href="#" data-tab="${tab}">${esc(
							label
						)}</a></li>`
				).join("")}</ul>`
			).appendTo($body);
			this.$tabs.on("click", ".nav-link", (e) => {
				e.preventDefault();
				this.show(e.currentTarget.dataset.tab);
			});

			this.$toolbar = $(`<div class="ms-toolbar">
				<div class="ms-date"></div>
				<button class="btn btn-default btn-sm" data-action="prev" title="${esc(
					__("Previous day")
				)}">◀</button>
				<button class="btn btn-default btn-sm" data-action="next" title="${esc(__("Next day"))}">▶</button>
				<button class="btn btn-default btn-sm" data-action="today">${esc(__("Today"))}</button>
				<button class="btn btn-default btn-sm" data-action="export">${esc(__("Export"))}</button>
			</div>`).appendTo($body);
			this.date_control = frappe.ui.form.make_control({
				parent: this.$toolbar.find(".ms-date"),
				df: {
					fieldtype: "Date",
					fieldname: "date",
					placeholder: __("Date"),
					change: () => this.date_changed(),
				},
				render_input: true,
			});
			this.$toolbar.on("click", "[data-action]", (e) =>
				this.toolbar_action(e.currentTarget.dataset.action)
			);

			$(`<div class="ms-legend">
				<span class="ms-done">${esc(__("Done"))}</span>
				<span class="ms-muted">${esc(__("No-show / Cancelled"))}</span>
				<span class="ms-overdue">${esc(__("Follow-up overdue"))}</span>
				<span class="ms-awaiting">${esc(__("Awaiting answer"))}</span>
				<span class="ms-error">${esc(__("Not saved"))}</span>
			</div>`).appendTo($body);
			this.$countries = $('<datalist id="ms-countries"></datalist>').appendTo($body);
			this.$grid = $('<div class="ms-wrap"></div>').appendTo($body);
			this.bind_grid();
			this.show_tab_header();
		}

		show(tab) {
			this.tab = tab;
			this.show_tab_header();
			this.flush().then(() => this.load());
		}

		show_tab_header() {
			this.$tabs
				.find(".nav-link")
				.each((_i, a) => $(a).toggleClass("active", a.dataset.tab === this.tab));
			this.$toolbar.toggle(this.tab === "day");
		}

		get columns() {
			return this.tab === "day" ? ms.DAY_COLUMNS : ms.FOLLOW_UP_COLUMNS;
		}

		date_changed() {
			const date = this.date_control.get_value();
			if (!date || date === this.date) return;
			this.date = date;
			this.flush().then(() => this.load());
		}

		toolbar_action(action) {
			if (action === "export") {
				return this.flush().then(() => {
					window.open(
						`/api/method/${METHOD}export_day?date=${encodeURIComponent(this.date)}`,
						"_blank"
					);
				});
			}
			this.set_date(
				action === "today"
					? this.ctx.today
					: frappe.datetime.add_days(this.date, action === "next" ? 1 : -1)
			);
		}

		set_date(date) {
			this.date_control.set_value(date).then(() => this.date_changed());
		}

		load() {
			if (!this.ctx || (this.tab === "day" && !this.date)) return;
			const { tab, date } = this;
			const request =
				this.tab === "day"
					? frappe
							.xcall(METHOD + "load_day", { date: this.date })
							.then((day) => ms.day_rows(day))
					: frappe
							.xcall(METHOD + "load_follow_ups", { view: this.tab })
							.then((rows) => rows.map((r) => ms.make_row(ms.FOLLOW_UP_COLUMNS, r)));
			request.then((rows) => {
				if (tab !== this.tab || date !== this.date) return; // another day or tab since
				this.rows = rows;
				this.$grid.html(ms.table_html(this.columns, rows, this.ctx));
			});
		}

		row_of(el) {
			const key = $(el).closest("tr").attr("data-key");
			return this.rows.find((r) => r.key === key);
		}

		$row(row) {
			return this.$grid.find(`tr[data-key="${CSS.escape(row.key)}"]`);
		}

		bind_grid() {
			const $grid = this.$grid;
			$grid.on("input change", ".ms-cell", (e) => {
				const row = this.row_of(e.target);
				const column = this.columns.find((c) => c.fieldname === e.target.dataset.field);
				const value =
					column.type === "check" ? (e.target.checked ? 1 : 0) : e.target.value;
				const was_empty = ms.is_empty(row);
				row.values[column.fieldname] = ms.normalize(column, value);
				if (was_empty && !ms.is_empty(row)) ms.apply_defaults(row);
				this.update_row(row);
				if (e.type === "change" && ms.LOOKUP_FIELDS.includes(column.fieldname)) {
					this.lookup(row);
				}
			});
			$grid.on("focusin", ".ms-cell", (e) => {
				this.editing = {
					el: e.target,
					value: e.target.type === "checkbox" ? e.target.checked : e.target.value,
				};
			});
			$grid.on("keydown", ".ms-cell", (e) => this.keydown(e));
			$grid.on("focusout", "tr", (e) => {
				const row = this.row_of(e.currentTarget);
				// the row is left once focus settles outside it
				setTimeout(() => {
					if (row && !this.$row(row)[0]?.contains(document.activeElement)) {
						this.save([row]);
					}
				}, 0);
			});
			$grid.on("click", ".ms-add", (e) => this.add_row(e.currentTarget.dataset.slot));
			$grid.on("paste", ".ms-cell", (e) => this.paste(e));
		}

		keydown(e) {
			if (e.key === "Escape" && this.editing && this.editing.el === e.target) {
				// put back what the cell held when it was entered
				e.preventDefault();
				if (e.target.type === "checkbox") {
					e.target.checked = this.editing.value;
				} else {
					e.target.value = this.editing.value;
				}
				$(e.target).trigger("input");
				return;
			}
			if (e.key === "Enter" && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
				e.preventDefault();
				const $next = $(e.target).closest("tr").next("tr");
				$next.find(`.ms-cell[data-field="${e.target.dataset.field}"]`).trigger("focus");
			}
		}

		// Inputs, colour, saved mark and lead badge of a row, without re-rendering it: focus stays put
		update_row(row) {
			const $tr = this.$row(row);
			for (const [field, value] of Object.entries(row.values)) {
				const input = $tr.find(`.ms-cell[data-field="${field}"]`)[0];
				if (!input) continue;
				if (input.type === "checkbox") {
					input.checked = !!value;
				} else if (input.tagName === "SELECT") {
					if (value && ![...input.options].some((o) => o.value === value)) {
						$(input).html(ms.select_options(this.ctx.options[field], value));
					}
					input.value = value;
				} else if (input.value !== value) {
					input.value = value;
				}
			}
			$tr.attr("class", ms.row_class(row, this.ctx.today));
			$tr.attr("title", row.state === "error" ? row.error : null);
			$tr.find(".ms-state").replaceWith(ms.state_html(row));
			$tr.find(".ms-lead").remove();
			$tr.find('.ms-cell[data-field="company_name"]').after(ms.lead_html(row, this.ctx));
		}

		lookup(row) {
			const { email, contact_details, country } = row.values;
			if (!email && !contact_details) return;
			frappe
				.xcall("vertex_outreach.meetings.find_lead", { email, contact_details, country })
				.then((r) => {
					if (
						row.values.email !== email ||
						row.values.contact_details !== contact_details
					) {
						return; // typed over while looking up
					}
					if (r.error) {
						row.state = "error";
						row.error = r.error;
					} else {
						if (row.state === "error") row.state = "";
						// the cleaned email and number, as they will be saved
						for (const [field, value] of Object.entries(r.cleaned || {})) {
							if (value) row.values[field] = value;
						}
						for (const field of ms.FILL_FIELDS) {
							const value = r.values && r.values[field];
							if (value && !row.values[field]) row.values[field] = value;
						}
						row.lead = r.lead;
						row.lead_status = r.lead_status;
					}
					this.update_row(row);
				});
		}

		add_row(slot) {
			const row = ms.make_row(ms.DAY_COLUMNS, { meeting_date: this.date }, slot);
			const last = this.rows.map((r) => r.slot).lastIndexOf(slot);
			this.rows.splice(last + 1, 0, row);
			this.$row(this.rows[last]).after(ms.row_html(ms.DAY_COLUMNS, row, this.ctx));
			this.$row(row).find(".ms-cell").first().trigger("focus");
		}

		payload(row) {
			const out = { key: row.key };
			if (row.name) {
				out.name = row.name;
				for (const [field, value] of Object.entries(row.values)) {
					if (value !== row.saved[field]) out[field] = value;
				}
			} else {
				Object.assign(out, { meeting_date: row.meeting_date, time_slot: row.slot });
				for (const [field, value] of Object.entries(row.values)) {
					if (value) out[field] = value;
				}
			}
			return out;
		}

		// Save the changed, non-empty rows, one request at a time so a row is never inserted twice
		save(rows) {
			const pending = () => rows.filter((r) => ms.is_dirty(r) && !ms.is_empty(r));
			if (!pending().length) return this.saving;
			this.saving = this.saving.then(() => {
				// worked out when its turn comes: an earlier save may have given a new row its name
				rows = pending();
				if (!rows.length) return;
				const sent = rows.map((row) => ({ row, values: { ...row.values } }));
				const payload = rows.map((row) => this.payload(row));
				rows.forEach((row) => {
					row.state = "saving";
					this.update_row(row);
				});
				return frappe
					.xcall(METHOD + "save_rows", { rows: payload })
					.then((results) => {
						results.forEach((result, i) => this.saved(sent[i], result));
					})
					.catch(() => {
						for (const { row } of sent) {
							row.state = "error";
							row.error = __("Not saved. Check your connection and try again.");
							this.update_row(row);
						}
					});
			});
			return this.saving;
		}

		saved({ row, values }, result) {
			if (!result.ok) {
				row.state = "error";
				row.error = result.error;
				this.update_row(row);
				return;
			}
			const server = {};
			for (const field of Object.keys(row.values)) {
				server[field] = ms.normalize(COLUMN_BY_FIELD[field], result.row[field]);
				// a cell typed into while saving keeps its new value, and the row stays unsaved
				if (row.values[field] === values[field]) row.values[field] = server[field];
			}
			Object.assign(row, {
				name: result.row.name,
				lead: result.row.lead,
				lead_status: result.row.lead_status,
			});
			row.saved = server;
			row.state = ms.is_dirty(row) ? "" : "saved";
			row.error = "";
			this.update_row(row);
		}

		flush() {
			return this.save(this.rows);
		}

		paste(e) {
			const text = (e.originalEvent || e).clipboardData?.getData("text/plain") || "";
			if (!/[\t\n]/.test(text.replace(/\n$/, ""))) return; // one value: the browser pastes it
			e.preventDefault();
			let grid = ms.parse_tsv(text);
			const columns = this.columns;
			const start_row = this.rows.indexOf(this.row_of(e.target));
			const start_col = columns.findIndex((c) => c.fieldname === e.target.dataset.field);
			const notes = [];
			if (grid.length > ms.MAX_PASTE_ROWS) {
				notes.push(
					__("Only the first {0} rows were pasted. Paste the rest in another go.", [
						ms.MAX_PASTE_ROWS,
					])
				);
				grid = grid.slice(0, ms.MAX_PASTE_ROWS);
			}
			if (start_row + grid.length > this.rows.length) {
				notes.push(
					__(
						"{0} rows did not fit below the selected cell. Add rows with + on a time slot first.",
						[start_row + grid.length - this.rows.length]
					)
				);
			}
			const touched = [];
			grid.forEach((cells, i) => {
				const row = this.rows[start_row + i];
				if (!row) return;
				const was_empty = ms.is_empty(row);
				cells.forEach((text, j) => {
					const column = columns[start_col + j];
					if (!column || column.read_only || column.type === "slot") return;
					const value = ms.paste_value(column, text, this.ctx.options[column.fieldname]);
					if (value === null) {
						notes.push(__("Row {0}: {1} is not a date", [start_row + i + 1, text]));
						return;
					}
					row.values[column.fieldname] = ms.normalize(column, value);
				});
				if (was_empty && !ms.is_empty(row)) ms.apply_defaults(row);
				touched.push(row);
				this.update_row(row);
			});
			if (notes.length) {
				frappe.msgprint({
					title: __("Paste"),
					message: notes.map(esc).join("<br>"),
					indicator: "orange",
				});
			}
			this.save(touched);
		}
	};
})();
