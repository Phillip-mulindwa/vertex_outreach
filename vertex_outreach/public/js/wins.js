// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// "Record SLA signed" and "Record portal given": find the company (or add it), then save a manual
// Partner Win credited to the current user. All rules are on the server
// (vertex_outreach.operations.wins); this dialog shows what it says.
frappe.provide("vertex_outreach");

const WINS_API = "vertex_outreach.operations.wins";
vertex_outreach.WIN_ADMIN_ROLES = ["Operations Director", "Outreach Manager", "System Manager"];

vertex_outreach.record_win = function (win_type, done) {
	const esc = frappe.utils.escape_html;
	const is_admin = frappe.user.has_role(vertex_outreach.WIN_ADMIN_ROLES);
	// similar: companies named like a new one ("Is it one of these?"); not_similar_to: the name the
	// user confirmed is none of them
	const state = { matches: [], picked: null, adding: false, timer: null, similar: null, not_similar_to: null };
	const title = win_type === "SLA signed" ? __("Record SLA signed") : __("Record portal given");
	const today = frappe.datetime.get_today();

	const d = new frappe.ui.Dialog({
		title,
		size: "large",
		fields: [
			{
				fieldname: "query",
				fieldtype: "Data",
				label: __("Company"),
				placeholder: __("Company name, email or WhatsApp number"),
				description: __("Search before adding a company, so it is never added twice."),
			},
			{ fieldname: "results", fieldtype: "HTML" },
			{ fieldname: "new_section", fieldtype: "Section Break", label: __("New company"), hidden: 1 },
			{ fieldname: "company", fieldtype: "Data", label: __("Company name") },
			{ fieldname: "email", fieldtype: "Data", label: __("Email") },
			{ fieldname: "new_col", fieldtype: "Column Break" },
			{ fieldname: "whatsapp", fieldtype: "Data", label: __("WhatsApp"), description: __("With the country code, like +256...") },
			{ fieldname: "country", fieldtype: "Link", options: "Country", label: __("Country (for a number without a code)") },
			{ fieldname: "win_section", fieldtype: "Section Break" },
			{
				fieldname: "win_date",
				fieldtype: "Date",
				label: __("Date"),
				default: today,
				reqd: 1,
				description: is_admin ? "" : __("Up to 7 days back."),
			},
			{ fieldname: "evidence", fieldtype: "Attach", label: __("Evidence (optional)") },
			{ fieldname: "win_col", fieldtype: "Column Break" },
			{ fieldname: "note", fieldtype: "Small Text", label: __("Note") },
			{ fieldname: "message", fieldtype: "HTML" },
		],
		primary_action_label: __("Save"),
		primary_action: () => save({}),
	});

	const say = (html, colour = "text-danger") =>
		d.fields_dict.message.$wrapper.html(html ? `<div class="${colour}" role="status" style="margin-top: var(--margin-sm)">${html}</div>` : "");

	// The contact section: for a new company (name, email, WhatsApp), or the email or WhatsApp a
	// picked company without contact details needs before saving.
	function update_sections() {
		const contact_only = !state.adding && state.picked && state.picked.no_contact;
		d.set_df_property("new_section", "hidden", state.adding || contact_only ? 0 : 1);
		d.set_df_property("company", "hidden", contact_only ? 1 : 0);
		d.set_df_property(
			"new_section",
			"label",
			contact_only
				? __("Contact details for {0} (needed before saving)", [state.picked.organization || ""])
				: __("New company")
		);
	}

	function set_adding(adding) {
		state.adding = adding;
		state.similar = null;
		if (adding) state.picked = null;
		update_sections();
		render();
	}

	function pick(match) {
		state.picked = match;
		state.adding = false;
		state.similar = null;
		say("");
		update_sections();
		render();
	}

	// Add new company: show companies with the same name first.
	function offer_similar(similar, company) {
		state.similar = similar;
		state.similar_for = company;
		state.adding = false;
		state.picked = null;
		update_sections();
		render();
	}

	function credit_line(m) {
		const credit = m.credits && m.credits[win_type];
		const sla = m.credits && m.credits["SLA signed"];
		let line = credit ? `<span class="text-warning">${esc(credit.text)}</span>` : "";
		if (!credit && win_type === "Portal access given" && !sla) {
			line = `<span class="text-muted">${__("No counted SLA yet")}</span>`;
		}
		return line;
	}

	function render() {
		const list = state.similar || state.matches;
		const rows = list
			.map((m, i) => {
				const picked = state.picked === m;
				const ids = [m.email, m.whatsapp].filter(Boolean).map(esc).join(" · ");
				return `<button type="button" class="btn btn-default btn-sm vo-win-pick ${picked ? "active btn-primary" : ""}"
						data-index="${i}" style="display:block; width:100%; text-align:left; margin-bottom:4px; white-space:normal">
					<b>${esc(m.organization || __("(no company name)"))}</b>
					${m.signed_partner ? `<span class="text-muted small">${__("Signed partner")}</span>` : ""}
					${m.no_contact ? `<span class="indicator-pill orange no-indicator-dot">${__("no contact details")}</span>` : ""}
					<div class="small text-muted">${ids}</div>
					<div class="small">${credit_line(m)}</div>
				</button>`;
			})
			.join("");
		if (state.similar) {
			d.fields_dict.results.$wrapper.html(
				`<div class="text-warning" style="margin-bottom: 4px"><b>${__("Is it one of these?")}</b>
					<span class="small">${__("Companies already named like {0}.", [esc(state.similar_for || "")])}</span></div>
				<div style="max-height: 260px; overflow-y: auto">${rows}</div>
				<div style="margin: 4px 0 8px">
					<button type="button" class="btn btn-xs btn-default vo-win-not-similar">${__("None of these: add a new company")}</button>
					<a href="#" class="vo-win-search small" style="margin-left: 8px">${__("Back to search")}</a>
				</div>`
			);
			return;
		}
		const add = state.adding
			? `<a href="#" class="vo-win-search small">${__("Back to search")}</a>`
			: `<a href="#" class="vo-win-add small">${__("Add new company")}</a>`;
		d.fields_dict.results.$wrapper.html(
			`${state.message ? `<div class="small text-muted">${esc(state.message)}</div>` : ""}
			<div style="max-height: 260px; overflow-y: auto">${state.adding ? "" : rows}</div>
			<div style="margin: 4px 0 8px">${add}</div>`
		);
	}

	function search() {
		const query = (d.get_value("query") || "").trim();
		state.picked = null;
		if (query.length < 3) {
			state.matches = [];
			state.message = "";
			return render();
		}
		frappe.call({ method: `${WINS_API}.search_company`, args: { query } }).then((r) => {
			if ((d.get_value("query") || "").trim() !== query) return; // typed on since
			state.matches = r.message.matches || [];
			state.message = r.message.message || "";
			state.similar = null;
			if (state.matches.length === 1) return pick(state.matches[0]);
			state.picked = null;
			update_sections();
			render();
		});
	}

	d.fields_dict.query.$input.on("input", () => {
		clearTimeout(state.timer);
		state.timer = setTimeout(search, 300);
	});
	d.$wrapper.on("click", ".vo-win-pick", (e) => {
		pick((state.similar || state.matches)[Number(e.currentTarget.dataset.index)]);
	});
	d.$wrapper.on("click", ".vo-win-add", (e) => {
		e.preventDefault();
		const query = (d.get_value("query") || "").trim();
		const is_email = query.includes("@");
		const is_number = !is_email && /\d{7,}/.test(query.replace(/\D/g, ""));
		if (is_email) d.set_value("email", query);
		else if (is_number) d.set_value("whatsapp", query);
		else d.set_value("company", query);
		if (is_email || is_number || query.length < 2) return set_adding(true);
		frappe.call({ method: `${WINS_API}.check_new_company`, args: { company: query } }).then((r) => {
			if (r.message.similar.length) offer_similar(r.message.similar, query);
			else set_adding(true);
		});
	});
	d.$wrapper.on("click", ".vo-win-not-similar", () => {
		state.not_similar_to = state.similar_for;
		if (!d.get_value("company")) d.set_value("company", state.similar_for);
		set_adding(true);
	});
	d.$wrapper.on("click", ".vo-win-search", (e) => {
		e.preventDefault();
		set_adding(false);
	});

	function company_values() {
		const v = d.get_values(true);
		if (state.picked) {
			const ids = { lead: state.picked.lead, signed_partner: state.picked.signed_partner };
			// a company without contact details gets them saved with the win
			return state.picked.no_contact ? { ...ids, email: v.email, whatsapp: v.whatsapp, country: v.country } : ids;
		}
		if (state.adding) {
			return { company: v.company, email: v.email, whatsapp: v.whatsapp, country: v.country,
				not_similar_to: state.not_similar_to };
		}
		return null;
	}

	function save(extra) {
		// a retry (claim reason, override) sends the same company again: the first try saved nothing
		const company = company_values();
		if (!company) return say(esc(__("Pick a company from the search, or add a new one.")));
		if (state.adding && !company.lead && !company.email && !company.whatsapp) {
			return say(esc(__("A new company needs its email or WhatsApp number.")));
		}
		if (state.picked && state.picked.no_contact && !company.email && !company.whatsapp) {
			return say(esc(__("{0} has no email or WhatsApp number yet. Add one before saving.", [state.picked.organization || ""])));
		}
		const v = d.get_values();
		if (!v) return;
		say("");
		frappe
			.call({
				method: `${WINS_API}.record_win`,
				args: {
					win_type,
					values: { ...company, win_date: v.win_date, evidence: v.evidence, note: v.note, ...extra },
				},
				freeze: true,
			})
			.then((r) => {
				const res = r.message;
				if (res.error) return say(esc(res.error));
				if (res.similar) return offer_similar(res.similar, res.company);
				if (res.already) return already(res);
				if (res.needs_sla) return needs_sla(res);
				d.hide();
				frappe.show_alert({
					message: res.status === "Counted"
						? __("{0} recorded for {1}.", [__(win_type), res.company])
						: __("Sent to the duplicate review list: {0}.", [res.company]),
					indicator: res.status === "Counted" ? "green" : "orange",
				});
				done && done(res);
			});
	}

	// Already credited: say to whom, and offer the review list (with a reason).
	function already(res) {
		if (res.already.mine) {
			return say(esc(__("{0}. It is already yours, so there is nothing to add.", [res.already.text])), "text-warning");
		}
		say(
			`${esc(res.already.text)}.
			<div style="margin-top: 6px"><button type="button" class="btn btn-xs btn-default vo-win-claim">
				${__("Send to the duplicate review list")}</button></div>`,
			"text-warning"
		);
		d.$wrapper.off("click.claim").on("click.claim", ".vo-win-claim", () => {
			frappe.prompt(
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Why should this count for you?"), reqd: 1 },
				({ reason }) => save({ claim_reason: reason }),
				__("Send for review"),
				__("Send")
			);
		});
	}

	function needs_sla(res) {
		if (!res.can_override) return say(esc(res.message));
		say(
			`${esc(res.message)}
			<div style="margin-top: 6px"><button type="button" class="btn btn-xs btn-default vo-win-override">
				${__("Give portal access anyway (manager)")}</button></div>`,
			"text-warning"
		);
		d.$wrapper.off("click.override").on("click.override", ".vo-win-override", () => {
			frappe.prompt(
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Why without an SLA? (kept with your name)"), reqd: 1 },
				({ reason }) => save({ portal_override_reason: reason }),
				__("Portal access without an SLA"),
				__("Save")
			);
		});
	}

	render();
	d.show();
	return d;
};

// Change the date, evidence or note of a manual win, or delete it (same day for staff).
vertex_outreach.edit_manual_win = function (entry, done) {
	const d = new frappe.ui.Dialog({
		title: __("{0} · {1}", [__(entry.kind), entry.company || entry.name]),
		fields: [
			{ fieldname: "win_date", fieldtype: "Date", label: __("Date"), default: entry.date, reqd: 1 },
			{ fieldname: "evidence", fieldtype: "Attach", label: __("Evidence"), default: entry.evidence },
			{ fieldname: "note", fieldtype: "Small Text", label: __("Note"), default: entry.note },
		],
		primary_action_label: __("Save"),
		primary_action(values) {
			frappe
				.call({ method: `${WINS_API}.update_manual_win`, args: { name: entry.name, values } })
				.then(() => {
					d.hide();
					done && done();
				});
		},
		secondary_action_label: __("Delete"),
		secondary_action() {
			frappe.confirm(__("Delete this win? It stops counting straight away."), () =>
				frappe.call({ method: `${WINS_API}.delete_manual_win`, args: { name: entry.name } }).then(() => {
					d.hide();
					done && done();
				})
			);
		},
	});
	d.show();
};
