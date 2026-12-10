// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Team portfolio: for each team, every company it owns in one card each (Portfolio), what it did
// on a day or over a date range (Activity), and a meeting search. Every number opens the companies
// behind it (sortable, Export to Excel). Managers see every team, Operations and the total; a team
// lead or IT partner sees only their own team. Numbers are read live from
// vertex_outreach.operations.portfolio (metrics.py is the single source) and refreshed at least
// every minute, with "Updated hh:mm". Open a team with ?team=<team>, a tab with ?tab=activity|meetings.

frappe.pages["vertex-portfolio"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Team portfolio"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const API = "vertex_outreach.operations.portfolio.";
	const REFRESH_MS = 45 * 1000; // never older than a minute
	const TABS = [
		{ key: "portfolio", label: __("Portfolio") },
		{ key: "activity", label: __("Activity") },
		{ key: "meetings", label: __("Meeting search") },
	];
	const today = frappe.datetime.get_today();
	const state = {
		tab: "portfolio",
		team: "",
		portfolio: null,
		activity: null,
		from_date: today,
		to_date: today,
		include_imported: false,
		search: { from_date: today, to_date: today, team: "", outcome: "", company: "" },
	};

	const $main = ui.shell(wrapper, page, "vertex-portfolio");
	const { $when, $ctrl } = ui.top($main, __("Team portfolio"));
	const $tabs = $(`<div class="vx-seg" role="tablist"></div>`).appendTo($ctrl);
	const $panel = $(`<section class="vx-row"><div class="vx-panel vx-pf">${ui.skeleton(8)}</div></section>`).appendTo($main).find(".vx-panel");
	const call = (method, args = {}) => frappe.call({ method: API + method, args, type: "GET" }).then((r) => r && r.message);
	const date = (d) => (d ? esc(ui.uk_date(d)) : "—");

	function tabs() {
		$tabs.html(
			TABS.map((t) => `<button type="button" role="tab" class="${t.key === state.tab ? "on" : ""}" aria-selected="${t.key === state.tab}" data-tab="${t.key}">${esc(t.label)}</button>`).join("")
		);
	}
	$tabs.on("click", "[data-tab]", function () {
		state.tab = this.dataset.tab;
		vertex_outreach.live.set_tab(state.tab);
		load();
	});

	function updated(text) {
		$when.text(__("Updated {0}", [text]));
	}

	// numbers move by themselves after any change (live.js): portfolio and activity only, never
	// a search being typed
	vertex_outreach.live.watch("vertex-portfolio", () => state.tab !== "meetings" && load(true));

	const latest = vertex_outreach.live.latest();
	function load(quiet) {
		tabs();
		if (!quiet) $panel.html(ui.skeleton(8));
		const token = latest();
		const tab = state.tab;
		const mine = () => token.current() && tab === state.tab; // a newer request draws instead
		if (state.tab === "portfolio") {
			return call("get_portfolio").then((d) => {
				if (!d || !mine()) return;
				state.portfolio = d;
				updated(d.updated);
				vertex_outreach.live.around($panel, render_portfolio);
			});
		}
		if (state.tab === "activity") {
			return call("get_activity", { from_date: state.from_date, to_date: state.to_date, include_imported: state.include_imported ? 1 : 0 }).then((d) => {
				if (!d || !mine()) return;
				state.activity = d;
				updated(d.updated);
				quiet ? vertex_outreach.live.keep(render_activity) : render_activity();
			});
		}
		if (!quiet) render_search_form();
		return run_search();
	}

	// Portfolio
	// ---------

	function render_portfolio() {
		const d = state.portfolio;
		const owners = state.team && d.owners.includes(state.team) ? [state.team, ...d.owners.filter((o) => o !== state.team)] : d.owners;
		const cards = owners
			.map((o) => {
				const c = d.cards[o];
				const lines = d.card_order
					.map((k) => {
						const plus = c.today[k] ? `<span class="vx-pill in vx-pf-today">${__("+{0} today", [c.today[k]])}</span>` : "";
						return `<li class="vx-pf-line ${k === "owned" ? "vx-pf-owned" : ""} vx-pf-${k}">
							<div><b>${esc(d.card_labels[k])}</b><small class="vx-muted">${esc(d.definitions[k])}</small></div>
							<div class="vx-pf-n"><button type="button" class="vx-linkbtn tn vo-card" data-owner="${esc(o)}" data-bucket="${k}"
								aria-label="${esc(__("{0}: {1} {2}", [d.labels[o], c[k], d.card_labels[k]]))}">${c[k]}</button>${plus}</div>
						</li>`;
					})
					.join("");
				return `<article class="vx-pf-card ${o === state.team ? "vx-pf-focus" : ""} ${o === "total" ? "vx-pf-total" : ""}" data-owner="${esc(o)}">
					<header class="vx-pf-head"><h3>${esc(d.labels[o])}</h3>
						<button type="button" class="vx-btn sm vo-copy" data-owner="${esc(o)}">${__("Copy as message")}</button></header>
					<ul class="vx-pf-lines">${lines}</ul>
				</article>`;
			})
			.join("");
		$panel.html(`<div class="vx-ph"><div><h3>${__("Portfolio")}</h3><p>${__(
			"Every company counted once, under its owner. Select a number for the companies behind it."
		)}</p></div></div>
			<div class="vx-pf-grid">${cards || `<div class="vx-empty">${__("No teams in view.")}</div>`}</div>`);
		if (state.team) {
			const el = $panel.find(".vx-pf-focus")[0];
			if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest" });
		}
	}

	$panel.on("click", ".vo-copy", function () {
		const text = state.portfolio && state.portfolio.messages[this.dataset.owner];
		if (text) frappe.utils.copy_to_clipboard(text);
	});

	$panel.on("click", ".vo-card", function () {
		const d = state.portfolio;
		const args = { owner: this.dataset.owner, bucket: this.dataset.bucket };
		open_list(`${d.labels[args.owner]}: ${d.card_labels[args.bucket]}`, "portfolio_list", "portfolio", args, PORTFOLIO_COLUMNS);
	});

	// Activity
	// --------

	function render_activity() {
		const d = state.activity;
		const head = d.owners.map((o) => `<th class="r">${esc(d.labels[o])}</th>`).join("");
		const rows = d.metrics
			.map(
				(m) => `<tr><td>${esc(d.metric_labels[m])}</td>${d.owners
					.map((o) => {
						const n = d.activity[o][m];
						return `<td class="r tn">${n ? `<button type="button" class="vx-linkbtn vo-act" data-owner="${esc(o)}" data-metric="${m}">${n}</button>` : `<span class="vx-muted">0</span>`}</td>`;
					})
					.join("")}</tr>`
			)
			.join("");
		$panel.html(`<div class="vx-ph"><div><h3>${__("Activity")} · ${esc(ui.range_in_words(d.from_date, d.to_date))}</h3>
				<p>${__("What each team did on the day or over the range. Select a number for the records behind it.")}</p></div></div>
			<div class="vx-filters vx-pf-filters"></div>
			<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th></th>${head}</tr></thead><tbody>${rows}</tbody></table></div>`);
		const $f = $panel.find(".vx-pf-filters");
		const from = ui.uk_date_input({ value: state.from_date, label: __("From"), on_change: (v) => ((state.from_date = v), load()) });
		const to = ui.uk_date_input({ value: state.to_date, label: __("To"), on_change: (v) => ((state.to_date = v), load()) });
		$(`<label>${__("From")} </label>`).append(from.$el).appendTo($f);
		$(`<label>${__("To")} </label>`).append(to.$el).appendTo($f);
		ui.button(__("Today"), { small: true, click: () => ((state.from_date = state.to_date = today), load()) }).appendTo($f);
		$(`<label class="vx-pf-check"><input type="checkbox" class="vo-imported" ${state.include_imported ? "checked" : ""}> ${__("Include imported history")}</label>`).appendTo($f);
	}

	$panel.on("change", ".vo-imported", function () {
		state.include_imported = this.checked;
		load();
	});

	$panel.on("click", ".vo-act", function () {
		const d = state.activity;
		const args = { owner: this.dataset.owner, metric: this.dataset.metric, from_date: d.from_date, to_date: d.to_date, include_imported: d.include_imported ? 1 : 0 };
		open_list(`${d.labels[args.owner]}: ${d.metric_labels[args.metric]}`, "activity_list", "activity", args, ACTIVITY_COLUMNS);
	});

	// Meeting search
	// --------------

	function render_search_form() {
		$panel.html(`<div class="vx-ph"><div><h3>${__("Meeting search")}</h3>
				<p>${__("Who booked it, the VA pair that held it, the time (UK) and the outcome.")}</p></div></div>
			<form class="vx-filters vx-pf-search"></form>
			<div class="vx-pf-results">${ui.skeleton(4)}</div>`);
		const s = state.search;
		const $f = $panel.find(".vx-pf-search");
		const from = ui.uk_date_input({ value: s.from_date, label: __("From"), on_change: (v) => (s.from_date = v) });
		const to = ui.uk_date_input({ value: s.to_date, label: __("To"), on_change: (v) => (s.to_date = v) });
		$(`<label>${__("From")} </label>`).append(from.$el).appendTo($f);
		$(`<label>${__("To")} </label>`).append(to.$el).appendTo($f);
		$f.append(`<label>${__("Team")} <select class="vx-select vo-s-team"><option value="">${__("All teams in view")}</option></select></label>
			<label>${__("Outcome")} <select class="vx-select vo-s-outcome"><option value="">${__("Any outcome")}</option></select></label>
			<label>${__("Company")} <input type="text" class="vo-s-company" value="${esc(s.company)}" placeholder="${__("Name or ID")}"></label>
			<button type="submit" class="vx-btn pri sm">${__("Search")}</button>
			<button type="button" class="vx-btn sm vo-s-export">${__("Export to Excel")}</button>`);
	}

	function run_search() {
		const s = state.search;
		const $r = $panel.find(".vx-pf-results");
		$r.html(ui.skeleton(4));
		return call("search_meetings", s).then((d) => {
			if (!d) return;
			updated(d.updated);
			const $team = $panel.find(".vo-s-team");
			if ($team.find("option").length === 1) {
				d.teams.forEach((t) => $team.append(`<option value="${esc(t.team)}">${esc(t.label)}</option>`));
				d.outcomes.forEach((o) => $panel.find(".vo-s-outcome").append(`<option value="${esc(o)}">${esc(__(o))}</option>`));
				$team.val(s.team);
				$panel.find(".vo-s-outcome").val(s.outcome);
			}
			$r.html(table_html(d.rows, MEETING_COLUMNS, { key: "date", dir: -1 }));
			$r.data("rows", d.rows);
		});
	}

	$panel.on("submit", ".vx-pf-search", function (e) {
		e.preventDefault();
		Object.assign(state.search, {
			team: $panel.find(".vo-s-team").val() || "",
			outcome: $panel.find(".vo-s-outcome").val() || "",
			company: ($panel.find(".vo-s-company").val() || "").trim(),
		});
		run_search();
	});
	$panel.on("click", ".vo-s-export", () => download("meetings", state.search));

	// Lists behind a number: sortable, Export to Excel
	// -------------------------------------------------

	const company_cell = (r) => vertex_outreach.company_link(r.company, r.id);
	const PORTFOLIO_COLUMNS = [
		{ key: "vertex_id", label: __("ID"), html: (r) => `<span class="tn vx-id">${esc(r.vertex_id)}</span>` },
		{ key: "company", label: __("Company"), html: company_cell },
		{ key: "country", label: __("Country") },
		{ key: "status", label: __("Status") },
		{
			key: "last_activity",
			label: __("Last activity"),
			html: (r) => `${date(r.last_activity)}${r.last_heard ? `<div class="s vx-muted">${__("Last heard from {0}", [date(r.last_heard)])}</div>` : ""}`,
		},
		{
			key: "next_action",
			label: __("Next action"),
			html: (r) =>
				`${esc(r.next_action)}${
					r.days_since_signed !== null && r.days_since_signed !== undefined && !r.portal
						? `<div class="s ${r.over_wait ? "vx-warn" : "vx-muted"}">${__("Signed {0} days ago", [r.days_since_signed])}</div>`
						: ""
				}`,
		},
	];
	const ACTIVITY_COLUMNS = [
		{ key: "vertex_id", label: __("ID"), html: (r) => `<span class="tn vx-id">${esc(r.vertex_id)}</span>` },
		{ key: "company", label: __("Company"), html: company_cell },
		{ key: "date", label: __("Date"), html: (r) => date(r.date) },
		{ key: "what", label: __("What") },
		{ key: "by", label: __("By") },
	];
	const MEETING_COLUMNS = [
		{ key: "date", label: __("Date"), html: (r) => date(r.date) },
		{ key: "time", label: __("Time (UK)") },
		{ key: "company", label: __("Company"), html: (r) => `${company_cell(r)}${r.vertex_id ? ` <span class="tn vx-id">${esc(r.vertex_id)}</span>` : ""}` },
		{ key: "team", label: __("Team") },
		{ key: "booked_by", label: __("Booked by") },
		{ key: "held_by", label: __("Held by") },
		{ key: "outcome", label: __("Outcome"), html: (r) => `${esc(r.outcome)}${r.type ? `<div class="s vx-muted">${esc(r.type)}</div>` : ""}` },
	];

	function sorted(rows, sort) {
		if (!sort) return rows;
		const v = (r) => (r[sort.key] === null || r[sort.key] === undefined ? "" : r[sort.key]);
		return [...rows].sort((a, b) => {
			const x = v(a);
			const y = v(b);
			if (typeof x === "number" && typeof y === "number") return (x - y) * sort.dir;
			return String(x).localeCompare(String(y), undefined, { numeric: true, sensitivity: "base" }) * sort.dir;
		});
	}

	function table_html(rows, columns, sort) {
		if (!rows.length) return `<div class="vx-empty">${__("Nothing to show.")}</div>`;
		const head = columns
			.map((c) => {
				const on = sort && sort.key === c.key;
				const aria = on ? (sort.dir > 0 ? "ascending" : "descending") : "none";
				return `<th aria-sort="${aria}"><button type="button" class="vx-linkbtn vo-sort" data-key="${c.key}">${esc(c.label)}${on ? (sort.dir > 0 ? " ▲" : " ▼") : ""}</button></th>`;
			})
			.join("");
		const body = sorted(rows, sort)
			.map((r) => `<tr class="${r.over_wait ? "vx-flag" : ""}">${columns.map((c) => `<td>${c.html ? c.html(r) : esc(r[c.key] === null || r[c.key] === undefined ? "" : r[c.key])}</td>`).join("")}</tr>`)
			.join("");
		return `<div class="vx-table-wrap"><table class="vx-table vx-pf-table" data-sort="${esc(sort ? sort.key : "")}"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
	}

	// sorting the meeting results in place
	$panel.on("click", ".vx-pf-results .vo-sort", function () {
		const $r = $panel.find(".vx-pf-results");
		const sort = next_sort($r.data("sort"), this.dataset.key);
		$r.data("sort", sort);
		$r.html(table_html($r.data("rows") || [], MEETING_COLUMNS, sort));
	});

	function next_sort(sort, key) {
		return sort && sort.key === key ? { key, dir: -sort.dir } : { key, dir: 1 };
	}

	function open_list(title, method, kind, args, columns) {
		const panel = ui.side_panel(title);
		let rows = [];
		let sort = { key: "company", dir: 1 };
		const draw = () => {
			panel.set_title(title, rows.length === 1 ? __("1 company") : __("{0} rows", [rows.length]));
			panel.$body.html(`<div class="vx-row-btns"><button type="button" class="vx-btn sm vo-export">${__("Export to Excel")}</button></div>${table_html(rows, columns, sort)}`);
		};
		call(method, args).then((d) => {
			if (!d) return;
			rows = d.rows;
			draw();
		});
		panel.$body.on("click", ".vo-sort", function () {
			sort = next_sort(sort, this.dataset.key);
			draw();
		});
		panel.$body.on("click", ".vo-export", () => download(kind, args));
		panel.$body.on("click", "a.vx-co-link", function (e) {
			if (e.ctrlKey || e.metaKey) return;
			e.preventDefault();
			panel.close();
			vertex_outreach.open_company(new URL(this.href).searchParams.get("id"));
		});
	}

	function download(kind, args) {
		const params = new URLSearchParams({ kind, ...Object.fromEntries(Object.entries(args).map(([k, v]) => [k, v === null || v === undefined ? "" : String(v)])) });
		window.open(`/api/method/${API}export_xlsx?${params}`);
	}

	$panel.on("click", "a.vx-co-link", function (e) {
		if (e.ctrlKey || e.metaKey) return;
		e.preventDefault();
		vertex_outreach.open_company(new URL(this.href).searchParams.get("id"));
	});

	// Live: refresh while the page is open and visible, and on coming back to it
	const can_refresh = () => !document.hidden && $(wrapper).is(":visible") && state.tab !== "meetings" && !vertex_outreach.live.busy();
	setInterval(() => can_refresh() && load(true), REFRESH_MS);
	$(window).on("focus", () => can_refresh() && load(true));

	// a link that names a tab or team opens it; showing the page again keeps the selected tab
	wrapper.vo_take_route = function (again) {
		const params = new URLSearchParams(window.location.search);
		const opts = frappe.route_options || {};
		frappe.route_options = null;
		const tab = opts.tab || params.get("tab");
		state.team = opts.team || params.get("team") || state.team;
		const asked = tab && TABS.some((t) => t.key === tab) && tab !== state.tab ? tab : null;
		if (asked) state.tab = asked;
		vertex_outreach.live.set_tab(state.tab);
		load(again && !asked && state.tab !== "meetings");
	};
	wrapper.vo_take_route();
};

frappe.pages["vertex-portfolio"].on_page_show = function (wrapper) {
	if (wrapper.vo_loaded && wrapper.vo_take_route) wrapper.vo_take_route(true);
	wrapper.vo_loaded = true;
};
