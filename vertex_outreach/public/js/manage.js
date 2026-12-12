// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// In-place panels for managers, opened from the Operations Dashboard, Reports, Partner wins and
// Teams (vertex_outreach.operations.manage): the duplicate review, the report rows that need a
// look, staff without a team, and uploading a report. None of them opens a Frappe list or form.
frappe.provide("vertex_outreach");

(function () {
	const API = "vertex_outreach.operations.manage.";
	const call = (method, args = {}) => frappe.call({ method, args }).then((r) => r && r.message);
	const ui = () => vertex_outreach.ui;
	const esc = (v) => vertex_outreach.ui.esc(v);
	const day_text = (d) => vertex_outreach.uk_date.format(d);

	// The numbers check (central/numbers.py): every total worked out again from the records and
	// compared with what the pages show. Operations only; it changes nothing.
	vertex_outreach.numbers_panel = function (last, after) {
		const panel = ui().side_panel(__("Do the numbers match?"), {
			sub: __("Every total worked out again from the records and compared with what the pages show"),
		});
		function show(r) {
			if (!r || !r.at) {
				panel.$body.html(`<p class="vx-muted">${__("Not checked yet. Check now to compare every number with the records.")}</p>${again()}`);
				return;
			}
			const when = __("Checked {0}", [esc(frappe.datetime.prettyDate(r.at))]);
			const rows = (r.rows || [])
				.map(
					(x) => `<li><div><b>${esc(x.kind)}</b> · ${esc(x.where)}${x.note ? ` <small class="vx-muted">${esc(x.note)}</small>` : ""}</div>
					<p class="vx-small">${__("Shown: {0} · Records say: {1}", [esc(String(x.shown ?? "")), esc(String(x.records ?? ""))])}
					${x.link ? ` · <a href="${esc(x.link)}">${__("Open the records")}</a>` : ""}</p></li>`
				)
				.join("");
			const more = r.differences > (r.rows || []).length ? `<p class="vx-small vx-muted">${__("Showing the first {0} of each kind.", [50])}</p>` : "";
			panel.$body.html(
				r.differences
					? `<p>${__("{0} differences.", [r.differences])} <small class="vx-muted">${when}</small></p><ul class="vx-side-list">${rows}</ul>${more}${again()}`
					: `<p>${__("Every number matches the records.")} <small class="vx-muted">${when}</small></p>${again()}`
			);
		}
		const again = () => `<div class="vx-row-btns"><button type="button" class="vx-btn pri vo-check-again">${__("Check now")}</button></div>`;
		panel.$body.on("click", ".vo-check-again", function () {
			const $b = $(this);
			$b.text(__("Checking…"));
			ui()
				.busy(this, () => call("vertex_outreach.central.numbers.check_numbers"))
				.then((r) => {
					show(r);
					if (after) after(r);
				})
				.catch(() => $b.text(__("Check now")));
		});
		show(last);
	};

	// Recently taken (central/take.py): what teams took in the last 14 days, from whom and why; Give back
	// returns one to whoever had it before
	vertex_outreach.taken_panel = function (after) {
		const panel = ui().side_panel(__("Recently taken"), { sub: __("Companies teams took for themselves in the last 14 days") });
		function show(data) {
			const rows = (data && data.rows) || [];
			const teams = (data && data.teams) || [];
			const move = (r) =>
				`<select class="vx-input sm vo-move" data-lead="${esc(r.lead)}" aria-label="${__("Move to another team")}"><option value="">${__("Move to…")}</option>${teams
					.filter((t) => t.value !== r.to_team)
					.map((t) => `<option value="${esc(t.value)}">${esc(t.label)}</option>`)
					.join("")}</select>`;
			if (!rows.length) return panel.$body.html(`<p class="vx-muted">${__("No company has been taken in the last 14 days.")}</p>`);
			panel.$body.html(
				`<ul class="vx-side-list">${rows
					.map(
						(r) => `<li><div><a class="vx-co-link" data-open-company="${esc(r.lead)}">${esc(r.company)}</a> · ${esc(r.from)} → <b>${esc(r.to)}</b></div>
						<p class="vx-small">${__("{0}, {1}: {2}", [esc(r.by), esc(frappe.datetime.prettyDate(r.when)), esc(r.why)])}</p>
						${r.warned ? `<p class="vx-small vx-muted">${__("Warned: {0}", [esc(r.warned)])}</p>` : ""}
						${r.given_back ? `<p class="vx-small">${__("Given back")}</p>` : `<div class="vx-row-btns"><button type="button" class="vx-btn sm ghost vo-give-back" data-id="${esc(r.id)}">${__("Give back to {0}", [esc(r.from)])}</button>${move(r)}</div>`}</li>`
					)
					.join("")}</ul>`
			);
		}
		const load = () => call("vertex_outreach.central.take.recently_taken").then(show);
		panel.$body.on("change", ".vo-move", function () {
			const team = this.value;
			if (!team) return;
			const sel = this;
			ui()
				.busy(sel, () => call("vertex_outreach.central.owner.change_owner", { id: sel.dataset.lead, owner_type: "Team", team, reason: __("Moved from Recently taken") }))
				.then((r) => {
					frappe.show_alert({ message: esc((r && r.message) || __("Moved.")), indicator: "green" }, 5);
					load();
					if (after) after();
				})
				.catch(() => load());
		});
		panel.$body.on("click", ".vo-give-back", function () {
			const $b = $(this);
			$b.text(__("Working…"));
			ui()
				.busy(this, () => call("vertex_outreach.central.take.give_back", { change: this.dataset.id }))
				.then((r) => {
					frappe.show_alert({ message: esc(r.message), indicator: "green" }, 5);
					load();
					if (after) after();
				})
				.catch(() => load());
		});
		load();
	};

	// Met companies missing a journey step (central/journey.without_step): tick several and mark them in one go
	vertex_outreach.step_batch_panel = function (team, step, after) {
		const J = "vertex_outreach.central.journey.";
		const whatsapp = step === "WhatsApp group";
		const panel = ui().side_panel(whatsapp ? __("No WhatsApp group yet") : __("Follow-up email not sent yet"));
		function show(d) {
			const rows = (d && d.rows) || [];
			if (!rows.length) return panel.$body.html(`<p class="vx-muted">${whatsapp ? __("Every met company of {0} has a WhatsApp group.", [esc(d.label)]) : __("Every met company of {0} has had its follow-up email.", [esc(d.label)])}</p>`);
			panel.$body.html(`<p>${__("{0}: {1} companies", [esc(d.label), rows.length])}</p>
				<label class="vx-small"><input type="checkbox" class="vo-all"> ${__("Tick all")}</label>
				<ul class="vx-side-list">${rows
					.map((r) => `<li><label><input type="checkbox" class="vo-pick" value="${esc(r.id)}"> <a class="vx-co-link" data-open-company="${esc(r.id)}">${esc(r.company)}</a></label>
						<small class="vx-muted">${r.met_on ? __("Met {0}", [esc(vertex_outreach.ui.uk_date(r.met_on))]) : ""}</small></li>`)
					.join("")}</ul>
				<div class="vx-row-btns"><button type="button" class="vx-btn pri vo-mark" disabled>${whatsapp ? __("WhatsApp groups created") : __("Follow-up emails sent")}</button></div>`);
		}
		const load = () => call(J + "without_step", { team, step }).then(show);
		const picked = () => panel.$body.find(".vo-pick:checked").map((i, el) => el.value).get();
		panel.$body.on("change", ".vo-all", function () {
			panel.$body.find(".vo-pick").prop("checked", this.checked);
			panel.$body.find(".vo-mark").prop("disabled", !picked().length);
		});
		panel.$body.on("change", ".vo-pick", () => panel.$body.find(".vo-mark").prop("disabled", !picked().length));
		panel.$body.on("click", ".vo-mark", function () {
			const leads = picked();
			if (!leads.length) return;
			const $b = $(this);
			$b.text(__("Working…"));
			ui()
				.busy(this, () => call(J + "do_step_many", { leads, step }))
				.then((r) => {
					frappe.show_alert({ message: esc(r.message), indicator: r.skipped && r.skipped.length ? "orange" : "green" }, 6);
					load();
					if (after) after();
				})
				.catch(() => load());
		});
		load();
	};

	// A list of companies behind a number (H3): name (opens the panel), owner, stage, next step; 50 at a time
	vertex_outreach.company_list_panel = function (title, method, args = {}) {
		const panel = ui().side_panel(title);
		let start = 0;
		const row = (r) => `<li><div><a class="vx-co-link" data-company="${esc(r.id)}" href="${vertex_outreach.company_url(r.id)}">${esc(r.company)}</a>
			${r.vertex_id ? ` <small class="tn vx-id">${esc(r.vertex_id)}</small>` : ""}</div>
			<p class="vx-small">${esc([r.owner, r.stage && __(r.stage), r.step, r.next_step && __(r.next_step), r.due && __("due {0}", [vertex_outreach.ui.uk_date(r.due)]), r.by].filter(Boolean).join(" · "))}</p></li>`;
		function more() {
			const $btn = panel.$body.find(".vo-more").text(__("Working…"));
			call(method, { ...args, start }).then((r) => {
				$btn.remove();
				if (!start && !r.rows.length) return panel.$body.html(`<p>${__("Nothing here now.")}</p>`);
				if (!start) panel.$body.html(`<p class="vx-small vx-muted">${__("{0} companies", [r.total])}</p><ul class="vx-side-list"></ul>`);
				panel.$body.find("ul.vx-side-list").append(r.rows.map(row).join(""));
				start += r.rows.length;
				if (r.more) panel.$body.append(`<button type="button" class="vx-btn sm vo-more">${__("Show more")}</button>`);
			});
		}
		panel.$body.on("click", ".vo-more", more);
		more();
	};

	// Likely duplicates (H2), biggest groups first; each opens the Merge tool. Nothing is merged by itself.
	vertex_outreach.duplicates_panel = function (after) {
		const H = "vertex_outreach.central.health.";
		const panel = ui().side_panel(__("Likely duplicates"), { sub: __("Companies sharing an email, number, website or name. Merge the ones that are the same company; leave the rest.") });
		const BY = { email: __("Same email"), phone: __("Same WhatsApp number"), domain: __("Same website"), name: __("Same name") };
		let start = 0;
		const groups = [];
		const group_html = (g, i) => `<li data-g="${i}"><div><b>${esc(BY[g.by] || g.by)}</b>: <span class="tn">${esc(g.value)}</span> · ${__("{0} companies", [g.companies.length])}</div>
			<p class="vx-small">${g.companies.map((c) => `<a class="vx-co-link" data-company="${esc(c.id)}" href="${vertex_outreach.company_url(c.id)}">${esc(c.name)}</a>`).join(", ")}</p>
			<div class="vx-row-btns"><button type="button" class="vx-btn sm vo-merge" data-g="${i}">${__("Merge…")}</button></div></li>`;
		function more() {
			panel.$body.find(".vo-more").text(__("Working…"));
			call(H + "health_list", { kind: "duplicates", start }).then((r) => {
				panel.$body.find(".vo-more").remove();
				if (!start) panel.$body.html(`<p class="vx-small vx-muted">${__("{0} groups", [r.total])}</p><ul class="vx-side-list"></ul>`);
				const from = groups.length;
				groups.push(...r.groups);
				panel.$body.find("ul.vx-side-list").append(r.groups.map((g, k) => group_html(g, from + k)).join(""));
				start += r.groups.length;
				if (r.more) panel.$body.append(`<button type="button" class="vx-btn sm vo-more">${__("Show more")}</button>`);
			});
		}
		panel.$body.on("click", ".vo-more", more);
		panel.$body.on("click", ".vo-merge", function () {
			const i = Number(this.dataset.g);
			vertex_outreach.merge_companies(groups[i].companies, () => {
				panel.$body.find(`li[data-g="${i}"]`).addClass("vx-done").find(".vx-row-btns").html(`<small>${__("Merged")}</small>`);
				if (after) after();
			});
		});
		more();
	};

	// The Merge tool for a group: pick the company that stays and the ones that are the same company. The others
	// stay as aliases (their IDs and links keep working) and everything they had counts for it
	// (operations/company.link_records). A second counted SLA asks first.
	vertex_outreach.merge_companies = function (companies, done) {
		const d = new frappe.ui.Dialog({
			title: __("Merge companies"),
			fields: [
				{ fieldname: "keep", fieldtype: "Select", label: __("The company that stays"), reqd: 1, options: companies.map((c) => ({ value: c.id, label: `${c.name} (${c.id})` })), default: companies[0].id },
				{ fieldtype: "HTML", options: `<p class="vx-small">${__("Tick the ones that are the same company. Leave any that are different.")}</p>` },
				...companies.map((c) => ({ fieldname: `m_${c.id}`, fieldtype: "Check", label: `${c.name} (${c.id}${c.owner ? `, ${c.owner}` : ""})`, default: 1 })),
			],
			primary_action_label: __("Merge"),
			primary_action(v) {
				const others = companies.map((c) => c.id).filter((id) => id !== v.keep && v[`m_${id}`]);
				if (!others.length) return frappe.show_alert({ message: __("Tick at least one company to merge."), indicator: "orange" }, 5);
				const run = (confirm) => call("vertex_outreach.operations.company.link_records", { id: v.keep, others: JSON.stringify(others), confirm });
				ui()
					.busy(d.get_primary_btn(), () => run(0))
					.then((r) => {
						if (r && r.needs_confirm) {
							return new Promise((resolve) =>
								frappe.confirm(__("More than one counted SLA or portal win would be on this company. Merge anyway? The totals don't change; the extra win is listed for you to cancel if it is the same signing."), () => resolve(run(1)), () => resolve(null))
							);
						}
						return r;
					})
					.then((r) => {
						if (!r) return;
						d.hide();
						frappe.show_alert({ message: esc(r.message), indicator: "green" }, 5);
						done && done(r);
					});
			},
		});
		ui().dialog(d).show();
	};

	// Reports vs system (G4): per team and day, what the report said against the records; each company opens
	vertex_outreach.rvs_panel = function () {
		const panel = ui().side_panel(__("Reports vs system"), { sub: __("What each team reported in the last 7 days against what the system recorded.") });
		const co = (c) => (c.id ? `<a class="vx-co-link" data-company="${esc(c.id)}" href="${vertex_outreach.company_url(c.id)}">${esc(c.company)}</a>` : esc(c.company));
		call("vertex_outreach.operations.dashboard.get_reports_vs_system").then((r) => {
			if (!r.differences) return panel.$body.html(`<p>${__("Every report matches the system for the last {0} days.", [r.days])}</p>`);
			panel.$body.html(
				r.teams
					.map(
						(t) => `<h4>${esc(t.label)}</h4><ul class="vx-side-list">${t.rows
							.map(
								(x) => `<li><div><b>${esc(vertex_outreach.ui.uk_date(x.day))} · ${esc(x.label)}</b>: ${__("team said {0}, the system has {1}", [x.reported, x.recorded])}</div>
								${x.extra.length ? `<p class="vx-small">${__("Reported, not in the system")}: ${x.extra.map((c) => `${co(c)}${c.why ? ` <small>(${esc(c.why)})</small>` : ""}`).join(", ")}</p>` : ""}
								${x.missing.length ? `<p class="vx-small">${__("In the system, not in the report")}: ${x.missing.map(co).join(", ")}</p>` : ""}</li>`
							)
							.join("")}</ul>`
					)
					.join("")
			);
		});
	};

	// Preview re-check (central/recheck.py): what is no longer true, by kind and team, the first 50 with
	// their reasons; nothing changes until "Close these now" (System Manager, Operations Director)
	vertex_outreach.recheck_panel = function (after) {
		const R = "vertex_outreach.central.recheck.";
		const panel = ui().side_panel(__("Preview re-check"), { sub: __("Open items the records already answer. Nothing changes until you close them.") });
		const counts = (o) =>
			Object.entries(o || {})
				.map(([k, n]) => `<li><span>${esc(__(k))}</span> <b class="tn">${n}</b></li>`)
				.join("");
		function show(r) {
			if (!r.closing) return panel.$body.html(`<p>${__("Nothing to close: every open item still needs an answer.")}</p>`);
			panel.$body.html(`<p>${__("{0} of {1} open items are already answered by the records.", [r.closing, r.open])}</p>
				<div class="vx-cols"><div><h4>${__("By kind")}</h4><ul class="vx-side-list">${counts(r.by_kind)}</ul></div>
				<div><h4>${__("By team")}</h4><ul class="vx-side-list">${counts(r.by_team)}</ul></div></div>
				<h4>${__("First {0}", [r.items.length])}</h4>
				<ul class="vx-side-list">${r.items
					.map((i) => `<li><div><a class="vx-co-link" data-open-company="${esc(i.main || i.lead)}">${esc(i.company || i.lead)}</a> · ${esc(__(i.kind))} · <small>${esc(i.team || "")}</small></div><p class="vx-small">${esc(i.reason)}</p></li>`)
					.join("")}</ul>
				${r.can_close ? `<div class="vx-row-btns"><button type="button" class="vx-btn pri vo-close-now">${__("Close these now")}</button></div>` : `<p class="vx-small vx-muted">${__("The Operations Director or a System Manager can close them.")}</p>`}`);
		}
		const load = () => call(R + "preview_recheck").then(show);
		panel.$body.on("click", ".vo-close-now", function () {
			const btn = this;
			frappe.confirm(__("Close every item listed? Each is closed with its reason and written on the company's history."), () => {
				$(btn).text(__("Working…"));
				ui()
					.busy(btn, () => call(R + "close_now"))
					.then((r) => {
						frappe.show_alert({ message: esc(r.message), indicator: "green" }, 6);
						load();
						if (after) after();
					})
					.catch(() => load());
			});
		});
		load();
	};

	// The duplicate review: each claim beside the win it would replace, Approve or Reject in place.
	vertex_outreach.review_panel = function (after) {
		const panel = ui().side_panel(__("Claims to decide"), { sub: __("The same company and win claimed twice") });
		function load() {
			call(API + "pending_claims").then((d) => {
				if (!d) return;
				panel.$body.html(
					d.claims.length
						? `<ul class="vx-side-list">${d.claims
								.map(
									(c, i) => `<li class="vx-claim" data-i="${i}">
										<div><b>${vertex_outreach.company_link(c.company, c.partner)}</b> · ${esc(c.what)} <small>${esc(day_text(c.date))}</small></div>
										<p class="vx-small">${__("Claimed by {0} ({1})", [esc(c.claimed_by.name), esc(c.claimed_by.team)])}${
											c.counted_for ? ` · ${__("counted for {0} ({1}) on {2}", [esc(c.counted_for.name), esc(c.counted_for.team), esc(day_text(c.counted_on))])}` : ""
										}</p>
										${c.reason ? `<p class="vx-small vx-muted">“${esc(c.reason)}”</p>` : ""}
										<label class="vx-s-field"><span>${__("Why (optional)")}</span><input type="text" class="vx-claim-why"></label>
										<div class="vx-row-btns">
											<button type="button" class="vx-btn sm pri" data-decide="Approved">${__("Count it for {0}", [esc(c.claimed_by.name)])}</button>
											<button type="button" class="vx-btn sm" data-decide="Rejected">${__("Keep it as it is")}</button>
										</div>
									</li>`
								)
								.join("")}</ul>`
						: `<p class="vx-muted">${__("Nothing waiting. Every claim has been decided.")}</p>`
				);
				panel.$body.off("click").on("click", "[data-decide]", function () {
					const $li = $(this).closest(".vx-claim");
					const c = d.claims[Number($li.data("i"))];
					$li.find("button").prop("disabled", true);
					frappe
						.call({
							method: "vertex_outreach.vertex_outreach.doctype.partner_win.partner_win.review_claim",
							args: { name: c.id, decision: this.dataset.decide, reason: $li.find(".vx-claim-why").val() },
						})
						.then((r) => {
							if (!r || !r.message) return;
							frappe.show_alert({
								message: esc(this.dataset.decide === "Approved"
									? __("{0} now counts for {1}", [c.company, c.claimed_by.name])
									: __("{0} stays counted as it was", [c.company])),
								indicator: "green",
							});
							load();
							if (after) after();
						});
				});
			});
		}
		load();
		return panel;
	};

	// The rows of one report (or of one day) that need a look, in plain words.
	vertex_outreach.report_rows_panel = function (args, title) {
		const panel = ui().side_panel(title || __("Rows to check"));
		call(API + "report_rows", args).then((d) => {
			if (!d) return;
			panel.$body.html(
				d.rows.length
					? `<ul class="vx-side-list">${d.rows
							.map(
								(r) => `<li><div><b>${__("Row {0}", [r.row])}</b> ${vertex_outreach.company_link(r.company, r.partner)} <span class="vx-pill ${r.needs_fixing ? "miss" : "warn"}">${
									r.needs_fixing ? __("Needs fixing") : __("Worth a look")
								}</span></div><p class="vx-small">${esc(r.reason)}</p><small class="vx-muted">${esc(r.staff)} · ${esc(day_text(r.date))}</small></li>`
							)
							.join("")}</ul>`
					: `<p class="vx-muted">${__("Every row was read without problems.")}</p>`
			);
		});
		return panel;
	};

	// Staff without a team: pick a team and it is saved (two clicks).
	vertex_outreach.assign_panel = function (after) {
		const panel = ui().side_panel(__("Staff without a team"));
		function load() {
			call(API + "get_teams").then((d) => {
				if (!d) return;
				const options = `<option value="">${__("Pick a team")}</option>${d.teams.map((t) => `<option value="${esc(t.team)}">${esc(t.label)}</option>`).join("")}`;
				panel.$body.html(
					d.no_team.length
						? `<ul class="vx-side-list">${d.no_team
								.map(
									(p) => `<li><div><b>${esc(p.name)}</b></div>
										<label class="vx-s-field"><span class="sr-only">${__("Team for {0}", [esc(p.name)])}</span>
										<select data-user="${esc(p.user)}">${options}</select></label></li>`
								)
								.join("")}</ul>`
						: `<p class="vx-muted">${__("Everyone is in a team.")}</p>`
				);
				panel.$body.off("change").on("change", "select[data-user]", function () {
					if (!this.value) return;
					call(API + "assign_team", { user: this.dataset.user, team: this.value }).then((r) => {
						if (!r) return;
						frappe.show_alert({ message: esc(r.message), indicator: "green" });
						load();
						if (after) after();
					});
				});
			});
		}
		load();
		return panel;
	};

	// Upload a daily report in place: pick a file, see it read, then a plain summary.
	vertex_outreach.upload_report_panel = function (after) {
		const panel = ui().side_panel(__("Upload a report"));
		const template = "/api/method/vertex_outreach.operations.setup.download_template";
		panel.$body.html(`<p>${__("Pick the daily report file (.xlsx or .csv).")}</p>
			<input type="file" class="vx-up-file" accept=".xlsx,.csv" aria-label="${__("Report file")}">
			<div class="vx-s-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" hidden><i style="width:0%"></i></div>
			<p class="vx-up-text" role="status"></p><ul class="vx-s-fix"></ul>
			<p class="vx-small"><a href="${template}">${__("Download the template")}</a></p>`);
		const $text = panel.$body.find(".vx-up-text");
		const progress = (pct, text) => {
			panel.$body.find(".vx-s-progress").prop("hidden", false).attr("aria-valuenow", pct).find("i").css("width", `${pct}%`);
			if (text) $text.text(text);
		};
		function poll(name, tries = 0) {
			call("vertex_outreach.operations.quick.upload_result", { upload: name }).then((r) => {
				if (!r) return;
				if (!r.done) {
					progress(Math.min(95, 70 + tries * 3), r.text);
					return setTimeout(() => document.body.contains(panel.$body[0]) && poll(name, tries + 1), 1500);
				}
				progress(100, r.text);
				panel.$body.find(".vx-s-fix").html(r.fix.map((f) => `<li>${esc(__("Row {0}: {1}", [f.row, f.reason]))}</li>`).join(""));
				if (after) after();
			});
		}
		panel.$body.on("change", ".vx-up-file", function () {
			const file = this.files && this.files[0];
			if (!file) return;
			const form = new FormData();
			form.append("file", file, file.name);
			form.append("is_private", 1);
			form.append("folder", "Home");
			const xhr = new XMLHttpRequest();
			xhr.open("POST", "/api/method/upload_file");
			xhr.setRequestHeader("Accept", "application/json");
			xhr.setRequestHeader("X-Frappe-CSRF-Token", frappe.csrf_token);
			xhr.upload.onprogress = (e) => e.lengthComputable && progress(Math.round((60 * e.loaded) / e.total), __("Uploading…"));
			xhr.onerror = () => progress(0, __("The file could not be uploaded. Check your connection and try again."));
			xhr.onload = () => {
				let url = null;
				try {
					url = JSON.parse(xhr.responseText).message.file_url;
				} catch (e) {
					url = null;
				}
				if (xhr.status !== 200 || !url) return progress(0, __("The file could not be uploaded. Try again."));
				progress(65, __("Reading your file…"));
				call("vertex_outreach.operations.quick.upload_report", { file_url: url }).then((r) => r && poll(r.upload));
			};
			xhr.send(form);
		});
		return panel;
	};
})();
