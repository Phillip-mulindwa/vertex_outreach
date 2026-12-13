// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The hero "team race": one lane per team from the team standings
// (vertex_outreach.operations.standings). The bar shows how far along the period's goals a team is
// (its overall score times the share of the period gone), the pin its overall position, the thin
// line where a team on pace is by today and the dotted line the goal. The last place is red, or
// amber when that team is on pace; every rule lives on the server. Selecting a team opens its side
// panel (figures, goals, people and recent entries).
// With opts.metric_tabs (the dashboard) the race has a tab per metric (Meetings, New, Second, SLAs,
// Portal): each lane then shows that metric's progress against the team's goal for the period
// ("10 of 16 today", "Week so far: 30 of 80 (16 a day)") and its place on it, the lanes are in
// the order of that place (race_order), and opts.head draws the headline for the same metric.
frappe.provide("vertex_outreach");

// The lanes in the order of the selected metric's ranking: 1st at the top, teams without a place
// on it (no goal) last. Teams on the same place keep the overall order (the server's); without a
// metric (no tabs) the overall order is kept as it is.
vertex_outreach.race_order = function (rows, metric) {
	if (!metric) return rows.slice();
	const place = (r) => {
		const c = r.race && r.race[metric];
		return c && c.target != null && c.position ? c.position : Infinity;
	};
	return rows.map((r, i) => ({ r, i })).sort((a, b) => place(a.r) - place(b.r) || a.i - b.i).map((x) => x.r);
};

vertex_outreach.race_panel = function ($parent, opts = {}) {
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const GOAL_WORD = { Day: __("Daily goal"), Week: __("Weekly goal"), Month: __("Monthly goal") };
	const SHORT = { meetings_held: __("Meetings"), slas_signed: __("SLAs"), portal_given: __("Portal") };
	const state = { period: opts.period || "Week", date: opts.date || null, data: null, animated: false, metric: opts.metric || "meetings_held" };

	const $race = $(`<section class="vx-race" aria-label="${__("Team race")}">
		<div class="vx-race-head"><div class="vx-race-title"></div><div class="vx-race-meta"></div></div>
		<div class="vx-race-tabs"></div>
		<div class="vx-me-line"></div>
		<div class="vx-lanes" role="list">${ui.skeleton(4, "dark")}</div>
		<div class="vx-race-foot"></div>
	</section>`).appendTo($parent);

	// 1st–4th as coloured badges (the zone colours the badge's ring), the rest a plain place
	function badge(position, label, zone) {
		const top = position && position <= 4 ? ` p${position}` : "";
		return `<span class="vx-place${top} ${position ? esc(zone || "green") : "none"}" aria-hidden="true">${esc(label || "—")}</span>`;
	}

	// one metric's lane (the dashboard's tabs)
	function metric_lane(r, data) {
		const c = r.race[state.metric];
		const name = r.label || r.team;
		const ranked = c.target != null && !!c.position;
		const zone = c.zone || "green";
		// the bar's colour is against the pace line: green on or ahead, amber up to 15% behind, red further
		const bar = c.pace_zone || zone;
		const progress = ranked ? Math.max(0, Math.min(100, c.progress)) : 0;
		const pin_left = progress >= 100 ? "calc(100% - 17px)" : progress <= 0 ? "17px" : `max(17px, ${progress}%)`;
		const label = ranked ? __("{0}: {1}, {2}", [name, c.position_label, c.text]) : __("{0}: {1}", [name, c.text]);
		const track = ranked
			? `<div class="pace" style="left:${data.pace}%"></div>
				<div class="fill ${bar === "green" ? "" : bar}" style="width:${progress}%"></div>
				<div class="pin ${bar === "green" ? "" : bar}" style="left:${pin_left}">${c.position}</div>
				<div class="goalline"></div>`
			: "";
		const records = opts.open_records && c.record_metric
			? `role="button" tabindex="0" data-records="${esc(c.record_metric)}" title="${esc(__("Open the records"))}"
				aria-label="${esc(__("Open {0}'s records", [name]))}"`
			: 'aria-hidden="true"';
		return `<div class="vx-lane expand ${r.mine ? "mine" : ""}" role="listitem" data-team="${esc(r.team)}"
				tabindex="0" aria-haspopup="dialog" aria-label="${esc(label)}">
				${badge(ranked ? c.position : null, ranked ? c.position_label : "—", zone)}
				<div class="nm">${esc(name)}<small>${esc(c.text)}</small></div>
				<div class="vx-track ${opts.open_records ? "opens" : ""}" ${records}>${track}</div>
				<div class="sc tn">${ranked ? `${c.progress}<small>%</small>` : "—"}</div>
			</div>`;
	}

	function draw_tabs(data) {
		const $tabs = $race.find(".vx-race-tabs");
		if (!opts.metric_tabs || !data.race_metrics) return $tabs.empty().hide();
		$tabs.empty().show().append(
			ui.segmented(
				data.race_metrics.map((m) => [m.metric, m.label]),
				state.metric,
				(value) => {
					state.metric = value;
					render(state.data);
				},
				__("Race metric")
			)
		);
	}

	function lane(r, data) {
		if (opts.metric_tabs && r.race) return metric_lane(r, data);
		const ranked = !!r.position;
		const name = r.label || r.team; // Team.display_name
		const zone = r.zone || "green";
		const bar = r.pace_zone || zone;
		const progress = ranked ? Math.max(0, Math.min(100, r.progress)) : 0;
		const pin_left = progress >= 100 ? "calc(100% - 17px)" : progress <= 0 ? "17px" : `max(17px, ${progress}%)`;
		const figures = data.metrics
			.filter((m) => r.metrics && r.metrics[m.metric].target != null)
			.map((m) => `${SHORT[m.metric]} ${r.metrics[m.metric].actual} ${__("of")} ${Math.round(r.metrics[m.metric].target)}`)
			.concat(r.meetings_booked != null && r.metrics ? [__("{0} held of {1} booked", [r.metrics.meetings_held.actual, r.meetings_booked])] : [])
			.join(" · ");
		const label = ranked
			? __("{0}: {1}, {2}% of the goal, {3}", [name, r.position_label, r.progress, figures])
			: __("{0}: no goals this period", [name]);
		const track = ranked
			? `<div class="pace" style="left:${data.pace}%"></div>
				<div class="fill ${bar === "green" ? "" : bar}" style="width:${progress}%"></div>
				<div class="pin ${bar === "green" ? "" : bar}" style="left:${pin_left}">${r.position}</div>
				<div class="goalline"></div>`
			: "";
		return `<div class="vx-lane expand ${r.mine ? "mine" : ""}" role="listitem" data-team="${esc(r.team)}"
				tabindex="0" aria-haspopup="dialog" aria-label="${esc(label)}">
				${badge(ranked ? r.position : null, ranked ? r.position_label : "—", zone)}
				<div class="nm">${esc(name)}${r.mine ? ` <span class="sr-only">(${__("your team")})</span>` : ""}<small>${esc(figures || __("No goals this period"))}</small></div>
				<div class="vx-track" aria-hidden="true">${track}</div>
				<div class="sc tn">${ranked ? `${r.progress}<small>%</small>` : "—"}</div>
			</div>`;
	}

	function render(data) {
		state.data = data;
		draw_tabs(data);
		if (opts.head) opts.head(data, $race, state.metric);
		const me = data.me;
		$race.find(".vx-me-line").html(
			opts.show_me && me
				? `${__("You're {0} of {1} in your team {2}", [`<b>${esc(me.position_label)}</b>`, me.of, ui.THIS[data.period]])}
					<small> · ${__("on your {0}", [__(me.basis)])}</small>`
				: ""
		).toggle(!!(opts.show_me && me));
		const $lanes = $race.find(".vx-lanes");
		const before = measure($lanes);
		$lanes.html(
			data.rows.length
				? vertex_outreach.race_order(data.rows, opts.metric_tabs ? state.metric : null).map((r) => lane(r, data)).join("")
				: `<div class="vx-race-empty">${__("No active teams.")}</div>`
		);
		if (state.animated) slide($lanes, before);
		$race.find(".vx-race-note").remove();
		if (data.fallback) $race.find(".vx-race-head").after(`<p class="vx-race-note">${esc(data.fallback.text)}</p>`);
		$race.find(".vx-race-foot").html(`
			<span><i style="width:2px;height:12px;background:repeating-linear-gradient(180deg,rgba(255,255,255,.6) 0 3px,transparent 3px 5px)"></i>${__("Pace: where teams should be by today")}</span>
			<span>${__("Green on pace · amber up to 15% behind · red further behind")}</span>
			<span><i style="width:10px;height:2px;background:repeating-linear-gradient(90deg,#fff 0 3px,transparent 3px 5px)"></i>${esc(GOAL_WORD[data.period])}</span>
			<span>${
				opts.metric_tabs && data.race_metrics
					? __("Ranked on {0} against each team's goal", [esc((data.race_metrics.find((m) => m.metric === state.metric) || {}).label || "")])
					: __("Ranked on meetings held, SLAs signed and portal given against each team's goals")
			}</span>`);
		// one load animation (CSS skips it for prefers-reduced-motion)
		$race.toggleClass("animate", !state.animated);
		state.animated = true;
	}

	// Updates move: rows slide to their new place and bars grow from where they were (FLIP). Nothing moves for
	// prefers-reduced-motion.
	const still = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
	function measure($lanes) {
		const out = {};
		$lanes.find(".vx-lane[data-team]").each(function () {
			const fill = this.querySelector(".fill");
			out[this.dataset.team] = { top: this.getBoundingClientRect().top, width: fill ? fill.style.width : null };
		});
		return out;
	}
	function slide($lanes, before) {
		if (still()) return;
		$lanes.find(".vx-lane[data-team]").each(function () {
			const was = before[this.dataset.team];
			if (!was) return;
			const dy = was.top - this.getBoundingClientRect().top;
			const fill = this.querySelector(".fill");
			const pin = this.querySelector(".pin");
			const width = fill ? fill.style.width : null;
			const left = pin ? pin.style.left : null;
			if (dy) {
				this.style.transition = "none";
				this.style.transform = `translateY(${dy}px)`;
			}
			if (fill && was.width != null && was.width !== width) {
				fill.style.transition = "none";
				fill.style.width = was.width;
				if (pin) {
					pin.style.transition = "none";
					pin.style.left = `max(17px, ${was.width})`;
				}
			}
			this.getBoundingClientRect(); // apply the starting point before moving
			requestAnimationFrame(() => {
				this.style.transition = "transform .6s ease";
				this.style.transform = "";
				if (fill) {
					fill.style.transition = "width .6s ease";
					fill.style.width = width;
				}
				if (pin) {
					pin.style.transition = "left .6s ease";
					pin.style.left = left;
				}
			});
		});
	}

	// clicking a bar opens the records behind it; anywhere else on the lane opens the team's panel
	$race.on("click keydown", ".vx-track[data-records]", (e) => {
		if (e.type === "keydown" && !["Enter", " "].includes(e.key)) return;
		e.preventDefault();
		e.stopPropagation();
		const team = $(e.currentTarget).closest(".vx-lane").data("team");
		opts.open_records(e.currentTarget.dataset.records, team, state.period);
	});
	$race.on("click keydown", ".vx-lane.expand", (e) => {
		if (e.type === "keydown" && !["Enter", " "].includes(e.key)) return;
		e.preventDefault();
		const team = e.currentTarget.dataset.team;
		vertex_outreach.team_panel(team, { period: state.period, date: state.date });
	});

	function load() {
		frappe.call({
			method: "vertex_outreach.operations.standings.get_standings",
			args: { period: state.period, date: state.date },
			callback: (r) => r.message && render(r.message),
		});
	}

	return {
		$race,
		load,
		set(values) {
			Object.assign(state, values);
			load();
		},
		get data() {
			return state.data;
		},
		get metric() {
			return state.metric;
		},
	};
};

// One team's side panel: its figures for the period, its goals, its people and its latest
// entries (vertex_outreach.operations.standings.team_panel). Managers also see each person's place
// in the team, "—" for someone with nothing done yet.
vertex_outreach.team_panel = function (team, opts = {}) {
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const panel = ui.side_panel(team);
	frappe
		.call({
			method: "vertex_outreach.operations.standings.team_panel",
			args: { team, period: opts.period || "Week", date: opts.date || null },
		})
		.then((r) => {
			const d = r && r.message;
			if (!d) return panel.close();
			panel.set_title(d.label, d.lead_line || (d.it_partner_name ? "" : __("No lead set")));
			const t = d.totals;
			const reports = d.reports
				? __("{0} of {1}", [d.reports.in, d.reports.expected])
				: "—";
			const missing = d.reports && d.reports.missing_dates.length
				? `<p class="vx-small vx-warn">${esc(__("Missing: {0}", [d.reports.missing_dates.map((x) => ui.uk_date(x)).join(", ")]))}</p>`
				: "";
			const figure = (label, value) => `<div class="vx-cell"><div class="k">${esc(label)}</div><div class="v tn">${esc(value)}</div></div>`;
			const goals = d.goals.length
				? `<ul class="vx-side-list">${d.goals
						.map(
							(g) => `<li><div><b>${esc(g.metric_label)}</b> <small>${esc(__(g.period))}${g.inherited_from ? " · " + __("from the Every team goal") : ""}</small></div>
								${ui.goal_bar(g.actual, g.target_value, ui.status_bar_class(g.status))}${ui.status_pill(g.status)}</li>`
						)
						.join("")}</ul>`
				: `<p class="vx-muted">${__("No goals for this team yet.")}</p>`;
			const places = d.people.some((p) => p.position_label != null);
			const people = d.people.length
				? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr>${places ? `<th>${__("Place")}</th>` : ""}<th>${__("Name")}</th><th class="r">${__("Held")}</th><th class="r">${__("SLAs")}</th><th class="r">${__("Portal")}</th></tr></thead><tbody>${d.people
						.map(
							(p) => `<tr>${places ? `<td class="tn">${esc(p.position_label || "—")}</td>` : ""}<td>${esc(p.name)}</td>
								<td class="r tn">${p.meetings_held}</td><td class="r tn">${p.slas_signed}</td><td class="r tn">${p.portal_given}</td></tr>`
						)
						.join("")}</tbody></table></div>`
				: `<p class="vx-muted">${__("No members yet.")}</p>`;
			const recent = d.recent.length
				? `<ul class="vx-side-list">${d.recent
						.map((e) => `<li><div>${esc(e.text)}<small>${esc(e.who)} · ${esc(ui.uk_date(e.date))}</small></div></li>`)
						.join("")}</ul>`
				: `<p class="vx-muted">${__("Nothing entered yet.")}</p>`;
			panel.$body.html(`
				<p class="vx-small vx-muted">${esc(ui.range_in_words(d.from_date, d.to_date))}</p>
				<div class="vx-side-figures">
					${figure(__("Meetings held"), t.meetings_booked != null ? __("{0} of {1} booked", [t.meetings_held, t.meetings_booked]) : t.meetings_held)}${figure(__("SLAs signed"), t.slas_signed)}
					${figure(__("Portal given"), t.portal_given)}${figure(__("Reports in"), reports)}
				</div>${missing}
				<h3>${__("Goals")}</h3>${goals}
				<h3>${__("People")}</h3>${people}
				<h3>${__("Recent entries")}</h3>${recent}`);
		});
	return panel;
};
