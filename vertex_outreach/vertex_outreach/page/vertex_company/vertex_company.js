// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The company page (/app/vertex-company?id=...): everything one company has been through. A
// header (names, emails, WhatsApp numbers, country, where it is on the journey, the owning team,
// first and last contact), warnings that need action, the timeline (meetings, SLA and portal
// wins, report corrections, notes and comments, newest first; what didn't count stays, greyed,
// with why), and the records linked as this company. Managers can cancel a win, open a report
// correction, and link or unlink records as the same company. Everything comes from
// vertex_outreach.operations.company, which also decides who may open which company.

frappe.pages["vertex-company"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Company"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const API = "vertex_outreach.operations.company.";
	const state = { id: null, data: null, seq: 0 };
	vertex_outreach.company_page = wrapper;

	const $main = ui.shell(wrapper, page, "vertex-company");
	const { $top, $when, $ctrl } = ui.top($main, __("Company"));
	vertex_outreach.company_search($ctrl, { compact: true, placeholder: __("Find another company") });
	const $body = $(`<div class="vx-co" aria-live="polite"></div>`).appendTo($main);

	const KIND = {
		meeting: __("Meeting"),
		win: __("Win"),
		correction: __("Report corrected"),
		comment: __("Comment"),
		note: __("Note"),
		event: __("History"),
		log: __("Logged"),
	};
	const OWNER_PILL = { met: "in", assigned: "warn", operations: "off", unassigned: "miss", manager: "in" };

	function owner_html(d) {
		const kind = d.owner_kind || "unassigned";
		const tag = { met: __("Met"), assigned: __("Assigned, not met yet"), operations: __("Operations"), unassigned: __("Unassigned"), manager: __("Changed by manager") }[kind];
		const also = (d.also_met_by || []).length ? ` <span class="vx-muted vx-also-met">${esc(__("Also met by: {0}", [d.also_met_by.join(", ")]))}</span>` : "";
		return `<div class="vx-owner vx-owner-${esc(kind)}"><span class="vx-pill ${OWNER_PILL[kind] || "off"}">${esc(tag)}</span> <span>${esc(d.owner_line || "")}</span>${also}
			${d.can.change_owner ? ` <button type="button" class="vx-link vx-change-owner">${__("Change owner")}</button>` : ""}</div>`;
	}

	function status_html(d) {
		const side = d.side_statuses.includes(d.company_status);
		const at = d.status_path.indexOf(d.company_status);
		return `<ol class="vx-co-journey vx-status-path" aria-label="${__("Status: {0}", [esc(__(d.company_status || "New"))])}">${d.status_path
			.map((s, i) => `<li class="${!side && i < at ? "done" : !side && i === at ? "on" : ""}" ${!side && i === at ? 'aria-current="step"' : ""}><i aria-hidden="true"></i><span>${esc(__(s))}</span></li>`)
			.join("")}</ol>${side ? `<p><span class="vx-pill warn">${esc(__(d.company_status))}</span></p>` : ""}`;
	}

	// the same question cards and buttons as the panel and My Work (checks.js)
	function checks_html(d) {
		const items = (d.checks || []).map((c) => vertex_outreach.check_card_html(c, { company: false })).join("");
		const attention = (d.attention || []).map((m) => `<li class="vx-chk-item"><div class="vx-chk-body"><span class="vx-pill miss">${__("Needs your attention")}</span> ${esc(__("{0} on {1}: no outcome recorded yet", [m.vertex_id, ui.uk_date(m.date)]))}</div></li>`).join("");
		if (!items && !attention) return "";
		return `<section class="vx-row"><div class="vx-panel vx-co-checks"><h3>${__("Needs checking")}</h3><ul class="vx-s-list vx-chk-list">${attention}${items}</ul></div></section>`;
	}

	// a missing SLA ref is information only: it blocks nothing and is on no checking list
	function sla_ref_html(d) {
		const sla = d.profile.sla;
		if (sla.ref) return esc(sla.ref);
		if (sla.status !== "Signed") return "";
		return `<span class="vx-muted">${__("SLA ref not recorded")}</span>${d.can.add_sla_ref ? ` <button type="button" class="vx-link vx-add-sla-ref">${__("Add SLA ref")}</button>` : ""}`;
	}

	function profile_html(d) {
		const p = d.profile;
		const pts = (d.contact_points || []).map((c) => `<li><small class="vx-muted">${esc(__(c.contact_type))}</small> ${esc(c.value)}${c.vertex_id ? ` <small class="tn vx-muted">${esc(c.vertex_id)}</small>` : ""}</li>`).join("");
		const prov = p.provenance.imported
			? __("From the partner data export ({0}). Name from: {1}. Evidence: {2}.", [p.provenance.sources || "—", p.provenance.name_source || "—", p.provenance.evidence || "—"])
			: __("Entered in the system by {0} on {1}.", [p.provenance.entered_by, ui.uk_date((p.provenance.entered_on || "").slice(0, 10))]);
		const rows = [
			[__("Alternative names"), p.alternative_names.map(esc).join("<br>")],
			[__("Partner type"), esc(p.partner_type)],
			[__("Main contact"), esc(p.main_contact)],
			[__("Register no."), esc(p.legacy_cc_no)],
			[__("SLA"), esc([p.sla.status, p.sla.detail, p.sla.id, p.sla.confirmation, p.sla.source, p.sla.sent_by ? __("sent by {0}", [p.sla.sent_by]) : ""].filter(Boolean).join(" · "))],
			[__("SLA ref"), sla_ref_html(d)],
			[__("Portal"), esc([p.portal.status, p.portal.evidence, p.portal.id].filter(Boolean).join(" · "))],
			[__("WhatsApp group"), esc(p.whatsapp_group)],
			[__("Previous IDs"), esc(p.provenance.previous_ids.join(", "))],
		].filter(([, v]) => v);
		const ts = p.team_sheet || {};
		const day = (x) => (x ? ui.uk_date(x) : "");
		const sheet = ts.source
			? [
					[__("MCL No."), esc(ts.mcl_no)],
					[__("Also met by"), esc(ts.also_met_by.join(", "))],
					[__("Meetings"), ts.meetings ? esc(__("{0} ({1} no-shows)", [ts.meetings, ts.no_shows])) : ""],
					[__("First meeting"), esc(day(ts.first_meeting))],
					[__("Last meeting"), esc([day(ts.last_meeting), ts.last_meeting_type].filter(Boolean).join(" · "))],
					[__("Next meeting"), esc(day(ts.next_meeting))],
					[__("Latest note"), esc(ts.latest_note)],
			  ].filter(([, v]) => v)
			: [];
		return `<div class="vx-panel vx-co-profile"><div class="vx-ph"><div><h3>${__("Company")}</h3><p>${esc(prov)}</p></div></div>
			${p.excluded_country ? `<p><span class="vx-pill miss">${__("Excluded country")}</span></p>` : ""}
			<dl class="vx-co-facts">${rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>
			${sheet.length ? `<h4>${esc(__("From the team sheet ({0})", [ts.source]))}</h4><dl class="vx-co-facts">${sheet.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>` : ""}
			${pts ? `<h4>${__("Every email, phone and person")}</h4><ul class="vx-co-list">${pts}</ul>` : ""}
			${d.can.record_contact ? `<button type="button" class="vx-btn sm ghost vx-record-contact">${__("Record a contact")}</button>` : ""}</div>`;
	}

	function show(id) {
		if (!id) {
			$top.find(".vx-greet").text(__("Company"));
			$when.text("");
			return $body.html(`<section class="vx-row"><div class="vx-panel vx-empty">${__("Search for a company above.")}</div></section>`);
		}
		state.id = id;
		const seq = ++state.seq;
		$body.html(`<section class="vx-row"><div class="vx-panel">${ui.skeleton(3)}</div></section><section class="vx-row"><div class="vx-panel">${ui.skeleton(8)}</div></section>`);
		frappe
			.call({ method: API + "get_company", args: { id }, type: "GET", error_handlers: { PermissionError: () => denied(), DoesNotExistError: () => missing() } })
			.then((r) => {
				if (seq !== state.seq || !r || !r.message) return;
				state.data = r.message;
				render();
			})
			.catch(() => {});
	}
	// another team's or Operations' company: who has it, and Take when the viewer's team can take it
	function denied() {
		$top.find(".vx-greet").text(__("Company"));
		$body.html(`<section class="vx-row"><div class="vx-panel vx-empty">${__("This company isn't one your team has worked with, so you can't open it.")}</div></section>`);
		frappe.call({ method: "vertex_outreach.central.take.take_preview", args: { lead: state.id }, type: "GET" }).then((r) => {
			const p = r && r.message;
			if (!p) return;
			$top.find(".vx-greet").text(p.company);
			$body.html(`<section class="vx-row"><div class="vx-panel"><p>${__("Now with {0}.", [esc(p.owner_text)])}</p>
				${p.can_take ? `<button type="button" class="vx-btn" data-take="1">${__("Take this company")}</button>` : `<p class="vx-empty">${esc(p.message || "")}</p>`}</div></section>`);
		});
	}
	function missing() {
		$top.find(".vx-greet").text(__("Company"));
		$body.html(`<section class="vx-row"><div class="vx-panel vx-empty">${__("This company isn't in the system.")}</div></section>`);
	}

	function journey_html(d) {
		const at = d.journey.indexOf(d.stage);
		return `<ol class="vx-co-journey" aria-label="${__("Where the company is: {0}", [esc(__(d.stage))])}">${d.journey
			.map((s, i) => `<li class="${i < at ? "done" : i === at ? "on" : ""}" ${i === at ? 'aria-current="step"' : ""}><i aria-hidden="true"></i><span>${esc(__(s))}</span></li>`)
			.join("")}</ol>`;
	}

	function header_html(d) {
		const facts = [
			[__("ID"), `<span class="tn vx-id">${esc(d.vertex_id || "—")}</span>`],
			[__("Emails"), d.emails.map(esc).join("<br>") || "—"],
			[__("WhatsApp"), d.whatsapps.map(esc).join("<br>") || "—"],
			[__("Country"), esc(d.country || "—")],
			[__("Owner"), esc((d.quick && d.quick.owner) || d.owner_label || "—")],
			[__("SLA"), esc((d.quick && d.quick.sla_status) || "—")],
			[__("Portal"), esc((d.quick && d.quick.portal_status) || "—")],
			[__("SLA ref"), esc((d.quick && d.quick.sla_ref) || "—")],
			[__("MCL No."), esc((d.quick && d.quick.mcl_no) || "—")],
			[__("First contact"), d.first_contact ? esc(ui.uk_date(d.first_contact)) : "—"],
			[__("Last contact"), d.last_contact ? esc(ui.uk_date(d.last_contact)) : "—"],
		];
		return `<section class="vx-row"><div class="vx-panel vx-co-head">
			${owner_html(d)}
			${status_html(d)}
			${((d.quick && d.quick.actions) || []).length ? `<div class="vx-cp-actions">${d.nameless ? `<button type="button" class="vx-btn sm" data-cp-edit="organization">${__("Add company name")}</button>` : ""}<button type="button" class="vx-btn sm ghost" data-cp-edit="1">${__("Edit company")}</button></div>` : ""}
			${vertex_outreach.journey_html(d.quick && d.quick.journey, ((d.quick && d.quick.actions) || []).length > 0)}
			${vertex_outreach.company_actions_html((d.quick && d.quick.actions) || [])}
			${d.quick && d.quick.take ? `<div class="vx-cp-actions"><button type="button" class="vx-btn sm" data-take="1">${__("Take this company")}</button></div>` : ""}
			<dl class="vx-co-facts">${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>
		</div></section>`;
	}

	function warnings_html(d) {
		if (!d.warnings.length) return "";
		return `<section class="vx-row"><div class="vx-panel vx-co-warn" role="region" aria-label="${__("Warnings")}">
			<h3>${__("Needs a look")}</h3>
			<ul>${d.warnings.map((w) => `<li class="vx-co-w-${esc(w.kind)}">${ui.ICONS.alert || ""}<span>${esc(w.text)}</span></li>`).join("")}</ul>
		</div></section>`;
	}

	function event_html(e, i) {
		const status = e.status ? `<span class="vx-pill ${e.muted ? "off" : e.review ? "warn" : "in"}">${esc(e.status)}</span>` : "";
		const actions = [];
		if (e.can_cancel) actions.push(`<button type="button" class="vx-link" data-cancel="${i}">${__("Cancel this win")}</button>`);
		if (e.correction && d_can().manage) actions.push(`<button type="button" class="vx-link" data-correction="${i}">${__("Open the report")}</button>`);
		return `<li class="vx-co-ev ${e.kind} ${e.muted ? "muted" : ""}">
			<div class="vx-co-ev-date tn">${e.date ? esc(ui.uk_date(e.date)) : esc(__("No date"))}</div>
			<div class="vx-co-ev-body">
				<div class="vx-co-ev-line"><span class="vx-co-kind">${esc(KIND[e.kind] || "")}</span>${e.id ? ` <span class="tn vx-id">${esc(e.id)}</span>` : ""} ${esc(e.text)} ${status}</div>
				${e.facts && e.facts.length ? `<div class="vx-co-ev-facts s">${e.facts.map(esc).join(" · ")}</div>` : ""}
				${e.detail ? `<div class="vx-co-ev-detail">${esc(e.detail).replace(/\n/g, "<br>")}</div>` : ""}
				${e.reason ? `<div class="vx-co-ev-reason">${esc(e.reason)}</div>` : ""}
				${e.provenance ? `<div class="vx-co-ev-src s vx-muted">${esc(e.provenance)}</div>` : ""}
				${actions.length ? `<div class="vx-co-ev-act">${actions.join(" ")}</div>` : ""}
			</div>
		</li>`;
	}
	const d_can = () => (state.data && state.data.can) || {};

	function timeline_html(d) {
		return `<div class="vx-panel vx-co-timeline">
			<div class="vx-ph"><div><h3>${__("Timeline")}</h3><p>${__("Newest first. What didn't count stays here, greyed, with why.")}</p></div></div>
			${d.timeline.length ? `<ol class="vx-co-events">${d.timeline.map(event_html).join("")}</ol>` : `<div class="vx-empty">${__("Nothing recorded with this company yet.")}</div>`}
		</div>`;
	}

	function records_html(d) {
		const manage = d.can.link;
		const linked = d.records.length > 1;
		return `<div class="vx-panel vx-co-records">
			<div class="vx-ph"><div><h3>${linked ? __("Linked as this company") : __("Record")}</h3>
				<p>${linked ? __("{0} records, shown together", [d.records.length]) : __("One record")}</p></div></div>
			<ul class="vx-co-list">${d.records
				.map(
					(r, i) => `<li><span><b>${esc(r.company || __("(no company name)"))}</b>${r.main && linked ? ` <span class="vx-pill in">${__("Main")}</span>` : ""}
						<small>${esc([r.email, r.whatsapp].filter(Boolean).join(" · "))}</small></span>
						${manage && linked ? `<button type="button" class="vx-link" data-unlink="${i}">${__("Unlink")}</button>` : ""}</li>`
				)
				.join("")}</ul>
		</div>`;
	}

	function likely_html(d) {
		if (!d.likely.length) return "";
		const manage = d.can.link;
		return `<div class="vx-panel vx-co-likely">
			<div class="vx-ph"><div><h3>${__("Possibly the same company")}</h3>
				<p>${manage ? __("Link them to see their history together. Nothing is merged or deleted, and you can unlink later.") : __("Operations can link them as one company.")}</p></div></div>
			<ul class="vx-co-list">${d.likely
				.map(
					(x, i) => `<li><span>${vertex_outreach.company_link(x.company, x.id)}
						<small>${esc([x.email, x.reasons.join(", ")].filter(Boolean).join(" · "))}</small></span>
						${manage ? `<button type="button" class="vx-btn sm ghost" data-link="${i}">${__("Link as the same company")}</button>` : ""}</li>`
				)
				.join("")}</ul>
		</div>`;
	}

	function render() {
		const d = state.data;
		$top.find(".vx-greet").text(d.company || __("(no company name)"));
		$when.html(`<span class="tn vx-id">${esc(d.vertex_id || "")}</span> <span class="vx-pill ${d.side_statuses.includes(d.company_status) ? "warn" : "in"}">${esc(__(d.company_status || "New"))}</span> <span class="vx-muted">${esc(d.owner_line || "")}</span>`);
		frappe.utils.set_title(d.company || __("Company"));
		if (d.id !== d.asked || !new URLSearchParams(window.location.search).get("id")) {
			window.history.replaceState(null, null, vertex_outreach.company_url(d.id));
		}
		$body.html(`${header_html(d)}${checks_html(d)}${warnings_html(d)}
			<section class="vx-row vx-r2">${timeline_html(d)}<div class="vx-co-side">${profile_html(d)}${records_html(d)}${likely_html(d)}</div></section>`);
	}

	function reload() {
		show(state.id);
	}

	// Links to other companies stay on this page (Frappe's router would ignore them here)
	$body.on("click", "a.vx-co-link", function (e) {
		if (e.ctrlKey || e.metaKey) return;
		e.preventDefault();
		e.stopPropagation();
		vertex_outreach.open_company(new URL(this.href).searchParams.get("id"));
	});
	$body.on("click", "[data-cancel]", function () {
		const e = state.data.timeline[Number(this.dataset.cancel)];
		vertex_outreach.cancel_win(e.win, reload);
	});
	$body.on("click", "[data-correction]", function () {
		const c = state.data.timeline[Number(this.dataset.correction)].correction;
		frappe.route_options = { team: c.team, date: c.date };
		frappe.set_route("vertex-reports");
	});
	$body.on("click", "[data-unlink]", function () {
		const r = state.data.records[Number(this.dataset.unlink)];
		frappe.confirm(__("Unlink {0}? It becomes a company on its own again. Nothing else changes.", [esc(r.company || r.email)]), () =>
			ui.busy(this, () => frappe.call({ method: API + "unlink_record", args: { id: r.id } }).then((x) => x && x.message)).then((x) => {
				if (!x) return;
				frappe.show_alert({ message: esc(x.message), indicator: "green" }, 5);
				show(r.id === state.data.id ? x.id || r.id : state.data.id);
			})
		);
	});
	const C = "vertex_outreach.central.";
	$body.on("click", ".vx-change-owner", function () {
		const d = state.data;
		const options = [{ value: "Operations", label: __("Operations") }, { value: "Unassigned", label: __("Unassigned (back to the pool)") }]
			.concat(d.teams.map((t) => ({ value: "team:" + t.team, label: t.label })));
		const dlg = new frappe.ui.Dialog({
			title: __("Change owner"),
			fields: [
				{ fieldtype: "HTML", options: `<p>${esc(__("Now: {0}", [d.owner_line]))}</p>` },
				{ fieldname: "owner", fieldtype: "Select", label: __("New owner"), reqd: 1, options: options.map((o) => ({ value: o.value, label: o.label })) },
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Why"), reqd: 1 },
			],
			primary_action_label: __("Change owner"),
			primary_action(v) {
				const team = v.owner.startsWith("team:") ? v.owner.slice(5) : null;
				frappe
					.call({ method: C + "owner.change_owner", args: { id: d.id, owner_type: team ? "Team" : v.owner, team, reason: v.reason } })
					.then((r) => {
						if (!r) return;
						dlg.hide();
						frappe.show_alert({ message: esc(r.message.message), indicator: "green" }, 5);
						reload();
					});
			},
		});
		dlg.show();
	});
	$body.on("click", ".vx-add-sla-ref", function () {
		frappe.prompt(
			[{ fieldname: "ref", fieldtype: "Data", label: __("SLA ref"), reqd: 1, description: __("For example VIRL/ABC-2026/00123") }],
			(v) =>
				frappe.call({ method: "vertex_outreach.operations.company.add_sla_ref", args: { id: state.data.id, ref: v.ref } }).then((r) => {
					if (!r) return;
					frappe.show_alert({ message: esc(r.message.message), indicator: "green" }, 5);
					reload();
				}),
			__("Add SLA ref"),
			__("Save")
		);
	});
	vertex_outreach.bind_journey($body, () => state.id, () => state.data && state.data.quick && state.data.quick.for_log_meeting, reload);
	$body.on("click", "[data-cp-edit]", function () {
		vertex_outreach.edit_company(state.id, reload, { focus: this.dataset.cpEdit === "organization" ? "organization" : null });
	});
	$body.on("click", "[data-take]", function () {
		vertex_outreach.take_company(state.id, (out) => out && out.taken && reload());
	});
	$body.on("click", "[data-cp-action]", function () {
		const d = state.data;
		vertex_outreach.company_action(d.id, this.dataset.cpAction, d.quick.for_log_meeting, reload);
	});
	$body.on("click", ".vx-record-contact", function () {
		frappe.prompt(
			[
				{ fieldname: "channel", fieldtype: "Select", label: __("How"), options: ["Email", "WhatsApp", "Phone", "Video call", "Other"], default: "Email" },
				{ fieldname: "note", fieldtype: "Small Text", label: __("What happened"), reqd: 1 },
			],
			(v) => frappe.call({ method: C + "lists.record_contact", args: { id: state.data.id, note: v.note, channel: v.channel } }).then((r) => r && reload()),
			__("Record a contact")
		);
	});
	vertex_outreach.bind_checks($body, (name) => ((state.data && state.data.checks) || []).find((c) => c.name === name), () => reload());
	$body.on("click", "[data-link]", function () {
		const x = state.data.likely[Number(this.dataset.link)];
		link(x, 0, this);
	});

	// Link a record as this company. When both already have a counted SLA (or portal win), the
	// manager sees them first: totals don't change, they decide whether to cancel one.
	function link(x, confirm, button) {
		const run = () => frappe.call({ method: API + "link_records", args: { id: state.data.id, others: [x.id], confirm } }).then((r) => r && r.message);
		(button ? ui.busy(button, run) : run()).then((r) => {
			if (!r) return;
			if (r.needs_confirm) return confirm_link(x, r.conflicts);
			frappe.show_alert({ message: esc(r.message), indicator: "green" }, 5);
			reload();
		});
	}
	function confirm_link(x, conflicts) {
		const lines = conflicts
			.map((c) => `<li><b>${esc(c.what)}</b>: ${c.wins.map((w) => esc(__("{0} on {1} by {2}", [w.company, ui.uk_date(w.date), w.by]))).join("; ")}</li>`)
			.join("");
		const d = new frappe.ui.Dialog({
			title: __("Already counted on both records"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<p>${esc(__("These records each have a counted win. Linking them doesn't change any totals: both stay counted."))}</p>
						<ul>${lines}</ul>
						<p>${esc(__("If it is the same signing, cancel one of them afterwards from the timeline."))}</p>`,
				},
			],
			primary_action_label: __("Link anyway"),
			primary_action() {
				d.hide();
				link(x, 1);
			},
		});
		d.show();
	}

	wrapper.vo_show = show;
	window.addEventListener("popstate", () => {
		if (frappe.get_route()[0] !== "vertex-company") return;
		const id = new URLSearchParams(window.location.search).get("id");
		if (id && id !== state.id) show(id);
	});
	wrapper.vo_take_route = function () {
		const o = frappe.route_options || {};
		const id = o.id || new URLSearchParams(window.location.search).get("id");
		frappe.route_options = null;
		if (id && id !== state.id) show(id);
		else if (!id && !state.id) show(null);
	};
	wrapper.vo_take_route();
};

frappe.pages["vertex-company"].on_page_show = function (wrapper) {
	if (wrapper.vo_take_route) wrapper.vo_take_route();
};
