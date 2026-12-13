// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The company panel: click a company name anywhere and everything about it slides in from the
// right (vertex_outreach.open_company(id)). One request to
// vertex_outreach.operations.panel.get_company_panel, which checks who may see it, hides contact
// details from the VA Manager, and is cached for 30 seconds until the company changes.
// Header (status, SLA, portal, owner), quick actions for the owning team and Operations, contacts,
// open needs-checking items, warnings and the timeline (newest first), and a link to the full page.
// Esc, the close button or a click outside closes it. Ctrl/Cmd-click a name opens the full page.
frappe.provide("vertex_outreach");

(function () {
	const API = "vertex_outreach.operations.panel.";
	const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	const ui = () => vertex_outreach.ui;
	const STATUS_PILL = {
		New: "off", Contacted: "off", Replied: "warn", "Meeting booked": "warn", Met: "warn", "SLA sent": "warn",
		"SLA signed": "in", "Portal active": "in", "Active partner": "in", "No response": "miss", Declined: "miss",
		"Needs follow-up": "miss",
	};
	const SLA_PILL = { Signed: "in", Sent: "warn", "Not started": "off", Rejected: "miss" };
	const PORTAL_PILL = { "Account activated": "in", "Invitation sent": "warn", "Access issue": "miss" };
	const SEVERITY_PILL = { High: "miss", Medium: "warn", Low: "off" };
	const ACTION_LABELS = {
		log_meeting: __("Log meeting"),
		sla_sent: __("Mark SLA sent"),
		sla_signed: __("Mark SLA signed"),
		portal_given: __("Portal given"),
		note: __("Add note"),
	};
	let current = null; // {id, panel, seq}

	const pill = (map, value, prefix = "") => (value ? `<span class="vx-pill ${map[value] || "off"}">${esc(prefix)}${esc(__(value))}</span>` : "");

	// The buttons, shared with the full company page
	vertex_outreach.company_actions_html = function (actions) {
		if (!(actions || []).length) return "";
		return `<div class="vx-cp-actions" role="group" aria-label="${__("Quick actions")}">${actions
			.map((a, i) => `<button type="button" class="vx-btn sm ${i ? "ghost" : ""}" data-cp-action="${esc(a)}">${esc(ACTION_LABELS[a] || a)}</button>`)
			.join("")}</div>`;
	};

	// Run one quick action for company `id`; `done` runs after it is saved
	vertex_outreach.company_action = function (id, action, log_values, done) {
		const call = (args) =>
			frappe.call({ method: API + "company_action", args: { lead: id, action, ...args } }).then((r) => {
				const x = r && r.message;
				if (!x) return;
				frappe.show_alert({ message: esc(x.message), indicator: x.ok ? (x.state === "sent" ? "orange" : "green") : "orange" }, 6);
				$(document).trigger("vx:company-changed", [id, action]);
				done && done(x);
			});
		if (action === "log_meeting") {
			return vertex_outreach.log_meeting(log_values || {}, () => {
				$(document).trigger("vx:company-changed", [id, action]);
				done && done();
			});
		}
		const fields = [];
		let title = ACTION_LABELS[action];
		if (action === "sla_signed" || action === "portal_given") {
			fields.push({ fieldname: "win_date", fieldtype: "Date", label: action === "sla_signed" ? __("Signed on") : __("Given on"), default: frappe.datetime.get_today(), reqd: 1 });
		}
		fields.push({ fieldname: "note", fieldtype: "Small Text", label: action === "note" ? __("Note") : __("Note (optional)"), reqd: action === "note" ? 1 : 0 });
		const d = new frappe.ui.Dialog({
			title,
			fields,
			primary_action_label: action === "note" ? __("Add note") : __("Save"),
			primary_action(v) {
				ui().busy(d.get_primary_btn(), () => call(v)).then(() => d.hide());
			},
		});
		ui().dialog(d).show();
	};

	function facts_html(d) {
		const rows = [
			[__("Owner"), esc(d.owner)],
			[__("Also met by"), esc((d.also_met_by || []).join(", "))],
			[__("SLA ref"), esc(d.sla_ref)],
			[__("MCL No."), esc(d.mcl_no)],
			[__("First contact"), d.first_contact ? esc(ui().uk_date(d.first_contact)) : ""],
			[__("Last contact"), d.last_contact ? esc(ui().uk_date(d.last_contact)) : ""],
		].filter(([, v]) => v);
		return `<dl class="vx-cp-facts">${rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>`;
	}

	function contacts_html(d) {
		if (d.read_only) return `<p class="vx-muted vx-cp-hidden">${__("Contact details are hidden for your role.")}</p>`;
		const c = d.contacts;
		if (!c) return "";
		const seen = new Set();
		const lines = [];
		const add = (type, value) => {
			if (!value || seen.has(value)) return;
			seen.add(value);
			lines.push(`<li><small class="vx-muted">${esc(__(type))}</small> ${esc(value)}</li>`);
		};
		if (c.main_contact) add("Contact person", c.main_contact);
		(c.emails || []).forEach((e) => add("Email", e));
		(c.whatsapps || []).forEach((w) => add("WhatsApp", w));
		(c.points || []).forEach((p) => add(p.contact_type, p.value));
		if (!lines.length) return `<h3>${__("Contacts")}</h3><p class="vx-muted">${__("No email or phone recorded yet.")}</p>`;
		return `<h3>${__("Contacts")}</h3><ul class="vx-cp-list">${lines.join("")}</ul>`;
	}

	function checks_html(d) {
		const items = (d.checks || []).map((c) => vertex_outreach.check_card_html(c, { company: false }));
		const attention = (d.attention || []).map((m) => `<li class="vx-chk-item"><div class="vx-chk-body">${pill(SEVERITY_PILL, "High")} ${esc(__("{0} on {1}: no outcome recorded yet", [m.vertex_id, ui().uk_date(m.date)]))}</div></li>`);
		if (!items.length && !attention.length) return "";
		return `<h3>${__("Needs checking")} <span class="vx-cp-count">${items.length + attention.length}</span></h3><ul class="vx-s-list vx-chk-list">${attention.join("")}${items.join("")}</ul>`;
	}

	function warnings_html(d) {
		if (!(d.warnings || []).length) return "";
		return `<ul class="vx-cp-list vx-cp-warn">${d.warnings.map((w) => `<li>${esc(w.text || w.message || w.title || "")}</li>`).join("")}</ul>`;
	}

	function timeline_html(d) {
		if (!(d.timeline || []).length) return `<h3>${__("Timeline")}</h3><p class="vx-muted">${__("Nothing recorded yet.")}</p>`;
		const rows = d.timeline
			.map(
				(e) => `<li class="${e.muted ? "muted" : ""}">
					<span class="vx-cp-date tn">${e.date ? esc(ui().uk_date(e.date)) : "—"}</span>
					<div><b>${esc(e.text)}</b>${e.status ? ` ${pill({}, e.status)}` : ""}
						${(e.facts || []).length ? `<small>${esc(e.facts.join(" · "))}</small>` : ""}
						${e.detail ? `<small>${esc(e.detail)}</small>` : ""}
						${e.reason ? `<small class="vx-muted">${esc(e.reason)}</small>` : ""}
						${e.provenance ? `<small class="vx-muted">${esc(e.provenance)}</small>` : ""}</div></li>`
			)
			.join("");
		const more = d.timeline_more ? `<p class="vx-muted">${__("{0} older entries on the full page.", [d.timeline_more])}</p>` : "";
		return `<h3>${__("Timeline")}</h3><ol class="vx-cp-timeline">${rows}</ol>${more}`;
	}

	// Take this company for your team (central/take.py): one question, a warning first when another
	// team was active in the last 30 days, then it is yours at once
	vertex_outreach.take_company = function (id, done) {
		const M = "vertex_outreach.central.take.";
		frappe.call({ method: M + "take_preview", args: { lead: id }, type: "GET" }).then((r) => {
			const p = r && r.message;
			if (!p) return;
			if (!p.can_take) return frappe.show_alert({ message: esc(p.message), indicator: "orange" }, 6);
			const d = new frappe.ui.Dialog({
				title: __("Take {0} for {1}", [p.company, p.team_label]),
				fields: [
					{ fieldtype: "HTML", options: `<p class="vx-muted">${__("Now with {0}.", [esc(p.owner_text)])}${p.warning ? ` <strong>${esc(p.warning)}</strong>` : ""}</p>` },
					{ fieldname: "reason", fieldtype: "Select", label: __("Why are you taking it?"), reqd: 1, options: [""].concat(p.reasons.map((x) => x.value)) },
					{ fieldname: "note", fieldtype: "Small Text", label: __("Note"), mandatory_depends_on: "eval:doc.reason==='Other'" },
				],
				primary_action_label: p.warning ? __("Take anyway") : __("Take it"),
				primary_action(v) {
					const send = (confirm) =>
						frappe.call({ method: M + "take_company", args: { lead: id, reason: v.reason, note: v.note || "", confirm } }).then((x) => {
							const out = x && x.message;
							if (out && out.needs_confirm) return send(1); // the warning was shown in the dialog
							if (out) frappe.show_alert({ message: esc(out.message), indicator: out.taken ? "green" : "orange" }, 6);
							$(document).trigger("vx:company-changed", [id, "take"]);
							done && done(out);
						});
					ui().busy(d.get_primary_btn(), () => send(p.warning ? 1 : 0)).then(() => d.hide());
				},
			});
			ui().dialog(d).show();
		});
	};

	// A small Take button for any list naming a company (Check Leads); one handler for all of them
	vertex_outreach.take_button = (lead) =>
		lead ? ` <button type="button" class="vx-btn sm ghost" data-take-lead="${esc(lead)}">${__("Take")}</button>` : "";
	$(document).on("click", "[data-take-lead]", function (e) {
		e.preventDefault();
		const $b = $(this);
		vertex_outreach.take_company(this.dataset.takeLead, (out) => out && out.taken && $b.replaceWith(`<span class="vx-small">${__("Yours now")}</span>`));
	});

	// The follow-up journey (central/journey.py): ticks for what the records show, one Next step button
	vertex_outreach.journey_html = function (j, can_work) {
		if (!j || !(j.steps || []).length) return "";
		const steps = j.steps
			.map((s) => `<li class="${s.done ? "done" : ""}${s.optional ? " opt" : ""}${j.next && j.next.step === s.step ? " now" : ""}">${s.done ? "✓ " : ""}${s.optional && !s.done ? esc(__("Optional: {0}", [s.label])) : esc(s.label)}</li>`)
			.join("");
		const n = j.next;
		const due = n && n.due_words ? `<small class="${n.overdue ? "vx-bad" : "vx-muted"}">${n.overdue ? __("Overdue since {0}", [esc(n.due_words)]) : __("Due {0}", [esc(n.due_words)])}</small>` : "";
		// only what fits: a signed partner is never "Not interested"; Operations may record that it stopped
		// working with us, under More
		const end = j.can_end ? `<details class="vx-chk-more"><summary>${__("More")}</summary><button type="button" class="vx-btn sm ghost" data-partner-ended="1">${__("Partner stopped working with us")}</button></details>` : "";
		const btns =
			can_work && n
				? `<div class="vx-row-btns"><button type="button" class="vx-btn sm" data-next-step="${esc(n.step)}">${esc(n.label)}</button>
					<button type="button" class="vx-btn sm ghost" data-snooze="1">${__("Snooze 3 days")}</button>
					${j.signed ? "" : `<button type="button" class="vx-btn sm ghost" data-not-interested="1">${__("Not interested")}</button>`}${end}</div>`
				: can_work && end
					? `<div class="vx-row-btns">${end}</div>`
					: "";
		return `<div class="vx-jy">${vertex_outreach.whatsapp_badge({ stage: j.stage, whatsapp_group: j.whatsapp })}<ol class="vx-steps" aria-label="${__("Follow-up journey")}">${steps}</ol>${n ? `<p>${__("Next: {0}", [esc(n.label)])} ${due}</p>` : ""}${btns}</div>`;
	};

	// Run the journey buttons inside $root for company `id`; `done` after each
	vertex_outreach.bind_journey = function ($root, get_id, get_log_values, done) {
		const J = "vertex_outreach.central.journey.";
		// get_id(el) / get_log_values(el): the company of the clicked button (a page shows one, My Work many)
		let lead = null;
		const after = (r) => {
			const x = r && r.message;
			if (x && x.message) frappe.show_alert({ message: esc(x.message), indicator: "green" }, 5);
			$(document).trigger("vx:company-changed", [lead, "journey"]);
			done && done(x);
		};
		$root.on("click", "[data-next-step]", function () {
			const step = this.dataset.nextStep;
			const id = get_id(this);
			if (!id) return;
			lead = id;
			if (step === "Second meeting") return vertex_outreach.log_meeting(get_log_values(this) || {}, () => after());
			if (step === "SLA signed" || step === "Portal access") {
				const d = new frappe.ui.Dialog({
					title: step === "SLA signed" ? __("SLA signed") : __("Portal given"),
					fields: [{ fieldname: "win_date", fieldtype: "Date", label: step === "SLA signed" ? __("Signed on") : __("Given on"), default: frappe.datetime.get_today(), reqd: 1 }],
					primary_action_label: __("Save"),
					primary_action(v) {
						ui().busy(d.get_primary_btn(), () => frappe.call({ method: J + "do_next_step", args: { lead: id, step, win_date: v.win_date } }).then((r) => ((lead = id), after(r)))).then(() => d.hide());
					},
				});
				return ui().dialog(d).show();
			}
			ui().busy(this, () => frappe.call({ method: J + "do_next_step", args: { lead: id, step } }).then((r) => ((lead = id), after(r))));
		});
		$root.on("click", "[data-snooze]", function () {
			lead = get_id(this);
			if (lead) ui().busy(this, () => frappe.call({ method: J + "snooze", args: { lead } }).then(after));
		});
		$root.on("click", "[data-partner-ended]", function () {
			const btn = this;
			const id = get_id(btn);
			if (!id) return;
			frappe.prompt(
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Why did the partnership end?"), reqd: 1 },
				(v) => {
					lead = id;
					ui().busy(btn, () =>
						frappe.call({ method: J + "partner_stopped", args: { lead: id, reason: v.reason } }).then((r) => {
							after(r);
							const undo = $(`<button type="button" class="vx-link">${__("Undo")}</button>`).on("click", () =>
								frappe.call({ method: J + "partner_back", args: { lead: id } }).then(after)
							);
							frappe.show_alert({ message: __("Recorded. You can undo it."), indicator: "orange" }, 10);
							$(btn).closest(".vx-row-btns").empty().append(undo);
						})
					);
				},
				__("Partner stopped working with us"),
				__("Save")
			);
		});
		$root.on("click", "[data-not-interested]", function () {
			const btn = this;
			const id = get_id(btn);
			if (!id) return;
			frappe.confirm(__("Mark this company not interested? It moves to Declined."), () => {
				lead = id;
				ui().busy(btn, () => frappe.call({ method: J + "not_interested", args: { lead: id } }).then(after));
			});
		});
	};

	// Edit company (central/edit.py): one pre-filled dialog; statuses never move back (Operations may, with a
	// reason); contacts one per line, removing a line removes it; saved in one call
	vertex_outreach.edit_company = function (id, done, opts = {}) {
		const E = "vertex_outreach.central.edit.";
		frappe.call({ method: E + "get_edit", args: { lead: id }, type: "GET" }).then((r) => {
			const x = r && r.message;
			if (!x) return;
			const v = x.values;
			const sel = (field, label) => ({ fieldname: field, fieldtype: "Select", label, options: x.options[field].join("\n"), default: v[field] });
			const d = new frappe.ui.Dialog({
				title: __("Edit company"),
				fields: [
					{ fieldname: "organization", fieldtype: "Data", label: __("Company name"), reqd: 1, default: v.organization },
					{ fieldname: "country", fieldtype: "Link", options: "Country", label: __("Country"), default: v.country },
					{ fieldname: "contacts", fieldtype: "Small Text", label: __("Emails and WhatsApp numbers, one per line"), default: x.contacts,
						description: __("Remove a line to remove it. Numbers with their country code, like +256 772 123456.") },
					{ fieldtype: "Column Break" },
					sel("company_status", __("Status")),
					sel("sla_status", __("SLA")),
					{ fieldname: "sla_ref", fieldtype: "Data", label: __("SLA ref"), default: v.sla_ref },
					{ fieldname: "sla_first_sent", fieldtype: "Date", label: __("SLA sent on"), default: v.sla_first_sent },
					sel("portal_status", __("Portal")),
					{ fieldname: "mcl_no", fieldtype: "Data", label: __("MCL No."), default: v.mcl_no },
					{ fieldtype: "Section Break" },
					{ fieldname: "note", fieldtype: "Small Text", label: __("Note (optional)") },
					...(x.manager ? [{ fieldname: "reason", fieldtype: "Data", label: __("Reason, if a status moves back") }] : []),
				],
				primary_action_label: __("Save"),
				primary_action(values) {
					const { contacts, note, reason, ...rest } = values;
					ui()
						.busy(d.get_primary_btn(), () =>
							frappe.call({ method: E + "save_edit", args: { lead: id, values: JSON.stringify(rest), contacts: contacts || "", note: note || "", reason: reason || "" } })
						)
						.then((res) => {
							const m = res && res.message;
							if (!m) return;
							d.hide();
							frappe.show_alert({ message: esc(m.message), indicator: "green" }, 5);
							$(document).trigger("vx:company-changed", [id, "edit"]);
							done && done(m);
						});
				},
			});
			ui().dialog(d).show();
			if (opts.focus) setTimeout(() => d.fields_dict[opts.focus] && d.fields_dict[opts.focus].$input && d.fields_dict[opts.focus].$input.trigger("focus"), 200);
		});
	};

	function edit_html(d) {
		if (!(d.can && (d.can.actions || []).length)) return d.nameless ? `<p class="vx-small vx-muted">${__("No company name yet.")}</p>` : "";
		return `<div class="vx-cp-actions">${d.nameless ? `<button type="button" class="vx-btn sm" data-cp-edit="organization">${__("Add company name")}</button>` : ""}
			<button type="button" class="vx-btn sm ghost" data-cp-edit="1">${__("Edit company")}</button></div>`;
	}

	function take_html(d) {
		return d.can && d.can.take ? `<div class="vx-cp-actions"><button type="button" class="vx-btn sm" data-cp-take="1">${__("Take this company")}</button></div>` : "";
	}

	function render(d) {
		const p = current.panel;
		p.set_title(d.company || __("(no company name)"), [d.vertex_id, d.country ? __(d.country) : ""].filter(Boolean).join(" · "));
		p.$body.html(`<div class="vx-cp">
			<div class="vx-cp-chips">${pill(STATUS_PILL, d.company_status)}${pill(SLA_PILL, d.sla_status, __("SLA") + ": ")}${pill(PORTAL_PILL, d.portal_status, __("Portal") + ": ")}</div>
			${facts_html(d)}
			${edit_html(d)}
			${vertex_outreach.journey_html(d.journey, (d.can.actions || []).length > 0)}
			${vertex_outreach.company_actions_html(d.can.actions)}
			${take_html(d)}
			${warnings_html(d)}
			${checks_html(d)}
			${contacts_html(d)}
			${timeline_html(d)}
			${d.can.full_page ? `<p class="vx-cp-foot"><a class="vx-link" href="${vertex_outreach.company_url(d.id)}" data-full-page="1">${__("Open full page")} →</a></p>` : ""}
		</div>`);
	}

	function load(id) {
		const seq = (current.seq = (current.seq || 0) + 1);
		return frappe
			.call({
				method: API + "get_company_panel",
				args: { lead: id },
				type: "GET",
				error_handlers: {
					PermissionError: () => not_ours(id, seq),
					DoesNotExistError: () => message(__("This company isn't in the system.")),
				},
			})
			.then((r) => {
				if (!current || seq !== current.seq || !r || !r.message) return;
				current.data = r.message;
				render(r.message);
			})
			.catch(() => {});
	}

	// Another team's or Operations' company: who has it, and Take when the viewer's team can take it
	function not_ours(id, seq) {
		frappe.call({ method: "vertex_outreach.central.take.take_preview", args: { lead: id }, type: "GET" }).then((r) => {
			const p = r && r.message;
			if (!current || seq !== current.seq || !p) return;
			current.panel.set_title(p.company || __("Company"));
			current.panel.$body.html(`<div class="vx-cp"><p>${__("Now with {0}.", [esc(p.owner_text)])}</p>
				${take_html({ can: { take: p.can_take } }) || `<p class="vx-empty">${__("This company isn't one your team has worked with.")}</p>`}</div>`);
		});
	}

	function message(text) {
		if (!current) return;
		current.panel.set_title(__("Company"));
		current.panel.$body.html(`<p class="vx-empty">${esc(text)}</p>`);
	}

	vertex_outreach.open_company = function (id) {
		if (!id) return;
		const panel = ui().side_panel(__("Company"));
		panel.$body.closest(".vx-side").addClass("vx-cp-side");
		current = { id, panel, seq: 0, data: null };
		const mine = current;
		panel.$body.on("click", "[data-cp-action]", function () {
			const d = mine.data;
			if (!d) return;
			vertex_outreach.company_action(d.id, this.dataset.cpAction, d.for_log_meeting, () => current === mine && load(id));
		});
		vertex_outreach.bind_journey(panel.$body, () => id, () => mine.data && mine.data.for_log_meeting, () => current === mine && load(id));
		panel.$body.on("click", "[data-cp-edit]", function () {
			const focus = this.dataset.cpEdit === "organization" ? "organization" : null;
			vertex_outreach.edit_company(id, () => current === mine && load(id), { focus });
		});
		panel.$body.on("click", "[data-cp-take]", function () {
			vertex_outreach.take_company(id, () => current === mine && load(id));
		});
		panel.$body.on("click", "[data-full-page]", function (e) {
			if (e.ctrlKey || e.metaKey) return;
			e.preventDefault();
			panel.close();
			vertex_outreach.open_company_page(id);
		});
		vertex_outreach.bind_checks(panel.$body, (name) => ((mine.data && mine.data.checks) || []).find((c) => c.name === name), () => current === mine && load(id));
		vertex_outreach.reload_company_panel = () => current === mine && load(id);
		return load(id);
	};

	// Any company link anywhere opens the panel (a company named inside the panel opens in its
	// place). Caught before anything else sees the click: list views and the desk's router would
	// otherwise open a form or the full page first.
	document.addEventListener(
		"click",
		(e) => {
			const a = e.target.closest && e.target.closest("a.vx-co-link, [data-open-company]");
			if (!a || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
			if (vertex_outreach.can_open_panel && !vertex_outreach.can_open_panel()) return;
			const id = a.dataset.openCompany || a.dataset.company || new URL(a.href, window.location.origin).searchParams.get("id");
			if (!id) return;
			e.preventDefault();
			e.stopPropagation();
			vertex_outreach.open_company(id);
		},
		true
	);
})();
