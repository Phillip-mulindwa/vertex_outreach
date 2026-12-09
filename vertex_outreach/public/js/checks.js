// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Needs checking as clear actions, shared by My Work and the company page: items grouped by type
// with counts ("Follow-ups overdue (23)"), the top 5 of each (High first, then oldest), See all for
// the rest, and buttons that do the work (vertex_outreach.central.actions). Every action is logged on
// the company's timeline with who, when and what.

frappe.provide("vertex_outreach");

(function () {
	const A = "vertex_outreach.central.actions.";
	const esc = (s) => frappe.utils.escape_html(s === null || s === undefined ? "" : String(s));
	const LABELS = {
		followed_up: __("Followed up today"),
		book_meeting: __("Book next meeting"),
		not_interested: __("Not interested"),
		already_done: __("Already done…"),
		add_contact: __("Add email/phone"),
		portal_created: __("Portal created"),
		portal_requested: __("Portal requested from Operations"),
		done: __("Done…"),
	};
	const PILL = { High: "miss", Medium: "warn", Low: "off" };

	function item_html(i, hidden) {
		const buttons = i.actions
			.map((a, n) => `<button type="button" class="vx-s-btn ${n ? "ghost" : ""}" data-check-act="${a}" data-check="${esc(i.name)}">${esc(LABELS[a] || a)}</button>`)
			.join("");
		const form =
			i.type === "contact_missing"
				? `<form class="vx-chk-contact" data-check="${esc(i.name)}" hidden>
					${i.missing.includes("email") ? `<input type="email" name="email" placeholder="${__("Email")}" aria-label="${__("Email")}">` : ""}
					${i.missing.includes("whatsapp") ? `<input type="tel" name="whatsapp" placeholder="${__("WhatsApp, e.g. +256 772 123456")}" aria-label="${__("WhatsApp number")}">` : ""}
					<button type="submit" class="vx-s-btn">${__("Save")}</button></form>`
				: "";
		return `<li class="vx-chk-item" ${hidden ? "hidden" : ""}>
			<span class="vx-s-what"><span class="vx-pill ${PILL[i.severity] || "off"}">${esc(__(i.severity))}</span>
				${i.vertex_id ? `<span class="tn vx-id">${esc(i.vertex_id)}</span>` : ""} <b>${i.id && vertex_outreach.company_link ? vertex_outreach.company_link(i.title, i.id) : esc(i.title)}</b>
				${i.detail && i.type === "operations" ? `<small>${esc(i.detail)}</small>` : ""}</span>
			<span class="vx-chk-acts">${buttons}</span>${form}
		</li>`;
	}

	// groups: from the server (actions.grouped). opts.link(item): optional html before the title.
	vertex_outreach.checks_html = function (groups, opts = {}) {
		if (!groups || !groups.length) return opts.empty || "";
		return groups
			.map((g) => {
				const items = g.items.map((i, n) => item_html(i, n >= g.top)).join("");
				const more = g.count > g.top ? `<button type="button" class="vx-link vx-chk-all">${__("See all {0}", [g.count])}</button>` : "";
				return `<div class="vx-chk-group" data-type="${esc(g.type)}"><h3>${esc(g.heading)}</h3>
					<ul class="vx-s-list vx-chk-list">${items}</ul>${more}</div>`;
			})
			.join("");
	};

	// The buttons. items: name -> item (for prefilling Book next meeting); reload: after a change.
	vertex_outreach.bind_checks = function ($root, get_item, reload) {
		const run = (method, args, button) => {
			if (button) button.disabled = true;
			return frappe
				.call({ method: A + method, args, type: "POST" })
				.then((r) => {
					const m = r && r.message;
					if (m && m.message) frappe.show_alert({ message: esc(m.message), indicator: "green" }, 5);
					reload();
				})
				.always(() => button && (button.disabled = false));
		};
		$root.off(".vxchk");
		$root.on("click.vxchk", ".vx-chk-all", function () {
			$(this).closest(".vx-chk-group").find(".vx-chk-item").prop("hidden", false);
			$(this).remove();
		});
		$root.on("click.vxchk", "[data-check-act]", function () {
			const name = this.dataset.check;
			const act = this.dataset.checkAct;
			const item = get_item(name) || {};
			const button = this;
			if (act === "followed_up" || act === "portal_created") return run(act, { name }, button);
			if (act === "portal_requested") {
				return frappe.confirm(__("Ask Operations to create the portal account for {0}?", [esc(item.company)]), () => run(act, { name }, button));
			}
			if (act === "book_meeting") {
				return vertex_outreach.log_meeting({ email: item.email || "", number: item.whatsapp || "", company: item.company || "" }, reload);
			}
			if (act === "add_contact") {
				const $form = $(this).closest(".vx-chk-item").find(".vx-chk-contact");
				$form.prop("hidden", false).find("input").first().trigger("focus");
				return;
			}
			if (act === "not_interested") {
				return frappe.prompt(
					{ fieldname: "reason", fieldtype: "Small Text", label: __("Why are they not interested?"), reqd: 1 },
					(v) => run(act, { name, reason: v.reason }, button),
					__("Not interested"),
					__("Save")
				);
			}
			if (act === "done") {
				return frappe.prompt(
					{ fieldname: "note", fieldtype: "Small Text", label: __("What was done?"), reqd: 1 },
					(v) => run(act, { name, note: v.note }, button),
					__("Done"),
					__("Save")
				);
			}
			if (act === "already_done") {
				const d = new frappe.ui.Dialog({
					title: __("Already done"),
					fields: [
						{
							fieldname: "what",
							fieldtype: "Select",
							label: __("What happened?"),
							reqd: 1,
							options: [
								{ value: "Follow-up sent", label: __("Follow-up sent") },
								{ value: "SLA sent", label: __("SLA sent") },
								{ value: "Second meeting", label: __("Second meeting") },
								{ value: "Other", label: __("Other") },
							],
						},
						{ fieldname: "day", fieldtype: "Data", label: __("When? (dd/mm/yyyy)"), reqd: 1, default: vertex_outreach.uk_date.format(frappe.datetime.get_today()) },
						{ fieldname: "note", fieldtype: "Small Text", label: __("Note (needed for Other)") },
					],
					primary_action_label: __("Save"),
					primary_action(v) {
						const iso = vertex_outreach.uk_date.parse(v.day);
						if (!iso) return frappe.msgprint(__("Type the date as dd/mm/yyyy"));
						if (v.what === "Other" && !(v.note || "").trim()) return frappe.msgprint(__("Say what happened."));
						d.hide();
						run(act, { name, what: v.what, date: iso, note: v.note || "" }, button);
					},
				});
				d.show();
			}
		});
		$root.on("submit.vxchk", ".vx-chk-contact", function (e) {
			e.preventDefault();
			const $f = $(this);
			run("add_contact", { name: this.dataset.check, email: $f.find("[name=email]").val() || "", whatsapp: $f.find("[name=whatsapp]").val() || "" }, $f.find("button")[0]);
		});
	};
})();
