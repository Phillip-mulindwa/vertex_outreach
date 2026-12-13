// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Company search and links to the company page (/app/vertex-company?id=...). The search box is
// on the Operations Dashboard, My Work and the company page itself; results come as you type from
// vertex_outreach.operations.company.search, which only returns companies the viewer may open.
frappe.provide("vertex_outreach");

(function () {
	const API = "vertex_outreach.operations.company.";
	const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	const DEBOUNCE_MS = 150;

	vertex_outreach.company_url = (id) => `/app/vertex-company?id=${encodeURIComponent(id)}`;

	// A company name that opens its page; plain text when the record isn't known
	vertex_outreach.company_link = function (name, id) {
		const text = esc(name || __("(no company name)"));
		// a plain click opens the company panel (company_panel.js); Ctrl/Cmd-click opens the full page
		return id ? `<a class="vx-co-link" data-company="${esc(id)}" href="${vertex_outreach.company_url(id)}">${text}</a>` : text;
	};

	// Open a company's page. Frappe's router drops the query string and does nothing when the
	// page is already open, so on the company page the page itself is told (vo_show) and the
	// address keeps ?id= (shareable, and Back works); from anywhere else it goes by route_options.
	function route_to(id) {
		const wrapper = vertex_outreach.company_page; // set by the page when it loads
		if (frappe.get_route()[0] === "vertex-company" && wrapper && wrapper.vo_show) {
			window.history.pushState(null, null, vertex_outreach.company_url(id));
			return wrapper.vo_show(id);
		}
		frappe.route_options = { id };
		return frappe.set_route("vertex-company");
	}
	// the full page; vertex_outreach.open_company (company_panel.js) opens the panel
	vertex_outreach.open_company_page = route_to;
	// a search result: shown in place on the company page, in the panel anywhere else; another team's
	// company opens its status only (central/status.py)
	const open_one = (id) => (frappe.get_route()[0] === "vertex-company" ? route_to(id) : vertex_outreach.open_company(id));
	const pick = (id, other) => (other ? vertex_outreach.company_status(id) : open_one(id));

	// a company someone can't open (Check Leads for checkers): its status view
	$(document).on("click", "[data-status-company]", function (e) {
		e.preventDefault();
		vertex_outreach.company_status(this.dataset.statusCompany);
	});

	// The safe status view (F2): anyone may see where any company stands, never its contacts or notes
	vertex_outreach.company_status = function (id) {
		frappe.call({ method: "vertex_outreach.central.status.company_status", args: { lead: id }, type: "GET" }).then((r) => {
			const x = r && r.message;
			if (!x) return;
			const ui = vertex_outreach.ui;
			const line = (label, value) => (value ? `<li><span>${esc(label)}</span> <b>${value}</b></li>` : "");
			const steps = (x.steps || [])
				.map((st) => `<li class="${st.done ? "done" : ""}">${st.done ? "✓ " : ""}${esc(__(st.label))}</li>`)
				.join("");
			const d = new frappe.ui.Dialog({
				title: x.company,
				fields: [
					{
						fieldtype: "HTML",
						options: `<div class="vertex-ui"><p class="vx-status-line">${esc(x.sentence)}</p>
							<ul class="vx-side-list">
								${line(__("ID"), esc(x.vertex_id))}
								${line(__("Country"), esc(__(x.country)))}
								${line(__("Owner"), esc(x.owner))}
								${line(__("Stage"), vertex_outreach.stage_pill(x.stage))}
								${line(__("SLA"), esc(__(x.sla_status)))}
								${line(__("Portal"), esc(__(x.portal_status)))}
								${line(__("WhatsApp group"), x.whatsapp_group ? esc(__("Yes")) : "")}
								${line(__("Last contact"), x.last_contact ? esc([ui.uk_date(x.last_contact.date), x.last_contact.by].filter(Boolean).join(" · ")) : esc(__("None recorded")))}
								${line(__("Next meeting"), x.next_meeting ? esc(ui.uk_date(x.next_meeting)) : "")}
								${line(__("Also met by"), esc((x.also_met_by || []).join(", ")))}
							</ul>
							${steps ? `<h4>${__("Journey")}</h4><ol class="vx-steps">${steps}</ol>` : ""}
							<p class="vx-small vx-muted">${__("Contact details and notes stay with the team that owns it and Operations.")}</p></div>`,
					},
				],
				...(x.can_take
					? {
							primary_action_label: __("Take this company"),
							primary_action() {
								d.hide();
								vertex_outreach.take_company(id, (out) => out && out.taken && open_one(id));
							},
					  }
					: {}),
			});
			d.show();
		});
	};

	// the lifecycle's stages (vertex_outreach/lifecycle.py)
	const STAGE_PILL = {
		New: "off", Contacted: "off", Responding: "warn", Met: "warn", "Following up": "warn", "SLA sent": "warn",
		"SLA signed": "in", "Portal active": "in", Declined: "miss", "Do Not Contact": "miss", "Not a company": "miss", Merged: "off",
	};
	vertex_outreach.stage_pill = (stage) => `<span class="vx-pill ${STAGE_PILL[stage] || "off"}">${esc(__(stage || "New"))}</span>`;

	// The search box. opts: { placeholder, compact }. Returns the jQuery element.
	// WhatsApp group badge: green once the group exists, grey before (only after a meeting)
	vertex_outreach.whatsapp_badge = (r) => {
		const met = ["Met", "Following up", "SLA sent", "SLA signed", "Portal active"].includes(r.stage);
		if (!met && !r.whatsapp_group) return "";
		return ` <span class="vx-wa ${r.whatsapp_group ? "on" : ""}" title="${r.whatsapp_group ? __("WhatsApp group created") : __("No WhatsApp group yet")}">${__("WhatsApp")}${r.whatsapp_group ? " ✓" : ""}</span>`;
	};

	vertex_outreach.company_search = function ($parent, opts = {}) {
		const id = `vx-cs-${Math.random().toString(36).slice(2, 8)}`;
		const $box = $(`<div class="vx-cs ${opts.compact ? "compact" : ""}" role="search">
			<label class="sr-only" for="${id}">${__("Find a company")}</label>
			<input id="${id}" type="search" class="vx-cs-input" autocomplete="off" spellcheck="false"
				placeholder="${esc(opts.placeholder || __("Find any company — name, email, number or website"))}"
				role="combobox" aria-expanded="false" aria-controls="${id}-list" aria-autocomplete="list">
			<div class="vx-cs-list" id="${id}-list" role="listbox" hidden></div>
		</div>`).appendTo($parent);
		const $input = $box.find("input");
		const $list = $box.find(".vx-cs-list");
		const state = { timer: null, seq: 0, results: [], active: -1, query: "" };

		function close() {
			$list.prop("hidden", true);
			$input.attr("aria-expanded", "false").removeAttr("aria-activedescendant");
			state.active = -1;
		}
		function open() {
			$list.prop("hidden", false);
			$input.attr("aria-expanded", "true");
		}
		function render(message) {
			if (message) {
				$list.html(`<div class="vx-cs-msg">${esc(message)}</div>`);
				return open();
			}
			const first_other = state.results.findIndex((r) => r.other);
			$list.html(
				state.results
					.map((r, i) =>
						r.other
							? `${i === first_other ? `<div class="vx-cs-msg">${__("Other teams' companies (status only)")}</div>` : ""}<a class="vx-cs-item other" role="option" id="${id}-o${i}" href="#" data-i="${i}" aria-selected="false">
							<span class="vx-cs-main"><b>${r.vertex_id ? `<span class="tn vx-id">${esc(r.vertex_id)}</span> ` : ""}${esc(r.company)}</b>
								<small>${esc(__(r.country))}</small></span>
							<span class="vx-cs-side">${vertex_outreach.stage_pill(r.stage)}<small>${esc(r.owner)}</small></span></a>`
							: `<a class="vx-cs-item" role="option" id="${id}-o${i}" href="${vertex_outreach.company_url(r.id)}" data-i="${i}" aria-selected="false">
							<span class="vx-cs-main"><b>${r.vertex_id ? `<span class="tn vx-id">${esc(r.vertex_id)}</span> ` : ""}${esc(r.company || __("(no company name)"))}</b>
								<small>${esc([r.email, r.country].filter(Boolean).join(" · "))}</small></span>
							${(r.similar || []).length ? `<span role="button" tabindex="0" class="vx-link vx-cs-similar" data-similar="${i}" title="${esc(r.similar.map((x) => [x.vertex_id, x.company, x.email].filter(Boolean).join(" ")).join("\n"))}">${esc(r.similar.length === 1 ? __("+1 similar record") : __("+{0} similar records", [r.similar.length]))}</span>
							<span class="vx-cs-similar-list" hidden>${r.similar.map((x) => `<span role="link" tabindex="0" class="vx-cs-sim" data-sim="${esc(x.id)}">${x.vertex_id ? `<span class="tn vx-id">${esc(x.vertex_id)}</span> ` : ""}${esc(x.company || x.email || x.id)}</span>`).join("")}</span>` : ""}
							<span class="vx-cs-side">${vertex_outreach.stage_pill(r.stage)}${vertex_outreach.whatsapp_badge(r)}${r.can_take ? ` <span role="button" tabindex="0" class="vx-btn sm ghost vx-cs-take" data-take="${esc(r.id)}">${__("Take")}</span>` : ""}
								<small>${esc([r.owner_line, (r.also_met_by || []).length ? __("Also met by: {0}", [r.also_met_by.join(", ")]) : "", r.last_activity ? __("Last activity {0}", [vertex_outreach.ui.uk_date(r.last_activity)]) : ""].filter(Boolean).join(" · "))}</small></span>
						</a>`
					)
					.join("")
			);
			open();
		}
		function highlight(i) {
			const $items = $list.find(".vx-cs-item");
			if (!$items.length) return;
			state.active = (i + $items.length) % $items.length;
			$items.attr("aria-selected", "false").removeClass("on");
			const $on = $items.eq(state.active).attr("aria-selected", "true").addClass("on");
			$input.attr("aria-activedescendant", $on.attr("id"));
			$on[0].scrollIntoView({ block: "nearest" });
		}
		function search() {
			const query = $input.val().trim();
			state.query = query;
			if (query.length < 2) return close();
			const seq = ++state.seq;
			frappe.call({ method: API + "search", args: { query }, type: "GET" }).then((r) => {
				if (seq !== state.seq || !r || !r.message) return; // an older answer
				state.results = (r.message.results || []).concat((r.message.others || []).map((o) => ({ ...o, other: true })));
				state.active = -1;
				render(state.results.length ? null : __("No company found for “{0}”. Check the spelling, or try its email, WhatsApp number or website.", [query]));
			});
		}

		$input.on("input", () => {
			clearTimeout(state.timer);
			state.timer = setTimeout(search, DEBOUNCE_MS);
		});
		$input.on("keydown", (e) => {
			if (e.key === "ArrowDown") {
				e.preventDefault();
				if ($list.prop("hidden") && state.results.length) open();
				highlight(state.active + 1);
			} else if (e.key === "ArrowUp") {
				e.preventDefault();
				highlight(state.active - 1);
			} else if (e.key === "Enter") {
				const r = state.results[state.active >= 0 ? state.active : 0];
				if (r && !$list.prop("hidden")) {
					e.preventDefault();
					close();
					pick(r.id, r.other);
				}
			} else if (e.key === "Escape") {
				close();
			}
		});
		$input.on("focus", () => state.results.length && state.query === $input.val().trim() && open());
		$list.on("click keydown", ".vx-cs-take", function (e) {
			if (e.type === "keydown" && e.key !== "Enter" && e.key !== " ") return;
			e.preventDefault();
			e.stopPropagation();
			const lead = this.dataset.take;
			close();
			vertex_outreach.take_company(lead, (out) => out && out.taken && pick(lead));
		});
		// "+2 similar records": open the list under the result (never the result itself); each opens its record
		$list.on("click keydown", ".vx-cs-similar", function (e) {
			if (e.type === "keydown" && e.key !== "Enter" && e.key !== " ") return;
			e.preventDefault();
			e.stopPropagation();
			const $l = $(this).siblings(".vx-cs-similar-list");
			$l.prop("hidden", !$l.prop("hidden"));
		});
		$list.on("click keydown", ".vx-cs-sim", function (e) {
			if (e.type === "keydown" && e.key !== "Enter") return;
			e.preventDefault();
			e.stopPropagation();
			close();
			pick(this.dataset.sim);
		});
		$list.on("click", ".vx-cs-item", function (e) {
			e.preventDefault();
			close();
			const r = state.results[Number(this.dataset.i)];
			pick(r.id, r.other);
		});
		$(document).on("mousedown", (e) => {
			if (!$box[0].contains(e.target)) close();
		});
		return $box;
	};

	// "Cancel this win" (Operations): a reason is required; an SLA with a counted portal win after
	// it offers to cancel the portal win too. Used by Partner wins and the company page.
	vertex_outreach.cancel_win = function (name, done) {
		const WINS = "vertex_outreach.operations.wins.";
		const ui = vertex_outreach.ui;
		frappe.call({ method: WINS + "cancel_info", args: { name } }).then((r) => {
			const info = r && r.message;
			if (!info) return;
			const fields = [
				{ fieldtype: "HTML", options: `<p>${esc(__("{0}, {1}. It stops counting at once and stays listed as Cancelled.", [info.company, info.what]))}</p>` },
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Why is it cancelled?"), reqd: 1 },
			];
			if (info.portal.length) {
				const p = info.portal[0];
				fields.push(
					{ fieldtype: "HTML", options: `<p class="vx-warn" role="alert">${esc(__("This company also has a counted portal win ({0}, {1}). Portal access counts only after a counted SLA.", [ui.uk_date(p.date), p.by]))}</p>` },
					{ fieldname: "also_portal", fieldtype: "Check", label: __("Cancel the portal win too"), default: 1 }
				);
			}
			const d = new frappe.ui.Dialog({
				title: __("Cancel this win"),
				fields,
				primary_action_label: __("Cancel the win"),
				primary_action(v) {
					ui.busy(d.get_primary_btn(), () =>
						frappe.call({ method: WINS + "cancel_win", args: { name: info.name, reason: v.reason, also_portal: v.also_portal ? 1 : 0 } }).then((x) => x && x.message)
					).then((x) => {
						if (!x) return;
						d.hide();
						frappe.show_alert({ message: esc(x.message), indicator: "green" }, 5);
						done && done(x);
					});
				},
			});
			d.show();
		});
	};
})();
