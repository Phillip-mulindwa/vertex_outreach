// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Needs checking, answered with one click: one card per item, a plain question and the buttons
// that answer it (vertex_outreach.central.actions). Shared by My Work ("Needs your answer"), the
// company panel and page, and Operations' Fix list. After an answer the card shows "Undo" for 10
// minutes; the counts and numbers everywhere move through the shared after-change hook.
frappe.provide("vertex_outreach");

(function () {
	const A = "vertex_outreach.central.actions.";
	const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	const PILL = { High: "miss", Medium: "warn", Low: "off" };
	const UNDO_MS = 10 * 60 * 1000;

	vertex_outreach.check_buttons_html = function (item) {
		return `<div class="vx-chk-acts" role="group" aria-label="${esc(item.question)}">${(item.buttons || [])
			.map((b, n) => `<button type="button" class="vx-s-btn ${n ? "ghost" : ""}" data-chk="${esc(item.name)}" data-chk-act="${esc(b.action)}" data-value="${esc(b.value || "")}">${esc(b.label)}</button>`)
			.join("")}</div>`;
	};

	// One card. opts.company: show the company name (off inside the company panel)
	vertex_outreach.check_card_html = function (item, opts = {}) {
		const company = opts.company === false ? "" : `<span class="vx-chk-co">${item.id ? vertex_outreach.company_link(item.company || item.company_vertex_id, item.id) : esc(item.company)}${opts.team && item.owner_label ? ` <small class="vx-muted">· ${esc(item.owner_label)}</small>` : ""}</span>`;
		const tick = opts.tick ? `<input type="checkbox" class="vx-chk-tick" data-chk="${esc(item.name)}" aria-label="${__("Select")}">` : "";
		return `<li class="vx-chk-item" data-chk-item="${esc(item.name)}">
			${tick}<div class="vx-chk-body">
				<div class="vx-chk-q"><span class="vx-pill ${PILL[item.severity] || "off"}">${esc(__(item.severity))}</span> <b>${esc(item.question)}</b></div>
				${company}
				${item.problem && item.problem !== item.question ? `<small class="vx-muted">${esc(item.problem)}</small>` : ""}
				${item.evidence ? `<small class="vx-muted">${esc(item.evidence)}</small>` : ""}
				${item.recommended ? `<small>${esc(__("Suggested: {0}", [item.recommended]))}</small>` : ""}
				${(item.buttons || []).length ? vertex_outreach.check_buttons_html(item) : ""}
			</div></li>`;
	};

	vertex_outreach.checks_list_html = function (items, opts = {}) {
		if (!items.length) return `<p class="vx-s-empty">${esc(opts.empty || __("Nothing to answer. Well done."))}</p>`;
		return `<ul class="vx-s-list vx-chk-list">${items.map((i) => vertex_outreach.check_card_html(i, opts)).join("")}</ul>`;
	};

	function after(item_el, message, name, reload) {
		const $li = $(item_el).closest("[data-chk-item]");
		$li.addClass("vx-chk-done").html(
			`<div class="vx-chk-body"><span>${esc(message)}</span> <button type="button" class="vx-link" data-chk-undo="${esc(name)}">${__("Undo")}</button></div>`
		);
		setTimeout(() => $li.find("[data-chk-undo]").remove(), UNDO_MS);
		$(document).trigger("vx:check-answered", [name, message]);
		$(document).trigger("vx:checks-changed", [name]);
		reload && setTimeout(reload, 1200);
	}

	// Wire the buttons inside $root. get_item(name) -> item; reload() after a change.
	vertex_outreach.bind_checks = function ($root, get_item, reload) {
		const run = (button, name, action, extra = {}) =>
			vertex_outreach.ui
				.busy(button, () =>
					frappe.call({ method: A + "resolve_needs_checking", args: { name, action, ...extra } }).then((r) => r && r.message)
				)
				.then((m) => m && after(button, m.message, name, reload));
		$root.off(".vxchk");
		$root.on("click.vxchk", "[data-chk-undo]", function () {
			const name = this.dataset.chkUndo;
			frappe.call({ method: A + "undo_needs_checking", args: { name } }).then((r) => {
				if (!r || !r.message) return;
				frappe.show_alert({ message: esc(r.message.message), indicator: "blue" }, 4);
				$(document).trigger("vx:check-undone", [name]);
				$(document).trigger("vx:checks-changed", [name]);
				reload && reload();
			});
		});
		$root.on("click.vxchk", "[data-chk-act]", function () {
			const button = this;
			const name = this.dataset.chk;
			const action = this.dataset.chkAct;
			const item = get_item(name) || {};
			if (action === "book_meeting") {
				return vertex_outreach.log_meeting(item.for_log_meeting || {}, () => {
					$(document).trigger("vx:checks-changed", [name]);
					reload && reload();
				});
			}
			// a real edit dialog (central/edit.py); the item closes itself once the edit answers it
			if (action === "edit") return item.id && vertex_outreach.edit_company(item.id, () => reload && reload());
			if (action === "resolve") {
				return frappe.prompt({ fieldname: "note", fieldtype: "Small Text", label: __("How was it resolved?"), reqd: 1 }, (v) => run(button, name, action, { note: v.note }), __("Resolve"), __("Save"));
			}
			if (action === "add_contact") {
				return frappe.prompt({ fieldname: "value", fieldtype: "Data", label: __("Email or WhatsApp number (with country code)"), reqd: 1 }, (v) => run(button, name, action, { value: v.value }), item.question, __("Save"));
			}
			if (action === "move" || action === "to_operations" || action === "not_company") {
				return frappe.prompt({ fieldname: "note", fieldtype: "Small Text", label: __("Why? (optional)") }, (v) => run(button, name, action, { value: button.dataset.value, note: v.note || "" }), button.textContent, __("Save"));
			}
			return run(button, name, action, { value: button.dataset.value || "" });
		});
	};
})();
