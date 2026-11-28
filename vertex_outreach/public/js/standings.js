// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The "Team standings" card on the Operations Dashboard and My Work. Positions, scores and zones
// all come from vertex_outreach.operations.standings; the card only shows them. Colour is used
// only for the zone markers (green, amber, red).
frappe.provide("vertex_outreach");

vertex_outreach.standings_card = function ($parent, opts = {}) {
	const ui = vertex_outreach.ui;
	const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	const ZONE = { green: "vx-good", amber: "vx-warn", red: "vx-bad" };
	const ZONE_WORD = { green: __("Ahead"), amber: __("Last, but on pace"), red: __("Last") };
	const THIS = { Day: __("today"), Week: __("this week"), Month: __("this month") };
	const state = { period: "Week", date: opts.date || null, data: null, open: new Set() };

	const $card = $(`<section class="vx-section vx-standings">
		<div class="vx-group-head">
			<span class="vx-label">${__("Team standings")}</span>
			<span class="vx-standings-switch"></span>
		</div>
		<div class="vx-me"></div>
		<div class="vx-standings-body"></div>
	</section>`).appendTo($parent);
	ui.segmented(
		[
			["Day", __("Day")],
			["Week", __("Week")],
			["Month", __("Month")],
		],
		state.period,
		(value) => {
			state.period = value;
			load();
		}
	)
		.addClass("vx-seg-small")
		.appendTo($card.find(".vx-standings-switch"));

	function marker(zone, label) {
		if (!zone) return `<span class="vx-faint">${esc(label)}</span>`;
		return `<span class="vx-zone ${ZONE[zone]}" title="${esc(ZONE_WORD[zone])}"><i aria-hidden="true"></i>${esc(label)}<span class="sr-only"> (${esc(ZONE_WORD[zone])})</span></span>`;
	}

	function metric_cell(m) {
		const figure =
			m.target == null
				? `<div class="vx-small vx-faint">${m.actual} · ${__("no goal")}</div>`
				: `<div class="vx-small vx-muted">${m.actual} / ${Math.round(m.target)}</div>`;
		return `<td class="vx-num">${m.position ? marker(m.zone, m.position_label) : `<span class="vx-faint">—</span>`}${figure}</td>`;
	}

	function people_row(data, team, span) {
		const people = (data.people || {})[team] || [];
		const list = people.length
			? people
					.map((p) => `<span>${esc(p.position_label)} ${esc(p.name)} <span class="vx-faint">${p.score}%</span></span>`)
					.join(" · ")
			: __("No members");
		return `<tr class="vx-people-row"><td colspan="${span}" class="vx-small vx-muted">${list}</td></tr>`;
	}

	function render(data) {
		state.data = data;
		const me = data.me;
		$card.find(".vx-me").html(
			opts.show_me && me
				? `<p class="vx-strong" style="margin: 0 0 12px">${__("You're {0} of {1} in your team {2}", [me.position_label, me.of, THIS[data.period]])}
					<span class="vx-small vx-muted"> · ${__("on your {0}", [__(me.basis)])}</span></p>`
				: ""
		);
		const head = data.metrics.map((m) => `<th class="vx-num">${esc(m.label)}</th>`).join("");
		const span = data.metrics.length + 3;
		const can_expand = !!data.people;
		const rows = data.rows
			.map((r) => {
				const name = `${esc(r.team)}${r.mine ? ` <span class="vx-small vx-muted">· ${__("your team")}</span>` : ""}`;
				const row = `<tr class="${r.mine ? "vx-mine" : ""} ${can_expand ? "vx-expand" : ""}" data-team="${esc(r.team)}">
					<td>${r.position ? marker(r.zone, r.position_label) : `<span class="vx-faint">—</span>`}</td>
					<td class="vx-team-cell">${name}</td>
					${data.metrics.map((m) => metric_cell(r.metrics[m.metric])).join("")}
					<td class="vx-num">${r.position ? `${marker(r.zone, r.position_label)}<div class="vx-small vx-muted">${r.score}%</div>` : `<span class="vx-faint">—</span>`}</td>
				</tr>`;
				return row + (can_expand && state.open.has(r.team) ? people_row(data, r.team, span) : "");
			})
			.join("");
		$card.find(".vx-standings-body").html(
			data.rows.length
				? `<div class="vx-table-wrap"><table class="vx-table vx-standings-table">
					<thead><tr><th>${__("Pos")}</th><th>${__("Team")}</th>${head}<th class="vx-num">${__("Overall")}</th></tr></thead>
					<tbody>${rows}</tbody></table></div>
					<div class="vx-small vx-muted" style="margin-top: 8px">${esc(ui.range_in_words(data.from_date, data.to_date))} ·
					${__("against each team's goals, pro-rated to working days so far")}${can_expand ? " · " + __("click a team to see its people") : ""}</div>`
				: `<div class="vx-empty">${__("No active teams.")}</div>`
		);
	}

	$card.on("click", "tr.vx-expand", (e) => {
		const team = e.currentTarget.dataset.team;
		state.open.has(team) ? state.open.delete(team) : state.open.add(team);
		render(state.data);
	});

	function load() {
		frappe.call({
			method: "vertex_outreach.operations.standings.get_standings",
			args: { period: state.period, date: state.date },
			callback: (r) => r.message && render(r.message),
		});
	}

	return {
		load,
		set_date(date) {
			state.date = date;
			load();
		},
	};
};
