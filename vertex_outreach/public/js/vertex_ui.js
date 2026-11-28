// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Building blocks for the Vertex look (vertex_ui.bundle.css): the page frame, the header with a
// greeting, thin progress lines and plain-text goal states. Used by the Operations Dashboard, My
// Work, Goals and the Record SLA / portal dialogs.
frappe.provide("vertex_outreach.ui");

(function (ui) {
	const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));

	// Turn a desk page into a Vertex page: hides the desk's page head, returns the content box.
	ui.frame = function (wrapper, page) {
		$(wrapper).addClass("vertex-ui vx-frame");
		return $(`<div class="vx-page"></div>`).appendTo(page.body);
	};

	ui.first_name = function () {
		const full = frappe.session.user_fullname || frappe.session.user || "";
		return full.split(/\s+/)[0];
	};

	ui.greeting = function () {
		const hour = new Date().getHours();
		const part = hour < 12 ? __("Good morning") : hour < 18 ? __("Good afternoon") : __("Good evening");
		return `${part}, ${ui.first_name()}`;
	};

	ui.date_in_words = function (date) {
		return moment(date).format("dddd D MMMM YYYY");
	};

	ui.range_in_words = function (from, to) {
		if (from === to) return ui.date_in_words(from);
		const a = moment(from);
		const b = moment(to);
		return a.month() === b.month() && b.diff(a, "days") > 7
			? a.format("MMMM YYYY")
			: `${a.format("D MMM")} – ${b.format("D MMM YYYY")}`;
	};

	// <header>: eyebrow, greeting, sub line on the left; controls (a jQuery node) on the right.
	ui.header = function (eyebrow) {
		return $(`<header class="vx-header">
			<div>
				<div class="vx-eyebrow">${esc(eyebrow)}</div>
				<h1 class="vx-greeting">${esc(ui.greeting())}</h1>
				<div class="vx-sub"></div>
			</div>
			<div class="vx-controls"></div>
		</header>`);
	};

	// A 3px progress line; `mark` (0–100) is where it should be by today.
	ui.line = function (pct, mark) {
		const width = Math.max(0, Math.min(100, pct || 0));
		const tick = mark == null ? "" : `<i style="left: calc(${Math.max(0, Math.min(100, mark))}% - 1px)"></i>`;
		return `<div class="vx-line" role="img" aria-label="${esc(__("{0}% done", [Math.round(width)]))}"><span style="width:${width}%"></span>${tick}</div>`;
	};

	// Goal states as coloured words: green when fine, amber behind, red below concern.
	ui.STATUS_CLASS = {
		Met: "vx-good",
		"On pace": "vx-good",
		"Slightly behind": "vx-warn",
		Behind: "vx-warn",
		"Below concern": "vx-bad",
	};
	ui.status = function (status) {
		if (!status) return "";
		return `<span class="${ui.STATUS_CLASS[status] || "vx-muted"}">${esc(__(status))}</span>`;
	};

	// A Day / Week / Month switch.
	ui.segmented = function (options, value, on_change) {
		const $seg = $(`<div class="vx-seg" role="group"></div>`);
		for (const [v, label] of options) {
			$(`<button type="button" aria-pressed="${v === value}">${esc(label)}</button>`)
				.on("click", function () {
					$seg.find("button").attr("aria-pressed", "false");
					$(this).attr("aria-pressed", "true");
					on_change(v);
				})
				.appendTo($seg);
		}
		return $seg;
	};

	// A date picker in the header, using the desk's own Date control.
	ui.date_control = function ($parent, value, on_change) {
		const $box = $(`<div class="vx-date"></div>`).appendTo($parent);
		const control = frappe.ui.form.make_control({
			parent: $box,
			df: {
				fieldtype: "Date",
				fieldname: "vx_date",
				placeholder: __("Date"),
				change: () => on_change(control.get_value() || frappe.datetime.get_today()),
			},
			render_input: true,
		});
		control.set_value(value);
		$box.find(".control-label, .help-box").remove();
		return control;
	};

	// The dialogs (Record SLA / portal, record lists) in the same look.
	ui.dialog = function (dialog) {
		dialog.$wrapper.addClass("vertex-ui");
		return dialog;
	};
})(vertex_outreach.ui);
