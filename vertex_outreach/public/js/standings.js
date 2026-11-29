// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The hero "team race": one lane per team from the team standings
// (vertex_outreach.operations.standings). The bar shows how far along the period's goals a team is
// (its overall score times the share of the period gone), the pin its overall position, the thin
// line where a team on pace is by today and the dotted line the goal. The last place is red, or
// amber when that team is on pace; every rule lives on the server. Selecting a team opens its side
// panel (figures, goals, people and recent entries).
frappe.provide("vertex_outreach");

vertex_outreach.race_panel = function ($parent, opts = {}) {
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const GOAL_WORD = { Day: __("Daily goal"), Week: __("Weekly goal"), Month: __("Monthly goal") };
	const SHORT = { meetings_held: __("Meetings"), slas_signed: __("SLAs"), portal_given: __("Portal") };
	const state = { period: opts.period || "Week", date: opts.date || null, data: null, animated: false };

	const $race = $(`<section class="vx-race" aria-label="${__("Team race")}">
		<div class="vx-race-head"><div class="vx-race-title"></div><div class="vx-race-meta"></div></div>
		<div class="vx-me-line"></div>
		<div class="vx-lanes" role="list">${ui.skeleton(4, "dark")}</div>
		<div class="vx-race-foot"></div>
	</section>`).appendTo($parent);

	function lane(r, data) {
		const ranked = !!r.position;
		const zone = r.zone || "green";
		const progress = ranked ? Math.max(0, Math.min(100, r.progress)) : 0;
		const pin_left = progress >= 100 ? "calc(100% - 17px)" : progress <= 0 ? "17px" : `max(17px, ${progress}%)`;
		const figures = data.metrics
			.filter((m) => r.metrics[m.metric].target != null)
			.map((m) => `${SHORT[m.metric]} ${r.metrics[m.metric].actual} ${__("of")} ${Math.round(r.metrics[m.metric].target)}`)
			.join(" · ");
		const label = ranked
			? __("{0}: {1}, {2}% of the goal, {3}", [r.team, r.position_label, r.progress, figures])
			: __("{0}: no goals this period", [r.team]);
		const track = ranked
			? `<div class="pace" style="left:${data.pace}%"></div>
				<div class="fill ${zone === "green" ? "" : zone}" style="width:${progress}%"></div>
				<div class="pin ${zone === "green" ? "" : zone}" style="left:${pin_left}">${r.position}</div>
				<div class="goalline"></div>`
			: "";
		return `<div class="vx-lane expand ${r.mine ? "mine" : ""}" role="listitem" data-team="${esc(r.team)}"
				tabindex="0" aria-haspopup="dialog" aria-label="${esc(label)}">
				<div class="nm">${esc(r.team)}${r.mine ? ` <span class="sr-only">(${__("your team")})</span>` : ""}<small>${esc(figures || __("No goals this period"))}</small></div>
				<div class="vx-track" aria-hidden="true">${track}</div>
				<div class="sc tn">${ranked ? `${r.progress}<small>%</small>` : "—"}</div>
			</div>`;
	}

	function render(data) {
		state.data = data;
		if (opts.head) opts.head(data, $race);
		const me = data.me;
		$race.find(".vx-me-line").html(
			opts.show_me && me
				? `${__("You're {0} of {1} in your team {2}", [`<b>${esc(me.position_label)}</b>`, me.of, ui.THIS[data.period]])}
					<small> · ${__("on your {0}", [__(me.basis)])}</small>`
				: ""
		).toggle(!!(opts.show_me && me));
		$race.find(".vx-lanes").html(
			data.rows.length
				? data.rows.map((r) => lane(r, data)).join("")
				: `<div class="vx-race-empty">${__("No active teams.")}</div>`
		);
		$race.find(".vx-race-foot").html(`
			<span><i style="width:2px;height:12px;background:rgba(255,255,255,.4)"></i>${__("Where teams should be by today")}</span>
			<span><i style="width:10px;height:2px;background:repeating-linear-gradient(90deg,#fff 0 3px,transparent 3px 5px)"></i>${esc(GOAL_WORD[data.period])}</span>
			<span>${__("Ranked on meetings held, SLAs signed and portal given against each team's goals")}</span>`);
		// one load animation (CSS skips it for prefers-reduced-motion)
		$race.toggleClass("animate", !state.animated);
		state.animated = true;
	}

	$race.on("click keydown", ".vx-lane.expand", (e) => {
		if (e.type === "keydown" && !["Enter", " "].includes(e.key)) return;
		e.preventDefault();
		const team = e.currentTarget.dataset.team;
		const ranks = state.data && state.data.people ? state.data.people[team] : null;
		vertex_outreach.team_panel(team, { period: state.period, date: state.date, ranks });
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
	};
};

// One team's side panel: its figures for the period, its goals, its people and its latest
// entries (vertex_outreach.operations.standings.team_panel). `ranks` are the people's positions
// from the standings, for managers.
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
			panel.set_title(d.label, d.lead_name ? __("Lead: {0}", [d.lead_name]) : __("No lead set"));
			const t = d.totals;
			const reports = d.reports
				? __("{0} of {1}", [d.reports.in, d.reports.expected])
				: "—";
			const missing = d.reports && d.reports.missing_dates.length
				? `<p class="vx-small vx-warn">${esc(__("Missing: {0}", [d.reports.missing_dates.map((x) => moment(x).format("ddd D MMM")).join(", ")]))}</p>`
				: "";
			const figure = (label, value) => `<div class="vx-cell"><div class="k">${esc(label)}</div><div class="v tn">${esc(value)}</div></div>`;
			const ranks = Object.fromEntries((opts.ranks || []).map((p) => [p.user, p]));
			const goals = d.goals.length
				? `<ul class="vx-side-list">${d.goals
						.map(
							(g) => `<li><div><b>${esc(g.metric_label)}</b> <small>${esc(__(g.period))}${g.inherited_from ? " · " + __("from the Every team goal") : ""}</small></div>
								${ui.goal_bar(g.actual, g.target_value, ui.status_bar_class(g.status))}${ui.status_pill(g.status)}</li>`
						)
						.join("")}</ul>`
				: `<p class="vx-muted">${__("No goals for this team yet.")}</p>`;
			const people = d.people.length
				? `<table class="vx-table"><thead><tr><th>${__("Name")}</th><th class="r">${__("Held")}</th><th class="r">${__("SLAs")}</th><th class="r">${__("Portal")}</th></tr></thead><tbody>${d.people
						.map(
							(p) => `<tr><td>${ranks[p.user] && ranks[p.user].position ? `<b>${esc(ranks[p.user].position_label)}</b> ` : ""}${esc(p.name)}</td>
								<td class="r tn">${p.meetings_held}</td><td class="r tn">${p.slas_signed}</td><td class="r tn">${p.portal_given}</td></tr>`
						)
						.join("")}</tbody></table>`
				: `<p class="vx-muted">${__("No members yet.")}</p>`;
			const recent = d.recent.length
				? `<ul class="vx-side-list">${d.recent
						.map((e) => `<li><div>${esc(e.text)}<small>${esc(e.who)} · ${esc(moment(e.date).format("D MMM"))}</small></div></li>`)
						.join("")}</ul>`
				: `<p class="vx-muted">${__("Nothing entered yet.")}</p>`;
			panel.$body.html(`
				<p class="vx-small vx-muted">${esc(ui.range_in_words(d.from_date, d.to_date))}</p>
				<div class="vx-side-figures">
					${figure(__("Meetings held"), t.meetings_held)}${figure(__("SLAs signed"), t.slas_signed)}
					${figure(__("Portal given"), t.portal_given)}${figure(__("Reports in"), reports)}
				</div>${missing}
				<h3>${__("Goals")}</h3>${goals}
				<h3>${__("People")}</h3>${people}
				<h3>${__("Recent entries")}</h3>${recent}`);
		});
	return panel;
};
