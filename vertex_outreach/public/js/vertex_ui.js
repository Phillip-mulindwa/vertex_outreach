// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Building blocks for the Vertex pages (design/ops-dashboard-reference.html, styled by
// vertex_ui.bundle.css): the forest rail, the greeting row, segmented controls, sparklines, delta
// badges and pills. Used by the Operations Dashboard, My Work, Goals and their dialogs.
frappe.provide("vertex_outreach.ui");

(function (ui) {
	const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	ui.esc = esc;

	// One save at a time: the button is disabled (and marked busy) until the call settles, so a
	// double click, a second tap or Enter pressed twice never sends the same thing twice. `run`
	// returns the call's promise; a second click while it is in flight does nothing.
	// A pasted number without a country code is read in the partner's country, never guessed:
	// when none can be found, the preview asks for it (paste.py: add.needs_country)
	ui.has_country_code = (phone) => {
		const p = String(phone || "").replace(/[^\d+]/g, "");
		return /^(\+|00)/.test(p) || /^[1-9]\d{10,14}$/.test(p);
	};
	ui.needs_country = (add) => !!(add && add.needs_country && add.whatsapp && !ui.has_country_code(add.whatsapp) && !add.country);
	ui.countries_list = function () {
		if (!document.getElementById("vx-countries")) {
			const list = document.createElement("datalist");
			list.id = "vx-countries";
			document.body.appendChild(list);
			frappe.call({ method: "vertex_outreach.operations.paste.countries" }).then((r) => {
				list.innerHTML = ((r && r.message) || []).map((c) => `<option value="${ui.esc(c)}"></option>`).join("");
			});
		}
		return "vx-countries";
	};
	ui.country_input = (value) =>
		`<label class="vx-s-field"><span>${__("Partner's country (the number has no country code)")}</span><input data-k="country" list="${ui.countries_list()}" autocomplete="off" value="${ui.esc(value || "")}"></label>`;

	ui.busy = function (button, run) {
		const $b = $(button);
		if ($b.data("vx-busy")) return Promise.resolve(null);
		$b.data("vx-busy", true).prop("disabled", true).attr("aria-busy", "true");
		const settle = () => $b.data("vx-busy", false).prop("disabled", false).removeAttr("aria-busy");
		let call;
		try {
			call = Promise.resolve(run());
		} catch (e) {
			settle();
			return Promise.reject(e);
		}
		return call.then(
			(r) => {
				settle();
				return r;
			},
			(e) => {
				settle();
				throw e;
			}
		);
	};

	const svg = (body, size = 18, width = 1.8) =>
		`<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
	ui.ICONS = {
		dashboard: svg('<rect x="3" y="3" width="7" height="9" rx="2"/><rect x="14" y="3" width="7" height="5" rx="2"/><rect x="14" y="12" width="7" height="9" rx="2"/><rect x="3" y="16" width="7" height="5" rx="2"/>'),
		work: svg('<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/>'),
		goals: svg('<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>'),
		reports: svg('<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>'),
		wins: svg('<path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4z"/>'),
		teams: svg('<circle cx="9" cy="8" r="3"/><circle cx="17" cy="9" r="2.5"/><path d="M3 19c0-3 3-5 6-5s6 2 6 5M15 19c0-2 1.5-3.5 4-3.5"/>'),
		leads: svg('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>'),
		download: svg('<path d="M12 3v12m0 0-4-4m4 4 4-4M4 21h16"/>', 16, 2),
		upload: svg('<path d="M12 21V9m0 0-4 4m4-4 4 4M4 3h16"/>', 16, 2),
		plus: svg('<path d="M12 5v14M5 12h14"/>', 16, 2),
		file: svg('<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>', 18, 2),
		lock: svg('<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>', 18, 2),
		swap: svg('<path d="M7 7h11l-3-3M17 17H6l3 3"/>', 18, 2),
		down: svg('<path d="M3 7l6 6 4-4 8 8M21 11v6h-6"/>', 18, 2),
		check: svg('<path d="m5 12 5 5L20 7"/>', 18, 2),
		alert: svg('<path d="M12 9v4m0 4h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>', 18, 2),
		devices: svg('<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/>', 18, 2),
		people: svg('<circle cx="9" cy="8" r="3"/><path d="M3 19c0-3 3-5 6-5s6 2 6 5"/><path d="M19 8v6M16 11h6"/>', 18, 2),
	};

	// The rail's links, all Vertex pages (never a Frappe list or form); each shows only to people
	// who may open it.
	const NAV = [
		{ key: "ops-dashboard", label: __("Dashboard"), icon: "dashboard", page: true },
		{ key: "my-work", label: __("My work"), icon: "work", page: true },
		{ key: "vertex-goals", label: __("Goals"), icon: "goals", page: true },
		{ key: "check-leads", label: __("Check leads"), icon: "leads", page: true, checkers_only: true },
		{ key: "vertex-reports", label: __("Reports"), icon: "reports", page: true },
		{ key: "vertex-wins", label: __("Partner wins"), icon: "wins", page: true },
		{ key: "vertex-teams", label: __("Teams"), icon: "teams", page: true },
		{ key: "vertex-portfolio", label: __("Team portfolio"), icon: "reports", page: true },
		{ key: "vertex-ops-lists", label: __("Company lists"), icon: "reports", page: true },
		{ key: "vertex-import", label: __("Import data"), icon: "leads", page: true },
		{ key: "system-health", label: __("System health"), icon: "reports", page: true },
		// vertex_inventory's Devices page: only when that app is installed (operations/inventory.py)
		{ key: "devices", label: __("Devices"), icon: "devices", inventory: true },
	];

	function may_open(item) {
		const checker_routes = frappe.boot.checker_routes; // a lead checker's route guard
		if (checker_routes) return checker_routes.includes(item.key);
		if (item.checkers_only) return false;
		if (item.inventory) return !!(frappe.boot.inventory || {}).devices;
		if (item.page) return !!(frappe.boot.page_info || {})[item.key];
		return frappe.model.can_read(item.doctype);
	}

	ui.initials = function (name) {
		// "Amina Okello" -> AO; an email address uses its local part ("amina.okello@..." -> AO)
		const parts = String(name || "").split("@")[0].split(/[\s.]+/).filter(Boolean);
		if (!parts.length) return "?";
		return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : parts[0][1] || "")).toUpperCase();
	};

	ui.first_name = function () {
		const full = frappe.session.user_fullname || frappe.session.user || "";
		return full.split(/\s+/)[0];
	};

	// The page frame: forest rail on the left, the page in <main>. Returns the <main> node.
	ui.shell = function (wrapper, page, active) {
		$(wrapper).addClass("vertex-ui vx-frame");
		help_key = active;
		const links = NAV.filter(may_open)
			.map(
				(item) => `<a href="/app/${item.key}" class="${item.key === active ? "on" : ""}" ${item.key === active ? 'aria-current="page"' : ""}>${ui.ICONS[item.icon]}${esc(item.label)}</a>`
			)
			.join("");
		const name = frappe.session.user_fullname || frappe.session.user;
		const $app = $(`<div class="vx-app">
			<aside class="vx-rail" aria-label="${__("Vertex navigation")}">
				<a href="/app/${esc(frappe.boot.vertex_home || active)}" class="vx-home" aria-label="${__("Vertex International Recruitment")}">
					<img class="vx-logo" src="/assets/vertex_outreach/images/vertex-logo-horizontal-white.png" alt="${__("Vertex International Recruitment")}">
				</a>
				<nav class="vx-nav">${links}</nav>
				<div class="vx-spacer"></div>
				<div class="vx-challenge-slot"></div>
				<div class="vx-me"><div class="vx-av">${esc(ui.initials(name))}</div><div><span class="vx-me-name">${esc(ui.first_name())}</span><small class="vx-me-role"></small></div></div>
			</aside>
			<main class="vx-main"></main>
		</div>`).appendTo(page.body);
		frappe.call({
			method: "vertex_outreach.operations.shell.get_shell",
			callback: (r) => r.message && fill_rail($app, r.message),
		});
		whats_new($app.find(".vx-main"));
		return $app.find(".vx-main");
	};

	// What's new (central/whats_new.py): once per person per release, closed for good with one click
	function whats_new($main) {
		const w = frappe.boot.vertex_whats_new;
		if (!w || !w.lines || !w.lines.length) return;
		const $b = $(`<section class="vx-whats-new" role="status">
			<div><b>${__("What's new")}</b><ul>${w.lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></div>
			<button type="button" class="vx-btn sm ghost vx-wn-close">${__("Got it")}</button></section>`).prependTo($main);
		$b.on("click", ".vx-wn-close", () => {
			frappe.boot.vertex_whats_new = null;
			$b.remove();
			frappe.call({ method: "vertex_outreach.central.whats_new.seen", args: { release: w.release } });
		});
	}

	function fill_rail($app, data) {
		$app.find(".vx-av").first().text(data.user.initials);
		$app.find(".vx-me-name").text(data.user.first_name);
		$app.find(".vx-me-role").text(data.user.role);
		// "Needs your answer": how many wait, beside My Work
		const $mw = $app.find('.vx-nav a[href="/app/my-work"]');
		$mw.find(".vx-nav-count").remove();
		if (data.answers)
			$mw.append(`<span class="vx-nav-count" title="${esc(__("{0} companies on your To do", [data.answers]))}">${data.answers}<span class="sr-only"> ${esc(__("companies on your To do"))}</span></span>`);
		const c = data.challenge;
		if (!c) return $app.find(".vx-challenge-slot").empty();
		// one square a day when it fits, otherwise a bar
		const days =
			c.days <= 31
				? `<div class="vx-days" style="grid-template-columns: repeat(${c.days}, 1fr)" aria-hidden="true">${Array.from(
						{ length: c.days },
						(_x, i) => `<i class="${i + 1 < c.day ? "done" : i + 1 === c.day ? "today" : ""}"></i>`
					).join("")}</div>`
				: `<div class="vx-days-bar" aria-hidden="true"><i style="width:${(100 * c.day) / c.days}%"></i></div>`;
		const can_open = may_open({ key: "vertex-goal", doctype: "Vertex Goal" });
		const tag = can_open ? "a" : "div";
		$app.find(".vx-challenge-slot").html(
			`<${tag} class="vx-challenge" ${can_open ? `href="/app/vertex-goal/${encodeURIComponent(c.goal)}"` : ""} title="${esc(c.title)}">
				<div class="t">${esc(c.label)}</div>
				<div class="d">${__("Day {0} of {1}", [`<b>${c.day}</b>`, c.days])}</div>
				${days}
			</${tag}>`
		);
	}

	ui.greeting_html = function () {
		const hour = new Date().getHours();
		const part = hour < 12 ? __("Good morning") : hour < 18 ? __("Good afternoon") : __("Good evening");
		return `${esc(part)}, <b>${esc(ui.first_name())}</b>`;
	};

	ui.date_in_words = (date) => moment(date).format("dddd D MMMM");

	ui.range_in_words = function (from, to) {
		if (from === to) return moment(from).format("dddd D MMMM");
		const a = moment(from);
		const b = moment(to);
		if (a.date() === 1 && b.clone().add(1, "day").date() === 1) return a.format("MMMM YYYY");
		return `${a.format("D MMM")} – ${b.format("D MMM YYYY")}`;
	};

	// The greeting row. Returns { $top, $when, $ctrl }.
	// "?" on each page: what the page is for and how to use it, in two lines
	const HELP = {
		"ops-dashboard": [__("Every team's day at a glance: meetings, reports, follow-ups and what needs checking."), __("Every number opens the companies or records behind it. Data health lists what to tidy up.")],
		"my-work": [__("Your To do: one card per company with the one next step. Do the step, and the card moves on."), __("Send your daily report here; it is checked against the records before it goes.")],
		"check-leads": [__("Check whether a company is already in the system before you contact it."), __("Paste a list in Check many to check up to hundreds at once. Names open the company or its status.")],
		"vertex-goals": [__("Targets for each team and person, and how far along each one is."), __("Pick a goal to see who is ahead and what is left to do.")],
		"vertex-reports": [__("Every daily report sent, newest first, with who sent it and what it changed."), __("Correct report opens any team's report for any day; corrections need a reason.")],
		"vertex-wins": [__("Signed SLAs and portal access, each credited to the person who won it."), __("Wins waiting for a decision are on top: confirm or cancel each one.")],
		"vertex-teams": [__("Each team's lead, IT partner, name, members and goals. Changes here show everywhere."), __("Someone is leaving moves their open work to their team and keeps their history.")],
		"vertex-portfolio": [__("Every company a team owns, grouped by where it stands."), __("Pick a team and a group to see the companies in it.")],
		"vertex-ops-lists": [__("Lists of companies for Operations: unassigned, cold, declined and more."), __("Each list opens a company in its panel, where you can act on it.")],
		"vertex-import": [__("Bring in companies or meetings from a spreadsheet."), __("A dry run shows exactly what would change before anything is saved.")],
		"vertex-company": [__("One company: where it stands, its people, meetings and history."), __("Next step moves it forward; every change is recorded with who made it.")],
		"system-health": [__("What went wrong in the last day: errors, slow calls, failed jobs and the nightly checks."), __("Nothing here changes anything. Each line opens the records behind it.")],
	};
	let help_key = null;
	ui.help_button = function (key) {
		const lines = HELP[key || help_key];
		if (!lines) return "";
		return `<button type="button" class="vx-help-btn" aria-expanded="false" aria-label="${esc(__("What is this page?"))}" title="${esc(__("What is this page?"))}">?</button>
			<div class="vx-help-text" hidden>${lines.map((l) => `<p>${esc(l)}</p>`).join("")}</div>`;
	};
	$(document).on("click", ".vx-help-btn", function () {
		const $t = $(this).siblings(".vx-help-text");
		const open = $t.prop("hidden");
		$t.prop("hidden", !open);
		$(this).attr("aria-expanded", String(open));
	});

	ui.top = function ($main, title_html) {
		const $top = $(`<div class="vx-top">
			<div><h1 class="vx-greet">${title_html || ui.greeting_html()}</h1><div class="vx-when"></div>${ui.help_button()}</div>
			<div class="vx-ctrl"></div>
		</div>`).appendTo($main);
		return { $top, $when: $top.find(".vx-when"), $ctrl: $top.find(".vx-ctrl") };
	};

	ui.segmented = function (options, value, on_change, label) {
		const $seg = $(`<div class="vx-seg" role="group" aria-label="${esc(label || __("Period"))}"></div>`);
		for (const [v, text] of options) {
			$(`<button type="button" aria-pressed="${v === value}">${esc(text)}</button>`)
				.on("click", function () {
					$seg.find("button").attr("aria-pressed", "false");
					$(this).attr("aria-pressed", "true");
					on_change(v);
				})
				.appendTo($seg);
		}
		return $seg;
	};

	ui.PERIODS = [
		["Day", __("Today")],
		["Week", __("This week")],
		["Month", __("This month")],
	];
	ui.THIS = { Day: __("today"), Week: __("this week"), Month: __("this month") };
	ui.LAST = { Day: __("yesterday"), Week: __("last week"), Month: __("last month") };

	ui.button = function (label, opts = {}) {
		return $(`<button type="button" class="vx-btn ${opts.primary ? "pri" : ""} ${opts.small ? "sm" : ""}">${opts.icon ? ui.ICONS[opts.icon] : ""}${esc(label)}</button>`).on(
			"click",
			opts.click || (() => {})
		);
	};

	// UK dates (public/js/uk_date.js): shown and typed as dd/mm/yyyy, whatever the browser locale
	// or the site's date format; the value is ISO (yyyy-mm-dd).
	ui.uk_date = (value) => vertex_outreach.uk_date.format(value);

	// A dd/mm/yyyy date box. opts: value, min, max (ISO), label, on_change(iso). Returns
	// { $el, get(), set(iso) }; get() is null while what is typed isn't a valid date in range.
	ui.uk_date_input = function (opts = {}) {
		const UK = vertex_outreach.uk_date;
		let value = opts.value || "";
		const $el = $(`<input type="text" class="vx-uk-date" inputmode="numeric" autocomplete="off" maxlength="10"
			placeholder="${__("dd/mm/yyyy")}" aria-label="${esc(opts.label || __("Date"))}" value="${esc(UK.format(value))}">`);
		const check = () => {
			const iso = UK.parse($el.val());
			const outside = iso && UK.outside(iso, opts.min, opts.max);
			const why = !iso
				? __("Type the date as dd/mm/yyyy")
				: outside === "min"
					? __("The earliest date is {0}", [UK.format(opts.min)])
					: outside === "max"
						? __("The latest date is {0}", [UK.format(opts.max)])
						: "";
			$el.attr({ "aria-invalid": why ? "true" : "false", title: why });
			return why ? null : iso;
		};
		$el.on("change blur", () => {
			const iso = check();
			if (!iso || iso === value) return;
			value = iso;
			$el.val(UK.format(iso));
			if (opts.on_change) opts.on_change(iso);
		});
		return {
			$el,
			get: () => check(),
			set(iso) {
				value = iso || "";
				$el.val(UK.format(value));
				check();
			},
		};
	};

	ui.date_control = function ($parent, value, on_change) {
		const $box = $(`<div class="vx-date"></div>`).appendTo($parent);
		const input = ui.uk_date_input({ value, label: __("Date"), on_change });
		input.$el.appendTo($box);
		return { get_value: input.get, set_value: input.set, $input: input.$el };
	};

	// A sparkline: a thin line through the values, coloured by the class (currentColor).
	ui.spark = function (values, cls = "vx-spark-up") {
		if (!values || values.length < 2) return "";
		const max = Math.max(...values);
		const min = Math.min(...values);
		const span = max - min || 1;
		const step = 120 / (values.length - 1);
		const d = values.map((v, i) => `${i ? "L" : "M"}${(i * step).toFixed(1)} ${(24 - (20 * (v - min)) / span).toFixed(1)}`).join(" ");
		return `<svg class="${cls}" width="100%" height="28" viewBox="0 0 120 28" preserveAspectRatio="none" aria-hidden="true"><path d="${d}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`;
	};

	// A delta badge against the previous period. `better` is "up" or "down".
	ui.delta = function (now, before, better = "up", as_points = false) {
		const diff = now - before;
		if (!diff) return `<span class="vx-d flat">${__("Same")}</span>`;
		const good = better === "up" ? diff > 0 : diff < 0;
		const cls = good ? "up" : better === "down" ? "bad" : "warn";
		let text;
		if (as_points) text = diff > 0 ? __("Up {0} pts", [Math.abs(diff)]) : __("Down {0} pts", [Math.abs(diff)]);
		else if (!before) text = `+${diff}`;
		else text = `${diff > 0 ? "+" : "−"}${Math.abs(Math.round((100 * diff) / before))}%`;
		return `<span class="vx-d ${cls}">${esc(text)}</span>`;
	};

	// Goal states as pills: mint when fine, amber behind, red below concern.
	ui.STATUS_PILL = { Met: "in", "On pace": "in", "Slightly behind": "warn", Behind: "warn", "Below concern": "miss" };
	ui.status_pill = function (status) {
		if (!status) return "";
		return `<span class="vx-pill ${ui.STATUS_PILL[status] || "off"}">${esc(__(status))}</span>`;
	};
	ui.status_bar_class = (status) => ({ "Below concern": "red", Behind: "amber", "Slightly behind": "amber" })[status] || "";

	// A small goal bar with "actual/target".
	ui.goal_bar = function (actual, target, cls = "") {
		const pct = target ? Math.min(100, (100 * actual) / target) : 0;
		return `<div class="vx-gp"><div class="tr" role="img" aria-label="${esc(__("{0} of {1}", [actual, target]))}"><i class="${cls}" style="width:${pct}%"></i></div><span class="tn">${actual}/${target}</span></div>`;
	};

	ui.dialog = function (dialog) {
		dialog.$wrapper.addClass("vertex-ui");
		return dialog;
	};

	// Grey placeholder lines shown while a section loads (the page never freezes).
	ui.skeleton = function (lines = 3, cls = "") {
		const widths = [92, 76, 84, 60, 70];
		return `<div class="vx-skel-wrap ${cls}" aria-hidden="true">${Array.from(
			{ length: lines },
			(_x, i) => `<div class="vx-skel" style="width:${widths[i % widths.length]}%"></div>`
		).join("")}</div>`;
	};

	// A panel that slides in from the right, over the page, and opens in place. Esc, the close
	// button or a click outside closes it and focus returns where it was.
	ui.side_panel = function (title, opts = {}) {
		$(".vx-side-backdrop").remove();
		const back_to = document.activeElement;
		const $wrap = $(`<div class="vertex-ui vx-side-backdrop">
			<aside class="vx-side" role="dialog" aria-modal="true" aria-labelledby="vx-side-title">
				<header class="vx-side-head"><div><h2 id="vx-side-title"></h2><p class="vx-side-sub"></p></div>
					<button type="button" class="vx-side-x" aria-label="${__("Close")}">&times;</button></header>
				<div class="vx-side-body">${ui.skeleton(6)}</div>
			</aside>
		</div>`).appendTo(document.body);
		const close = () => {
			$wrap.remove();
			$(document).off("keydown.vxside");
			if (back_to && back_to.focus) back_to.focus();
		};
		const panel = {
			$body: $wrap.find(".vx-side-body"),
			set_title(text, sub = "") {
				$wrap.find("#vx-side-title").text(text);
				$wrap.find(".vx-side-sub").text(sub).toggle(!!sub);
			},
			close,
		};
		panel.set_title(title, opts.sub || "");
		$wrap.on("click", (e) => e.target === $wrap[0] && close());
		$wrap.find(".vx-side-x").on("click", close).trigger("focus");
		// Escape closes the panel, not a dialog opened from it (the dialog closes itself first)
		$(document).on("keydown.vxside", (e) => e.key === "Escape" && !$(".modal.show").length && close());
		return panel;
	};
})(vertex_outreach.ui);
