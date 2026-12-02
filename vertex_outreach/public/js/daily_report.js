// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Send today's report (My Work): the team's day on one screen, sent in one go
// (vertex_outreach.operations.daily_report). Rows start with the meetings already booked for the
// date and what was recorded during the day; a pasted list adds more companies. One row per
// company: what happened, the meeting type (set from the company's history), SLA signed and
// Portal given. A live line at the top sums it up. On a phone the rows stack as cards.
// A team lead can change a sent report until 12:00 UK on the next working day, then asks
// Operations to correct it. Managers open any team's report for any day (opts.team, opts.date:
// Correct report on the Reports page) and give a reason when they send a correction.
// The day's tasks: per company "WhatsApp group created" and "Email and draft SLA sent", and once
// for the day "All partner WhatsApp chats answered?" (Yes, or No with how many are still open).
// Pasting: each line can hold a name, emails and phone numbers in any order (spreadsheet columns
// too); every line shows what was understood, "Add all not found" adds the missing companies in
// one go, and a line with several matches is a quick pick. The report is kept as a draft on the
// server every few seconds and on each change, and restored when it is opened again.
frappe.provide("vertex_outreach");

(function () {
	const API = "vertex_outreach.operations.daily_report.";
	const HELD = "Held";
	const NO_SHOW = "No-show";
	const RESCHEDULED = "Rescheduled";
	const TYPES = ["New", "Second", "Follow-up"];
	const PILL = { ready: "in", not_found: "miss", many: "warn", unreadable: "miss" };

	const call = (method, args = {}, opts = {}) => frappe.call({ method: API + method, args, ...opts }).then((r) => r && r.message);

	// "16 meetings: 9 new, 4 second, 3 follow-up · 2 no-shows · 1 rescheduled · 3 SLAs signed ·
	// 1 portal given" (the server words the confirmation the same way)
	function counts(rows) {
		const held = rows.filter((r) => r.outcome === HELD);
		return {
			held: held.length,
			new: held.filter((r) => r.type === "New").length,
			second: held.filter((r) => r.type === "Second").length,
			follow_up: held.filter((r) => r.type === "Follow-up").length,
			no_shows: rows.filter((r) => r.outcome === NO_SHOW).length,
			rescheduled: rows.filter((r) => r.outcome === RESCHEDULED).length,
			slas: rows.filter((r) => r.sla).length,
			portal: rows.filter((r) => r.portal).length,
		};
	}

	function summary_text(c) {
		const held = c.held === 1 ? __("1 meeting") : __("{0} meetings", [c.held]);
		const parts = [__("{0}: {1} new, {2} second, {3} follow-up", [held, c.new, c.second, c.follow_up])];
		if (c.no_shows) parts.push(c.no_shows === 1 ? __("1 no-show") : __("{0} no-shows", [c.no_shows]));
		if (c.rescheduled) parts.push(__("{0} rescheduled", [c.rescheduled]));
		parts.push(c.slas === 1 ? __("1 SLA signed") : __("{0} SLAs signed", [c.slas]));
		parts.push(__("{0} portal given", [c.portal]));
		return parts.join(" · ");
	}

	// Ticking Portal ticks SLA too, unless the company's SLA is already counted
	function tick(row, box, on) {
		row[box] = on;
		if (box === "portal" && on && !row.sla && !(row.sla_state && row.sla_state.state === "done") && !row.sla_locked) row.sla = true;
	}

	vertex_outreach.daily_report = function ($main, opts = {}) {
		const ui = vertex_outreach.ui;
		const esc = ui.esc;
		const state = { data: null, rows: [], lines: [], merged: 0, date: opts.date || null, whatsapp: { cleared: null, open: 0 } };
		const team = opts.team || "";
		const draft = { timer: null, every: null, dirty: false, sending: false };

		function title(d) {
			if (d.correction) return __("Correct report");
			return d.is_today ? __("Today's report") : __("{0}'s report", [esc(d.weekday)]);
		}

		// "Ask Operations to correct it": what's wrong goes to their Needs attention list
		function ask_operations() {
			const d = new frappe.ui.Dialog({
				title: __("Ask Operations to correct it"),
				fields: [{ fieldname: "details", fieldtype: "Small Text", label: __("What's wrong with the report?"), reqd: 1 }],
				primary_action_label: __("Send to Operations"),
				primary_action(v) {
					ui.busy(d.get_primary_btn(), () => call("request_correction", { date: state.date, details: v.details, team })).then((r) => {
						if (!r) return;
						d.hide();
						frappe.show_alert({ message: esc(r.message), indicator: "green" }, 5);
						load(state.date);
					});
				},
			});
			d.show();
		}

		// a manager's correction: the reason is kept with what changed
		function ask_reason() {
			return new Promise((resolve) => {
				const d = new frappe.ui.Dialog({
					title: __("Why are you correcting this report?"),
					fields: [{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }],
					primary_action_label: __("Send the correction"),
					primary_action(v) {
						resolve(v.reason); // before hide: onhide resolves null
						d.hide();
					},
				});
				d.onhide = () => resolve(null);
				d.show();
			});
		}

		function notes_html(d) {
			const out = [];
			if (!d.editable) {
				out.push(`<div class="vx-dr-note" role="note"><p>${__("This report can no longer be changed here.")}</p>${
					d.can_ask ? `<button type="button" class="vx-s-btn vx-dr-ask">${__("Ask Operations to correct it")}</button>` : ""
				}</div>`);
			} else if (d.deadline) {
				out.push(`<p class="vx-dr-note" role="note">${esc(d.deadline)}</p>`);
			}
			if (d.correction) {
				out.push(`<p class="vx-dr-note" role="note">${__("You're correcting {0}'s report. You'll be asked for a reason when you send it.", [esc(d.team_label)])}</p>`);
			}
			for (const a of d.asked || []) {
				out.push(`<p class="vx-dr-note vx-muted" role="note">${__("Asked Operations to correct it")}: ${esc(a.request)}</p>`);
			}
			return out.join("");
		}

		function load(date) {
			$main.html(`<div class="vx-dr">${ui.skeleton(6)}</div>`);
			call("get_report", { date: date || state.date || "", team }).then((d) => {
				if (!d) return;
				state.data = d;
				state.date = d.date;
				state.rows = d.rows;
				state.whatsapp = { ...(d.whatsapp || { cleared: null, open: 0 }) };
				state.lines = (d.draft && d.draft.lines) || [];
				state.removed = (d.draft && d.draft.removed) || [];
				state.merged = 0;
				draft.dirty = false;
				render();
			});
		}

		function render() {
			const d = state.data;
			const locked = !d.editable;
			$main.html(`<div class="vx-dr">
				<div class="vx-s-head">
					<button type="button" class="vx-s-btn ghost vx-dr-back">← ${__("Back")}</button>
					<h1>${title(d)}</h1>
				</div>
				<div class="vx-dr-meta">
					<span>${esc(d.team_label)}</span>
					<label class="vx-s-field vx-dr-date"><span>${__("Report date")}</span></label>
					${d.sent ? `<span class="vx-pill in">${d.sent.by ? __("Sent by {0} at {1}", [esc(d.sent.by), esc(d.sent.at)]) : __("Sent at {0}", [esc(d.sent.at)])}</span>` : `<span class="vx-pill miss">${__("Not sent yet")}</span>`}
					<span class="vx-muted vx-dr-draft" role="status" aria-live="polite">${d.draft ? esc(__("Draft restored, saved at {0} by {1}", [d.draft.saved_at, d.draft.by])) : ""}</span>
				</div>
				${notes_html(d)}
				<p class="vx-dr-summary" role="status" aria-live="polite"></p>
				${locked ? "" : `<section class="vx-dr-paste" aria-label="${__("Add companies")}">
					<label class="vx-s-field"><span>${__("Add companies: one per line, with their name, email or WhatsApp number in any order (columns copied from a spreadsheet work too)")}</span>
						<textarea class="vx-s-paste vx-dr-text" rows="3"></textarea></label>
					<button type="button" class="vx-s-btn vx-dr-add">${__("Add to report")}</button>
					<div class="vx-dr-lines"></div>
				</section>`}
				<div class="vx-dr-rows"></div>
				<section class="vx-dr-day" aria-label="${__("The day's tasks")}"></section>
				${locked ? "" : `<div class="vx-dr-foot"><button type="button" class="vx-s-btn pri vx-dr-send">${d.correction ? __("Send the correction") : d.sent ? __("Send the changes") : __("Send today's report")}</button></div>`}
			</div>`);
			const $date = $main.find(".vx-dr-date");
			if (d.can_pick_date) {
				ui.uk_date_input({ value: d.date, min: d.earliest, max: d.today, label: __("Report date"), on_change: (iso) => iso !== state.date && load(iso) }).$el.appendTo($date);
			} else {
				$date.append(`<b>${esc(ui.uk_date(d.date))}</b>`);
			}
			draw_rows();
			draw_lines();
			draw_day();
			if (d.editable && !draft.every) draft.every = setInterval(save_draft, 5000);
		}

		// Drafts: saved a moment after each change and every few seconds while something changed
		function changed() {
			if (!state.data || !state.data.editable) return;
			draft.dirty = true;
			clearTimeout(draft.timer);
			draft.timer = setTimeout(save_draft, 1500);
		}
		function stop_drafts() {
			clearInterval(draft.every);
			clearTimeout(draft.timer);
			draft.every = null;
		}
		function save_draft() {
			clearTimeout(draft.timer);
			if (!$main.find(".vx-dr-rows").length) return stop_drafts(); // left the report
			if (!draft.dirty || draft.sending || !state.data || !state.data.editable) return;
			draft.dirty = false;
			const w = state.whatsapp;
			return frappe
				.call({
					method: API + "save_draft",
					type: "POST",
					args: {
						rows: JSON.stringify(state.rows),
						lines: JSON.stringify(state.lines),
						removed: JSON.stringify(state.removed || []),
						whatsapp_cleared: w.cleared || "",
						whatsapp_open: w.open || 0,
						date: state.date,
						team,
					},
					error: () => stop_drafts(), // closed meanwhile: say it once, not every few seconds
				})
				.then((r) => r && r.message && $main.find(".vx-dr-draft").text(__("Draft saved at {0}", [r.message.saved_at])));
		}

		// "All partner WhatsApp chats answered?" Yes / No, and with No how many are still open
		function draw_day() {
			const w = state.whatsapp;
			const editable = state.data.editable;
			const $day = $main.find(".vx-dr-day").html(`<div class="vx-dr-q"><span class="vx-dr-q-label">${__("All partner WhatsApp chats answered?")}</span></div>
				${w.cleared === "No" ? `<label class="vx-s-field vx-dr-open"><span>${__("How many still open?")}</span>
					<input type="number" min="1" step="1" inputmode="numeric" class="vx-dr-open-n" value="${w.open || ""}" ${editable ? "" : "disabled"}></label>` : ""}`);
			const $seg = ui.segmented(
				[
					["Yes", __("Yes")],
					["No", __("No")],
				],
				w.cleared,
				(v) => {
					w.cleared = v;
					if (v === "Yes") w.open = 0;
					draw_day();
					changed();
					if (v === "No") $main.find(".vx-dr-open-n").trigger("focus");
				},
				__("All partner WhatsApp chats answered?")
			);
			if (!editable) $seg.find("button").prop("disabled", true);
			$day.find(".vx-dr-q").append($seg);
		}

		function draw_summary() {
			$main.find(".vx-dr-summary").text(summary_text(counts(state.rows)));
		}

		function box_html(r, i, box, label) {
			const st = r[`${box}_state`];
			const disabled = !state.data.editable || r[`${box}_locked`] || (st && st.state === "done" && !r[box]);
			const note = st ? st.text : "";
			const review = r[box] && st && st.state === "other" ? __("Goes to Operations to check") : "";
			return `<label class="vx-dr-box"><input type="checkbox" data-box="${box}" data-i="${i}" ${r[box] ? "checked" : ""} ${disabled ? "disabled" : ""}>
				<span>${esc(label)}</span>${note ? `<small class="${st.state === "other" ? "vx-warn" : "vx-muted"}">${esc(note)}</small>` : ""}${review ? `<small class="vx-warn">${esc(review)}</small>` : ""}</label>`;
		}

		// a day's task for the company (no Operations check, nothing locked)
		function task_html(r, i, box, label) {
			return `<label class="vx-dr-box"><input type="checkbox" data-task="${box}" data-i="${i}" ${r[box] ? "checked" : ""} ${state.data.editable ? "" : "disabled"}>
				<span>${esc(label)}</span></label>`;
		}

		function draw_rows() {
			draw_summary();
			const $rows = $main.find(".vx-dr-rows");
			if (!state.rows.length) {
				$rows.html(`<p class="vx-s-empty">${__("No meetings booked for this day yet. Add companies above, or send the report as it is if there were none.")}</p>`);
				return;
			}
			const editable = state.data.editable;
			$rows.html(`<table class="vx-dr-table">
				<thead><tr><th>${__("Company")}</th><th>${__("What happened")}</th><th>${__("Type")}</th><th>${__("SLA signed")}</th><th>${__("Portal given")}</th><th>${__("WhatsApp group created")}</th><th>${__("Email and draft SLA sent")}</th><th><span class="sr-only">${__("Remove")}</span></th></tr></thead>
				<tbody>${state.rows
					.map(
						(r, i) => `<tr class="vx-dr-row" data-i="${i}">
						<td class="vx-dr-co" data-label="${__("Company")}"><b>${esc(r.company)}</b>${r.contact ? `<small>${esc(r.contact)}</small>` : ""}</td>
						<td data-label="${__("What happened")}"><div class="vx-dr-outcome"></div>${r.outcome === RESCHEDULED ? `<label class="vx-s-field vx-dr-new-date"><span>${__("New date")}</span></label>` : ""}</td>
						<td data-label="${__("Type")}">${
							r.outcome === NO_SHOW
								? `<span class="vx-muted">—</span>`
								: `<select class="vx-select vx-dr-type" data-i="${i}" aria-label="${__("Meeting type for {0}", [esc(r.company)])}" ${editable ? "" : "disabled"}>${TYPES.map(
										(t) => `<option value="${t}" ${t === r.type ? "selected" : ""}>${esc(__(t))}</option>`
									).join("")}</select>${r.type !== r.auto_type ? `<small class="vx-muted">${__("Changed from {0}", [esc(__(r.auto_type))])}</small>` : ""}`
						}</td>
						<td data-label="${__("SLA signed")}">${box_html(r, i, "sla", __("SLA signed"))}</td>
						<td data-label="${__("Portal given")}">${box_html(r, i, "portal", __("Portal given"))}</td>
						<td data-label="${__("WhatsApp group created")}">${task_html(r, i, "wa_group", __("WhatsApp group created"))}</td>
						<td data-label="${__("Email and draft SLA sent")}">${task_html(r, i, "email_sla", __("Email and draft SLA sent"))}</td>
						<td class="r">${editable ? `<button type="button" class="vx-s-btn ghost vx-dr-remove" data-i="${i}" aria-label="${__("Remove {0}", [esc(r.company)])}">${__("Remove")}</button>` : ""}</td>
					</tr>`
					)
					.join("")}</tbody></table>`);
			$rows.find(".vx-dr-row").each(function () {
				const i = Number(this.dataset.i);
				const r = state.rows[i];
				const $seg = ui.segmented(
					[
						[HELD, __("Held")],
						[NO_SHOW, __("No-show")],
						[RESCHEDULED, __("Rescheduled")],
					],
					r.outcome,
					(v) => {
						r.outcome = v;
						if (v !== RESCHEDULED) r.new_date = null;
						draw_rows();
						changed();
					},
					__("What happened with {0}", [r.company])
				);
				if (!editable) $seg.find("button").prop("disabled", true);
				$(this).find(".vx-dr-outcome").append($seg);
				if (r.outcome === RESCHEDULED) {
					const min = frappe.datetime.add_days(state.data.date, 1);
					const input = ui.uk_date_input({ value: r.new_date, min, label: __("New date"), on_change: (iso) => { r.new_date = iso; changed(); } });
					if (!editable) input.$el.prop("disabled", true);
					input.$el.appendTo($(this).find(".vx-dr-new-date"));
				}
			});
		}

		function add_rows(rows) {
			const have = new Set(state.rows.map((r) => r.lead || r.key));
			let merged = 0;
			for (const row of rows) {
				if (have.has(row.lead || row.key)) {
					merged += 1;
					continue;
				}
				have.add(row.lead || row.key);
				state.rows.push(row);
			}
			return merged;
		}

		// what was understood on a pasted line: name · email · phone
		function understood_html(u) {
			if (!u) return "";
			const parts = [u.name, u.email, u.phone].filter(Boolean).map(esc);
			return parts.length ? `<small class="vx-muted">${__("Read as")}: ${parts.join(" · ")}</small>` : "";
		}

		// a number without a country code needs the partner's country first (never guessed)
		const can_add = (l) => l.status === "not_found" && l.add && (l.add.email || l.add.whatsapp) && !ui.needs_country(l.add);

		function draw_lines() {
			const $lines = $main.find(".vx-dr-lines");
			if (!$lines.length) return;
			const merged = state.merged
				? `<p class="vx-s-small" role="status">${state.merged === 1 ? __("1 duplicate line merged") : __("{0} duplicate lines merged", [state.merged])}</p>`
				: "";
			const addable = state.lines.filter(can_add).length;
			const country = state.lines.filter((l) => l.status === "not_found" && ui.needs_country(l.add)).length;
			const ask = state.lines.filter((l) => l.status === "not_found" && !can_add(l)).length - country;
			const add_all = addable
				? `<div class="vx-s-row"><button type="button" class="vx-s-btn pri vx-dr-add-all">${__("Add all not found ({0})", [addable])}</button>${
						ask ? `<small class="vx-muted">${ask === 1 ? __("1 line needs an email or WhatsApp number first") : __("{0} lines need an email or WhatsApp number first", [ask])}</small>` : ""
					}${
						country ? `<small class="vx-muted">${country === 1 ? __("1 line needs the partner's country first") : __("{0} lines need the partner's country first", [country])}</small>` : ""
					}</div>`
				: "";
			$lines.html(`${merged}${add_all}<ul class="vx-s-list">${state.lines
				.map((l, i) => {
					let extra = "";
					if (l.status === "not_found") {
						const a = l.add || {};
						extra = `<div class="vx-s-inline" data-line="${i}">
							<label class="vx-s-field"><span>${__("Company name")}</span><input data-k="company" value="${esc(a.company || "")}"></label>
							<label class="vx-s-field"><span>${__("Email")}</span><input type="email" data-k="email" value="${esc(a.email || "")}"></label>
							<label class="vx-s-field"><span>${__("WhatsApp")}</span><input type="tel" data-k="whatsapp" placeholder="+256…" value="${esc(a.whatsapp || "")}"></label>
							${a.needs_country ? ui.country_input(a.country) : ""}
							<button type="button" class="vx-s-btn vx-dr-inline-add" data-line="${i}">${__("Add")}</button>
							<small class="vx-warn vx-dr-inline-msg">${esc(l.message || (a.email || a.whatsapp ? "" : __("Add an email or WhatsApp number")))}</small>
						</div>`;
					} else if (l.status === "many") {
						extra = `<div class="vx-dr-picks" role="group" aria-label="${__("Which one?")}">${l.choices
							.map((c, j) => {
								const where = [c.domain, c.country].filter(Boolean).join(" · ");
								return `<button type="button" class="vx-s-btn vx-dr-pick" data-pick="${i}" data-choice="${j}">${esc(c.company)}${where ? ` <small>${esc(where)}</small>` : ""}</button>`;
							})
							.join("")}</div>`;
					}
					return `<li class="vx-s-prev"><span class="vx-s-what"><b>${esc(l.line)}</b>${understood_html(l.understood)}${extra}</span><span class="vx-pill ${PILL[l.status] || "off"}">${esc(l.text)}</span></li>`;
				})
				.join("")}</ul>`);
		}

		function matched(r) {
			if (!r) return;
			const ready = r.lines.filter((l) => l.status === "ready");
			state.merged += r.merged + add_rows(ready.map((l) => l.row));
			// a line not found starts with the details found on it, ready to add
			const open = r.lines.filter((l) => l.status !== "ready").map((l) => ({ ...l, add: l.add || (l.understood && { ...l.understood.add }) || {} }));
			state.lines = state.lines.concat(open);
			draw_rows();
			draw_lines();
			changed();
		}

		$main.off(".vxdr");
		$main.on("click.vxdr", ".vx-dr-back", () => {
			save_draft();
			stop_drafts();
			if (opts.on_back) opts.on_back();
		});
		$main.on("click.vxdr", ".vx-dr-add", () => {
			const text = $main.find(".vx-dr-text").val();
			if (!text.trim()) return;
			state.lines = [];
			state.merged = 0;
			call("match_lines", { text, date: state.date, team }, { freeze: true }).then((r) => {
				$main.find(".vx-dr-text").val("");
				matched(r);
			});
		});
		$main.on("click.vxdr", ".vx-dr-pick", function () {
			const i = Number(this.dataset.pick);
			const l = state.lines[i];
			const c = l.choices[Number(this.dataset.choice)];
			if (!c) return;
			ui.busy($main.find(`.vx-dr-pick[data-pick="${i}"]`), () =>
				call("match_lines", { lines: JSON.stringify([{ line: l.line, parsed: l.parsed, pick: { lead: c.lead, signed_partner: c.signed_partner } }]), date: state.date, team })
			).then((r) => {
				if (!r) return;
				state.lines.splice(i, 1);
				matched(r);
			});
		});
		$main.on("input.vxdr", ".vx-s-inline input", function () {
			const l = state.lines[Number($(this).closest(".vx-s-inline").data("line"))];
			l.add = l.add || {};
			l.add[this.dataset.k] = this.value.trim();
			l.message = "";
			changed();
		});
		$main.on("change.vxdr", ".vx-s-inline input", () => draw_lines());
		$main.on("click.vxdr", ".vx-dr-inline-add", function () {
			const i = Number(this.dataset.line);
			const l = state.lines[i];
			ui.busy(this, () => call("add_company", { ...(l.add || {}), date: state.date, team })).then((r) => {
				if (!r) return;
				if (!r.ok) {
					l.message = r.message;
					if (r.needs_country) l.add = { ...(l.add || {}), needs_country: true };
					return draw_lines();
				}
				state.lines.splice(i, 1);
				state.merged += add_rows([r.row]);
				draw_rows();
				draw_lines();
				changed();
			});
		});
		// Add all not found: every line with an email or phone, in one go; the rest stay, asking for one
		$main.on("click.vxdr", ".vx-dr-add-all", function () {
			const todo = state.lines.filter(can_add);
			ui.busy(this, () =>
				call("add_companies", { items: JSON.stringify(todo.map((l) => ({ line: l.line, ...l.add }))), date: state.date, team }, { freeze: true })
			).then((r) => {
				if (!r) return;
				const rows = [];
				r.results.forEach((res, k) => {
					if (res.ok) {
						rows.push(res.row);
						todo[k].done = true;
					} else {
						todo[k].message = res.message;
						if (res.needs_country) todo[k].add = { ...(todo[k].add || {}), needs_country: true };
					}
				});
				state.lines = state.lines.filter((l) => !l.done);
				state.merged += add_rows(rows);
				draw_rows();
				draw_lines();
				changed();
				frappe.show_alert({ message: r.added === 1 ? __("1 company added") : __("{0} companies added", [r.added]), indicator: "green" }, 4);
			});
		});
		$main.on("change.vxdr", ".vx-dr-type", function () {
			state.rows[Number(this.dataset.i)].type = this.value;
			draw_rows();
			changed();
		});
		$main.on("change.vxdr", "[data-task]", function () {
			state.rows[Number(this.dataset.i)][this.dataset.task] = this.checked;
			changed();
		});
		$main.on("input.vxdr change.vxdr", ".vx-dr-open-n", function () {
			state.whatsapp.open = Math.max(0, parseInt(this.value, 10) || 0);
			changed();
		});
		$main.on("change.vxdr", "[data-box]", function () {
			tick(state.rows[Number(this.dataset.i)], this.dataset.box, this.checked);
			draw_rows();
			changed();
		});
		$main.on("click.vxdr", ".vx-dr-remove", function () {
			const [row] = state.rows.splice(Number(this.dataset.i), 1);
			// a meeting taken out stays out when the draft is restored
			if (row && row.key) state.removed = [...(state.removed || []), row.key];
			draw_rows();
			changed();
		});
		$main.on("click.vxdr", ".vx-dr-send", function () {
			const missing = state.rows.find((r) => r.outcome === RESCHEDULED && !r.new_date);
			if (missing) return frappe.show_alert({ message: esc(__("{0}: pick the new date.", [missing.company])), indicator: "orange" }, 5);
			const w = state.whatsapp;
			if (!w.cleared && !state.data.correction) return frappe.show_alert({ message: __("Answer: were all partner WhatsApp chats answered?"), indicator: "orange" }, 5);
			if (w.cleared === "No" && !(w.open > 0)) return frappe.show_alert({ message: __("Say how many WhatsApp chats are still open."), indicator: "orange" }, 5);
			const button = this;
			const reason = state.data.correction ? ask_reason() : Promise.resolve("");
			reason.then((why) => {
				if (why === null) return null;
				draft.sending = true;
				return ui.busy(button, () =>
					call("send_report", { rows: JSON.stringify(state.rows), date: state.date, team, reason: why, whatsapp_cleared: w.cleared || "", whatsapp_open: w.open || 0 }, { freeze: true, freeze_message: __("Sending your report…") })
				);
			}).then((r) => {
				draft.sending = false;
				if (!r) return;
				stop_drafts(); // sent: the draft is gone
				done(r);
				if (opts.on_sent) opts.on_sent(r);
			});
		});
		$main.on("click.vxdr", ".vx-dr-again", () => load(state.date));
		$main.on("click.vxdr", ".vx-dr-ask", () => ask_operations());

		function done(r) {
			$main.html(`<div class="vx-dr vx-dr-done" role="status">
				<h1>${esc(r.message)}</h1>
				<p class="vx-dr-summary">${esc(r.summary)}</p>
				${r.notes.map((n) => `<p class="vx-s-small">${esc(n)}</p>`).join("")}
				${r.problems.length ? `<ul class="vx-s-fix">${r.problems.map((p) => `<li>${esc(p.company ? `${p.company}: ${p.reason}` : p.reason)}</li>`).join("")}</ul>` : ""}
				<div class="vx-s-row">
					<button type="button" class="vx-s-btn pri vx-dr-back">${esc(opts.back_label || __("Back to My Work"))}</button>
					<button type="button" class="vx-s-btn vx-dr-again">${__("Change the report")}</button>
				</div>
			</div>`);
		}

		load();
		return { reload: () => load(state.date) };
	};

	// for the Node tests
	vertex_outreach.daily_report.counts = counts;
	vertex_outreach.daily_report.summary_text = summary_text;
	vertex_outreach.daily_report.tick = tick;
})();
