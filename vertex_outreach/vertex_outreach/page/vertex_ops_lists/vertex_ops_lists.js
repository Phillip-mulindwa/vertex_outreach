// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Company lists (Operations only): the Follow-up pool (assign ticked companies to a team, or share
// them out evenly after a preview), Operations follow-ups, the Ownership check list (Held / Not held
// per team meeting, Move to the team of the first held meeting) and Confirm outcomes (bulk outcomes
// for imported meetings with no recorded outcome). Everything comes from vertex_outreach.central
// and every change is logged on the company's timeline. The Fix list answers Needs Checking items
// (central/actions.py); Conflicts shows each company in conflict once, with one-click answers
// (central/conflicts.py). Open a tab directly with ?tab=pool|ops|check|outcomes|fix|conflicts.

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
		{ key: "fix", label: __("Fix list") },
		{ key: "conflicts", label: __("Conflicts") },
	];
	const state = { tab: "pool", data: null, ticked: new Set(), filters: { team: "", from_date: "", to_date: "" }, fix: { kind: "", team: "", severity: "" } };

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
		vertex_outreach.live.set_tab(state.tab);
		load();
	});

	// quiet: a live refresh, drawn in place (no skeleton, same scroll, ticked boxes kept)
	const latest = vertex_outreach.live.latest();
	function load(quiet) {
		tabs();
		if (!quiet) $panel.html(ui.skeleton(8));
		const token = latest();
		const tab = state.tab;
		const method = { pool: "pool.get_pool", ops: "lists.get_ops_follow_ups", check: "lists.get_ownership_check", outcomes: "lists.get_unrecorded", fix: "actions.get_fix_list", conflicts: "conflicts.get_conflicts" }[state.tab];
		const args = state.tab === "outcomes" ? state.filters : state.tab === "fix" ? state.fix : {};
		frappe.call({ method: C + method, args, type: "GET" }).then((r) => {
			// a newer request (another tab, or a later refresh) draws instead
			if (!r || !r.message || !token.current() || tab !== state.tab) return;
			state.data = r.message;
			const draw = () => ({ pool: render_pool, ops: render_ops, check: render_check, outcomes: render_outcomes, fix: render_fix, conflicts: render_conflicts })[tab]();
			quiet ? vertex_outreach.live.keep(() => keep_fields(draw)) : draw();
		});
	}

	// a refresh keeps what was picked but not yet saved (the pool's team, an outcome to set...)
	const FIELDS = "select, input:not([type=checkbox]):not([type=radio])";
	function keep_fields(draw) {
		const picked = {};
		$panel.find(FIELDS).each(function (i) {
			picked[`${this.className}|${this.dataset.name || ""}|${i}`] = $(this).val();
		});
		draw();
		$panel.find(FIELDS).each(function (i) {
			const k = `${this.className}|${this.dataset.name || ""}|${i}`;
			if (k in picked && picked[k] !== null && $(this).val() !== picked[k]) $(this).val(picked[k]);
		});
		// ticked rows that have since gone (assigned or answered elsewhere) drop out of the count
		const shown = new Set($panel.find(".vx-tick, .vx-chk-tick").map(function () {
			return this.dataset.name || this.dataset.chk;
		}).get());
		[...state.ticked].forEach((n) => shown.has(n) || state.ticked.delete(n));
		$panel.find(".vx-ticked").text(__("{0} ticked", [state.ticked.size]));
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
				.map((x) => `<tr><td class="tn">${esc(x.vertex_id)}</td><td>${company(x.company, x.name)}</td><td>${esc(x.team_label || x.skipped)}</td></tr>`)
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
			${d.rows.length ? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("ID")}</th><th>${__("Company")}</th><th>${__("Country")}</th><th>${__("Last activity")}</th><th>${__("SLA / portal")}</th><th>${__("Needs checking")}</th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="vx-empty">${__("Nothing to follow up.")}</div>`}`);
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

	// Fix list (Operations): every open Needs Checking item as a question with its buttons,
	// filtered by kind, team and severity; tick several and give them the same answer
	const BULK = [
		["not_a_problem", __("Not a problem")],
		["keep", __("Keep what's there")],
		["not_needed", __("Not needed")],
		["follow_up_sent", __("Follow-up sent")],
		["signed", __("SLA signed")],
		["sent", __("SLA sent, not signed yet")],
		["resolve", __("Resolve (with a note)")],
	];
	function render_fix() {
		const d = state.data;
		const f = state.fix;
		const opt = (v, label, on) => `<option value="${esc(v)}" ${on === v ? "selected" : ""}>${esc(label)}</option>`;
		const kinds = [opt("", __("Every kind"), f.kind), ...d.kinds.map((k) => opt(k, `${__(k)} (${d.counts[k] || 0})`, f.kind))].join("");
		const teams = [opt("", __("Every team"), f.team), opt("Operations", __("Operations"), f.team), opt("Unassigned", __("Unassigned"), f.team), ...d.teams.map((t) => opt(t.team, t.label, f.team))].join("");
		const sev = [opt("", __("Any severity"), f.severity), ...["High", "Medium", "Low"].map((s) => opt(s, __(s), f.severity))].join("");
		$when.text(__("{0} open", [d.total]));
		$panel.html(`<div class="vx-ph"><div><h3>${__("Fix list")}</h3><p>${__("Every open item, highest severity first. Answer one with its buttons, or tick several and give them the same answer. Each answer is logged on the company with your name.")}</p></div></div>
			<div class="vx-filters"><label class="vx-s-field"><span>${__("Kind")}</span><select class="vx-f-kind">${kinds}</select></label>
				<label class="vx-s-field"><span>${__("Team")}</span><select class="vx-f-team">${teams}</select></label>
				<label class="vx-s-field"><span>${__("Severity")}</span><select class="vx-f-sev">${sev}</select></label>
				<div class="vx-actions"><label class="vx-muted"><input type="checkbox" class="vx-f-all"> ${__("Select all shown")}</label>
				<span class="vx-ticked vx-muted">${__("{0} ticked", [state.ticked.size])}</span>
				<select class="vx-f-answer"><option value="">${__("Same answer for all selected…")}</option>${BULK.map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join("")}</select>
				<button type="button" class="vx-btn sm vx-f-save">${__("Answer ticked")}</button></div></div>
			${vertex_outreach.checks_list_html(d.items, { tick: true, team: true, empty: __("Nothing open with these filters.") })}
			${d.total > d.items.length ? `<p class="vx-muted">${esc(__("Showing {0} of {1}. Narrow the filters to see the rest.", [d.items.length, d.total]))}</p>` : ""}`);
		$panel.find(".vx-chk-tick").each(function () {
			this.checked = state.ticked.has(this.dataset.chk);
		});
	}
	$panel.on("change", ".vx-f-kind, .vx-f-team, .vx-f-sev", function () {
		state.fix = { kind: $panel.find(".vx-f-kind").val(), team: $panel.find(".vx-f-team").val(), severity: $panel.find(".vx-f-sev").val() };
		state.ticked.clear();
		load();
	});
	$panel.on("change", ".vx-chk-tick", function () {
		this.checked ? state.ticked.add(this.dataset.chk) : state.ticked.delete(this.dataset.chk);
		$panel.find(".vx-ticked").text(__("{0} ticked", [state.ticked.size]));
	});
	$panel.on("change", ".vx-f-all", function () {
		const on = this.checked;
		$panel.find(".vx-chk-tick").each(function () {
			this.checked = on;
			on ? state.ticked.add(this.dataset.chk) : state.ticked.delete(this.dataset.chk);
		});
		$panel.find(".vx-ticked").text(__("{0} ticked", [state.ticked.size]));
	});
	$panel.on("click", ".vx-f-save", function () {
		const action = $panel.find(".vx-f-answer").val();
		if (!action) return frappe.msgprint(__("Choose the answer."));
		if (!state.ticked.size) return frappe.msgprint(__("Tick the items."));
		const label = $panel.find(".vx-f-answer option:selected").text();
		const go = (note) =>
			frappe.call({ method: C + "actions.resolve_many", args: { names: [...state.ticked], action, note: note || "" }, freeze: true }).then((r) => {
				if (!r) return;
				const m = r.message;
				frappe.show_alert({ message: esc(m.message), indicator: m.skipped.length ? "orange" : "green" }, 7);
				if (m.skipped.length) frappe.msgprint({ title: __("Not answered"), message: m.skipped.map((s) => esc(s.why)).slice(0, 20).join("<br>") });
				state.ticked.clear();
				$(document).trigger("vx:checks-changed");
				load();
			});
		frappe.prompt({ fieldname: "note", fieldtype: "Small Text", label: action === "resolve" ? __("How were they resolved?") : __("Note (optional)"), reqd: action === "resolve" ? 1 : 0 },
			(v) => go(v.note), __("{0}: {1} items", [label, state.ticked.size]), __("Answer"));
	});
	vertex_outreach.bind_checks($panel, (name) => ((state.data && state.data.items) || []).find((i) => i.name === name), () => load());

	// Conflicts (Operations): one row per company, answered in one click
	function render_conflicts() {
		const d = state.data;
		$when.text(__("{0} companies", [d.count]));
		const rows = d.rows
			.map((r, i) => {
				const claims = r.claims
					.map((c) => `<li>${esc(__("{0} on {1}, claimed by {2} ({3})", [c.what, ui.uk_date(c.date), c.by, c.team]))}${c.reason ? ` <small class="vx-muted">${esc(c.reason)}</small>` : ""}
						<span class="vx-chk-acts"><button type="button" class="vx-s-btn ghost" data-claim="${esc(c.name)}" data-first="1">${__("Keep the first claim")}</button>
						<button type="button" class="vx-s-btn ghost" data-claim="${esc(c.name)}" data-first="0">${__("Give it to this claim")}</button></span></li>`)
					.join("");
				const items = r.items.map((x) => `<li><small>${esc(x.problem || x.category)}</small></li>`).join("");
				return `<li class="vx-chk-item vx-cf-row" data-cf="${i}"><div class="vx-chk-body">
					<div class="vx-chk-q"><span class="tn vx-id">${esc(r.vertex_id)}</span> <b>${company(r.company, r.id)}</b> <small class="vx-muted">${esc(r.country)}</small></div>
					<small>${esc(__("Owner: {0}", [r.owner]))}${r.teams.length ? ` · ${esc(__("Teams involved: {0}", [r.teams.join(", ")]))}` : ""}</small>
					<div>${r.reasons.map((x) => `<span class="vx-pill warn">${esc(x)}</span>`).join(" ")}</div>
					${items ? `<ul class="vx-cp-list">${items}</ul>` : ""}${claims ? `<ul class="vx-cp-list">${claims}</ul>` : ""}
					<div class="vx-chk-acts">${r.buttons.map((b, j) => `<button type="button" class="vx-s-btn ${j ? "ghost" : ""}" data-cf-act="${esc(b.action)}" data-value="${esc(b.value || "")}">${esc(b.label)}</button>`).join("")}
						${r.duplicate ? `<a class="vx-s-btn ghost" href="${vertex_outreach.company_url(r.id)}">${__("Merge duplicate")}</a>` : ""}</div>
				</div></li>`;
			})
			.join("");
		$panel.html(`<div class="vx-ph"><div><h3>${__("Conflicts")}</h3><p>${__("Companies met by more than one team, ownership questions, possible duplicates, duplicate claims and import conflicts, one row per company. One answer settles the company; it is logged with your name and the teams' numbers move at once.")}</p></div></div>
			${d.rows.length ? `<ul class="vx-s-list vx-chk-list">${rows}</ul>` : `<div class="vx-empty">${__("No conflicts. Nothing to decide.")}</div>`}`);
	}
	$panel.on("click", "[data-cf-act]", function () {
		const r = state.data.rows[Number($(this).closest("[data-cf]").data("cf"))];
		const action = this.dataset.cfAct;
		const team = this.dataset.value;
		const button = this;
		const go = (note) =>
			ui.busy(button, () => frappe.call({ method: C + "conflicts.resolve_conflict", args: { id: r.id, action, team, note: note || "" } })).then((x) => {
				if (!x) return;
				frappe.show_alert({ message: esc(x.message.message), indicator: "green" }, 5);
				$(button).closest(".vx-cf-row").addClass("vx-chk-done");
				$(document).trigger("vx:checks-changed");
				setTimeout(load, 900);
			});
		if (action === "move" || action === "to_operations") {
			return frappe.prompt({ fieldname: "note", fieldtype: "Small Text", label: __("Why? (optional)") }, (v) => go(v.note), button.textContent, __("Save"));
		}
		go("");
	});
	$panel.on("click", "[data-claim]", function () {
		const name = this.dataset.claim;
		const first = this.dataset.first;
		ui.busy(this, () => frappe.call({ method: C + "conflicts.decide_claim", args: { name, keep_first: first } })).then((x) => {
			if (!x) return;
			frappe.show_alert({ message: esc(x.message.message), indicator: "green" }, 5);
			load();
		});
	});

	$panel.on("click", "a.vx-co-link", function (e) {
		if (e.ctrlKey || e.metaKey) return;
		e.preventDefault();
		vertex_outreach.open_company(new URL(this.href).searchParams.get("id"));
	});

	// every tab moves by itself (live.js), in place: the tab, scroll and ticked boxes stay
	vertex_outreach.live.watch("vertex-ops-lists", () => state.data && load(true));

	// a link that names a tab (route options or ?tab=) opens it; showing the page again otherwise
	// keeps the tab that was selected and refreshes it in place
	wrapper.vo_take_route = function (again) {
		const query = new URLSearchParams(window.location.search);
		const tab = (frappe.route_options || {}).tab || query.get("tab");
		// the dashboard's "Needs checking" link names the team for the Fix list
		const fix_team = (frappe.route_options || {}).team || (tab === "fix" ? query.get("team") : null);
		if (fix_team) state.fix.team = fix_team;
		frappe.route_options = null;
		const asked = tab && TABS.some((t) => t.key === tab) && tab !== state.tab ? tab : null;
		if (asked) {
			state.tab = asked;
			state.ticked.clear();
		}
		vertex_outreach.live.set_tab(state.tab);
		load(again && !asked);
	};
	wrapper.vo_take_route();
};

frappe.pages["vertex-ops-lists"].on_page_show = function (wrapper) {
	if (wrapper.vo_loaded && wrapper.vo_take_route) wrapper.vo_take_route(true);
	wrapper.vo_loaded = true;
};
