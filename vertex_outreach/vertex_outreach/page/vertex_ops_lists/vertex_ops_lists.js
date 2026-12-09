// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Company lists (Operations only): the Follow-up pool (assign ticked companies to a team, or share
// them out evenly after a preview), Operations follow-ups, the Ownership check list (Held / Not held
// per team meeting, Move to the team of the first held meeting) and Confirm outcomes (bulk outcomes
// for imported meetings with no recorded outcome). Everything comes from vertex_outreach.central
// and every change is logged on the company's timeline. Open a tab directly with ?tab=pool|ops|check|outcomes.

frappe.pages["vertex-ops-lists"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Company lists"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const C = "vertex_outreach.central.";
	const TABS = [
		{ key: "pool", label: __("Follow-up pool") },
		{ key: "ops", label: __("Operations follow-ups") },
		{ key: "check", label: __("Ownership check") },
		{ key: "outcomes", label: __("Confirm outcomes") },
	];
	const state = { tab: "pool", data: null, ticked: new Set(), filters: { team: "", from_date: "", to_date: "" } };

	const $main = ui.shell(wrapper, page, "vertex-ops-lists");
	const { $when, $ctrl } = ui.top($main, __("Company lists"));
	const $tabs = $(`<div class="vx-seg" role="tablist"></div>`).appendTo($ctrl);
	const $panel = $(`<section class="vx-row"><div class="vx-panel">${ui.skeleton(8)}</div></section>`).appendTo($main).find(".vx-panel");

	const id_cell = (r) => `<span class="tn vx-id">${esc(r.vertex_id || "")}</span>`;
	const company = (name, id) => vertex_outreach.company_link(name, id);
	const date = (d) => (d ? esc(ui.uk_date(d)) : "—");

	function tabs() {
		$tabs.html(TABS.map((t) => `<button type="button" role="tab" class="${t.key === state.tab ? "on" : ""}" aria-selected="${t.key === state.tab}" data-tab="${t.key}">${esc(t.label)}</button>`).join(""));
	}
	$tabs.on("click", "[data-tab]", function () {
		state.tab = this.dataset.tab;
		state.ticked.clear();
		load();
	});

	function load() {
		tabs();
		$panel.html(ui.skeleton(8));
		const method = { pool: "pool.get_pool", ops: "lists.get_ops_follow_ups", check: "lists.get_ownership_check", outcomes: "lists.get_unrecorded" }[state.tab];
		const args = state.tab === "outcomes" ? state.filters : {};
		frappe.call({ method: C + method, args, type: "GET" }).then((r) => {
			if (!r || !r.message) return;
			state.data = r.message;
			({ pool: render_pool, ops: render_ops, check: render_check, outcomes: render_outcomes })[state.tab]();
		});
	}

	function tick_box(name) {
		return `<input type="checkbox" class="vx-tick" data-name="${esc(name)}" ${state.ticked.has(name) ? "checked" : ""} aria-label="${__("Tick")}">`;
	}
	$panel.on("change", ".vx-tick", function () {
		this.checked ? state.ticked.add(this.dataset.name) : state.ticked.delete(this.dataset.name);
		$panel.find(".vx-ticked").text(__("{0} ticked", [state.ticked.size]));
	});
	$panel.on("change", ".vx-tick-all", function () {
		const on = this.checked;
		$panel.find(".vx-tick").each(function () {
			this.checked = on;
			on ? state.ticked.add(this.dataset.name) : state.ticked.delete(this.dataset.name);
		});
		$panel.find(".vx-ticked").text(__("{0} ticked", [state.ticked.size]));
	});

	// Follow-up pool
	function render_pool() {
		const d = state.data;
		$when.text(__("{0} companies in the pool", [d.rows.length]) + (d.returned ? ` · ${__("{0} returned", [d.returned])}` : ""));
		const teams = d.teams.map((t) => `<option value="${esc(t.team)}">${esc(t.label)}</option>`).join("");
		const rows = d.rows
			.map(
				(r) => `<tr class="${r.returned_to_pool_on ? "vx-flag" : ""}">
				<td>${tick_box(r.name)}</td><td>${id_cell(r)}</td>
				<td><div class="n">${company(r.organization, r.name)}</div><div class="s vx-muted">${esc(r.export_status || r.company_status || "")}</div></td>
				<td>${esc(r.country || "—")}${r.excluded_country ? ` <span class="vx-pill off">${__("Excluded")}</span>` : ""}</td>
				<td class="tn">${date(r.last_activity_date)}</td>
				<td><div class="s">${esc(__("SLA: {0}", [r.sla_status || "—"]))}</div><div class="s">${esc(__("Portal: {0}", [r.portal_status || "—"]))}</div></td>
				<td class="s">${esc(r.why)}</td></tr>`
			)
			.join("");
		$panel.html(`<div class="vx-ph"><div><h3>${__("Follow-up pool")}</h3><p>${__("Companies nobody owns. Active partners and those awaiting documentation first. Operations companies are never here.")}</p></div>
			<div class="vx-actions"><span class="vx-ticked vx-muted">${__("{0} ticked", [state.ticked.size])}</span>
			<select class="vx-pool-team"><option value="">${__("Assign to…")}</option>${teams}</select>
			<button type="button" class="vx-btn sm vx-assign">${__("Assign ticked")}</button>
			<button type="button" class="vx-btn sm ghost vx-share">${__("Share out evenly")}</button></div></div>
			${d.rows.length ? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th><input type="checkbox" class="vx-tick-all" aria-label="${__("Tick all")}"></th>
				<th>${__("ID")}</th><th>${__("Company")}</th><th>${__("Country")}</th><th>${__("Last activity")}</th><th>${__("SLA / portal")}</th><th>${__("Why unassigned")}</th></tr></thead>
				<tbody>${rows}</tbody></table></div>` : `<div class="vx-empty">${__("The pool is empty.")}</div>`}`);
	}
	$panel.on("click", ".vx-assign", function () {
		const team = $panel.find(".vx-pool-team").val();
		if (!team) return frappe.msgprint(__("Choose the team."));
		if (!state.ticked.size) return frappe.msgprint(__("Tick the companies to assign."));
		ui.busy(this, () => frappe.call({ method: C + "pool.assign_to_team", args: { names: [...state.ticked], team } })).then((r) => {
			if (!r) return;
			frappe.show_alert({ message: esc(r.message.message), indicator: "green" }, 5);
			state.ticked.clear();
			load();
		});
	});
	$panel.on("click", ".vx-share", function () {
		const names = state.ticked.size ? [...state.ticked] : null;
		ui.busy(this, () => frappe.call({ method: C + "pool.share_out", args: { names, confirm: 0 } })).then((r) => {
			if (!r) return;
			const p = r.message;
			const counts = Object.entries(p.counts).map(([t, n]) => `<li>${esc(t)}: <b>${n}</b></li>`).join("");
			const lines = p.preview
				.slice(0, 300)
				.map((x) => `<tr><td class="tn">${esc(x.vertex_id)}</td><td>${esc(x.company || "")}</td><td>${esc(x.team_label || x.skipped)}</td></tr>`)
				.join("");
			const dlg = new frappe.ui.Dialog({
				title: __("Share out evenly: preview"),
				size: "large",
				fields: [{ fieldtype: "HTML", options: `<p>${__("Round-robin over the active teams. Excluded countries stay in the pool.")}</p><ul>${counts}</ul>
					${p.skipped ? `<p>${esc(__("{0} skipped (excluded country).", [p.skipped]))}</p>` : ""}
					<div style="max-height:360px;overflow:auto"><table class="table table-sm"><tbody>${lines}</tbody></table></div>` }],
				primary_action_label: __("Save these assignments"),
				primary_action() {
					dlg.hide();
					frappe.call({ method: C + "pool.share_out", args: { names, confirm: 1 } }).then((x) => {
						if (!x) return;
						frappe.show_alert({ message: esc(x.message.message), indicator: "green" }, 5);
						state.ticked.clear();
						load();
					});
				},
			});
			dlg.show();
		});
	});

	// Operations follow-ups
	function render_ops() {
		const d = state.data;
		$when.text(__("{0} companies", [d.rows.length]));
		const rows = d.rows
			.map(
				(r) => `<tr><td>${id_cell(r)}</td>
				<td><div class="n">${company(r.organization, r.name)}</div><div class="s vx-muted">${esc(r.export_status || r.company_status || "")}</div></td>
				<td>${esc(r.country || "—")}</td><td class="tn">${date(r.last_activity_date)}</td>
				<td><div class="s">${esc(__("SLA: {0}", [r.sla_status || "—"]))}</div><div class="s">${esc(__("Portal: {0}", [r.portal_status || "—"]))}</div></td>
				<td>${r.checks.length ? `<ul class="vx-checks">${r.checks.map((c) => `<li><span class="vx-pill ${c.severity === "High" ? "miss" : c.severity === "Medium" ? "warn" : "off"}">${esc(c.severity)}</span> ${esc(c.problem)}</li>`).join("")}</ul>` : "—"}</td></tr>`
			)
			.join("");
		$panel.html(`<div class="vx-ph"><div><h3>${__("Operations follow-ups")}</h3><p>${__("Companies Operations own that need following up, oldest activity first. They stay with Operations; the 7-day pool rule doesn't apply.")}</p></div></div>
			${d.rows.length ? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("ID")}</th><th>${__("Company")}</th><th>${__("Country")}</th><th>${__("Last activity")}</th><th>${__("SLA / portal")}</th><th>${__("Needs checking")}</th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="vx-empty">${__("Nothing to follow up.")}</div>`}
			<div class="vx-ph"><div><h3>${__("Checks for Operations")}</h3><p>${__("Duplicates, ownership, policy and data conflicts, from every team. Team leads never see these.")}</p></div></div>
			${vertex_outreach.checks_html(d.check_groups || [], { empty: `<div class="vx-empty">${__("No checks for Operations. Nice.")}</div>` })}`);
		vertex_outreach.bind_checks(
			$panel,
			(name) => (d.check_groups || []).flatMap((g) => g.items).find((i) => i.name === name),
			() => load()
		);
	}

	// Ownership check
	function meeting_line(m, decide) {
		const buttons = decide
			? `<button type="button" class="vx-btn sm vx-held" data-m="${esc(m.name)}" data-held="1">${__("Held")}</button>
				<button type="button" class="vx-btn sm ghost vx-held" data-m="${esc(m.name)}" data-held="0">${__("Not held")}</button>`
			: "";
		return `<li><span class="tn vx-id">${esc(m.vertex_id)}</span> ${date(m.date)} ${esc(m.time || "")} · ${esc(m.team_label)} · <b>${esc(m.status_label)}</b>
			${m.original && m.original !== m.status_label ? `<small class="vx-muted">(${esc(__("export: {0}", [m.original]))})</small>` : ""}
			${m.confirmed ? `<span class="vx-pill in">${__("Confirmed")}</span>` : ""} ${buttons}</li>`;
	}
	function render_check() {
		const d = state.data;
		$when.text(__("{0} companies to check", [d.rows.length]));
		const cards = d.rows
			.map(
				(r) => `<article class="vx-check-card">
				<header>${id_cell(r)} <b>${company(r.company, r.name)}</b> <span class="vx-muted">${esc(r.country || "")}</span>
					<span class="vx-pill off">${esc(__("Owner: {0}", [r.owner]))}</span></header>
				<p class="s">${esc(r.reason)}</p>
				<h4>${__("Team meetings")}</h4><ul>${r.meetings.map((m) => meeting_line(m, true)).join("") || `<li class="vx-muted">${__("None")}</li>`}</ul>
				${r.ops_meetings.length ? `<h4>${__("Operations meetings")}</h4><ul>${r.ops_meetings.map((m) => meeting_line(m, false)).join("")}</ul>` : ""}
				<footer>${r.offer ? `<button type="button" class="vx-btn sm vx-move" data-id="${esc(r.name)}">${esc(__("Move to {0} (first held meeting)", [r.offer.team_label]))}</button>` : ""}
					<button type="button" class="vx-btn sm ghost vx-keep" data-id="${esc(r.name)}">${__("Keep the owner")}</button></footer>
			</article>`
			)
			.join("");
		$panel.html(`<div class="vx-ph"><div><h3>${__("Ownership check")}</h3><p>${__("Companies a VA team met or booked while Operations or another team owns them. Nothing moves by itself: confirm each team meeting, then decide.")}</p></div></div>
			${d.rows.length ? `<div class="vx-check-list">${cards}</div>` : `<div class="vx-empty">${__("Nothing to check.")}</div>`}`);
	}
	$panel.on("click", ".vx-held", function () {
		ui.busy(this, () => frappe.call({ method: C + "lists.decide_meeting", args: { meeting: this.dataset.m, held: this.dataset.held } })).then((r) => r && load());
	});
	$panel.on("click", ".vx-move", function () {
		const id = this.dataset.id;
		frappe.confirm(__("Move this company to the team of its first held meeting? It is logged on the timeline."), () =>
			frappe.call({ method: C + "lists.move_to_first_held", args: { id } }).then((r) => {
				if (!r) return;
				frappe.show_alert({ message: esc(r.message.message), indicator: "green" }, 5);
				load();
			})
		);
	});
	$panel.on("click", ".vx-keep", function () {
		const id = this.dataset.id;
		frappe.prompt({ fieldname: "reason", fieldtype: "Small Text", label: __("Why does the owner stay?"), reqd: 1 }, (v) =>
			frappe.call({ method: C + "lists.keep_owner", args: { id, reason: v.reason } }).then((r) => r && load()), __("Keep the owner"));
	});

	// Confirm outcomes
	function render_outcomes() {
		const d = state.data;
		$when.text(__("{0} meetings with no recorded outcome", [d.rows.length]));
		const f = state.filters;
		const teams = [`<option value="">${__("All teams")}</option>`, `<option value="Operations" ${f.team === "Operations" ? "selected" : ""}>${__("Operations")}</option>`]
			.concat(d.teams.map((t) => `<option value="${esc(t.team)}" ${f.team === t.team ? "selected" : ""}>${esc(t.label)}</option>`))
			.join("");
		const outcomes = d.outcomes.map((o) => `<option value="${esc(o.value)}">${esc(o.label)}</option>`).join("");
		const rows = d.rows
			.map(
				(m) => `<tr><td>${tick_box(m.name)}</td><td class="tn vx-id">${esc(m.vertex_id)}</td>
				<td><div class="n">${company(m.company, m.lead)}</div><div class="s vx-muted">${esc(m.company_vertex_id || "")} · ${esc(m.owner)}</div></td>
				<td class="tn">${date(m.date)} ${esc(m.time || "")}</td><td>${esc(m.team_label)}</td><td class="s">${esc(m.original)}</td></tr>`
			)
			.join("");
		$panel.html(`<div class="vx-ph"><div><h3>${__("Confirm outcomes")}</h3><p>${__("Imported meetings with no recorded outcome. Set the outcome for the ticked ones; owners follow the first-held rule (Operations companies stay with Operations unless a team meeting is now the first held).")}</p></div></div>
			<div class="vx-filters"><label class="vx-s-field"><span>${__("Team")}</span><select class="vx-o-team">${teams}</select></label>
				<label class="vx-s-field"><span>${__("From")}</span><input type="date" class="vx-o-from" value="${esc(f.from_date)}"></label>
				<label class="vx-s-field"><span>${__("To")}</span><input type="date" class="vx-o-to" value="${esc(f.to_date)}"></label>
				<div class="vx-actions"><span class="vx-ticked vx-muted">${__("{0} ticked", [state.ticked.size])}</span>
				<select class="vx-o-outcome"><option value="">${__("Set outcome…")}</option>${outcomes}</select>
				<button type="button" class="vx-btn sm vx-o-save">${__("Save for ticked")}</button></div></div>
			${d.rows.length ? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th><input type="checkbox" class="vx-tick-all" aria-label="${__("Tick all")}"></th><th>${__("ID")}</th><th>${__("Company")}</th><th>${__("When (UK)")}</th><th>${__("Team")}</th><th>${__("In the export")}</th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="vx-empty">${__("Every imported meeting has an outcome.")}</div>`}`);
	}
	$panel.on("change", ".vx-o-team, .vx-o-from, .vx-o-to", function () {
		state.filters = { team: $panel.find(".vx-o-team").val(), from_date: $panel.find(".vx-o-from").val(), to_date: $panel.find(".vx-o-to").val() };
		state.ticked.clear();
		load();
	});
	$panel.on("click", ".vx-o-save", function () {
		const outcome = $panel.find(".vx-o-outcome").val();
		if (!outcome) return frappe.msgprint(__("Choose the outcome."));
		if (!state.ticked.size) return frappe.msgprint(__("Tick the meetings."));
		frappe.confirm(__("Set {0} on {1} meetings? Each change is logged.", [esc($panel.find(".vx-o-outcome option:selected").text()), state.ticked.size]), () =>
			frappe.call({ method: C + "lists.confirm_outcomes", args: { meetings: [...state.ticked], outcome } }).then((r) => {
				if (!r) return;
				frappe.show_alert({ message: esc(r.message.message), indicator: "green" }, 7);
				state.ticked.clear();
				load();
			})
		);
	});

	$panel.on("click", "a.vx-co-link", function (e) {
		if (e.ctrlKey || e.metaKey) return;
		e.preventDefault();
		vertex_outreach.open_company(new URL(this.href).searchParams.get("id"));
	});

	wrapper.vo_take_route = function () {
		const tab = (frappe.route_options || {}).tab || new URLSearchParams(window.location.search).get("tab");
		frappe.route_options = null;
		if (tab && TABS.some((t) => t.key === tab)) state.tab = tab;
		load();
	};
	wrapper.vo_take_route();
};

frappe.pages["vertex-ops-lists"].on_page_show = function (wrapper) {
	if (wrapper.vo_loaded && wrapper.vo_take_route) wrapper.vo_take_route();
	wrapper.vo_loaded = true;
};
