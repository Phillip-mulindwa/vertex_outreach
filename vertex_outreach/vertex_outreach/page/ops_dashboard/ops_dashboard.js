// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Operations Dashboard (design/ops-dashboard-reference.html): the team race, the headline figures,
// what needs attention, meetings by day, the partner journey, and every team and person with
// meetings held (New / Second / Follow-up), no-shows, SLAs signed and portal access given for a
// day, week or month. Every number opens the records behind it. All numbers and the team scope
// come from the server (vertex_outreach.operations.dashboard and .standings).

const OPS_API = "vertex_outreach.operations.dashboard";

frappe.pages["ops-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Operations Dashboard"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const state = { date: frappe.datetime.get_today(), team: "", period: "Day", data: null };
	const MIXED = ["new", "second", "follow_up"];

	const $main = ui.shell(wrapper, page, "ops-dashboard");
	const { $when, $ctrl } = ui.top($main);

	const $team = $(`<select class="vx-select" aria-label="${__("Team")}"></select>`)
		.on("change", function () {
			state.team = this.value || "";
			load();
		})
		.appendTo($ctrl);
	const date_ctl = ui.date_control($ctrl, state.date, (value) => {
		state.date = value;
		load();
	});
	// ‹ Yesterday · Today ›: a working day back or forward, yesterday being the last working day (the server's)
	const days = { today: frappe.datetime.get_today(), yesterday: null };
	const step = (iso, dir) => {
		let d = moment(iso);
		do d = d.add(dir, "days");
		while (d.day() === 0 || d.day() === 6);
		return d.format("YYYY-MM-DD");
	};
	const go = (iso) => {
		if (!iso || iso === state.date) return;
		state.date = iso;
		date_ctl.set_value(iso);
		load();
	};
	const $days = $(`<div class="vx-day-switch" role="group" aria-label="${__("Day")}">
		<button type="button" class="vx-btn sm ghost" data-day-go="-1" aria-label="${__("Previous working day")}">‹</button>
		<button type="button" class="vx-btn sm ghost" data-day-go="yesterday">${__("Yesterday")}</button>
		<button type="button" class="vx-btn sm ghost" data-day-go="today">${__("Today")}</button>
		<button type="button" class="vx-btn sm ghost" data-day-go="1" aria-label="${__("Next working day")}">›</button>
	</div>`)
		.on("click", "[data-day-go]", function () {
			const how = this.dataset.dayGo;
			if (how === "today") return go(days.today);
			if (how === "yesterday") return go(days.yesterday || step(days.today, -1));
			const next = step(state.date, Number(how));
			if (next <= days.today) go(next);
		})
		.insertAfter(date_ctl.$input.closest(".vx-date"));
	function mark_days() {
		$days.find('[data-day-go="today"]').attr("aria-pressed", String(state.date === days.today));
		$days.find('[data-day-go="yesterday"]').attr("aria-pressed", String(state.date === days.yesterday));
		$days.find('[data-day-go="1"]').prop("disabled", state.date >= days.today);
	}
	ui.segmented(ui.PERIODS, state.period, (value) => {
		state.period = value;
		load();
	}).appendTo($ctrl);
	ui.button(__("Export"), {
		icon: "download",
		click: () => {
			const args = new URLSearchParams({ date: state.date, team: state.team, period: state.period });
			window.open(`/api/method/${OPS_API}.export_xlsx?${args}`);
		},
	})
		.attr("title", __("Export to XLSX"))
		.appendTo($ctrl);
	ui.button(__("Upload report"), { icon: "upload", primary: true, click: () => vertex_outreach.upload_report_panel(load) }).appendTo($ctrl);
	// Operations only: the server sends numbers_check to them alone
	const $numbers = ui.button(__("Check numbers"), {
		icon: "check",
		click: () => vertex_outreach.numbers_panel(state.data && state.data.numbers_check, () => load()),
	})
		.attr("title", __("Compare every number with the records"))
		.prop("hidden", true)
		.appendTo($ctrl);
	// Operations only, like the numbers check: what the re-check would close (central/recheck.py)
	const $recheck = ui.button(__("Preview re-check"), { icon: "alert", click: () => vertex_outreach.recheck_panel(() => load()) })
		.attr("title", __("Open items the records already answer"))
		.prop("hidden", true)
		.appendTo($ctrl);
	// find any company and open everything it has been through (operations/company.py)
	$(`<section class="vx-yday" aria-label="${__("Yesterday's reports")}" hidden></section>`).appendTo($main);
	vertex_outreach.company_search($(`<section class="vx-cs-bar"></section>`).appendTo($main));

	// The team race follows the dashboard's date and period; its tabs pick the metric that both the
	// headline and the lanes show
	const race = vertex_outreach.race_panel($main, { period: state.period, date: state.date, metric_tabs: true, head: render_race_head,
		// a bar opens the records behind it (the team, the tab's metric, the race's period)
		open_records: (metric, team) => show_records(metric, null, team, null) });
	// The page shell and grey placeholders show at once; each section fills when its data arrives
	const sk = (n) => ui.skeleton(n);
	const $body = $(`<div>
		<section class="vx-strip" aria-label="${__("Headline figures")}">${[1, 2, 3, 4].map(() => `<div class="vx-cell">${sk(2)}</div>`).join("")}</section>
		<section class="vx-row"><div class="vx-panel vx-att">${sk(3)}</div></section>
		<section class="vx-row vx-r2">
			<div class="vx-panel vx-meetings">${sk(5)}</div>
			<div class="vx-panel vx-journey-panel">${sk(5)}</div>
		</section>
		<section class="vx-row"><div class="vx-panel vx-teams">${sk(4)}</div></section>
		<section class="vx-row vx-cal-row" hidden><div class="vx-panel vx-cal"></div></section>
		<section class="vx-row vx-health-row" hidden><div class="vx-panel vx-health"></div></section>
		<section class="vx-row vx-gadgets-row" hidden><div class="vx-panel vx-gadgets"></div></section>
		<section class="vx-row"><div class="vx-panel vx-people">${sk(6)}</div></section>
	</div>`).appendTo($main);
	race.$race.find(".vx-race-title").html(sk(2));

	// A number that opens the records behind it (person, team, or everyone in view).
	function num(metric, value, opts = {}) {
		const attrs = `data-metric="${metric}" data-user="${esc(opts.user || "")}" data-team="${esc(opts.team || "")}" data-day="${esc(opts.day || "")}"`;
		return `<a href="#" class="vo-cell ${opts.cls ?? `vx-num ${value ? "" : "zero"}`}" ${attrs}>${esc(opts.label ?? value)}</a>`;
	}

	// Mornings: which teams sent yesterday's report and which are missing; each opens that report
	function render_yesterday(y) {
		const $y = $main.find(".vx-yday");
		if (!y || !y.teams.length) return $y.prop("hidden", true).empty();
		const WORD = { on_time: __("Sent"), late: __("Sent late"), missing: __("Missing") };
		const CLS = { on_time: "in", late: "warn", missing: "miss" };
		const items = y.teams
			.map((t) => {
				const when = t.state === "missing" ? WORD.missing : [WORD[t.state], t.at, t.by].filter(Boolean).join(" · ");
				return `<button type="button" class="vx-yday-team vx-cal-day-open" data-team="${esc(t.team)}" data-day="${esc(y.day)}"><span class="vx-pill ${CLS[t.state]}">${esc(t.label)}</span> <small>${esc(when)}</small></button>`;
			})
			.join("");
		$y.html(`<b>${__("Yesterday's reports")}</b> <small class="vx-muted">${esc(ui.uk_date(y.day))}${y.missing ? ` · ${__("{0} missing", [y.missing])}` : ` · ${__("all in")}`}</small><div class="vx-yday-list">${items}</div>`).prop("hidden", false);
	}

	function render_head(data) {
		days.today = data.today || days.today;
		days.yesterday = data.yesterday || days.yesterday;
		mark_days();
		render_yesterday(data.yesterday_reports);
		const updated = moment().format("HH:mm");
		$when.text(`${ui.range_in_words(data.from_date, data.to_date)}, ${__("updated {0}", [updated])}`);
		const label = (t) => data.team_labels[t] || t;
		const options = [["", __("All teams")], ...data.teams.map((t) => [t, label(t)]), [data.no_team_filter, __("No team")]];
		$team.html(options.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join("")).val(state.team);
	}

	// The race's headline: the selected metric for the whole company against the Whole company
	// goal, else the sum of the teams' goals (standings data); "Signed, no portal" comes from the
	// dashboard's own data once it is in.
	function render_race_head(sdata, $race, metric) {
		const h = sdata.headline && sdata.headline[metric];
		if (!h) return;
		const tab = (sdata.race_metrics.find((m) => m.metric === metric) || {}).label || "";
		const source = h.target && h.label ? ` · ${esc(h.label)}` : "";
		const scale = h.target && sdata.period !== "Day" ? `<div class="vx-race-scale">${esc(h.text)}</div>` : "";
		$race.find(".vx-race-title").html(`<h2>${esc(tab)} ${esc(ui.THIS[sdata.period])}${source}</h2>
			<div class="vx-big tn">${num(metric, h.actual, { cls: "" })}${h.target ? `<span> ${__("of {0}", [h.target])}</span>` : ""}</div>${scale}`);
		const n = state.data ? state.data.signed_no_portal : null;
		$race.find(".vx-race-meta").html(`
			<div><div class="k">${__("Needed per day")}</div><div class="v tn">${h.needed_per_day ?? "—"}</div></div>
			${n == null ? "" : `<div><div class="k">${__("Signed, no portal")}</div><div class="v tn ${n ? "warn" : ""}">${n}</div></div>`}`);
	}

	function render_strip(data) {
		const t = data.totals;
		const p = data.previous.totals;
		const last = ui.LAST[data.period];
		const rate = (x) => (x.meetings_held + x.no_shows ? Math.round((100 * x.no_shows) / (x.meetings_held + x.no_shows)) : 0);
		const series = data.series;
		// counted per team (each lead reports for the team), working days only
		const missing = data.reports.expected - data.reports.in;
		const missing_teams = data.team_cards.filter((c) => c.missing).map((c) => c.label || c.team);
		const cell = (k, v, s, spark = "") => `<div class="vx-cell"><div class="k">${k}</div><div class="v tn">${v}</div><div class="s">${s}</div>${spark}</div>`;
		$body.find(".vx-strip").html(
			cell(
				__("Meetings held"),
				// "33 held of 43 booked": held = Done; booked = every meeting in the range but Cancelled
				`${num("meetings_held", t.meetings_held, { cls: "" })}<small> ${__("of")} ${num("meetings_booked", t.meetings_booked || 0, { cls: "", label: __("{0} booked", [t.meetings_booked || 0]) })}</small>`,
				`${ui.delta(t.meetings_held, p.meetings_held)}${__("on {0}", [last])}`,
				ui.spark(series.map((d) => d.meetings_held))
			) +
				cell(
					__("New companies met"),
					num("new", t.new, { cls: "" }),
					`${ui.delta(t.new, p.new)}${__("on {0}", [last])}`,
					ui.spark(series.map((d) => d.new))
				) +
				cell(
					data.period === "Day" ? __("Team reports in") : __("Team reports {0}", [ui.THIS[data.period]]),
					`<a class="vx-link" href="/app/vertex-reports" title="${__("Open the reports")}">${esc(data.reports.in)}</a><small> ${__("of {0}", [data.reports.expected])}</small>`,
					(missing
						? `<span class="vx-d warn">${__("{0} missing", [missing])}</span>${esc(missing_teams.join(", "))}`
						: data.reports.expected
							? `<span class="vx-d up">${__("All in")}</span>`
							: `<span class="vx-d flat">${__("No working days yet")}</span>`) +
						(data.reports.note ? `<div class="vx-small vx-muted">${esc(data.reports.note)}</div>` : "")
				) +
				cell(
					__("No-show rate"),
					num("no_shows", t.no_shows, { cls: "", label: `${rate(t)}%` }),
					`${ui.delta(rate(t), rate(p), "down", true)}${__("on {0}", [last])}`,
					ui.spark(
						series.map((d) => rate(d)),
						"vx-spark-bad"
					)
				)
		);
	}

	function render_attention(data) {
		const a = data.attention;
		const I = ui.ICONS;
		const items = [];
		const item = (kind, icon, head, detail, go = "") =>
			items.push(`<div class="i"><div class="vx-ic ${kind}">${icon}</div><div><div class="a">${head}</div><div class="b">${detail}</div></div>${go}</div>`);
		const names = (list) => {
			const shown = list.slice(0, 2).map((s) => esc(s.name));
			return list.length > 2 ? __("{0} and {1} more", [shown.join(", "), list.length - 2]) : shown.join(", ");
		};
		if (a.no_report.length) {
			item(
				"r",
				I.file,
				a.no_report.length === 1 ? __("Team report missing") : __("{0} team reports missing", [a.no_report.length]),
				`${names(a.no_report)}, ${esc(ui.uk_date(a.report_day))}`,
				`<a class="vx-go" href="/app/vertex-reports">${__("Open reports")}</a>`
			);
		}
		// team leads' "Ask Operations to correct it": Correct report opens it on the Reports page
		// or a win (from Recently added): Open the win, where it can be cancelled
		(a.correction_requests || []).forEach((q, i) =>
			q.win
				? item(
						"a",
						I.file,
						__("{0} asked to correct a win", [esc(q.label)]),
						`${esc(q.win_text)}, ${esc(ui.uk_date(q.date))}: ${esc(q.request)}`,
						`<button type="button" class="vx-go vx-linkbtn vo-correct" data-i="${i}">${__("Open the win")}</button>`
				  )
				: item(
						"a",
						I.file,
						__("{0} asked to correct a report", [esc(q.label)]),
						`${esc(ui.uk_date(q.date))}: ${esc(q.request)}`,
						`<button type="button" class="vx-go vx-linkbtn vo-correct" data-i="${i}">${__("Correct report")}</button>`
				  )
		);
		if (data.signed_no_portal) {
			item(
				"a",
				I.lock,
				__("{0} signed without portal", [data.signed_no_portal]),
				__("An SLA is in but no portal access yet"),
				`<a href="#" class="vx-go vo-cell" data-metric="slas_signed" data-user="" data-team="" data-day="">${__("Review")}</a>`
			);
		}
		if (a.duplicate_claims) {
			item(
				"a",
				I.swap,
				a.duplicate_claims === 1 ? __("Duplicate claim") : __("{0} duplicate claims", [a.duplicate_claims]),
				__("The same partner credited twice"),
				`<button type="button" class="vx-go vx-linkbtn vo-review">${__("Decide")}</button>`
			);
		}
		for (const g of a.goals_below_concern) {
			item(
				"r",
				I.down,
				__("Goal below concern"),
				`${esc(g.title)}, ${__("{0} of {1}", [g.actual, g.target_value])}`,
				`<a class="vx-go" href="/app/vertex-goals">${__("Open")}</a>`
			);
		}
		if (a.warning_rows) {
			item(
				"a",
				I.alert,
				__("{0} report rows with warnings", [a.warning_rows]),
				__("Imported, but worth a look"),
				`<button type="button" class="vx-go vx-linkbtn vo-warnings">${__("Check")}</button>`
			);
		}
		const cf = a.central || {};
		const lists = (tab, label) => `<a class="vx-go" href="/app/vertex-ops-lists?tab=${tab}">${label}</a>`;
		if (cf.needs_attention)
			item("r", I.alert, __("{0} meetings with no outcome", [cf.needs_attention]), __("Not recorded by 10:00 UK the next working day"), cf.ownership_check !== undefined ? lists("outcomes", __("Open")) : "");
		if (cf.conflicts) item("a", I.swap, __("{0} companies with conflicts", [cf.conflicts]), __("Met by more than one team, ownership questions, duplicates"), lists("conflicts", __("Decide")));
		if (cf.checks_open) item("a", I.alert, __("{0} items need checking", [cf.checks_open]), __("Answer them with one click on the Fix list"), lists("fix", __("Open")));
		if (cf.ownership_check) item("a", I.swap, __("{0} companies on the ownership check", [cf.ownership_check]), __("A team met a company someone else owns"), lists("check", __("Check")));
		if (cf.returned_to_pool) item("a", I.people, __("{0} companies returned to the pool", [cf.returned_to_pool]), __("No contact within 7 days of the assignment"), lists("pool", __("Open the pool")));
		if (cf.unrecorded) item("a", I.file, __("{0} imported meetings with no outcome", [cf.unrecorded]), __("Confirm their outcomes in bulk"), lists("outcomes", __("Confirm")));
		if (data.recently_taken)
			item(
				"a",
				I.swap,
				data.recently_taken === 1 ? __("1 company taken by a team") : __("{0} companies taken by teams", [data.recently_taken]),
				__("In the last 14 days: keep them there or give them back"),
				`<button type="button" class="vx-go vx-linkbtn vo-taken">${__("Review")}</button>`
			);
		if (data.reports_vs_system)
			item(
				"a",
				I.file,
				data.reports_vs_system === 1 ? __("1 report number doesn't match the system") : __("{0} report numbers don't match the system", [data.reports_vs_system]),
				__("What teams reported in the last 7 days against the records"),
				`<button type="button" class="vx-go vx-linkbtn vo-rvs">${__("See them")}</button>`
			);
		const nc = data.numbers_check;
		if (nc && nc.differences)
			item(
				"r",
				I.alert,
				nc.differences === 1 ? __("1 number doesn't match the records") : __("{0} numbers don't match the records", [nc.differences]),
				__("Found by the numbers check, {0}", [esc(frappe.datetime.prettyDate(nc.at))]),
				`<button type="button" class="vx-go vx-linkbtn vo-numbers">${__("See them")}</button>`
			);
		if (a.no_team.length) {
			item(
				"a",
				I.people,
				__("{0} staff without a team", [a.no_team.length]),
				names(a.no_team),
				`<button type="button" class="vx-go vx-linkbtn vo-assign">${__("Assign")}</button>`
			);
		}
		const open = items.length;
		for (const c of data.team_cards) {
			if (!c.missing && ["On pace", "Met"].includes(c.sla_status)) {
				item(
					"g",
					I.check,
					c.sla_status === "Met" ? __("{0} hit its goal", [esc(c.label || c.team)]) : __("{0} is on pace", [esc(c.label || c.team)]),
					__("{0} of {1} SLAs", [c.slas_signed, c.sla_target])
				);
			}
		}
		if (!items.length) item("g", I.check, __("All clear"), __("Every team report is in and nothing is waiting"));
		$body.find(".vx-att").html(
			`<div class="vx-ph"><div><h3>${__("Needs your attention")}</h3><p>${
				open === 1 ? __("1 open item") : __("{0} open items", [open])
			}</p></div></div>${items.join("")}`
		);
	}

	function render_meetings(data) {
		// Monday to Friday, and the weekend only when something happened then
		const days = data.week.filter((d) => moment(d.date).isoWeekday() <= 5 || d.new + d.second + d.follow_up);
		const max = Math.max(1, ...days.map((d) => d.new + d.second + d.follow_up));
		const h = (n) => (85 * n) / max; // the tallest column fills 85%, leaving room for its label
		const today = frappe.datetime.get_today();
		const cols = days
			.map((d) => {
				const total = d.new + d.second + d.follow_up;
				const label = __("{0}: {1} new, {2} second, {3} follow-up", [moment(d.date).format("dddd D MMM"), d.new, d.second, d.follow_up]);
				return `<button type="button" class="vx-col vo-cell ${d.date === today ? "today" : ""}" data-metric="meetings_held" data-user="" data-team="" data-day="${d.date}" aria-label="${esc(label)}" title="${esc(label)}">
					<i class="vx-new" style="height:${h(d.new)}%"></i><i class="vx-second" style="height:${h(d.second)}%"></i><i class="vx-follow" style="height:${h(d.follow_up)}%"></i>
					<span class="t tn" style="bottom:calc(${h(total)}% + 6px)">${total}</span>
				</button>`;
			})
			.join("");
		const x = days.map((d) => `<div class="${d.date === today ? "on" : ""}">${moment(d.date).format("ddd")}</div>`).join("");
		$body.find(".vx-meetings").html(`<div class="vx-ph"><div><h3>${__("Meetings this week")}</h3><p>${__("New companies, second meetings and follow-ups")}</p></div>
			<div class="vx-legend"><span><i class="vx-new"></i>${__("New")}</span><span><i class="vx-second"></i>${__("Second")}</span><span><i class="vx-follow"></i>${__("Follow-up")}</span></div></div>
			<div class="vx-chart">${cols}</div><div class="vx-x" aria-hidden="true">${x}</div>`);
	}

	function render_journey(data) {
		const t = data.totals;
		const base = Math.max(1, t.meetings_held, t.slas_signed, t.portal_given);
		const w = (n) => (100 * n) / base;
		const n = data.signed_no_portal;
		const j = data.journey || {};
		const row = (label, metric, value, cls, note = "", extra = "") => `<div class="vx-jr">
			<div class="l"><span>${label}</span><span>${num(metric, value, { cls: "tn" })}${extra}</span></div>
			<div class="tr" role="img" aria-label="${esc(`${label}: ${value}`)}"><i class="${cls}" style="width:${w(value)}%"></i></div>
			${note ? `<div class="c">${note}</div>` : ""}</div>`;
		$body.find(".vx-journey-panel").html(`<div class="vx-ph"><div><h3>${__("Partner journey")}</h3><p>${__("From first meeting to portal access")}</p></div></div>
			<div class="vx-journey">
				${row(__("Meetings held"), "meetings_held", t.meetings_held, "vx-j-meet", "", ` <small class="vx-muted">${__("of")} ${num("meetings_booked", t.meetings_booked || 0, { cls: "tn", label: __("{0} booked", [t.meetings_booked || 0]) })}</small>`)}
				${row(__("SLA signed"), "slas_signed", t.slas_signed, "vx-new", j.sla_rate != null ? __("{0}% of meetings led to a signed SLA", [j.sla_rate]) : "")}
				${row(__("Portal active"), "portal_given", t.portal_given, "vx-second", __("{0} portals given · {1} signed without portal", [j.portal_given || 0, j.signed_no_portal || 0]))}
			</div>
			${
				n
					? `<div class="vx-note">${ui.ICONS.alert}<span><button type="button" class="vx-linkbtn tn vo-nop">${__("{0} companies", [n])}</button> ${__("signed but have no portal access yet.")}</span></div>`
					: `<div class="vx-note ok">${ui.ICONS.check}<span>${__("Every signed company has portal access.")}</span></div>`
			}`);
	}

	function mix(r, opts) {
		const total = r.new + r.second + r.follow_up;
		const bar = total
			? `<div class="vx-mix" aria-hidden="true"><i class="vx-new" style="width:${(100 * r.new) / total}%"></i><i class="vx-second" style="width:${(100 * r.second) / total}%"></i><i class="vx-follow" style="width:${(100 * r.follow_up) / total}%"></i></div>`
			: `<div class="vx-mix none" aria-hidden="true"></div>`;
		const link = (metric, label) => num(metric, r[metric], { ...opts, cls: "", label });
		return `${bar}<div class="vx-mixl tn">${link("new", __("{0} new", [r.new]))}, ${link("second", __("{0} second", [r.second]))}, ${link("follow_up", __("{0} follow-up", [r.follow_up]))}</div>`;
	}

	function sum(rows) {
		const out = {};
		for (const c of data_columns()) out[c] = rows.reduce((n, r) => n + (r[c] || 0), 0);
		return out;
	}
	const data_columns = () => state.data.columns.map((c) => c.metric);

	// Today's targets for one team (the Day view): green when met, red when not, grey without a
	// target yet; the same checklist as on My Work
	function targets_cell(t) {
		if (!t) return `<span class="vx-muted">—</span>`;
		const short = (i) => {
			if (i.key === "whatsapp_cleared") return i.actual === "Yes" ? __("Yes") : i.actual === "No" ? __("No, {0} open", [i.open]) : "—";
			return i.target != null ? `${i.actual}/${i.target}` : String(i.actual);
		};
		const chips = t.items
			.map((i) => `<span class="vx-chip ${i.met === true ? "met" : i.met === false ? "miss" : ""}" title="${esc(`${i.label}: ${i.text}`)}">${esc(i.label)} ${esc(short(i))}</span>`)
			.join("");
		return `<div class="vx-chips" aria-label="${esc(__("{0} of {1} targets met", [t.met, t.of]))}">${chips}</div>`;
	}

	// "Follow-ups: 16 due today · 112 overdue · …": each number opens the companies behind it
	function followup_line(card) {
		const f = card.followup || {};
		const parts = [
			["due_today", __("{0} due today", [f.due_today || 0]), __("Due today")],
			["overdue", __("{0} overdue", [f.overdue || 0]), __("Overdue")],
			["waiting", __("{0} waiting on the partner", [f.waiting || 0]), __("Waiting on partner")],
			["cold", __("{0} cold", [f.cold || 0]), __("Cold")],
			["steps_today", __("{0} steps done today", [f.steps_today || 0]), __("Steps done today")],
		]
			.map(([kind, text, title]) => `<button type="button" class="vx-linkbtn tn vo-fu" data-team="${esc(card.team)}" data-kind="${kind}" data-label="${esc(`${card.label || card.team}: ${title}`)}">${esc(text)}</button>`)
			.join(" · ");
		return `<div class="s vx-tm-fu">${__("Follow-ups")}: ${parts}</div>`;
	}

	function render_teams(data) {
		const groups = data.team_cards.map((c) => ({ card: c, team: c.team, rows: data.rows.filter((r) => r.team === c.team) }));
		const unassigned = data.rows.filter((r) => !r.team);
		if (unassigned.length) groups.push({ card: null, team: data.no_team_filter, rows: unassigned });
		const rows = groups
			.map(({ card, team, rows: members }) => {
				// a team's numbers are the records recorded for it, whoever is in it now
				const s = card && card.totals ? card.totals : sum(members);
				const name = card ? card.label || card.team : __("No team");
				const missing = card ? card.missing : 0;
				// one report per team: the lead reports for everyone; staff without a team never count
				let today = `<span class="vx-muted">—</span>`;
				if (card && card.reports_expected && state.period === "Day") {
					// once per team a day: "Sent by Gilbert at 17:05", whoever of the pair sent it
					today = missing
						? `<span class="vx-pill miss">${__("Missing")}</span>`
						: `<span class="vx-pill in">${card.sent_text ? esc(card.sent_text) : __("In")}</span>`;
				} else if (card && card.reports_expected) {
					today = `<span class="vx-pill ${missing ? "warn" : "in"}">${__("{0} of {1} days", [card.reports_in, card.reports_expected])}</span>`;
				}
				const goal = card && card.sla_target ? ui.goal_bar(card.slas_signed, card.sla_target, ui.status_bar_class(card.sla_status)) : `<span class="vx-muted">—</span>`;
				const lead = card && card.lead_line ? esc(card.lead_line) : card ? __("No lead set") : __("Staff without a team");
				return `<tr>
					<td><div class="vx-tm"><div class="vx-av ${card && card.badge ? `t${card.badge.colour}` : ""} ${missing ? "bad" : ""}" aria-hidden="true">${esc(card && card.badge ? card.badge.text : ui.initials(name))}</div><div>${
						card ? `<button type="button" class="n vx-linkbtn vo-team" data-team="${esc(card.team)}">${esc(name)}</button>` : `<div class="n">${esc(name)}</div>`
					}<div class="s">${lead}${
						card ? ` · <a class="vx-link" href="/app/vertex-portfolio?team=${encodeURIComponent(card.team)}">${__("Portfolio")}</a>` : ""
					}</div></div></div></td>
					<td>${mix(s, { team })}</td>
					<td class="r tn">${num("meetings_held", s.meetings_held, { team })}<small class="vx-muted"> / ${num("meetings_booked", s.meetings_booked || 0, { team, cls: "" })}</small></td>
					<td class="r tn">${num("slas_signed", s.slas_signed, { team })}</td>
					<td class="r tn">${num("portal_given", s.portal_given, { team })}</td>
					<td>${goal}</td>
					${data.period === "Day" ? `<td>${targets_cell(card && card.targets)}</td>` : ""}
					<td>${today}</td>
				</tr>${
					// the team's details on their own full-width line, never squeezed into the name column
					card
						? `<tr class="vx-tm-detail"><td colspan="${data.period === "Day" ? 8 : 7}"><div class="vx-tm-more">
							<div class="s vx-tm-checks"><a class="vx-link" href="/app/vertex-ops-lists?tab=fix&team=${encodeURIComponent(card.team)}">${__("Needs checking")}</a>: <span class="tn" data-live="checks-open|${esc(card.team)}">${__("{0} open", [card.checks_open || 0])}</span> · <span class="tn" data-live="checks-cleared|${esc(card.team)}">${__("{0} cleared today", [card.checks_cleared_today || 0])}</span></div>
							<div class="s"><button type="button" class="vx-linkbtn vo-wa" data-team="${esc(card.team)}" title="${__("Met companies with no WhatsApp group yet")}">${__("WhatsApp groups: {0} of {1} met companies", [card.whatsapp_groups || 0, card.met_companies || 0])}</button></div>
							${followup_line(card)}</div></td></tr>`
						: ""
				}`;
			})
			.join("");
		$body.find(".vx-teams").html(`<div class="vx-ph"><div><h3>${__("Teams {0}", [ui.THIS[data.period]])}</h3><p>${__("Select a team for its figures, goals and recent entries, or a number for the companies behind it")}</p></div></div>
			${
				rows
					? `<div class="vx-table-wrap"><table class="vx-table vx-teams-table ${data.period === "Day" ? "day" : ""}"><thead><tr><th>${__("Team")}</th><th>${__("Meeting mix")}</th><th class="r" title="${__("Meetings held / booked (every meeting but cancelled)")}">${__("Held / booked")}</th>
						<th class="r">${__("SLAs")}</th><th class="r">${__("Portal")}</th><th>${__("Goal")}</th>${data.period === "Day" ? `<th>${__("Today's targets")}</th>` : ""}<th>${data.period === "Day" ? __("Report") : __("Reports")}</th></tr></thead><tbody>${rows}</tbody></table></div>`
					: `<div class="vx-empty">${__("No teams in view.")}</div>`
			}`);
	}

	// Report: "Team missing" when the person's team hasn't reported (the lead reports for the
	// team), "On leave" for staff on leave; otherwise the time of the report for a day, or the days
	// with a report.
	function report_pill(r) {
		const open = (cls, label) => num("report_in", r.report_in, { user: r.user, cls: `vx-pill ${cls}`, label });
		if (r.missing) return open("miss", __("Team missing"));
		if (!r.report_in && r.status === "On leave") return open("off", __("On leave"));
		if (!r.report_in) return open("off", __("No report"));
		if (state.period === "Day") return open("in", r.report_at ? __("In {0}", [r.report_at]) : __("In"));
		return open("in", r.report_in === 1 ? __("1 day") : __("{0} days", [r.report_in]));
	}

	function render_people(data) {
		// the WhatsApp chats answer is the team's (in the teams table), not a person's
		const columns = data.columns.filter((c) => !MIXED.includes(c.metric) && !["report_in", "whatsapp_cleared", "whatsapp_open"].includes(c.metric));
		const head = columns.map((c) => `<th class="r">${esc(c.label)}</th>`).join("");
		const rows = data.rows
			.map((r) => {
				const team = r.team ? esc(r.team_label || r.team) : `<span class="vx-warn">${__("No team")}</span>`;
				const goal = r.goal_status ? ` · <a class="vx-link" href="/app/vertex-goals">${esc(__(r.goal_status))}</a>` : "";
				return `<tr>
					<td><div class="vx-tm"><div class="vx-av ${r.missing ? "bad" : ""}" aria-hidden="true">${esc(ui.initials(r.name))}</div>
						<div>${r.team ? `<button type="button" class="n vx-linkbtn vo-team" data-team="${esc(r.team)}">${esc(r.name)}</button>` : `<div class="n">${esc(r.name)}</div>`}<div class="s">${team}${goal}</div></div></div></td>
					<td>${mix(r, { user: r.user })}</td>
					${columns.map((c) => `<td class="r tn">${num(c.metric, r[c.metric], { user: r.user })}</td>`).join("")}
					<td>${report_pill(r)}</td>
				</tr>`;
			})
			.join("");
		const t = data.totals;
		const totals = `<tr class="vx-total"><td>${__("Total")}</td><td>${mix(t, {})}</td>
			${columns.map((c) => `<td class="r tn">${num(c.metric, t[c.metric])}</td>`).join("")}
			<td><span class="vx-pill in">${__("{0} of {1} teams", [data.reports.in, data.reports.expected])}</span></td></tr>`;
		$body.find(".vx-people").html(`<div class="vx-ph"><div><h3>${__("People {0}", [ui.THIS[data.period]])}</h3><p>${__("Teams with a missing report first. Select a number to see the records behind it")}</p></div></div>
			${
				data.rows.length
					? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("Name")}</th><th>${__("Meeting mix")}</th>${head}<th>${__("Report")}</th></tr></thead>
						<tbody>${rows}${totals}</tbody></table></div>`
					: `<div class="vx-empty">${__("No staff or activity for this period.")}</div>`
			}`);
	}

	function render(data) {
		state.data = data;
		$numbers.prop("hidden", !data.numbers_check);
		$recheck.prop("hidden", !data.numbers_check);
		render_head(data);
		if (race.data) render_race_head(race.data, race.$race, race.metric);
		render_strip(data);
		render_attention(data);
		render_meetings(data);
		render_journey(data);
		render_teams(data);
		render_people(data);
	}

	// Gadgets: vertex_inventory's summary, when that app is installed and lets this user see it
	// (operations/inventory.py). Anything else (missing app, refused, an error) hides the card.
	function render_gadgets(card) {
		const $row = $body.find(".vx-gadgets-row");
		if (!card) return $row.prop("hidden", true);
		const can = frappe.boot.page_info || {};
		const link = (key, url, text) => (can[key] ? `<a class="vx-link" href="${url}">${esc(text)} →</a>` : "");
		const tiles = card.gadgets
			.map(
				(g) => `<div class="vx-gd-tile"><b class="tn" data-live="gadget|${esc(g.label)}">${g.total}</b><span>${esc(g.label)}</span>
					<small>${esc(__("{0} with people · {1} office / store", [g.with_people, g.store]))}${g.missing ? ` · <em class="vx-gd-miss">${esc(__("{0} missing", [g.missing]))}</em>` : ""}</small></div>`
			)
			.join("");
		const b = card.blocks;
		const arrow = { up: "bad", down: "up", same: "flat" }[b.trend];
		$body.find(".vx-gadgets").html(`<div class="vx-ph"><div><h3>${__("Gadgets")}</h3><p>${__("Company phones, laptops and other kit, from Inventory")}</p></div>
				<div class="vx-gd-links">${link("devices", card.links.devices, __("Devices"))}${link("inventory-overview", card.links.overview, __("Inventory overview"))}</div></div>
			<div class="vx-gd-tiles">${tiles || `<p class="vx-muted">${__("No gadgets recorded yet.")}</p>`}</div>
			<div class="vx-gd-cols">
				<div><h4>${__("Missing right now")} <span class="vx-pill ${card.missing_count ? "miss" : "in"}" data-live="gadgets-missing">${card.missing_count}</span></h4>
					${card.missing_count ? `<ul class="vx-gd-list">${card.missing.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>${card.missing_count > card.missing.length ? `<p class="vx-muted">${esc(__("and {0} more", [card.missing_count - card.missing.length]))}</p>` : ""}` : `<p class="vx-muted">${__("Everything is accounted for.")}</p>`}</div>
				<div><h4>${__("Blocked numbers")} <span class="vx-pill ${card.blocked ? "warn" : "in"}" data-live="gadgets-blocked">${card.blocked}</span></h4>
					<p>${esc(__("{0} blocked in {1}, {2} in {3}", [b.this_month, b.this_label, b.last_month, b.last_label]))} <span class="vx-d ${arrow}">${esc({ up: __("rising"), down: __("falling"), same: __("steady") }[b.trend])}</span></p>
					${card.at_risk ? `<p class="vx-muted">${esc(__("{0} at risk", [card.at_risk]))}</p>` : ""}
					${card.personal_phones ? `<p class="vx-muted">${esc(__("Personal phones holding company eSIMs: {0}", [card.personal_phones]))}</p>` : ""}</div>
			</div>`);
		$row.prop("hidden", false);
	}
	function load_gadgets() {
		if (!(frappe.boot.inventory || {}).installed) return render_gadgets(null);
		frappe
			.call({ method: "vertex_outreach.operations.inventory.gadgets_card", type: "GET" })
			.then((r) => render_gadgets(r && r.message))
			.catch(() => render_gadgets(null));
	}

	// Data health (H2), Operations only: loaded after the dashboard, so the page never waits for it
	function render_health(h) {
		const $row = $body.find(".vx-health-row");
		if (!h) return $row.prop("hidden", true);
		const unit = (i) => (i.unit === "groups" ? __("{0} groups ({1} companies)", [i.count, i.companies]) : i.unit === "differences" ? __("{0} differences", [i.count]) : __("{0} companies", [i.count]));
		const items = h.items
			.map(
				(i) => `<li><div><b>${esc(i.label)}</b><p class="vx-small vx-muted">${esc(i.hint)}</p></div>
				${i.count ? `<button type="button" class="vx-linkbtn tn vo-hl" data-kind="${esc(i.key)}" data-label="${esc(i.label)}">${esc(unit(i))}</button>` : `<span class="vx-pill in">${__("None")}</span>`}</li>`
			)
			.join("");
		$body.find(".vx-health").html(`<div class="vx-ph"><div><h3>${__("Data health")} <span class="vx-pill ${h.percent >= 90 ? "in" : h.percent >= 75 ? "warn" : "miss"} tn" data-live="health">${h.percent}%</span></h3>
			<p>${__("{0} of {1} companies have nothing to fix. Each line opens the companies behind it.", [h.healthy, h.total])}</p></div></div>
			<ul class="vx-side-list vx-health-list">${items}</ul>`);
		$row.prop("hidden", false);
	}
	// Daily reports, last 14 working days, per team: on time, late or missing; each day opens that report on
	// the Reports page (operations/daily_report.report_calendar)
	function render_calendar(c) {
		const $row = $body.find(".vx-cal-row");
		if (!c || !c.teams.length) return $row.prop("hidden", true);
		const WORD = { on_time: __("On time"), late: __("Late"), missing: __("Missing") };
		const CLS = { on_time: "in", late: "warn", missing: "miss" };
		const head = c.days.map((d) => `<th scope="col">${esc(moment(d).format("dd D"))}</th>`).join("");
		const rows = c.teams
			.map(
				(t) => `<tr><th scope="row">${esc(t.label)}</th>${t.days
					.map((x, i) => {
						const title = `${t.label}, ${moment(c.days[i]).format("dddd D MMM")}: ${WORD[x.state]}${x.late_on ? ` (${ui.uk_date(x.late_on)})` : ""}${x.asked ? ` · ${__("Correction requested")}` : ""}`;
						return `<td><button type="button" class="vx-cal-day ${CLS[x.state]}${x.asked ? " asked" : ""}" data-team="${esc(t.team)}" data-day="${esc(c.days[i])}" title="${esc(title)}" aria-label="${esc(title)}"></button></td>`;
					})
					.join("")}</tr>`
			)
			.join("");
		$body.find(".vx-cal").html(`<div class="vx-ph"><div><h3>${__("Daily reports")}</h3><p>${__("The last two weeks, working days only. Each day opens that report.")}</p></div>
			<div class="vx-legend"><span><i class="vx-cal-key in"></i>${WORD.on_time}</span><span><i class="vx-cal-key warn"></i>${WORD.late}</span><span><i class="vx-cal-key miss"></i>${WORD.missing}</span></div></div>
			<div class="vx-cal-wrap"><table class="vx-cal-table"><thead><tr><th></th>${head}</tr></thead><tbody>${rows}</tbody></table></div>`);
		$row.prop("hidden", false);
	}
	function load_calendar() {
		frappe
			.call({ method: "vertex_outreach.operations.daily_report.report_calendar", type: "GET" })
			.then((r) => render_calendar(r && r.message))
			.catch(() => render_calendar(null));
	}

	function load_health() {
		frappe
			.call({ method: "vertex_outreach.central.health.get_data_health", type: "GET" })
			.then((r) => render_health(r && r.message))
			.catch(() => render_health(null));
	}

	function load() {
		load_gadgets();
		race.set({ date: state.date, period: state.period });
		frappe.call({
			method: `${OPS_API}.get_dashboard`,
			args: { date: state.date, team: state.team, period: state.period },
			callback: (r) => {
				if (!r.message) return;
				vertex_outreach.live.around($body, () => render(r.message));
				// Operations only (the numbers check is theirs too); once per load
				if (r.message.numbers_check) {
					load_health();
					load_calendar();
				} else {
					render_health(null);
					render_calendar(null);
				}
			},
		});
	}

	// The records behind a number: for a person, a team, a single day, or everyone in view.
	function show_records(metric, user, team, day) {
		frappe.call({
			method: `${OPS_API}.get_records`,
			args: {
				metric,
				user,
				date: day || state.date,
				team: team || state.team,
				period: day ? "Day" : state.period,
			},
			callback: (r) => {
				const data = r.message;
				const rows = data.records
					.map((rec) => {
						const source = rec.report_import
							? `${esc((rec.file || "").split("/").pop() || __("Daily report"))}, ${__("row {0}", [rec.row_number])}`
							: __("Entered by hand");
						return `<tr>
							<td>${rec.partner ? vertex_outreach.company_link(rec.company, rec.partner) : esc(rec.company || "")}</td>
							<td>${esc(rec.staff || "")}</td>
							<td class="tn">${esc(ui.uk_date(rec.day))} ${esc(rec.time || "")}</td>
							<td>${esc([rec.meeting_type, rec.status].filter(Boolean).join(" · "))}</td>
							<td>${esc(rec.notes || rec.outcome || "")}</td>
							<td>${source}</td>
						</tr>`;
					})
					.join("");
				const team_name = team === state.data.no_team_filter ? __("No team") : team;
				const who = user
					? (state.data.rows.find((x) => x.user === user) || {}).name || user
					: team_name || __("Everyone");
				const when = day ? ` · ${ui.uk_date(day)}` : "";
				const d = ui.dialog(
					new frappe.ui.Dialog({
						title: `${data.label} · ${who}${when} (${data.records.length})`,
						size: "extra-large",
						fields: [{ fieldtype: "HTML", fieldname: "list" }],
					})
				);
				d.fields_dict.list.$wrapper.html(
					data.records.length
						? `<div class="vx-table-wrap"><table class="vx-table">
							<thead><tr><th>${__("Company")}</th><th>${__("Staff")}</th><th>${__("When")}</th>
							<th>${__("Type / status")}</th><th>${__("Outcome")}</th><th>${__("Source")}</th></tr></thead>
							<tbody>${rows}</tbody></table></div>`
						: `<div class="vx-empty">${__("No records.")}</div>`
				);
				d.show();
			},
		});
	}

	// in-place panels (public/js/manage.js, standings.js)
	$main.on("click", ".vo-review", () => vertex_outreach.review_panel(load));
	$main.on("click", ".vo-warnings", () =>
		vertex_outreach.report_rows_panel({ day: state.data.attention.report_day }, __("Rows worth a look, {0}", [ui.uk_date(state.data.attention.report_day)]))
	);
	$main.on("click", ".vo-assign", () => vertex_outreach.assign_panel(load));
	$main.on("click", ".vo-wa", function () {
		vertex_outreach.step_batch_panel(this.dataset.team, "WhatsApp group", () => load());
	});
	$main.on("click", ".vo-taken", () => vertex_outreach.taken_panel(() => load()));
	$main.on("click", ".vo-rvs", () => vertex_outreach.rvs_panel());
	// follow-up health and Data health (central/health.py): every number opens the companies behind it
	$main.on("click", ".vo-nop", () =>
		vertex_outreach.company_list_panel(__("Signed, no portal access yet"), "vertex_outreach.central.health.signed_no_portal_list", { team: state.team || "" })
	);
	$main.on("click", ".vx-cal-day, .vx-cal-day-open", function () {
		frappe.route_options = { team: this.dataset.team, date: this.dataset.day };
		frappe.set_route("vertex-reports");
	});
	$main.on("click", ".vo-fu", function () {
		const { team, kind, label } = this.dataset;
		vertex_outreach.company_list_panel(label, "vertex_outreach.central.health.followup_list", { team, kind });
	});
	$main.on("click", ".vo-hl", function () {
		const { kind, label } = this.dataset;
		if (kind === "duplicates") return vertex_outreach.duplicates_panel(() => load());
		if (kind === "numbers") return vertex_outreach.rvs_panel();
		vertex_outreach.company_list_panel(label, "vertex_outreach.central.health.health_list", { kind });
	});
	$main.on("click", ".vo-numbers", () => vertex_outreach.numbers_panel(state.data && state.data.numbers_check, () => load()));
	$main.on("click", ".vo-correct", function () {
		const q = state.data.attention.correction_requests[Number(this.dataset.i)];
		if (q.win) {
			frappe.route_options = { win: q.win };
			return frappe.set_route("vertex-wins");
		}
		frappe.route_options = { team: q.team, date: q.date };
		frappe.set_route("vertex-reports");
	});
	$main.on("click", ".vo-team", (e) => {
		const team = e.currentTarget.dataset.team;
		vertex_outreach.team_panel(team, { period: state.period, date: state.date });
	});

	$main.on("click", ".vo-cell", (e) => {
		e.preventDefault();
		const el = e.currentTarget.dataset;
		show_records(el.metric, el.user || null, el.team || null, el.day || null);
	});

	frappe.realtime.on("vo_operations_refresh", () => load());
	// any change anywhere moves the numbers here (live.js)
	vertex_outreach.live.watch("ops-dashboard", () => state.data && load());
	wrapper.vo_ops_reload = () => state.data && load();
	load();
};

frappe.pages["ops-dashboard"].on_page_show = function (wrapper) {
	if (wrapper.vo_ops_reload) wrapper.vo_ops_reload();
};
