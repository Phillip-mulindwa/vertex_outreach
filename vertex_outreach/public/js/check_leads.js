// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.provide("vertex_outreach");

vertex_outreach.CHECK_ROLES = ["Outreach User", "Outreach Manager", "System Manager"];
vertex_outreach.MANAGER_ROLES = ["Outreach Manager", "System Manager"];

vertex_outreach.VERDICT_COLOURS = {
	FRESH: "green",
	"ALREADY CONTACTED": "orange",
	"SIGNED PARTNER": "blue",
	"DO NOT CONTACT": "red",
	CONFLICT: "yellow",
	"EXCLUDED COUNTRY": "purple",
	INVALID: "gray",
};

vertex_outreach.can_check_leads = function () {
	return frappe.user.has_role(vertex_outreach.CHECK_ROLES);
};
// Old name
vertex_outreach.can_check_emails = vertex_outreach.can_check_leads;

// The VA Manager looks things up read only: no claims, no contact details (the server hides them)
vertex_outreach.VA_MANAGER = "VA Manager";
vertex_outreach.FULLER_ROLES = ["Operations Director", "Outreach Manager", "System Manager", "Team Lead", "Daily Reporter", "Outreach User", "Meeting Logger"];
vertex_outreach.is_va_reader = function () {
	return frappe.session.user !== "Administrator" && frappe.user.has_role(vertex_outreach.VA_MANAGER) && !frappe.user.has_role(vertex_outreach.FULLER_ROLES);
};
// who may open the company panel (the server checks which companies)
vertex_outreach.PANEL_ROLES = ["Operations Director", "Outreach Manager", "System Manager", "Team Lead", "Daily Reporter", "VA Manager"];
vertex_outreach.can_open_panel = function () {
	return frappe.session.user === "Administrator" || frappe.user.has_role(vertex_outreach.PANEL_ROLES);
};
// a company name that opens the panel for those who may, plain text for everyone else
vertex_outreach.panel_name = function (name, lead) {
	if (lead && vertex_outreach.can_open_panel() && vertex_outreach.company_link) return vertex_outreach.company_link(name, lead);
	return frappe.utils.escape_html(name || "");
};

// Checkers see which lead matched, but only managers get a link to open it
vertex_outreach.can_open_leads = function () {
	return frappe.user.has_role(vertex_outreach.MANAGER_ROLES);
};

// Check many: emails and numbers each have their own box, so nothing is read from the wrong one
vertex_outreach.check_fields = function () {
	return [
		{
			fieldname: "emails",
			fieldtype: "Long Text",
			label: __("Emails"),
			description: __("One per line, or pasted in any format"),
		},
		{ fieldtype: "Column Break" },
		{
			fieldname: "whatsapps",
			fieldtype: "Long Text",
			label: __("WhatsApp numbers"),
			description: __("One per line, or pasted in any format"),
		},
		{
			fieldname: "default_country",
			fieldtype: "Link",
			options: "Country",
			label: __("Country for numbers without a code"),
			// never prefilled: a number is only read in a country picked for this check
		},
		{ fieldtype: "Section Break" },
		{
			fieldname: "companies",
			fieldtype: "Small Text",
			label: __("Company names (optional)"),
			description: __(
				"One per line. Shows possible matches by company name to look at before contacting. It never decides a verdict or claims anything."
			),
		},
		{ fieldtype: "Section Break" },
		{ fieldname: "results", fieldtype: "HTML" },
	];
};

vertex_outreach.size_check_boxes = function (fields_dict) {
	fields_dict.emails.$input.css("height", "200px");
	fields_dict.whatsapps.$input.css("height", "200px");
	fields_dict.companies.$input.css("height", "90px");
};

vertex_outreach.check_leads = function (values, claim, $results) {
	const emails = (values.emails || "").trim();
	const whatsapps = (values.whatsapps || "").trim();
	const companies = (values.companies || "").trim();
	if (!emails && !whatsapps && (claim || !companies)) {
		frappe.show_alert({
			message: companies
				? __("Claiming needs an email or a WhatsApp number. Company names are only searched.")
				: __("Paste some emails or WhatsApp numbers first"),
			indicator: "orange",
		});
		return Promise.resolve();
	}
	return frappe
		.call({
			method: "vertex_outreach.api.check_leads",
			args: {
				emails: values.emails || "",
				whatsapps: values.whatsapps || "",
				companies: values.companies || "",
				claim: claim ? 1 : 0,
				default_country: values.default_country || "",
			},
			freeze: true,
			freeze_message: claim ? __("Checking and claiming...") : __("Checking..."),
		})
		.then((r) => {
			vertex_outreach.render_check_results(r.message, $results);
			if (claim && r.message.claimed.length && window.cur_list?.doctype === "Outreach Contact") {
				cur_list.refresh();
			}
			return r.message;
		});
};

// A company: its panel for whoever may open it (Ctrl-click: the full page); for everyone else its safe status
// view (central/status.py), never the desk form, which they can't open
vertex_outreach.lead_link = function (lead, organization) {
	const esc = frappe.utils.escape_html;
	if (vertex_outreach.can_open_panel()) {
		// the same link as company_link (company.js): a plain click opens the panel
		return `<a class="vx-co-link" data-company="${esc(lead)}" href="/app/vertex-company?id=${encodeURIComponent(lead)}">${esc(organization || lead)}</a>`;
	}
	return `<a href="#" class="vx-status-link" data-status-company="${esc(lead)}">${esc(organization || lead)}</a>`;
};

// The lead's ID: a link for managers, plain text for checkers
vertex_outreach.lead_ref = function (lead) {
	return vertex_outreach.can_open_leads()
		? vertex_outreach.lead_link(lead)
		: frappe.utils.escape_html(lead);
};

// "Matched on Email: x@y.com → LEAD-00123 (Acme), claimed by ... on ...", one line per matched lead
vertex_outreach.proof_html = function (r) {
	const esc = frappe.utils.escape_html;
	return (r.proof || [])
		.map((p) => {
			const matched = p.matched_on.map(([kind, value]) => `${esc(__(kind))}: ${esc(value)}`).join(" + ");
			return `${__("Matched on {0} → {1}", [matched, vertex_outreach.lead_ref(p.lead)])}${esc(p.details)}`;
		})
		.join("<br>");
};

// "Pasted 3 times", opening to the entries as they were typed
vertex_outreach.pasted_badge = function (r) {
	if (!(r.count > 1)) return "";
	const esc = frappe.utils.escape_html;
	const variants = r.variants || [r.input];
	const typed =
		variants.length > 1
			? variants.map(esc).join(", ")
			: __("{0} (the same each time)", [esc(variants[0])]);
	return `<details class="vo-pasted" style="margin-top: 2px;">
		<summary style="cursor: pointer; list-style: none;" title="${esc(variants.join(", "))}">
			<span class="indicator-pill blue">${__("Pasted {0} times", [r.count])}</span>
		</summary>
		<div class="text-muted small">${__("As typed")}: ${typed}</div>
	</details>`;
};

vertex_outreach.render_check_results = function (data, $results) {
	const esc = frappe.utils.escape_html;
	const order = Object.keys(vertex_outreach.VERDICT_COLOURS);
	const summary = order
		.filter((v) => data.summary[v])
		.map(
			(v) =>
				`<span class="indicator-pill ${vertex_outreach.VERDICT_COLOURS[v]}">${esc(
					__(v)
				)}: ${data.summary[v]}</span>`
		)
		.join(" ");
	const fresh = [...new Set(data.results.filter((r) => r.verdict === "FRESH").map((r) => r.input))];
	const translate_parts = (text) =>
		text
			.split(" + ")
			.map((t) => __(t))
			.join(" + ");
	// Emails first, then numbers (the server sends them in that order)
	const group_of = (r) => (r.type === "WhatsApp" ? "whatsapp" : "email");
	const group_labels = { email: __("Emails"), whatsapp: __("WhatsApp numbers") };
	const group_sizes = {};
	for (const r of data.results) group_sizes[group_of(r)] = (group_sizes[group_of(r)] || 0) + 1;

	let group = null;
	const rows = data.results
		.map((r) => {
			let header = "";
			if (group_of(r) !== group) {
				group = group_of(r);
				header = `<tr class="vo-group"><th colspan="9" style="background: var(--subtle-fg);">${esc(
					group_labels[group]
				)} (${group_sizes[group]})</th></tr>`;
			}
			const colour = vertex_outreach.VERDICT_COLOURS[r.verdict];
			let verdict = `<span class="indicator-pill ${colour}">${esc(__(r.verdict))}</span>`;
			if (r.claimed) verdict += ` <span class="text-muted small">${__("claimed by you")}</span>`;

			const normalized = [r.email, r.whatsapp].filter((v) => v && !r.input.includes(v));
			const input =
				esc(r.input) +
				(normalized.length ? `<div class="text-muted small">→ ${esc(normalized.join(", "))}</div>` : "") +
				vertex_outreach.pasted_badge(r);

			let organization = "";
			if (r.conflict) {
				organization = r.conflict.map((c) => vertex_outreach.panel_name(c.organization || "", c.lead)).join("<br>");
			} else if (r.organization) {
				organization = r.lead ? vertex_outreach.panel_name(r.organization, r.lead) : esc(r.organization);
				if (r.verdict === "SIGNED PARTNER") organization = `<b>${organization}</b>`;
				if (r.can_take) organization += vertex_outreach.take_button(r.lead);
			}

			return `${header}<tr>
				<td>${input}</td>
				<td>${r.type ? esc(translate_parts(r.type)) : ""}</td>
				<td>${verdict}</td>
				<td>${r.proof ? vertex_outreach.proof_html(r) : ""}</td>
				<td>${organization}</td>
				<td>${r.status ? esc(__(r.status)) : ""}</td>
				<td>${r.contacted_by_name ? esc(r.contacted_by_name) : ""}</td>
				<td>${r.contacted_on ? frappe.datetime.str_to_user(r.contacted_on) : ""}</td>
				<td>${r.note ? esc(r.note) : ""}</td>
			</tr>`;
		})
		.join("");

	const duplicates = data.duplicates
		? `<span class="text-muted">${
				data.duplicates === 1
					? __("1 duplicate in your paste")
					: __("{0} duplicates in your paste", [data.duplicates])
		  }</span>`
		: "";
	const leads_html =
		data.results.length || !(data.companies || []).length
			? `<div class="vo-check-summary" style="margin: var(--margin-md) 0; display: flex; flex-wrap: wrap; gap: 6px; align-items: center;">
			<b>${__("{0} checked", [data.results.length])}</b> ${summary} ${duplicates}
			${data.claimed.length ? `<span class="text-muted">${__("{0} claimed", [data.claimed.length])}</span>` : ""}
			<button class="btn btn-xs btn-default vo-copy-fresh" style="margin-left: auto;" ${
				fresh.length ? "" : "disabled"
			}>${__("Copy fresh")} (${fresh.length})</button>
		</div>
		<div style="overflow-x: auto;">
			<table class="table table-bordered table-sm" style="font-size: var(--text-sm);">
				<thead><tr>
					<th>${__("Input")}</th><th>${__("Type")}</th><th>${__("Verdict")}</th><th>${__("Proof")}</th>
					<th>${__("Organization")}</th><th>${__("Status")}</th><th>${__("Contacted by")}</th>
					<th>${__("When")}</th><th>${__("Note")}</th>
				</tr></thead>
				<tbody>${
					rows ||
					`<tr><td colspan="9" class="text-muted">${__("No emails or numbers found in the text")}</td></tr>`
				}</tbody>
			</table>
		</div>`
			: "";

	$results.html(leads_html + vertex_outreach.company_searches_html(data.companies || []));
	$results.find(".vo-copy-fresh").on("click", () => frappe.utils.copy_to_clipboard(fresh.join("\n")));
};

// Company search is information only: a neutral count and a list, never a verdict

vertex_outreach.company_count_text = function (search) {
	if (search.error) return search.error;
	if (!search.total) return __("No matches");
	if (search.total === 1) return __("1 possible match");
	if (search.total > search.matches.length) {
		return __("{0} possible matches (showing the best {1})", [search.total, search.matches.length]);
	}
	return __("{0} possible matches", [search.total]);
};

vertex_outreach.company_matches_table = function (matches) {
	const esc = frappe.utils.escape_html;
	const rows = matches
		.map(
			(m) => `<tr>
				<td>${vertex_outreach.panel_name(m.organization || "", m.lead)}</td>
				<td>${esc(m.country ? __(m.country) : "")}</td>
				<td>${esc(m.email || "")}</td>
				<td>${esc(m.whatsapp || "")}</td>
				<td>${m.status ? esc(__(m.status)) : ""}</td>
				<td>${esc(m.claimed_by_name || "")}</td>
				<td>${m.claimed_on ? frappe.datetime.str_to_user(m.claimed_on) : ""}</td>
			</tr>`
		)
		.join("");
	return `<div style="overflow-x: auto;">
		<table class="table table-bordered table-sm vo-company-matches" style="font-size: var(--text-sm); margin-bottom: 0;">
			<thead><tr>
				<th>${__("Company")}</th><th>${__("Country")}</th><th>${__("Email")}</th><th>${__("Number")}</th>
				<th>${__("Status")}</th><th>${__("Claimed by")}</th><th>${__("Claimed on")}</th>
			</tr></thead>
			<tbody>${rows}</tbody>
		</table>
	</div>`;
};

vertex_outreach.company_searches_html = function (searches) {
	if (!searches.length) return "";
	const esc = frappe.utils.escape_html;
	const rows = searches
		.map((s) => {
			const count = `<span class="indicator-pill gray">${esc(vertex_outreach.company_count_text(s))}</span>`;
			const list = s.matches?.length
				? `<details class="vo-company-details"><summary style="cursor: pointer;">${count}</summary>
					${vertex_outreach.company_matches_table(s.matches)}</details>`
				: count;
			return `<tr><td style="white-space: nowrap;">${esc(s.query)}</td><td>${list}</td></tr>`;
		})
		.join("");
	return `<div class="vo-company-searches" style="margin-top: var(--margin-lg);">
		<div style="font-weight: 600;">${__("Possible matches by company name (check before contacting)")}</div>
		<div class="text-muted small" style="margin-bottom: var(--margin-sm);">${__(
			"Information only: a company name never decides a verdict or blocks a claim."
		)}</div>
		<div style="overflow-x: auto;">
			<table class="table table-bordered table-sm" style="font-size: var(--text-sm);">
				<thead><tr><th>${__("Company name")}</th><th>${__("Possible matches")}</th></tr></thead>
				<tbody>${rows}</tbody>
			</table>
		</div>
	</div>`;
};

vertex_outreach.render_company_search = function (search, $result) {
	const esc = frappe.utils.escape_html;
	$result.html(`<div class="vo-company-search" style="margin-top: var(--margin-md); padding: var(--padding-md) var(--padding-lg);
			border: 1px solid var(--border-color); border-radius: var(--border-radius-md);">
		<div style="font-weight: 600;">${__("Possible matches by company name (check before contacting)")}</div>
		<div class="text-muted small" style="margin: 2px 0 var(--margin-sm);">${esc(
			__("Searched for {0}", [search.query])
		)} · <span class="indicator-pill gray">${esc(vertex_outreach.company_count_text(search))}</span> · ${__(
		"Information only: to check or claim, use the email or number."
	)}</div>
		${search.matches?.length ? vertex_outreach.company_matches_table(search.matches) : ""}
	</div>`);
};

vertex_outreach.show_check_leads_dialog = function () {
	const dialog = new frappe.ui.Dialog({
		title: __("Check Leads"),
		size: "extra-large",
		fields: vertex_outreach.check_fields(),
		primary_action_label: __("Check"),
		primary_action: (values) =>
			vertex_outreach.check_leads(values, false, dialog.fields_dict.results.$wrapper),
		secondary_action_label: __("Check & Claim Fresh"),
		secondary_action: () =>
			vertex_outreach.check_leads(dialog.get_values(), true, dialog.fields_dict.results.$wrapper),
	});
	vertex_outreach.size_check_boxes(dialog.fields_dict);
	dialog.show();
	return dialog;
};
// Old name
vertex_outreach.show_check_emails_dialog = vertex_outreach.show_check_leads_dialog;

vertex_outreach.mark_contacted = function (names) {
	return frappe
		.call({
			method: "vertex_outreach.api.mark_contacted",
			args: { names: JSON.stringify(names) },
			freeze: true,
		})
		.then((r) => {
			frappe.show_alert({ message: __("{0} marked as contacted", [r.message]), indicator: "green" });
			return r.message;
		});
};

// Check one lead: separate fields, inline validation and a single result card

vertex_outreach.EMAIL_RE = /^[^\s@<>(),;:"]+@[^\s@<>(),;:"]+\.[a-z]{2,63}$/i;
vertex_outreach.WHATSAPP_HINT = __("Include the country code, or pick the country.");
vertex_outreach.SINGLE_CHECK_FIELDS = ["company", "email", "whatsapp", "whatsapp_country"];

vertex_outreach.make_single_check = function ($parent) {
	const fields = new frappe.ui.FieldGroup({
		body: $parent,
		fields: [
			{ fieldname: "company", fieldtype: "Data", label: __("Company name") },
			{
				fieldname: "search_company",
				fieldtype: "Button",
				label: __("Search"),
				description: __("Shows leads with a similar company name. Information only."),
				click: () => search_company(),
			},
			{
				fieldname: "email",
				fieldtype: "Data",
				label: __("Email"),
				placeholder: "name@company.com",
				onchange: () => check_email(),
			},
			{ fieldtype: "Column Break" },
			{
				// never prefilled: a number is only read in a country picked for this check
				fieldname: "whatsapp_country",
				fieldtype: "Link",
				options: "Country",
				label: __("WhatsApp country"),
				onchange: () => check_whatsapp(),
			},
			{
				fieldname: "whatsapp",
				fieldtype: "Data",
				label: __("WhatsApp number"),
				placeholder: __("e.g. 772 123 456"),
				description: vertex_outreach.WHATSAPP_HINT,
				onchange: () => check_whatsapp(),
			},
			{ fieldtype: "Section Break" },
			{ fieldname: "result", fieldtype: "HTML" },
			{ fieldname: "company_result", fieldtype: "HTML" },
		],
	});
	fields.make();

	const esc = frappe.utils.escape_html;
	const say = (fieldname, text, colour) =>
		fields.set_df_property(
			fieldname,
			"description",
			text ? `<span style="color: var(--${colour}-600)">${esc(text)}</span>` : ""
		);
	const value = (fieldname) => (fields.get_value(fieldname) || "").trim();
	// What the inputs hold right now: exactly what a check sends
	const current_args = () => ({
		company: value("company"),
		email: value("email"),
		whatsapp: value("whatsapp"),
		whatsapp_country: value("whatsapp_country"),
	});
	const same_args = (a, b) => vertex_outreach.SINGLE_CHECK_FIELDS.every((f) => a[f] === b[f]);

	// A result is only ever shown for the input it was checked against: any keystroke clears it
	// (not only the debounced change), and a response is dropped once the inputs have moved on
	// or a newer check has started.
	let latest_check = 0;
	const clear_result = () => fields.fields_dict.result.$wrapper.empty();
	for (const fieldname of vertex_outreach.SINGLE_CHECK_FIELDS) {
		fields.fields_dict[fieldname].$input.on("input change", clear_result);
	}

	// Company search: information only, shown apart from the verdict and never claiming
	let latest_company_search = 0;
	const $company_result = fields.fields_dict.company_result.$wrapper;
	fields.fields_dict.company.$input.on("input change", () => {
		latest_company_search++;
		$company_result.empty();
	});
	fields.fields_dict.company.$input.on("keydown", (e) => {
		if (e.key === "Enter") search_company();
	});
	function search_company(company = value("company")) {
		const search = ++latest_company_search;
		$company_result.empty();
		if (company.length < 3) {
			say("company", __("Type at least 3 letters of the company name."), "red");
			return Promise.resolve();
		}
		say("company", "");
		return frappe
			.call({ method: "vertex_outreach.api.search_company", args: { company } })
			.then((r) => {
				if (search !== latest_company_search || company !== value("company")) return;
				vertex_outreach.render_company_search(r.message, $company_result);
				return r.message;
			});
	}

	function check_email(email = value("email")) {
		if (email && !vertex_outreach.EMAIL_RE.test(email)) {
			say("email", __("That email doesn't look right. Check it for typos, e.g. name@company.com."), "red");
			return false;
		}
		say("email", "");
		return true;
	}

	// Validated by the server's normalizer, the same one claiming uses
	let latest_validation = 0;
	function check_whatsapp(whatsapp = value("whatsapp"), whatsapp_country = value("whatsapp_country")) {
		if (!whatsapp) {
			fields.set_df_property("whatsapp", "description", vertex_outreach.WHATSAPP_HINT);
			return Promise.resolve(true);
		}
		const call = ++latest_validation;
		return frappe
			.call({
				method: "vertex_outreach.api.validate_whatsapp",
				args: { whatsapp, whatsapp_country },
			})
			.then((r) => {
				if (call !== latest_validation) return !r.message.error;
				if (r.message.error) {
					say("whatsapp", r.message.error, "red");
					return false;
				}
				say("whatsapp", `→ ${r.message.whatsapp}${r.message.country ? ` (${r.message.country})` : ""}`, "green");
				return true;
			});
	}

	function run(claim) {
		const args = current_args();
		const check = ++latest_check;
		clear_result();
		if (!args.email && !args.whatsapp) {
			say("email", __("Enter an email or a WhatsApp number."), "red");
			return Promise.resolve();
		}
		if (!check_email(args.email)) return Promise.resolve();
		return check_whatsapp(args.whatsapp, args.whatsapp_country).then((ok) => {
			if (!ok || check !== latest_check) return;
			return frappe
				.call({
					method: "vertex_outreach.api.check_one",
					args: { ...args, claim: claim ? 1 : 0 },
					freeze: true,
					freeze_message: claim ? __("Checking and claiming...") : __("Checking..."),
				})
				.then((r) => {
					if (check !== latest_check || !same_args(args, current_args())) return;
					// Cleared first, so clearing the inputs doesn't also clear the claim's result
					const cleared = r.message.claimed
						? fields.set_values({ company: "", email: "", whatsapp: "" })
						: Promise.resolve();
					return cleared.then(() =>
						vertex_outreach.render_single_result(r.message, fields.fields_dict.result.$wrapper)
					);
				});
		});
	}

	return { fields, run, current_args, search_company };
};

vertex_outreach.render_single_result = function (r, $result) {
	const esc = frappe.utils.escape_html;
	const colour = vertex_outreach.VERDICT_COLOURS[r.verdict] || "gray";
	const proof = vertex_outreach.proof_html(r);
	let open = "";
	if (r.claimed && vertex_outreach.can_open_leads()) {
		open = vertex_outreach.lead_link(r.claimed, __("Open lead {0}", [r.claimed]));
	}
	// Exactly what the server looked up, so a number left over from the last lead can't hide
	const checked = r.checked || {};
	const checked_parts = [
		[__("Email"), checked.email],
		[__("WhatsApp"), checked.whatsapp],
		[__("Company"), checked.company],
	]
		.filter(([, v]) => v)
		.map(([label, v]) => `${esc(label)}: ${esc(v)}`);
	const note = r.note && !r.summary.includes(r.note) ? r.note : "";
	$result.html(`
		<div style="margin-top: var(--margin-md); padding: var(--padding-md) var(--padding-lg);
			border: 1px solid var(--border-color); border-left: 4px solid var(--${colour}-500);
			border-radius: var(--border-radius-md);">
			<div style="font-size: var(--text-lg); font-weight: 600;">${esc(proof ? __(r.verdict) : r.summary)}</div>
			${proof ? `<div class="vo-proof" style="margin-top: 4px;">${proof}</div>` : ""}
			${note ? `<div class="text-muted" style="margin-top: 4px;">${esc(note)}</div>` : ""}
			${r.can_take ? `<div style="margin-top: 8px;">${__("Another team or Operations has it.")}${vertex_outreach.take_button(r.lead)}</div>` : ""}
			${
				checked_parts.length
					? `<div class="text-muted small" style="margin-top: 8px;">${__("Checked")}: ${checked_parts.join(" · ")}</div>`
					: ""
			}
			${open ? `<div style="margin-top: 8px;">${open}</div>` : ""}
		</div>`);
};
