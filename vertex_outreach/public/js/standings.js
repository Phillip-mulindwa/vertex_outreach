// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The hero "team race": one lane per team from the team standings
// (vertex_outreach.operations.standings). The bar shows how far along the period's goals a team is
// (its overall score times the share of the period gone), the pin its overall position, the thin
// line where a team on pace is by today and the dotted line the goal. The last place is red, or
// amber when that team is on pace; every rule lives on the server.
frappe.provide("vertex_outreach");

vertex_outreach.race_panel = function ($parent, opts = {}) {
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const GOAL_WORD = { Day: __("Daily goal"), Week: __("Weekly goal"), Month: __("Monthly goal") };
	const SHORT = { meetings_held: __("Meetings"), slas_signed: __("SLAs"), portal_given: __("Portal") };
	const state = { period: opts.period || "Week", date: opts.date || null, data: null, open: new Set(), animated: false };

	const $race = $(`<section class="vx-race" aria-label="${__("Team race")}">
		<div class="vx-race-head"><div class="vx-race-title"></div><div class="vx-race-meta"></div></div>
		<div class="vx-me-line"></div>
		<div class="vx-lanes" role="list"></div>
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
		const expand = !!data.people;
		const people =
			expand && state.open.has(r.team)
				? `<div class="vx-lane-people">${
						(data.people[r.team] || [])
							.map((p) => `<b>${esc(p.position_label)}</b> ${esc(p.name)} ${p.score}%`)
							.join(" · ") || __("No members")
					}</div>`
				: "";
		return `<div class="vx-lane ${r.mine ? "mine" : ""} ${expand ? "expand" : ""}" role="listitem" data-team="${esc(r.team)}"
				${expand ? `tabindex="0" aria-expanded="${state.open.has(r.team)}"` : ""} aria-label="${esc(label)}">
				<div class="nm">${esc(r.team)}${r.mine ? ` <span class="sr-only">(${__("your team")})</span>` : ""}<small>${esc(figures || __("No goals this period"))}</small></div>
				<div class="vx-track" aria-hidden="true">${track}</div>
				<div class="sc tn">${ranked ? `${r.progress}<small>%</small>` : "—"}</div>
			</div>${people}`;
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
			<span>${__("Ranked on meetings held, SLAs signed and portal given against each team's goals")}${data.people ? " · " + __("select a team to see its people") : ""}</span>`);
		// one load animation (CSS skips it for prefers-reduced-motion)
		$race.toggleClass("animate", !state.animated);
		state.animated = true;
	}

	$race.on("click keydown", ".vx-lane.expand", (e) => {
		if (e.type === "keydown" && !["Enter", " "].includes(e.key)) return;
		e.preventDefault();
		const team = e.currentTarget.dataset.team;
		state.open.has(team) ? state.open.delete(team) : state.open.add(team);
		render(state.data);
		$race.find(`.vx-lane[data-team="${CSS.escape(team)}"]`).trigger("focus");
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
