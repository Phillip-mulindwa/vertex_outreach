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
	};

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
	function denied() {
		$top.find(".vx-greet").text(__("Company"));
		$body.html(`<section class="vx-row"><div class="vx-panel vx-empty">${__("This company isn't one your team has worked with, so you can't open it.")}</div></section>`);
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
			[__("Emails"), d.emails.map(esc).join("<br>") || "—"],
			[__("WhatsApp"), d.whatsapps.map(esc).join("<br>") || "—"],
			[__("Country"), esc(d.country || "—")],
			[__("Owning team"), esc(d.team_label || "—")],
			[__("First contact"), d.first_contact ? esc(ui.uk_date(d.first_contact)) : "—"],
			[__("Last contact"), d.last_contact ? esc(ui.uk_date(d.last_contact)) : "—"],
		];
		return `<section class="vx-row"><div class="vx-panel vx-co-head">
			${journey_html(d)}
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
			<div class="vx-co-ev-date tn">${esc(ui.uk_date(e.date))}</div>
			<div class="vx-co-ev-body">
				<div class="vx-co-ev-line"><span class="vx-co-kind">${esc(KIND[e.kind] || "")}</span> ${esc(e.text)} ${status}</div>
				${e.detail ? `<div class="vx-co-ev-detail">${esc(e.detail).replace(/\n/g, "<br>")}</div>` : ""}
				${e.reason ? `<div class="vx-co-ev-reason">${esc(e.reason)}</div>` : ""}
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
		$when.html(`${vertex_outreach.stage_pill(d.stage)}${d.team_label ? ` <span class="vx-muted">${esc(d.team_label)}</span>` : ""}`);
		frappe.utils.set_title(d.company || __("Company"));
		if (d.id !== d.asked || !new URLSearchParams(window.location.search).get("id")) {
			window.history.replaceState(null, null, vertex_outreach.company_url(d.id));
		}
		$body.html(`${header_html(d)}${warnings_html(d)}
			<section class="vx-row vx-r2">${timeline_html(d)}<div class="vx-co-side">${records_html(d)}${likely_html(d)}</div></section>`);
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
