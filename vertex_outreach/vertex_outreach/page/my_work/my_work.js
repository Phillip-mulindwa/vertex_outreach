// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// My Work: the simplest screen, for staff and team leads. A greeting with today's report status,
// three big buttons (send today's report, mark SLAs and portal, log a meeting; uploading a file is
// the smaller link beside the first, public/js/daily_report.js has the report), one line for the
// team's main goal, and what they added today and yesterday (with Undo for today's own entries).
// Everything comes from vertex_outreach.operations.quick; nothing here opens a desk form or list.

frappe.pages["my-work"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("My Work"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const Q = "vertex_outreach.operations.quick.";
	const SLA = "SLA signed";
	const PORTAL = "Portal access given";
	const TEMPLATE_URL = "/api/method/vertex_outreach.operations.setup.download_template";
	const ANSWERS_PAGE = 10;
	// answers_shown: how many "Needs your answer" items are on screen (10 at a time); kept when the
	// numbers refresh by themselves
	// todo: the last To do page (central/todo.py); todo_chip and todo_shown are kept across refreshes so
	// nothing moves; resolved: answers of the last 10 minutes, with Undo ("Recently resolved")
	const state = { home: null, view: "home", tab: "companies", answers_shown: ANSWERS_PAGE, todo: null, todo_chip: null, todo_shown: ANSWERS_PAGE, resolved: [] };
	const T = "vertex_outreach.central.todo.";
	const UNDO_MS = 10 * 60 * 1000;

	const call = (method, args = {}, opts = {}) =>
		frappe.call({ method: Q + method, args, ...opts }).then((r) => r && r.message);
	const toast = (message, ok = true) => frappe.show_alert({ message: esc(message), indicator: ok ? "green" : "orange" }, 5);

	$(wrapper).addClass("vertex-ui vx-frame vx-simple");
	// the person's other pages, each only if the desk lets them open it (page_info; inventory's Devices only when
	// that app is installed and allows it)
	const can = frappe.boot.page_info || {};
	const pages = [
		["ops-dashboard", __("Dashboard")],
		["vertex-goals", __("Goals")],
		["vertex-reports", __("Reports")],
		["check-leads", __("Check leads")],
	].filter(([key]) => can[key] && !frappe.boot.checker_routes);
	if ((frappe.boot.inventory || {}).devices) pages.push(["devices", __("Devices")]);
	const $root = $(`<div class="vx-s">
		<header class="vx-s-bar">
			<img class="vx-s-logo" src="/assets/vertex_outreach/images/vertex-logo-horizontal.png" alt="${__("Vertex International Recruitment")}">
			<div class="vx-s-right"><nav class="vx-s-nav" aria-label="${__("Your pages")}">${pages.map(([key, label]) => `<a class="vx-s-link" href="/app/${key}">${esc(label)}</a>`).join("")}</nav>
				<div class="vx-s-help">${ui.help_button("my-work")}</div></div>
		</header>
		<main class="vx-s-main" aria-live="polite"></main>
	</div>`).appendTo(page.body);
	const $main = $root.find(".vx-s-main");

	// Home
	// ----

	// "Your team's devices" (vertex_inventory, when installed): one line, to Team Kit if they may open it
	function devices_html(dv) {
		const text = `<span class="vx-s-what ${dv.missing ? "miss" : ""}" data-live="team-devices">${esc(dv.text)}</span>`;
		const go = (frappe.boot.page_info || {})["team-kit"] ? `<a class="vx-s-link" href="${dv.url}">${__("Team kit")} →</a>` : "";
		return `<section class="vx-s-work vx-s-devices" aria-label="${__("Your team's devices")}"><div><h2>${__("Your team's devices")}</h2>${text}</div>${go}</section>`;
	}

	function render_home() {
		const d = state.home;
		state.view = "home";
		const sent = !!d.report_at;
		const goal = d.goal && d.goal.main;
		const answers = state.todo ? state.todo.all : 0;
		$main.html(`
			<section class="vx-s-hello">
				<h1>${ui.greeting_html()}</h1>
				<p class="vx-s-report"><span class="vx-s-dot ${sent ? "green" : "red"}" aria-hidden="true"></span>
					${report_line(d, sent)}
					<span class="vx-s-days"></span>
					<a href="#vx-s-todo" class="vx-s-answer-link" data-answer-link ${answers ? "" : "hidden"}>${esc(todo_count_text(answers))}</a></p>
			</section>
			${d.work ? `<section class="vx-s-work vx-s-todo" id="vx-s-todo" aria-labelledby="vx-s-todo-h">${state.todo ? todo_html(state.todo) : ui.skeleton(3)}</section>` : ""}
			${d.can.search ? `<section class="vx-s-find" aria-label="${__("Find a company")}"></section>` : ""}
			<section class="vx-s-actions" aria-label="${__("What do you want to do?")}">
				${
					d.can.report
						? `<div class="vx-s-first"><button type="button" class="vx-s-big vx-s-main-act" data-act="report">${ui.ICONS.work}<span>${__("Send today's report")}</span></button>
							${d.can.upload ? `<button type="button" class="vx-s-link-btn" data-act="upload">${__("Upload a file instead")}</button>` : ""}</div>`
						: d.can.upload
						? `<button type="button" class="vx-s-big" data-act="upload">${ui.ICONS.upload}<span>${__("Upload today's report")}</span></button>`
						: ""
				}
				${d.can.mark ? `<button type="button" class="vx-s-big" data-act="mark">${ui.ICONS.check}<span>${__("Mark SLAs and portal")}</span></button>` : ""}
				${d.can.log_meeting ? `<button type="button" class="vx-s-big" data-act="meeting">${ui.ICONS.plus}<span>${__("Log a meeting")}</span></button>` : ""}
			</section>
			${d.can.report ? `<section class="vx-s-work vx-s-past" aria-labelledby="vx-s-past-h" ${state.past_html ? "" : "hidden"}>${state.past_html || ""}</section>` : ""}
			${d.can.upload ? `<p class="vx-s-small"><a href="${TEMPLATE_URL}">${__("Download the template")}</a></p>` : ""}
			${d.work ? work_html(d.work) : ""}
			${d.portfolio ? portfolio_html(d.portfolio) : ""}
			${d.devices ? devices_html(d.devices) : ""}
			${d.targets ? targets_html(d) : ""}
			${d.can.standings ? `<section class="vx-s-standings" aria-label="${__("Team standings")}">${ui.skeleton(3)}</section>` : ""}
			${goal ? goal_html(d.goal) : d.goal ? `<section class="vx-s-goal"><p class="vx-s-empty vx-muted">${__("No goals set yet")}</p></section>` : ""}
			<section class="vx-s-recent">
				<h2>${__("Recently added")}</h2>
				${recent_html(d.recent)}
			</section>
			<input type="file" class="vx-s-file" accept=".xlsx,.csv" hidden>`);
		if (d.can.search) vertex_outreach.company_search($main.find(".vx-s-find"), { placeholder: __("Find one of your team's companies") });
	}

	// Our portfolio (team leads and IT partners): the team's companies in one card each, "+n today",
	// each number opening the companies behind it, and the to-do list
	// (vertex_outreach.operations.portfolio.my_portfolio, the same numbers as the Team portfolio page)
	function portfolio_html(p) {
		const lines = p.card_order
			.map((k) => {
				const plus = p.card.today[k] ? `<span class="vx-pill in vx-pf-today">${__("+{0} today", [p.card.today[k]])}</span>` : "";
				return `<li class="vx-pf-line vx-pf-${k}"><div><b>${esc(p.card_labels[k])}</b><small class="vx-muted">${esc(p.definitions[k])}</small></div>
					<div class="vx-pf-n"><button type="button" class="vx-linkbtn tn vo-pf-card" data-owner="${esc(p.owner)}" data-bucket="${k}">${p.card[k]}</button>${plus}</div></li>`;
			})
			.join("");
		return `<section class="vx-s-portfolio" aria-label="${__("Our portfolio")}">
			<h2>${__("Our portfolio")} <small>${esc(p.label)} · ${__("Updated {0}", [esc(p.updated)])}</small></h2>
			<div class="vx-pf-card"><ul class="vx-pf-lines">${lines}</ul></div>
			<p class="vx-s-small"><a href="/app/vertex-portfolio">${__("Open the Team portfolio")}</a></p>
		</section>`;
	}
	$main.on("click", ".vo-pf-card", function () {
		const p = state.home && state.home.portfolio;
		if (!p) return;
		const panel = ui.side_panel(`${p.label}: ${p.card_labels[this.dataset.bucket]}`);
		frappe
			.call({ method: "vertex_outreach.operations.portfolio.portfolio_list", args: { owner: this.dataset.owner, bucket: this.dataset.bucket }, type: "GET" })
			.then((r) => {
				const rows = (r && r.message && r.message.rows) || [];
				panel.$body.html(
					rows.length
						? `<ul class="vx-s-list">${rows
								.map((c) => `<li><span class="vx-s-what"><span class="tn vx-id">${esc(c.vertex_id)}</span> ${vertex_outreach.company_link(c.company, c.id)}
									<small>${esc([c.status, c.next_action].filter(Boolean).join(" · "))}${c.over_wait ? ` · <span class="vx-warn">${esc(__("Signed {0} days ago", [c.days_since_signed]))}</span>` : ""}</small></span></li>`)
								.join("")}</ul>`
						: `<p class="vx-s-empty vx-muted">${__("No companies.")}</p>`
				);
			});
	});

	// Today's targets: the team's daily checklist (operations/targets.py), each item ticked when
	// met, crossed when missed and left open when it has no target yet
	function targets_html(d) {
		const t = d.targets;
		const mark = (met) => (met === true ? "met" : met === false ? "miss" : "open");
		const sign = { met: "✓", miss: "✕", open: "○" };
		const word = { met: __("Met"), miss: __("Not met"), open: __("No target yet") };
		const title = d.report_weekday ? __("{0}'s targets", [esc(d.report_weekday)]) : __("Today's targets");
		return `<section class="vx-s-targets" aria-label="${esc(title)}">
			<h2>${title} <small>${esc(t.label)} · ${__("{0} of {1} met", [t.met, t.of])}</small></h2>
			<ul>${t.items
				.map((i) => {
					const m = mark(i.met);
					return `<li class="${m}"><span class="vx-s-tick" aria-hidden="true">${sign[m]}</span><b>${esc(i.label)}</b>
						<span class="tn">${esc(i.text)}</span><span class="sr-only">${word[m]}</span></li>`;
				})
				.join("")}</ul>
		</section>`;
	}

	// Past reports (operations/daily_report.past_reports): the team's last 14 working days, one row a day; each
	// opens that day's report (read only once sent, with Request a correction; a missed day up to 7 days back
	// can still be sent, and shows as sent late). Kept open or closed across refreshes.
	function load_past() {
		const $box = $main.find(".vx-s-past");
		if (!$box.length) return;
		frappe.call({ method: "vertex_outreach.operations.daily_report.past_reports", type: "GET" }).then((r) => {
			const p = r && r.message;
			if (!p || !p.days.length) return;
			const row = (x) => {
				const day = ui.date_in_words ? moment(x.date).format("ddd D MMM") : x.date;
				const text =
					x.state === "missing"
						? x.can_send && p.can_pick_date
							? __("Not sent · send it now")
							: __("Not sent")
						: x.late_on
							? __("Sent late on {0} by {1}", [ui.uk_date(x.late_on), x.by])
							: __("Sent at {0} by {1}", [x.at, x.by]);
				const asked = x.asked ? ` <span class="vx-pill warn">${__("Correction requested")}</span>` : "";
				const dot = { on_time: "green", late: "amber", missing: "red" }[x.state];
				const open = p.can_pick_date && (x.state !== "missing" || x.can_send);
				return `<li><span class="vx-s-dot ${dot}" aria-hidden="true"></span><b>${esc(day)}</b>
					${open ? `<button type="button" class="vx-s-link-btn" data-report-day="${esc(x.date)}">${esc(text)}</button>` : `<span>${esc(text)}</span>`}${asked}</li>`;
			};
			state.past_html = `<details ${state.past_open ? "open" : ""}><summary><h2 id="vx-s-past-h">${__("Past reports")}</h2></summary>
				<ul class="vx-s-past-list">${p.days.map(row).join("")}</ul></details>`;
			$box.html(state.past_html).prop("hidden", false);
			if (p.can_pick_date) {
				const prev = p.days.find((x) => x.date < frappe.datetime.get_today());
				const $days = $main.find(".vx-s-days").empty();
				if (prev) $days.append(`<button type="button" class="vx-s-link-btn" data-report-day="${esc(prev.date)}">‹ ${__("Yesterday")}</button>`);
				const earliest = p.days[p.days.length - 1].date;
				ui.uk_date_input({ value: "", min: earliest, max: frappe.datetime.get_today(), label: __("Pick a day"), on_change: (iso) => iso && open_report(iso) }).$el.addClass("vx-s-day-pick").appendTo($days);
			}
		});
	}
	function open_report(date) {
		state.view = "report";
		vertex_outreach.daily_report($main, { date, on_back: () => load() });
	}

	// "Today's report: ..." on a working day; on a weekend the last working day's ("Friday's
	// report: ..."), since weekends never count as missing
	// "Sent by Gilbert at 17:05": the team's report counts once, whoever of the pair sent it
	function report_line(d, sent) {
		const when = d.report_by ? __("Sent by {0} at {1}", [esc(d.report_by), esc(d.report_at)]) : __("Sent at {0}", [esc(d.report_at)]);
		if (d.report_weekday) {
			return sent ? __("{0}'s report: {1}", [esc(d.report_weekday), when]) : __("{0}'s report: Not sent", [esc(d.report_weekday)]);
		}
		return sent ? __("Today's report: {0}", [when]) : __("Today's report: Not sent yet");
	}

	// Team standings (team leads): this week's place and name of every team; only our own team
	// shows its progress. Tapping it shows the places for meetings, SLAs and portal.
	const ZONE_TEXT = { green: __("On track"), amber: __("Last, but on pace"), red: __("Last place") };

	function load_standings() {
		const $box = $main.find(".vx-s-standings");
		if (!$box.length) return;
		frappe
			.call({ method: "vertex_outreach.operations.standings.my_work_standings" })
			.then((r) => {
				const s = r && r.message;
				if (!s) return $box.remove();
				$box.html(standings_html(s));
			});
	}

	let pace = null;
	function place_html(p) {
		const zone = p.zone ? `<span class="vx-s-zone ${p.zone}" aria-hidden="true"></span>` : `<span class="vx-s-zone" aria-hidden="true"></span>`;
		const progress = p.mine && p.progress && p.progress.length
			? `<small>${p.progress.map((g) => esc(__("{0} {1} of {2}", [g.label, g.actual, g.target]))).join(" · ")}</small>`
			: "";
		// the compact race: a place badge (1st–4th), the zone colour, and only the own team's bar against the pace
		const track = p.mine && p.percent != null
			? `<a class="vx-s-race-track" href="/app/ops-dashboard" title="${esc(__("Open the race and its records"))}"
				aria-label="${esc(__("Open the race and its records"))}"><i class="${esc(p.pace_zone || p.zone || "green")}" style="width:${p.percent}%"></i>${pace != null ? `<b style="left:${pace}%"></b>` : ""}</a>`
			: "";
		return `<li class="${p.mine ? "mine" : ""}" ${p.mine ? 'aria-current="true"' : ""}>
			<b class="vx-s-pos vx-place ${p.position && p.position <= 4 ? `p${p.position}` : ""}">${esc(p.position_label)}</b>${zone}
			<span class="vx-s-team">${esc(p.label)}${p.mine ? ` <em>${__("Your team")}</em>` : ""}${progress}${track}</span>
			${p.zone ? `<span class="sr-only">${esc(ZONE_TEXT[p.zone] || "")}</span>` : ""}
		</li>`;
	}

	function standings_html(s) {
		pace = s.pace;
		if (!s.show) return `<p class="vx-s-empty vx-muted">${__("Standings start once goals are set")}</p>`;
		const more = s.metrics
			.map((m) => `<div class="vx-s-metric"><h3>${esc(m.label)}</h3><ol class="vx-s-places sm">${m.rows.map(place_html).join("")}</ol></div>`)
			.join("");
		return `<button type="button" class="vx-s-standings-head" aria-expanded="false">
				<span><b>${__("Team standings")}</b> <small>${__("This week")}</small></span><span class="vx-s-chev" aria-hidden="true">▾</span>
			</button>
			${s.me_line ? `<p class="vx-s-me">${esc(s.me_line)}</p>` : ""}
			<ol class="vx-s-places">${s.rows.map(place_html).join("")}</ol>
			<div class="vx-s-standings-more" hidden>${more}</div>`;
	}

	$main.on("click", ".vx-s-standings-head", function () {
		const open = $(this).attr("aria-expanded") === "true";
		$(this).attr("aria-expanded", String(!open));
		$main.find(".vx-s-standings-more").prop("hidden", open);
	});

	function bar(line) {
		return `<div class="vx-s-bar-track" aria-hidden="true"><i class="${line.met ? "met" : ""}" style="width:${line.percent}%"></i></div>`;
	}

	function goal_html(g) {
		const m = g.main;
		const others = g.others
			.map((o) => `<li><span>${esc(o.label)}: ${__("{0} of {1}", [o.actual, o.target])} <small>${__("this {0}", [esc(o.period)])}</small></span>${bar(o)}</li>`)
			.join("");
		return `<section class="vx-s-goal">
			<button type="button" class="vx-s-goal-line" aria-expanded="false" ${others ? "" : "disabled"}>
				<span class="vx-s-goal-text"><b>${esc(m.label)}: ${__("{0} of {1}", [m.actual, m.target])}</b>
					<small>${__("this {0}", [esc(m.period)])}</small></span>
				${g.place ? `<span class="vx-s-place">${esc(g.place)}</span>` : ""}
				${bar(m)}
			</button>
			${others ? `<ul class="vx-s-goal-more" hidden><li class="vx-s-small">${__("Other goals for {0}", [esc(g.label || g.team)])}</li>${others}</ul>` : ""}
		</section>`;
	}

	// The team's follow-up work (vertex_outreach.central): meetings needing an outcome, companies
	// assigned from the follow-up pool (they go back after 7 days without contact), Needs checking
	function work_html(w) {
		const link = (name, id) => vertex_outreach.company_link(name, id);
		const pill = (sev) => `<span class="vx-pill ${sev === "High" ? "miss" : sev === "Medium" ? "warn" : "off"}">${esc(__(sev))}</span>`;
		const parts = [];
		if (w.attention.length)
			parts.push(`<section class="vx-s-work vx-s-attention"><h2>${__("Needs your attention")}</h2>
				<p class="vx-s-small">${__("Meetings with no outcome by 10:00 UK the next working day.")}</p>
				<ul class="vx-s-list">${w.attention.map((m) => `<li><span class="vx-s-what"><span class="tn vx-id">${esc(m.vertex_id)}</span> ${link(m.company, m.lead)}
					<small>${esc(__("{0} {1}: no outcome recorded", [ui.uk_date(m.date), m.time || ""]))}</small></span></li>`).join("")}</ul></section>`);
		if (w.from_pool.length)
			parts.push(`<section class="vx-s-work"><h2>${__("Assigned to us from the pool")}</h2>
				<p class="vx-s-small">${__("Record a contact or a meeting within 7 days, or the company goes back to the pool.")}</p>
				<ul class="vx-s-list">${w.from_pool.map((c) => `<li><span class="vx-s-what"><span class="tn vx-id">${esc(c.vertex_id)}</span> ${link(c.organization, c.name)}
					<small>${esc(__("Assigned {0} · {1} days left", [ui.uk_date(c.pool_assigned_on), c.days_left]))}</small></span></li>`).join("")}</ul></section>`);
		return parts.join("");
	}

	// The one To do (central/todo.py), right after the greeting: one card per company, name first, with
	// its questions, its next journey step, a no-show or an SLA waiting; chips filter it; 10 at a time
	function todo_count_text(n) {
		return n === 1 ? __("1 company to do") : __("{0} companies to do", [n]);
	}

	function todo_card_html(c) {
		const due = c.due_words ? `<small class="${c.overdue ? "vx-bad" : "vx-muted"}">${c.overdue ? __("Overdue since {0}", [esc(c.due_words)]) : __("Due {0}", [esc(c.due_words)])}</small>` : "";
		const ns = c.no_show
			? `<div class="vx-td-line"><b>${__("No-show on {0}", [esc(ui.uk_date(c.no_show.date))])}</b>
				<div class="vx-row-btns"><button type="button" class="vx-s-btn" data-td-rebook="${esc(c.id)}">${__("Rebooked")}</button>
				${c.journey && c.journey.signed ? "" : `<button type="button" class="vx-s-btn ghost" data-td-no="${esc(c.id)}">${__("Not interested")}</button>`}
				<button type="button" class="vx-s-btn ghost" data-td-later="${esc(c.id)}">${__("Try again later")}</button></div></div>`
			: "";
		const sla = c.sla_waiting
			? `<div class="vx-td-line"><b>${__("SLA sent, no reply yet")}</b>
				<div class="vx-row-btns"><button type="button" class="vx-s-btn" data-td-chased="${esc(c.id)}">${__("Chased")}</button>
				<button type="button" class="vx-s-btn ghost" data-td-signed="${esc(c.id)}">${__("Signed")}</button>
				<button type="button" class="vx-s-btn ghost" data-td-no="${esc(c.id)}">${__("Not interested")}</button></div></div>`
			: "";
		// the journey's own buttons, except where the no-show or SLA line already asks the question
		const j = c.journey && (c.no_show || c.sla_waiting) ? { ...c.journey, next: null } : c.journey;
		return `<li class="vx-td-card" data-td="${esc(c.id)}">
			<div class="vx-td-head">${vertex_outreach.company_link(c.company, c.id)} ${vertex_outreach.stage_pill(c.stage)}${vertex_outreach.whatsapp_badge({ stage: c.stage, whatsapp_group: c.whatsapp })} ${due}
				${c.vertex_id ? `<small class="tn vx-id">${esc(c.vertex_id)}</small>` : ""}</div>
			${ns}${sla}
			${c.hide_step ? "" : `<div class="vx-td-journey" data-td-journey="${esc(c.id)}">${vertex_outreach.journey_html(j, true)}</div>`}
			${c.questions.length ? vertex_outreach.checks_list_html(c.questions, { company: false }) : ""}
		</li>`;
	}

	function resolved_html() {
		const now = Date.now();
		state.resolved = state.resolved.filter((r) => now - r.at < UNDO_MS);
		if (!state.resolved.length) return "";
		return `<div class="vx-td-resolved" aria-label="${__("Recently resolved")}"><b>${__("Recently resolved")}</b>
			<ul>${state.resolved
				.map((r) => `<li>${esc(r.message)} <button type="button" class="vx-link" data-chk-undo="${esc(r.name)}">${__("Undo")}</button></li>`)
				.join("")}</ul></div>`;
	}

	function todo_html(t) {
		const chips = t.chips
			.filter((c) => c.count || c.key === t.chip)
			.map((c) => `<button type="button" class="vx-chip ${c.key === t.chip ? "on" : ""}" data-td-chip="${esc(c.key)}" aria-pressed="${c.key === t.chip}">${esc(c.label)} <span class="tn">${c.count}</span></button>`)
			.join("");
		const all = `<button type="button" class="vx-chip ${t.chip ? "" : "on"}" data-td-chip="" aria-pressed="${!t.chip}">${__("All")} <span class="tn">${t.all}</span></button>`;
		const list = t.cards.length
			? `<ul class="vx-s-list vx-td-list">${t.cards.map(todo_card_html).join("")}</ul>`
			: `<p class="vx-s-empty">${t.chip ? __("Nothing here. Pick another filter or All.") : __("Nothing to do right now. New follow-ups appear here after each meeting.")}</p>`;
		return `<h2 id="vx-s-todo-h">${__("To do")} <span class="vx-cp-count" data-answer-count>${t.all}</span></h2>
			<div class="vx-chips" role="group" aria-label="${__("Filter")}">${all}${chips}</div>
			${resolved_html()}
			${list}
			${t.more ? `<button type="button" class="vx-s-btn vx-s-more" data-td-more>${esc(__("Show {0} more", [Math.min(ANSWERS_PAGE, t.more)]))}</button>` : ""}`;
	}

	// Load (or refresh in place) the To do: same filter, same number shown, so nothing jumps
	function fetch_todo() {
		return frappe.call({ method: T + "get_todo", args: { chip: state.todo_chip || "", start: 0, limit: state.todo_shown }, type: "GET" });
	}
	// pending: a request already on its way (the first load asks for the To do alongside the page)
	function load_todo(pending) {
		const $box = $main.find(".vx-s-todo");
		if (!$box.length) return Promise.resolve();
		return (pending || fetch_todo())
			.then((r) => {
				const t = r && r.message;
				if (!t || t.operations) return $box.remove();
				state.todo = t;
				if ($box.find(".modal.show").length || document.querySelector(".modal.show")) return; // never under an open dialog
				$main.find(".vx-s-todo").html(todo_html(t));
				const $link = $main.find("[data-answer-link]");
				$link.text(todo_count_text(t.all)).prop("hidden", !t.all);
				if (t.all) $(".vx-nav-count").contents().first().replaceWith(String(t.all));
				else $(".vx-nav-count").remove();
			});
	}
	$main.on("click", "[data-td-chip]", function () {
		state.todo_chip = this.dataset.tdChip || null;
		state.todo_shown = ANSWERS_PAGE;
		ui.busy(this, () => load_todo());
	});
	$main.on("click", "[data-td-more]", function () {
		state.todo_shown += ANSWERS_PAGE;
		ui.busy(this, () => load_todo());
	});
	const todo_card = (id) => ((state.todo && state.todo.cards) || []).find((c) => c.id === id) || {};
	const J = "vertex_outreach.central.journey.";
	const todo_call = (btn, method, args) =>
		ui.busy(btn, () => frappe.call({ method, args }).then((r) => {
			const x = r && r.message;
			if (x && x.message) toast(x.message);
			$(document).trigger("vx:company-changed", [args.lead, method]);
			return load_todo();
		}));
	$main.on("click", "[data-td-rebook]", function () {
		const c = todo_card(this.dataset.tdRebook);
		vertex_outreach.log_meeting({ ...(c.for_log_meeting || {}), meeting_type: "Follow-up" }, () => load_todo());
	});
	$main.on("click", "[data-td-later]", function () {
		todo_call(this, J + "snooze", { lead: this.dataset.tdLater });
	});
	$main.on("click", "[data-td-no]", function () {
		const btn = this;
		frappe.confirm(__("Mark {0} not interested? It moves to Declined.", [esc(todo_card(btn.dataset.tdNo).company || "")]), () =>
			todo_call(btn, J + "not_interested", { lead: btn.dataset.tdNo })
		);
	});
	$main.on("click", "[data-td-chased]", function () {
		todo_call(this, T + "sla_chased", { lead: this.dataset.tdChased });
	});
	$main.on("click", "[data-td-signed]", function () {
		const lead = this.dataset.tdSigned;
		const d = new frappe.ui.Dialog({
			title: __("SLA signed"),
			fields: [{ fieldname: "win_date", fieldtype: "Date", label: __("Signed on"), default: frappe.datetime.get_today(), reqd: 1 }],
			primary_action_label: __("Save"),
			primary_action(v) {
				todo_call(d.get_primary_btn(), J + "do_next_step", { lead, step: "SLA signed", win_date: v.win_date }).then(() => d.hide());
			},
		});
		ui.dialog(d).show();
	});
	// the journey buttons on each card (Next step, Snooze, Not interested): the card's company
	const card_of = (el) => $(el).closest("[data-td-journey]").attr("data-td-journey") || null;
	vertex_outreach.bind_journey(
		$main,
		card_of,
		(el) => ({ ...(todo_card(card_of(el)).for_log_meeting || {}), meeting_type: "Second" }),
		() => load_todo()
	);
	$main.on("click", "[data-answer-link]", (e) => {
		e.preventDefault();
		const el = document.getElementById("vx-s-todo");
		if (el) {
			el.scrollIntoView({ block: "start" });
			const first = el.querySelector("button");
			if (first) first.focus({ preventScroll: true });
		}
	});
	// each answer goes on "Recently resolved" with Undo for 10 minutes; the card list refreshes in place
	$(document).off("vx:check-answered.mywork").on("vx:check-answered.mywork", (e, name, message) => {
		state.resolved.unshift({ name, message, at: Date.now() });
	});
	$(document).off("vx:check-undone.mywork").on("vx:check-undone.mywork", (e, name) => {
		state.resolved = state.resolved.filter((r) => r.name !== name);
	});
	vertex_outreach.bind_checks(
		$main,
		(name) => ((state.todo && state.todo.cards) || []).flatMap((c) => c.questions).find((q) => q.name === name),
		() => load_todo()
	);
	$main.on("click", "a.vx-co-link", function (e) {
		if (e.ctrlKey || e.metaKey) return;
		e.preventDefault();
		vertex_outreach.open_company(new URL(this.href).searchParams.get("id"));
	});

	function recent_html(rows) {
		if (!rows.length) return `<p class="vx-s-empty">${__("Nothing added today or yesterday.")}</p>`;
		return `<ul class="vx-s-list">${rows
			.map(
				(e, i) => `<li>
					<span class="vx-s-what">${esc(e.text)}${e.note ? `<small>${esc(e.note)}</small>` : ""}</span>
					${e.undo ? `<button type="button" class="vx-s-btn ghost" data-undo="${i}">${__("Undo")}</button>` : ""}
					${e.ask ? `<button type="button" class="vx-s-btn ghost" data-ask="${i}">${__("Ask Operations to correct it")}</button>` : ""}
					${e.view ? `<button type="button" class="vx-s-btn ghost" data-view="${i}">${__("View")}</button>` : ""}
				</li>`
			)
			.join("")}</ul>`;
	}

	$main.on("click", ".vx-s-goal-line", function () {
		const open = $(this).attr("aria-expanded") === "true";
		$(this).attr("aria-expanded", String(!open));
		$main.find(".vx-s-goal-more").prop("hidden", open);
	});
	$main.on("click", "[data-act=upload]", () => $main.find(".vx-s-file").trigger("click"));
	$main.on("change", ".vx-s-file", function () {
		const file = this.files && this.files[0];
		this.value = "";
		if (file) upload(file);
	});
	$main.on("click", "[data-act=mark]", () => render_mark());
	// <details> toggle doesn't bubble: the click on its summary comes just before it opens or closes
	$main.on("click", ".vx-s-past summary", function () {
		const open = !this.parentElement.open;
		state.past_open = open;
		if (state.past_html) state.past_html = state.past_html.replace(/^<details[^>]*>/, `<details ${open ? "open" : ""}>`);
	});
	$main.on("click", "[data-report-day]", function () {
		open_report(this.dataset.reportDay);
	});
	$main.on("click", "[data-act=report]", () => {
		state.view = "report";
		vertex_outreach.daily_report($main, { on_back: () => load() });
	});
	$main.on("click", "[data-act=meeting]", () => vertex_outreach.log_meeting({}, load));
	$main.on("click", "[data-undo]", function () {
		const e = state.home.recent[Number(this.dataset.undo)];
		$(this).prop("disabled", true);
		call("undo", { kind: e.kind, id: e.id }).then((r) => {
			if (r) toast(r.message);
			load();
		});
	});
	// a win past its undo window: what's wrong goes to Operations' Needs attention
	$main.on("click", "[data-ask]", function () {
		const e = state.home.recent[Number(this.dataset.ask)];
		const d = new frappe.ui.Dialog({
			title: __("Ask Operations to correct it"),
			fields: [
				{ fieldtype: "HTML", options: `<p>${esc(e.text)}</p>` },
				{ fieldname: "details", fieldtype: "Small Text", label: __("What's wrong with it?"), reqd: 1 },
			],
			primary_action_label: __("Send to Operations"),
			primary_action(v) {
				ui.busy(d.get_primary_btn(), () =>
					frappe.call({ method: "vertex_outreach.operations.wins.ask_to_correct_win", args: { name: e.id, details: v.details } }).then((r) => r && r.message)
				).then((r) => {
					if (!r) return;
					d.hide();
					toast(r.message);
					load();
				});
			},
		});
		d.show();
	});
	$main.on("click", "[data-view]", function () {
		const e = state.home.recent[Number(this.dataset.view)];
		const d = upload_dialog();
		poll(d, e.id);
	});

	// Upload today's report
	// ---------------------

	function upload_dialog() {
		const d = ui.dialog(new frappe.ui.Dialog({ title: __("Upload today's report"), fields: [{ fieldtype: "HTML", fieldname: "body" }] }));
		d.fields_dict.body.$wrapper.html(`<div class="vx-s-upload">
			<div class="vx-s-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><i style="width:0%"></i></div>
			<p class="vx-s-upload-text">${__("Uploading…")}</p>
			<ul class="vx-s-fix"></ul>
			<p class="vx-s-small"><a href="${TEMPLATE_URL}">${__("Download the template")}</a></p>
		</div>`);
		d.show();
		return d;
	}

	function progress(d, pct, text) {
		const $w = d.fields_dict.body.$wrapper;
		$w.find(".vx-s-progress").attr("aria-valuenow", pct).find("i").css("width", `${pct}%`);
		if (text) $w.find(".vx-s-upload-text").text(text);
	}

	function upload(file) {
		const d = upload_dialog();
		const form = new FormData();
		form.append("file", file, file.name);
		form.append("is_private", 1);
		form.append("folder", "Home");
		const xhr = new XMLHttpRequest();
		xhr.open("POST", "/api/method/upload_file");
		xhr.setRequestHeader("Accept", "application/json");
		xhr.setRequestHeader("X-Frappe-CSRF-Token", frappe.csrf_token);
		xhr.upload.onprogress = (e) => e.lengthComputable && progress(d, Math.round((60 * e.loaded) / e.total));
		xhr.onerror = () => progress(d, 0, __("The file could not be uploaded. Check your connection and try again."));
		xhr.onload = () => {
			let url = null;
			try {
				url = JSON.parse(xhr.responseText).message.file_url;
			} catch (e) {
				url = null;
			}
			if (xhr.status !== 200 || !url) return progress(d, 0, __("The file could not be uploaded. Try again."));
			progress(d, 65, __("Reading your file…"));
			call("upload_report", { file_url: url }).then((r) => r && poll(d, r.upload));
		};
		xhr.send(form);
	}

	function poll(d, name, tries = 0) {
		call("upload_result", { upload: name }).then((r) => {
			if (!r) return;
			if (!r.done) {
				progress(d, Math.min(95, 70 + tries * 3), r.text);
				setTimeout(() => d.display && poll(d, name, tries + 1), 1500);
				return;
			}
			progress(d, 100, r.text);
			d.fields_dict.body.$wrapper
				.find(".vx-s-fix")
				.html(r.fix.map((f) => `<li>${esc(__("Row {0}: {1}", [f.row, f.reason]))}</li>`).join(""));
			d.fields_dict.body.$wrapper.find(".vx-s-upload-text").toggleClass("ok", !!r.ok);
			if (state.view === "home") load();
		});
	}

	// Mark SLAs and portal
	// --------------------

	const TABS = [
		["companies", __("Companies we've met")],
		["paste", __("Paste a list")],
		["add", __("Company not in the list?")],
	];

	function render_mark() {
		state.view = "mark";
		$main.html(`
			<div class="vx-s-head">
				<button type="button" class="vx-s-btn ghost vx-s-back">← ${__("Back")}</button>
				<h1>${__("Mark SLAs and portal")}</h1>
			</div>
			<div class="vx-s-tabs" role="tablist">${TABS.map(
				([key, label]) => `<button type="button" role="tab" id="vx-tab-${key}" data-tab="${key}" aria-selected="${key === state.tab}" tabindex="${key === state.tab ? 0 : -1}">${esc(label)}</button>`
			).join("")}</div>
			<div class="vx-s-panel" role="tabpanel"></div>`);
		show_tab(state.tab);
	}

	function show_tab(tab) {
		state.tab = tab;
		$main.find("[role=tab]").each(function () {
			const on = this.dataset.tab === tab;
			$(this).attr({ "aria-selected": on, tabindex: on ? 0 : -1 });
		});
		const $panel = $main.find(".vx-s-panel").attr("aria-labelledby", `vx-tab-${tab}`).empty();
		({ companies: companies_tab, paste: paste_tab, add: add_tab })[tab]($panel);
	}

	$main.on("click", ".vx-s-back", () => load());
	$main.on("click", "[role=tab]", function () {
		show_tab(this.dataset.tab);
	});
	$main.on("keydown", "[role=tab]", function (e) {
		const keys = TABS.map((t) => t[0]);
		const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
		if (!step) return;
		const next = keys[(keys.indexOf(this.dataset.tab) + step + keys.length) % keys.length];
		show_tab(next);
		$main.find(`[data-tab=${next}]`).trigger("focus");
	});

	const short_date = (value, today) => (value === today ? __("Today") : ui.uk_date(value));

	// (a) the companies we've met
	function companies_tab($panel) {
		const list = { search: "", stage: "all", start: 0, rows: [], dates: {}, data: null };
		$panel.html(`<div class="vx-s-filters">
				<label class="vx-s-field"><span>${__("Search")}</span><input type="search" class="vx-s-search" placeholder="${__("Name, email or WhatsApp")}"></label>
				<label class="vx-s-field"><span>${__("Stage")}</span><select class="vx-s-stage"><option value="all">${__("All stages")}</option></select></label>
			</div>
			<ul class="vx-s-list vx-s-companies"></ul>
			<p class="vx-s-small vx-s-count"></p>
			<button type="button" class="vx-s-btn vx-s-more" hidden>${__("Show more")}</button>`);
		const $list = $panel.find(".vx-s-companies");

		function fetch(append) {
			call("team_companies", { search: list.search, stage: list.stage, start: list.start }).then((d) => {
				if (!d) return;
				list.data = d;
				list.rows = append ? list.rows.concat(d.companies) : d.companies;
				const $stage = $panel.find(".vx-s-stage");
				if ($stage.children().length === 1) {
					for (const s of d.stages) $stage.append(`<option value="${esc(s.value)}">${esc(s.label)}</option>`);
				}
				draw();
			});
		}

		function draw() {
			const d = list.data;
			$list.html(
				list.rows.length
					? list.rows.map((c, i) => company_row(c, i, list.dates[c.lead] || d.today, d)).join("")
					: `<li class="vx-s-empty">${list.search ? __("No company matches “{0}”.", [esc(list.search)]) : __("Your team has no meetings yet.")}</li>`
			);
			$panel.find(".vx-s-count").text(d.total ? __("Showing {0} of {1}", [list.rows.length, d.total]) : "");
			$panel.find(".vx-s-more").prop("hidden", list.rows.length >= d.total);
		}

		function win_button(c, i, type, credit) {
			const label = type === SLA ? __("SLA signed") : __("Portal given");
			if (credit && credit.state === "done") return `<span class="vx-s-tick">${ui.ICONS.check}${esc(label)}</span>`;
			if (credit && credit.state === "needs_sla")
				return `<button type="button" class="vx-s-btn" disabled title="${__("Needs SLA first")}">${esc(label)}<small>${__("SLA first")}</small></button>`;
			if (credit && credit.state === "other") return "";
			return `<button type="button" class="vx-s-btn pri" data-mark="${i}" data-type="${type}">${esc(label)}</button>`;
		}

		function company_row(c, i, date, d) {
			const others = [c.sla, c.portal].filter((x) => x && x.state === "other");
			return `<li class="vx-s-co">
				<div class="vx-s-what"><b>${vertex_outreach.company_link(c.company, c.lead)}</b>
					<small>${c.last_meeting ? __("Last met {0}", [ui.uk_date(c.last_meeting)]) : ""} · ${esc(c.stage)}</small>
					${(c.also_met_by || []).length ? `<small class="vx-s-also">${esc(__("Also met by: {0}", [c.also_met_by.join(", ")]))}</small>` : ""}
					${others
						.map(
							(o) => `<small class="vx-s-other">${esc(o.text)} ·
								<button type="button" class="vx-s-linkbtn" data-ask="${i}" data-type="${o === c.sla ? SLA : PORTAL}">${__("Ask Operations to check")}</button></small>`
						)
						.join("")}
				</div>
				<div class="vx-s-acts">
					${win_button(c, i, SLA, c.sla)}
					${win_button(c, i, PORTAL, c.portal)}
					<span class="vx-s-pop-wrap">
						<button type="button" class="vx-s-btn ghost" data-date="${i}" aria-haspopup="true" aria-expanded="false"
							aria-label="${__("Date: {0}. Change the date", [short_date(date, d.today)])}">${short_date(date, d.today)} ▾</button>
					</span>
				</div>
			</li>`;
		}

		let timer = null;
		$panel.on("input", ".vx-s-search", function () {
			clearTimeout(timer);
			timer = setTimeout(() => {
				list.search = this.value.trim();
				list.start = 0;
				fetch(false);
			}, 300);
		});
		$panel.on("change", ".vx-s-stage", function () {
			list.stage = this.value;
			list.start = 0;
			fetch(false);
		});
		$panel.on("click", ".vx-s-more", () => {
			list.start = list.rows.length;
			fetch(true);
		});
		$panel.on("click", "[data-date]", function () {
			const c = list.rows[Number(this.dataset.date)];
			const $wrap = $(this).parent();
			const open = $wrap.find(".vx-s-pop").length;
			$panel.find(".vx-s-pop").remove();
			$panel.find("[data-date]").attr("aria-expanded", "false");
			if (open) return;
			$(this).attr("aria-expanded", "true");
			const d = list.data;
			const $pop = $(`<div class="vx-s-pop" role="dialog" aria-label="${__("Date")}">
				<label class="vx-s-field"><span>${__("Date it happened")}</span></label></div>`).appendTo($wrap);
			const input = ui.uk_date_input({
				value: list.dates[c.lead] || d.today,
				min: d.earliest,
				max: d.today,
				label: __("Date it happened"),
				on_change: (iso) => {
					list.dates[c.lead] = iso;
					draw();
				},
			});
			input.$el
				.appendTo($pop.find("label"))
				.trigger("focus")
				.on("keydown", (e) => {
					if (e.key === "Escape") draw();
					if (e.key === "Enter") input.$el.trigger("change");
				});
		});
		$panel.on("click", "[data-mark]", function () {
			const c = list.rows[Number(this.dataset.mark)];
			const type = this.dataset.type;
			ui.busy(this, () => call("mark", { lead: c.lead, win_type: type, win_date: list.dates[c.lead] || list.data.today })).then((r) => {
				if (!r) return draw();
				toast(r.message, r.ok);
				if (r.state === "done" || r.state === "sent") {
					c[type === SLA ? "sla" : "portal"] = { state: "done" };
					if (type === SLA && c.portal && c.portal.state === "needs_sla") c.portal = null;
				} else if (r.state === "other") {
					c[type === SLA ? "sla" : "portal"] = { state: "other", text: r.message };
				}
				draw();
			});
		});
		$panel.on("click", "[data-ask]", function () {
			const c = list.rows[Number(this.dataset.ask)];
			ask_operations(this.dataset.type, (reason) =>
				ui.busy(this, () => call("ask_operations", { lead: c.lead, win_type: this.dataset.type, win_date: list.dates[c.lead] || list.data.today, reason })).then((r) => {
					if (r) toast(r.message, r.ok);
					fetch(false);
				})
			);
		});
		fetch(false);
	}

	function ask_operations(type, send) {
		const d = ui.dialog(
			new frappe.ui.Dialog({
				title: __("Ask Operations to check"),
				fields: [
					{
						fieldtype: "Small Text",
						fieldname: "reason",
						label: __("Why should it count for you? (optional)"),
					},
				],
				primary_action_label: __("Send"),
				primary_action(values) {
					d.hide();
					send(values.reason || "");
				},
			})
		);
		d.show();
	}

	// (b) a pasted list
	function paste_tab($panel) {
		const today = frappe.datetime.get_today();
		const bulk = { rows: [], type: SLA, date: today, totals: { saved: 0, sent: 0, needs: 0 }, merged: "" };
		$panel.html(`<label class="vx-s-field"><span>${__("One company per line: its name, email or WhatsApp number in any order (columns copied from a spreadsheet work too)")}</span>
				<textarea class="vx-s-paste" rows="7"></textarea></label>
			<div class="vx-s-filters">
				<div class="vx-s-field"><span>${__("What happened")}</span><div class="vx-s-seg-slot"></div></div>
				<label class="vx-s-field vx-s-bulk-date-slot"><span>${__("Date")}</span></label>
			</div>
			<button type="button" class="vx-s-btn pri vx-s-check">${__("Check list")}</button>
			<div class="vx-s-preview"></div>`);
		$panel.find(".vx-s-seg-slot").append(
			ui.segmented(
				[
					[SLA, __("SLA signed")],
					[PORTAL, __("Portal given")],
				],
				bulk.type,
				(v) => {
					bulk.type = v;
					if (bulk.rows.length) check(lines_payload());
				},
				__("What happened")
			)
		);
		const $preview = $panel.find(".vx-s-preview");
		const STATUS_PILL = { ready: "in", already: "off", other_team: "warn", not_found: "miss", many: "warn", needs_sla: "warn", twice: "off", unreadable: "miss" };

		function lines_payload() {
			return bulk.rows.map((r) => ({ line: r.line, parsed: r.parsed || null, pick: r.pick || null, add: r.add || null }));
		}

		function check(lines) {
			const args = lines ? { lines: JSON.stringify(lines), win_type: bulk.type } : { text: $panel.find(".vx-s-paste").val(), win_type: bulk.type };
			call("bulk_check", args, { freeze: true }).then((r) => {
				if (!r) return;
				const old = Object.fromEntries(bulk.rows.map((x) => [x.line, x]));
				// a line not found starts with the details found on it (Add all not found)
				bulk.rows = r.rows.map((x) => ({ ...x, pick: (old[x.line] || {}).pick, add: (old[x.line] || {}).add || (x.understood && { ...x.understood.add }) }));
				if (!lines) bulk.merged = r.merged_text || "";
				draw();
			});
		}

		function draw() {
			const ready = bulk.rows.filter((r) => r.status === "ready").length;
			const adds = bulk.rows.filter(addable).length;
			const ask = bulk.rows.filter((r) => r.status === "not_found" && !addable(r)).length;
			const others = bulk.rows.filter((r) => r.status === "other_team").length;
			const t = bulk.totals;
			$preview.html(`
				${t.saved || t.sent || t.needs ? `<p class="vx-s-result" role="status">${esc(summary(t))}</p>` : ""}
				${bulk.merged ? `<p class="vx-s-small" role="status">${esc(bulk.merged)}</p>` : ""}
				<ul class="vx-s-list">${bulk.rows.map((r, i) => preview_row(r, i)).join("")}</ul>
				${ask ? `<p class="vx-s-small vx-muted">${ask === 1 ? __("1 line needs an email or WhatsApp number first") : __("{0} lines need an email or WhatsApp number first", [ask])}</p>` : ""}
				<div class="vx-s-row">
					<button type="button" class="vx-s-btn pri vx-s-save" ${ready + adds ? "" : "disabled"}>${save_label(ready, adds)}</button>
					${others ? `<button type="button" class="vx-s-btn vx-s-send">${__("Send {0} to Operations to check", [others])}</button>` : ""}
				</div>`);
		}

		const addable = (r) => r.status === "not_found" && r.add && (r.add.email || r.add.whatsapp) && !ui.needs_country(r.add);
		// "Save 5 ready and add 2 not found": the missing companies are added in the same click
		function save_label(ready, adds) {
			return adds ? __("Save {0} ready and add {1} not found", [ready, adds]) : __("Save {0} ready", [ready]);
		}

		function summary(t) {
			const parts = [__("Saved {0}", [t.saved])];
			if (t.sent) parts.push(__("{0} sent to Operations", [t.sent]));
			if (t.needs) parts.push(t.needs === 1 ? __("1 needs details") : __("{0} need details", [t.needs]));
			return parts.join(", ");
		}

		function preview_row(r, i) {
			let extra = "";
			if (r.status === "not_found") {
				const a = r.add || {};
				extra = `<div class="vx-s-inline" data-add="${i}">
					<label class="vx-s-field"><span>${__("Company name")}</span><input data-k="company" value="${esc(a.company || "")}"></label>
					<label class="vx-s-field"><span>${__("Email")}</span><input type="email" data-k="email" value="${esc(a.email || "")}"></label>
					<label class="vx-s-field"><span>${__("WhatsApp")}</span><input type="tel" data-k="whatsapp" placeholder="+256…" value="${esc(a.whatsapp || "")}"></label>
					${a.needs_country ? ui.country_input(a.country) : ""}
				</div>`;
			} else if (r.status === "many") {
				// a quick pick: each company with its email domain and country
				extra = `<div class="vx-dr-picks" role="group" aria-label="${__("Which one?")}">${r.choices
					.map((c, j) => {
						const where = [c.domain, c.country].filter(Boolean).join(" · ");
						return `<button type="button" class="vx-s-btn" data-pick="${i}" data-choice="${j}">${esc(c.company)}${where ? ` <small>${esc(where)}</small>` : ""}</button>`;
					})
					.join("")}</div>`;
			}
			const u = r.understood || {};
			const read = [u.name, u.email, u.phone].filter(Boolean).map(esc).join(" · ");
			return `<li class="vx-s-prev">
				<span class="vx-s-what"><b>${esc(r.company || r.line)}</b>${r.company && r.company !== r.line ? `<small>${esc(r.line)}</small>` : ""}${
					read ? `<small class="vx-muted">${__("Read as")}: ${read}</small>` : ""
				}${extra}</span>
				<span class="vx-pill ${STATUS_PILL[r.status] || "off"}">${esc(r.text)}</span>
			</li>`;
		}

		$panel.on("click", ".vx-s-check", () => {
			bulk.totals = { saved: 0, sent: 0, needs: 0 };
			bulk.rows = [];
			check(null);
		});
		ui.uk_date_input({
			value: today,
			min: frappe.datetime.add_days(today, -7),
			max: today,
			label: __("Date"),
			on_change: (iso) => (bulk.date = iso),
		}).$el.appendTo($panel.find(".vx-s-bulk-date-slot"));
		$panel.on("input", "[data-add] input", function () {
			const r = bulk.rows[Number($(this).closest("[data-add]").data("add"))];
			r.add = r.add || {};
			r.add[this.dataset.k] = this.value.trim();
			const ready = bulk.rows.filter((x) => x.status === "ready").length;
			const adds = bulk.rows.filter(addable).length;
			$panel.find(".vx-s-save").prop("disabled", !(ready + adds)).text(save_label(ready, adds));
		});
		$panel.on("click", "[data-pick]", function () {
			const r = bulk.rows[Number(this.dataset.pick)];
			const c = r.choices[Number(this.dataset.choice)];
			if (!c) return;
			r.pick = { lead: c.lead, signed_partner: c.signed_partner };
			check(lines_payload());
		});
		$panel.on("click", ".vx-s-save", function () {
			ui.busy(this, () => call("bulk_save", { lines: JSON.stringify(lines_payload()), win_type: bulk.type, win_date: bulk.date }, { freeze: true })).then((r) => {
				if (!r) return draw();
				bulk.totals.saved += r.saved;
				bulk.totals.needs = r.needs_details;
				for (const res of r.results) if (!res.ok && res.state !== "done") toast(res.message, false);
				for (const row of bulk.rows) if (row.status === "not_found" && r.results.some((x) => x.line === row.line && x.ok)) row.add = null;
				toast(summary(bulk.totals));
				check(lines_payload());
			});
		});
		$panel.on("click", ".vx-s-send", function () {
			const btn = this;
			ask_operations(bulk.type, (reason) =>
				ui.busy(btn, () => call("bulk_send", { lines: JSON.stringify(lines_payload()), win_type: bulk.type, win_date: bulk.date, reason }, { freeze: true })).then((r) => {
					if (!r) return;
					bulk.totals.sent += r.sent;
					toast(summary(bulk.totals));
					check(lines_payload());
				})
			);
		});
	}

	// (c) a company not in the list
	function add_tab($panel) {
		const today = frappe.datetime.get_today();
		let type = SLA;
		$panel.html(`<p class="vx-s-small">${__("Add the company with its email or WhatsApp number, so it is never added twice.")}</p>
			<div class="vx-s-form">
				<label class="vx-s-field"><span>${__("Company name")}</span><input class="vx-s-in" data-k="company" autocomplete="off"></label>
				<label class="vx-s-field"><span>${__("Email")}</span><input type="email" class="vx-s-in" data-k="email"></label>
				<label class="vx-s-field"><span>${__("WhatsApp (with the country code)")}</span><input type="tel" class="vx-s-in" data-k="whatsapp" placeholder="+256…"></label>
				<div class="vx-s-field"><span>${__("What happened")}</span><div class="vx-s-seg-slot"></div></div>
				<label class="vx-s-field vx-s-date-slot"><span>${__("Date")}</span></label>
			</div>
			<div class="vx-s-similar"></div>
			<button type="button" class="vx-s-btn pri vx-s-add">${__("Save")}</button>`);
		$panel.find(".vx-s-seg-slot").append(
			ui.segmented(
				[
					[SLA, __("SLA signed")],
					[PORTAL, __("Portal given")],
				],
				type,
				(v) => (type = v),
				__("What happened")
			)
		);
		const date = ui.uk_date_input({ value: today, min: frappe.datetime.add_days(today, -7), max: today, label: __("Date") });
		date.$el.appendTo($panel.find(".vx-s-date-slot"));
		const values = () => {
			const v = { win_date: date.get() || today };
			$panel.find(".vx-s-in").each(function () {
				v[this.dataset.k] = this.value.trim();
			});
			return v;
		};
		function save(extra = {}) {
			const v = { ...values(), ...extra };
			if (!extra.lead && !extra.signed_partner && !v.email && !v.whatsapp) return toast(__("Add an email or a WhatsApp number."), false);
			ui.busy($panel.find(".vx-s-add, .vx-s-none, [data-same]"), () => call("add_company", { win_type: type, values: JSON.stringify(v) }, { freeze: true })).then((r) => {
				if (!r) return;
				const $similar = $panel.find(".vx-s-similar").empty();
				if (r.state === "similar") {
					$similar.html(`<p><b>${esc(r.message)}</b></p><ul class="vx-s-list">${r.similar
						.map((s, i) => `<li><span class="vx-s-what">${esc(s.company)}<small>${esc(s.contact || "")}</small></span>
							<button type="button" class="vx-s-btn" data-same="${i}">${__("Yes, this one")}</button></li>`)
						.join("")}</ul>
						<button type="button" class="vx-s-btn ghost vx-s-none">${__("None of these, add it")}</button>`);
					$similar.data("similar", r.similar);
					return;
				}
				toast(r.message, r.ok);
				if (r.ok) $panel.find(".vx-s-in[data-k=company], .vx-s-in[data-k=email], .vx-s-in[data-k=whatsapp]").val("");
			});
		}
		$panel.on("click", ".vx-s-add", () => save());
		$panel.on("click", ".vx-s-none", () => save({ not_similar_to: values().company }));
		$panel.on("click", "[data-same]", function () {
			const s = $panel.find(".vx-s-similar").data("similar")[Number(this.dataset.same)];
			save({ lead: s.lead, signed_partner: s.signed_partner });
		});
	}

	// Loading
	// -------

	// never a grey screen: the page shows at once with placeholders, and each part fills in as it arrives
	function load() {
		const first = !state.home;
		if (first) $main.html(`<div class="vx-s-loading" aria-busy="true">${ui.skeleton(2)}${ui.skeleton(4)}</div>`);
		// the To do is asked for at the same time as the page, not after it
		const todo = first ? fetch_todo().catch(() => null) : null;
		call("get_home", {}).then((d) => {
			if (!d) return;
			state.home = d;
			vertex_outreach.live.around($main, render_home);
			load_standings();
			load_todo(todo);
			load_past();
		});
	}
	wrapper.vo_my_work_reload = () => state.home && state.view === "home" && load();
	// numbers and "Needs your answer" move by themselves (live.js), only on the home view
	vertex_outreach.live.watch("my-work", () => state.home && state.view === "home" && load());
	load();
};

frappe.pages["my-work"].on_page_show = function (wrapper) {
	if (wrapper.vo_my_work_reload) wrapper.vo_my_work_reload();
};
