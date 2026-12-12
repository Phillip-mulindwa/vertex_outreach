// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Send today's report (My Work): the team's day on one screen, sent in one go
// (vertex_outreach.operations.daily_report). Two separate sections:
//  - Today's meetings: the meetings already booked for the date, and more from a pasted list. One
//    row per company: what happened (Held, No-show, Rescheduled), the meeting type (set from the
//    company's history) and the day's tasks ("WhatsApp group created", "Email and draft SLA
//    sent"). Only this section makes meetings and counts toward meetings held and no-shows.
//  - SLAs signed and portals given: its own pasted list; each row has only SLA signed and Portal
//    given. It records SLAs and portals, never a meeting, so a company met days or weeks ago can
//    be reported today. A company may be in both sections (met today and signed today).
// A live summary at the top shows the two parts separately. On a phone the rows stack as cards.
// A team lead can change a sent report until 12:00 UK on the next working day, then asks
// Operations to correct it. Managers open any team's report for any day (opts.team, opts.date:
// Correct report on the Reports page) and give a reason when they send a correction. A meeting
// row can be moved to SLAs signed and portals given (it was only an SLA) or removed: the meeting
// stops counting, and the screen asks why.
// Once for the day: "All partner WhatsApp chats answered?" (Yes, or No with how many are open).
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
	const MEETINGS = "meetings";
	const WINS = "wins";

	const call = (method, args = {}, opts = {}) => frappe.call({ method: API + method, args, ...opts }).then((r) => r && r.message);

	// meetings from Today's meetings only; SLAs and portals from SLAs signed and portals given
	function counts(rows, win_rows = []) {
		const held = rows.filter((r) => r.outcome === HELD);
		return {
			held: held.length,
			new: held.filter((r) => r.type === "New").length,
			second: held.filter((r) => r.type === "Second").length,
			follow_up: held.filter((r) => r.type === "Follow-up").length,
			no_shows: rows.filter((r) => r.outcome === NO_SHOW).length,
			rescheduled: rows.filter((r) => r.outcome === RESCHEDULED).length,
			slas: win_rows.filter((r) => r.sla).length,
			portal: win_rows.filter((r) => r.portal).length,
		};
	}

	// "Meetings today: 14 (10 new, 4 second, 0 follow-up) · 2 no-shows" (the server words the
	// confirmation the same way)
	function meetings_text(c, today = true) {
		const label = today ? __("Meetings today") : __("Meetings");
		const parts = [__("{0}: {1} ({2} new, {3} second, {4} follow-up)", [label, c.held, c.new, c.second, c.follow_up])];
		if (c.no_shows) parts.push(c.no_shows === 1 ? __("1 no-show") : __("{0} no-shows", [c.no_shows]));
		if (c.rescheduled) parts.push(__("{0} rescheduled", [c.rescheduled]));
		return parts.join(" · ");
	}

	// "SLAs signed: 3 · Portals given: 2"
	function wins_text(c) {
		return __("SLAs signed: {0} · Portals given: {1}", [c.slas, c.portal]);
	}

	// Today's meetings has one row per meeting: the rows whose company name is on another row too
	// (two people's meetings, or two records with the same name) show who had each meeting
	function shared_names(rows) {
		const seen = new Map();
		for (const r of rows) {
			const name = String(r.company || "").trim().toLowerCase();
			if (name) seen.set(name, (seen.get(name) || 0) + 1);
		}
		return new Set([...seen].filter(([, n]) => n > 1).map(([name]) => name));
	}

	// Ticking Portal ticks SLA too, unless the company's SLA is already counted
	function tick(row, box, on) {
		row[box] = on;
		if (box === "portal" && on && !row.sla && !(row.sla_state && row.sla_state.state === "done") && !row.sla_locked) row.sla = true;
	}

	// a row of SLAs signed and portals given needs at least one tick
	const unticked = (r) => !r.sla && !r.portal;

	// the report screen on show, told by the server when its team's report is sent elsewhere
	let active = null;
	if (frappe.realtime) frappe.realtime.on("vo_report_sent", (data) => active && active.sent_elsewhere(data));

	vertex_outreach.daily_report = function ($main, opts = {}) {
		const ui = vertex_outreach.ui;
		const esc = ui.esc;
		const blank = () => ({ rows: [], lines: [], merged: 0, removed: [] });
		// picked: the user chose the date; otherwise the server picks today each time (a screen left
		// open overnight never shows yesterday's rows)
		const state = { data: null, date: opts.date || null, picked: !!opts.date, whatsapp: { cleared: null, open: 0 }, taken_out: [], s: { [MEETINGS]: blank(), [WINS]: blank() } };
		const team = opts.team || "";
		const draft = { timer: null, every: null, dirty: false, sending: false };
		const sec = (el) => $(el).closest("[data-section]").data("section");

		// ‹ Yesterday · Today ›: working days only, never ahead of today nor before the earliest day allowed
		const working = (iso, step) => {
			let m = moment(iso);
			do m = m.add(step, "days");
			while (m.isoWeekday() > 5);
			return m.format("YYYY-MM-DD");
		};
		function switcher_html(d) {
			if (!d.can_pick_date) return "";
			const prev = working(d.date, -1);
			const next = working(d.date, 1);
			const can_prev = !d.earliest || prev >= d.earliest;
			const can_next = next <= d.default_date;
			return `<span class="vx-dr-switch" role="group" aria-label="${__("Report day")}">
				<button type="button" class="vx-s-btn ghost sm vx-dr-day-go" data-day="${prev}" ${can_prev ? "" : "disabled"} aria-label="${__("The working day before")}">‹ ${d.date === d.default_date ? __("Yesterday") : __("Earlier")}</button>
				${d.date === d.default_date ? "" : `<button type="button" class="vx-s-btn ghost sm vx-dr-day-go" data-day="${d.default_date}">${__("Today")}</button>`}
				<button type="button" class="vx-s-btn ghost sm vx-dr-day-go" data-day="${next}" ${can_next ? "" : "disabled"} aria-label="${__("The next working day")}">›</button>
			</span>`;
		}
		// half-typed rows are saved as the day's draft before another day opens; coming back restores them
		function go_day(iso) {
			if (!iso || iso === state.date) return;
			const saving = draft.dirty ? save_draft() : null;
			Promise.resolve(saving).then(() => {
				state.picked = iso !== (state.data && state.data.default_date);
				load(iso);
			});
		}
		const late_text = (s) => (s && s.late_on ? __("Sent late on {0}", [ui.uk_date(s.late_on)]) : "");

		function title(d) {
			if (d.correction) return __("Correct report");
			return d.is_today ? __("Today's report") : __("{0}'s report", [esc(d.weekday)]);
		}

		function section_title(d, section) {
			if (section === WINS) return d.is_today ? __("SLAs signed and portals given today") : __("SLAs signed and portals given on {0}", [esc(d.weekday)]);
			return d.is_today ? __("Today's meetings") : __("Meetings on {0}", [esc(d.weekday)]);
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

		// a manager's correction, or meetings taken out or moved: the reason is kept with what changed
		function ask_reason() {
			const moved = state.taken_out.filter((t) => t.moved).map((t) => t.company);
			const out = state.taken_out.filter((t) => !t.moved).map((t) => t.company);
			const lines = [];
			if (moved.length) lines.push(__("Moved to SLAs signed and portals given: {0}", [moved.map(esc).join(", ")]));
			if (out.length) lines.push(__("Meetings taken out: {0}", [out.map(esc).join(", ")]));
			return new Promise((resolve) => {
				const d = new frappe.ui.Dialog({
					title: state.data.correction ? __("Why are you correcting this report?") : __("Why are you taking these meetings out?"),
					fields: [
						...(lines.length ? [{ fieldname: "what", fieldtype: "HTML", options: `<p class="text-muted">${lines.join("<br>")}</p><p class="text-muted">${__("They won't count as meetings.")}</p>` }] : []),
						{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
					],
					primary_action_label: state.data.correction ? __("Send the correction") : __("Send the report"),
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

		// "Today's report sent at 17:40 by Grace Achieng"
		function sent_line(d, at, by) {
			const what = d.is_today ? __("Today's report") : __("{0}'s report", [d.weekday]);
			return by ? __("{0} sent at {1} by {2}", [what, at, by]) : __("{0} sent at {1}", [what, at]);
		}

		// what the report updated: each company (opening its panel) and what was recorded for it
		function sent_companies_html(d) {
			const link = (r) => (r.lead ? vertex_outreach.company_link(r.company, r.lead) : esc(r.company));
			const met = (d.rows || []).map((r) => `<li>${link(r)} <small>${esc([__(r.outcome), r.type && __(r.type)].filter(Boolean).join(" · "))}</small></li>`);
			const won = (d.win_rows || []).map((r) => `<li>${link(r)} <small>${esc([r.sla && __("SLA signed"), r.portal && __("Portal given")].filter(Boolean).join(" · ") || __("SLA or portal"))}</small></li>`);
			if (!met.length && !won.length) return "";
			return `<div class="vx-dr-sent-list">
				${met.length ? `<h2>${__("Meetings")}</h2><ul class="vx-side-list">${met.join("")}</ul>` : ""}
				${won.length ? `<h2>${__("SLAs and portals")}</h2><ul class="vx-side-list">${won.join("")}</ul>` : ""}
			</div>`;
		}

		// a finished day: no rows, no draft; what was sent, and a way to ask for a correction
		function sent_view(d, extra = {}) {
			stop_drafts();
			state.s = { [MEETINGS]: blank(), [WINS]: blank() };
			state.taken_out = [];
			const s = d.sent || {};
			const problems = extra.problems || [];
			$main.html(`<div class="vx-dr vx-dr-done" role="status">
				<div class="vx-s-head">
					<button type="button" class="vx-s-btn ghost vx-dr-back">← ${__("Back")}</button>
					<h1>${esc(sent_line(d, s.at, s.by))}</h1>
				</div>
				<p class="vx-muted">${esc(d.team_label || "")} ${switcher_html(d)}</p>
				${s.late_on ? `<p><span class="vx-pill warn">${esc(late_text(s))}</span></p>` : ""}
				<p class="vx-dr-summary">${esc(extra.summary || s.summary || "")}</p>
				<p class="vx-dr-summary">${esc(extra.wins_summary || s.wins_summary || "")}</p>
				${(extra.notes || []).map((n) => `<p class="vx-s-small">${esc(n)}</p>`).join("")}
				${problems.length ? `<ul class="vx-s-fix">${problems.map((p) => `<li>${esc(p.company ? `${p.company}: ${p.reason}` : p.reason)}</li>`).join("")}</ul>` : ""}
				${(d.asked || []).map((a) => `<p class="vx-dr-note vx-muted" role="note">${__("Asked Operations to correct it")}: ${esc(a.request)}</p>`).join("")}
				${sent_companies_html(d)}
				<div class="vx-s-row">
					<button type="button" class="vx-s-btn pri vx-dr-back">${esc(opts.back_label || __("Back to My Work"))}</button>
					${d.editable || problems.length ? `<button type="button" class="vx-s-btn vx-dr-again">${problems.length ? __("Fix the report") : __("Change the report")}</button>` : ""}
					<a href="#" class="vx-dr-ask">${__("Request a correction")}</a>
				</div>
			</div>`);
		}

		function load(date, opts_ = {}) {
			$main.html(`<div class="vx-dr">${ui.skeleton(6)}</div>`);
			if (date) state.date = date;
			call("get_report", { date: date || (state.picked ? state.date : "") || "", team }).then((d) => {
				if (!d) return;
				if (d.sent && d.sent.done && !opts_.change) {
					state.data = d;
					state.date = d.date;
					return sent_view(d);
				}
				const kept = d.draft || {};
				state.data = d;
				state.date = d.date;
				state.whatsapp = { ...(d.whatsapp || { cleared: null, open: 0 }) };
				state.taken_out = kept.taken_out || [];
				state.s[MEETINGS] = { rows: d.rows, lines: kept.lines || [], merged: 0, removed: kept.removed || [] };
				state.s[WINS] = { rows: d.win_rows || [], lines: kept.win_lines || [], merged: 0, removed: kept.removed_wins || [] };
				draft.dirty = false;
				render();
			});
		}

		function paste_html(section) {
			const label =
				section === WINS
					? __("Add companies that signed an SLA or were given portal access, met today or before: one per line, with their name, email or WhatsApp number in any order")
					: __("Add companies: one per line, with their name, email or WhatsApp number in any order (columns copied from a spreadsheet work too)");
			return `<div class="vx-dr-paste">
				<label class="vx-s-field"><span>${label}</span>
					<textarea class="vx-s-paste vx-dr-text" rows="3"></textarea></label>
				<button type="button" class="vx-s-btn vx-dr-add">${section === WINS ? __("Add to SLAs and portals") : __("Add to report")}</button>
				<div class="vx-dr-lines"></div>
			</div>`;
		}

		function section_html(d, section) {
			const help =
				section === WINS
					? __("Only SLAs and portals: nothing here counts as a meeting. A company met today and signed today goes in both.")
					: __("Only meetings held, no-shows and rescheduled meetings of this day.");
			return `<section class="vx-dr-section" data-section="${section}" aria-labelledby="vx-dr-h-${section}">
				<h2 id="vx-dr-h-${section}">${section_title(d, section)}</h2>
				<p class="vx-muted vx-dr-help">${help}</p>
				${d.editable ? paste_html(section) : ""}
				<div class="vx-dr-rows"></div>
			</section>`;
		}

		function render() {
			const d = state.data;
			const locked = !d.editable;
			$main.html(`<div class="vx-dr">
				<div class="vx-s-head">
					${d.date !== d.default_date && d.can_pick_date ? `<button type="button" class="vx-s-btn ghost vx-dr-day-go" data-day="${d.default_date}">← ${__("Back to today")}</button>` : `<button type="button" class="vx-s-btn ghost vx-dr-back">← ${__("Back")}</button>`}
					<h1>${title(d)}</h1>
				</div>
				<div class="vx-dr-meta">
					<span>${esc(d.team_label)}</span>
					<label class="vx-s-field vx-dr-date"><span>${__("Report date")}</span></label>
					${switcher_html(d)}
					${d.sent && d.sent.late_on ? `<span class="vx-pill warn">${esc(late_text(d.sent))}</span>` : ""}
					${d.sent ? `<span class="vx-pill in">${d.sent.by ? __("Sent by {0} at {1}", [esc(d.sent.by), esc(d.sent.at)]) : __("Sent at {0}", [esc(d.sent.at)])}</span>` : `<span class="vx-pill miss">${__("Not sent yet")}</span>`}
					<span class="vx-muted vx-dr-draft" role="status" aria-live="polite">${d.draft ? esc(__("Draft restored, saved at {0} by {1}", [d.draft.saved_at, d.draft.by])) : ""}</span>
				</div>
				${notes_html(d)}
				<div class="vx-dr-sums" role="status" aria-live="polite">
					<p class="vx-dr-summary vx-dr-sum-meetings"></p>
					<p class="vx-dr-summary vx-dr-sum-wins"></p>
				</div>
				${section_html(d, MEETINGS)}
				${section_html(d, WINS)}
				<section class="vx-dr-day" aria-label="${__("The day's tasks")}"></section>
				${locked ? "" : `<div class="vx-dr-foot"><button type="button" class="vx-s-btn pri vx-dr-send">${d.correction ? __("Send the correction") : d.sent ? __("Send the changes") : __("Send today's report")}</button></div>`}
			</div>`);
			const $date = $main.find(".vx-dr-date");
			if (d.can_pick_date) {
				ui.uk_date_input({
					value: d.date, min: d.earliest, max: d.today, label: __("Report date"),
					on_change: (iso) => go_day(iso),
				}).$el.appendTo($date);
			} else {
				$date.append(`<b>${esc(ui.uk_date(d.date))}</b>`);
			}
			draw_rows(MEETINGS);
			draw_rows(WINS);
			draw_lines(MEETINGS);
			draw_lines(WINS);
			draw_day();
			// a report already sent with no problems keeps no draft (changing it means sending again)
			if (d.editable && !(d.sent && d.sent.done) && !draft.every) draft.every = setInterval(save_draft, 5000);
		}

		// Drafts: saved a moment after each change and every few seconds while something changed
		function changed() {
			if (!state.data || !state.data.editable) return;
			if (state.data.sent && state.data.sent.done) return;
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
			const m = state.s[MEETINGS];
			const s = state.s[WINS];
			return frappe
				.call({
					method: API + "save_draft",
					type: "POST",
					args: {
						rows: JSON.stringify(m.rows),
						lines: JSON.stringify(m.lines),
						removed: JSON.stringify(m.removed || []),
						win_rows: JSON.stringify(s.rows),
						win_lines: JSON.stringify(s.lines),
						removed_wins: JSON.stringify(s.removed || []),
						taken_out: JSON.stringify(state.taken_out),
						whatsapp_cleared: w.cleared || "",
						whatsapp_open: w.open || 0,
						date: state.date,
						team,
					},
					error: () => stop_drafts(), // closed meanwhile: say it once, not every few seconds
				})
				.then((r) => {
					const m = r && r.message;
					if (!m) return;
					if (m.sent) return stop_drafts(); // sent from another laptop: vo_report_sent shows it
					$main.find(".vx-dr-draft").text(__("Draft saved at {0}", [m.saved_at]));
				});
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
			const c = counts(state.s[MEETINGS].rows, state.s[WINS].rows);
			$main.find(".vx-dr-sum-meetings").text(meetings_text(c, state.data.is_today));
			$main.find(".vx-dr-sum-wins").text(wins_text(c));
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

		function company_html(r, with_person) {
			const details = [r.contact, with_person && r.person ? __("Met by {0}", [r.person]) : ""].filter(Boolean).join(" · ");
			return `<td class="vx-dr-co" data-label="${__("Company")}"><b>${esc(r.company)}</b>${details ? `<small>${esc(details)}</small>` : ""}`;
		}

		function draw_rows(section) {
			draw_summary();
			if (section === WINS) return draw_win_rows();
			const rows = state.s[MEETINGS].rows;
			const $rows = $main.find(`[data-section="${MEETINGS}"] .vx-dr-rows`);
			if (!rows.length) {
				$rows.html(`<p class="vx-s-empty">${__("No meetings booked for this day yet. Add companies above, or send the report as it is if there were none.")}</p>`);
				return;
			}
			const editable = state.data.editable;
			const shared = shared_names(rows);
			$rows.html(`<table class="vx-dr-table">
				<thead><tr><th>${__("Company")}</th><th>${__("What happened")}</th><th>${__("Type")}</th><th>${__("WhatsApp group created")}</th><th>${__("Email and draft SLA sent")}</th><th><span class="sr-only">${__("Change")}</span></th></tr></thead>
				<tbody>${rows
					.map(
						(r, i) => `<tr class="vx-dr-row" data-i="${i}">
						${company_html(r, shared.has(String(r.company || "").trim().toLowerCase()))}</td>
						<td data-label="${__("What happened")}"><div class="vx-dr-outcome"></div>${r.outcome === RESCHEDULED ? `<label class="vx-s-field vx-dr-new-date"><span>${__("New date")}</span></label>` : ""}</td>
						<td data-label="${__("Type")}">${
							r.outcome === NO_SHOW
								? `<span class="vx-muted">—</span>`
								: `<select class="vx-select vx-dr-type" data-i="${i}" aria-label="${__("Meeting type for {0}", [esc(r.company)])}" ${editable ? "" : "disabled"}>${TYPES.map(
										(t) => `<option value="${t}" ${t === r.type ? "selected" : ""}>${esc(__(t))}</option>`
									).join("")}</select>${r.type !== r.auto_type ? `<small class="vx-muted">${__("Changed from {0}", [esc(__(r.auto_type))])}</small>` : ""}`
						}</td>
						<td data-label="${__("WhatsApp group created")}">${task_html(r, i, "wa_group", __("WhatsApp group created"))}</td>
						<td data-label="${__("Email and draft SLA sent")}">${task_html(r, i, "email_sla", __("Email and draft SLA sent"))}</td>
						<td class="r vx-dr-acts">${
							editable
								? `<button type="button" class="vx-s-btn ghost vx-dr-move" data-i="${i}" aria-label="${__("Move {0} to SLAs signed and portals given", [esc(r.company)])}">${__("Move to SLAs and portals")}</button>
									<button type="button" class="vx-s-btn ghost vx-dr-remove" data-i="${i}" aria-label="${__("Remove {0}", [esc(r.company)])}">${__("Remove")}</button>`
								: ""
						}</td>
					</tr>`
					)
					.join("")}</tbody></table>`);
			$rows.find(".vx-dr-row").each(function () {
				const i = Number(this.dataset.i);
				const r = rows[i];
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
						draw_rows(MEETINGS);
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

		function draw_win_rows() {
			const rows = state.s[WINS].rows;
			const $rows = $main.find(`[data-section="${WINS}"] .vx-dr-rows`);
			if (!rows.length) {
				$rows.html(`<p class="vx-s-empty">${__("No SLAs or portals for this day yet. Add the companies that signed an SLA or were given portal access, even if you met them before.")}</p>`);
				return;
			}
			const editable = state.data.editable;
			$rows.html(`<table class="vx-dr-table vx-dr-wins">
				<thead><tr><th>${__("Company")}</th><th>${__("SLA signed")}</th><th>${__("Portal given")}</th><th><span class="sr-only">${__("Remove")}</span></th></tr></thead>
				<tbody>${rows
					.map(
						(r, i) => `<tr class="vx-dr-row${unticked(r) ? " vx-dr-unticked" : ""}" data-i="${i}">
						${company_html(r)}${unticked(r) ? `<small class="vx-warn">${__("Tick SLA signed or Portal given, or remove this company")}</small>` : ""}</td>
						<td data-label="${__("SLA signed")}">${box_html(r, i, "sla", __("SLA signed"))}</td>
						<td data-label="${__("Portal given")}">${box_html(r, i, "portal", __("Portal given"))}</td>
						<td class="r">${editable ? `<button type="button" class="vx-s-btn ghost vx-dr-remove" data-i="${i}" aria-label="${__("Remove {0}", [esc(r.company)])}">${__("Remove")}</button>` : ""}</td>
					</tr>`
					)
					.join("")}</tbody></table>`);
		}

		// the same company once per section; a meeting taken out and added again comes back
		function add_rows(section, rows) {
			const s = state.s[section];
			const have = new Set(s.rows.map((r) => r.lead || r.key));
			let merged = 0;
			for (const row of rows) {
				if (have.has(row.lead || row.key)) {
					merged += 1;
					continue;
				}
				have.add(row.lead || row.key);
				if (section === MEETINGS && row.lead) {
					const back = state.taken_out.find((t) => t.lead === row.lead);
					if (back) {
						row.meeting = back.meeting;
						state.taken_out = state.taken_out.filter((t) => t !== back);
						if (back.key) {
							row.key = back.key;
							s.removed = s.removed.filter((k) => k !== back.key);
						}
					}
				}
				s.rows.push(row);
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

		function draw_lines(section) {
			const s = state.s[section];
			const $lines = $main.find(`[data-section="${section}"] .vx-dr-lines`);
			if (!$lines.length) return;
			const merged = s.merged ? `<p class="vx-s-small" role="status">${s.merged === 1 ? __("1 duplicate line merged") : __("{0} duplicate lines merged", [s.merged])}</p>` : "";
			const addable = s.lines.filter(can_add).length;
			const country = s.lines.filter((l) => l.status === "not_found" && ui.needs_country(l.add)).length;
			const ask = s.lines.filter((l) => l.status === "not_found" && !can_add(l)).length - country;
			const add_all = addable
				? `<div class="vx-s-row"><button type="button" class="vx-s-btn pri vx-dr-add-all">${__("Add all not found ({0})", [addable])}</button>${
						ask ? `<small class="vx-muted">${ask === 1 ? __("1 line needs an email or WhatsApp number first") : __("{0} lines need an email or WhatsApp number first", [ask])}</small>` : ""
					}${
						country ? `<small class="vx-muted">${country === 1 ? __("1 line needs the partner's country first") : __("{0} lines need the partner's country first", [country])}</small>` : ""
					}</div>`
				: "";
			$lines.html(`${merged}${add_all}<ul class="vx-s-list">${s.lines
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

		function redraw(section) {
			draw_rows(section);
			draw_lines(section);
			changed();
		}

		function matched(section, r) {
			if (!r) return;
			const s = state.s[section];
			const ready = r.lines.filter((l) => l.status === "ready");
			s.merged += r.merged + add_rows(section, ready.map((l) => l.row));
			// a line not found starts with the details found on it, ready to add
			const open = r.lines.filter((l) => l.status !== "ready").map((l) => ({ ...l, add: l.add || (l.understood && { ...l.understood.add }) || {} }));
			s.lines = s.lines.concat(open);
			redraw(section);
		}

		// a meeting row taken out (moved or removed): its meeting stops counting when the report is sent
		function take_out(r, moved) {
			if (!r.meeting) return;
			state.taken_out = state.taken_out.filter((t) => t.meeting !== r.meeting).concat([{ meeting: r.meeting, moved, company: r.company, lead: r.lead, key: r.key }]);
		}

		$main.off(".vxdr");
		$main.on("click.vxdr", ".vx-dr-day-go", function () {
			go_day(this.dataset.day);
		});
		$main.on("click.vxdr", ".vx-dr-back", () => {
			save_draft();
			stop_drafts();
			if (opts.on_back) opts.on_back();
		});
		$main.on("click.vxdr", ".vx-dr-add", function () {
			const section = sec(this);
			const $text = $(this).closest(".vx-dr-paste").find(".vx-dr-text");
			const text = $text.val();
			if (!text.trim()) return;
			state.s[section].lines = [];
			state.s[section].merged = 0;
			call("match_lines", { text, date: state.date, team, section }, { freeze: true }).then((r) => {
				$text.val("");
				matched(section, r);
			});
		});
		$main.on("click.vxdr", ".vx-dr-pick", function () {
			const section = sec(this);
			const s = state.s[section];
			const i = Number(this.dataset.pick);
			const l = s.lines[i];
			const c = l.choices[Number(this.dataset.choice)];
			if (!c) return;
			ui.busy($(this).closest(".vx-dr-picks").find(".vx-dr-pick"), () =>
				call("match_lines", { lines: JSON.stringify([{ line: l.line, parsed: l.parsed, pick: { lead: c.lead, signed_partner: c.signed_partner } }]), date: state.date, team, section })
			).then((r) => {
				if (!r) return;
				s.lines.splice(i, 1);
				matched(section, r);
			});
		});
		$main.on("input.vxdr", ".vx-s-inline input", function () {
			const l = state.s[sec(this)].lines[Number($(this).closest(".vx-s-inline").data("line"))];
			l.add = l.add || {};
			l.add[this.dataset.k] = this.value.trim();
			l.message = "";
			changed();
		});
		$main.on("change.vxdr", ".vx-s-inline input", function () {
			draw_lines(sec(this));
		});
		$main.on("click.vxdr", ".vx-dr-inline-add", function () {
			const section = sec(this);
			const s = state.s[section];
			const i = Number(this.dataset.line);
			const l = s.lines[i];
			ui.busy(this, () => call("add_company", { ...(l.add || {}), date: state.date, team, section })).then((r) => {
				if (!r) return;
				if (!r.ok) {
					l.message = r.message;
					if (r.needs_country) l.add = { ...(l.add || {}), needs_country: true };
					return draw_lines(section);
				}
				s.lines.splice(i, 1);
				s.merged += add_rows(section, [r.row]);
				redraw(section);
			});
		});
		// Add all not found: every line with an email or phone, in one go; the rest stay, asking for one
		$main.on("click.vxdr", ".vx-dr-add-all", function () {
			const section = sec(this);
			const s = state.s[section];
			const todo = s.lines.filter(can_add);
			ui.busy(this, () =>
				call("add_companies", { items: JSON.stringify(todo.map((l) => ({ line: l.line, ...l.add }))), date: state.date, team, section }, { freeze: true })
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
				s.lines = s.lines.filter((l) => !l.done);
				s.merged += add_rows(section, rows);
				redraw(section);
				frappe.show_alert({ message: r.added === 1 ? __("1 company added") : __("{0} companies added", [r.added]), indicator: "green" }, 4);
			});
		});
		$main.on("change.vxdr", ".vx-dr-type", function () {
			state.s[MEETINGS].rows[Number(this.dataset.i)].type = this.value;
			draw_rows(MEETINGS);
			changed();
		});
		$main.on("change.vxdr", "[data-task]", function () {
			state.s[MEETINGS].rows[Number(this.dataset.i)][this.dataset.task] = this.checked;
			changed();
		});
		$main.on("input.vxdr change.vxdr", ".vx-dr-open-n", function () {
			state.whatsapp.open = Math.max(0, parseInt(this.value, 10) || 0);
			changed();
		});
		$main.on("change.vxdr", "[data-box]", function () {
			tick(state.s[WINS].rows[Number(this.dataset.i)], this.dataset.box, this.checked);
			draw_rows(WINS);
			changed();
		});
		$main.on("click.vxdr", ".vx-dr-remove", function () {
			const section = sec(this);
			const s = state.s[section];
			const [row] = s.rows.splice(Number(this.dataset.i), 1);
			// a row taken out stays out when the draft is restored; its meeting stops counting
			if (row && row.key) s.removed = [...(s.removed || []), row.key];
			if (row && section === MEETINGS) take_out(row, false);
			draw_rows(section);
			changed();
		});
		// Only an SLA or portal: the company leaves Today's meetings (its meeting stops counting)
		// and is added to SLAs signed and portals given, to tick what happened
		$main.on("click.vxdr", ".vx-dr-move", function () {
			const m = state.s[MEETINGS];
			const i = Number(this.dataset.i);
			const row = m.rows[i];
			ui.busy(this, () => call("move_row", { row: JSON.stringify(row), date: state.date, team })).then((r) => {
				if (!r) return;
				m.rows = m.rows.filter((x) => x !== row);
				if (row.key) m.removed = [...(m.removed || []), row.key];
				take_out(row, true);
				add_rows(WINS, [r.row]);
				draw_rows(MEETINGS);
				draw_rows(WINS);
				changed();
				frappe.show_alert({ message: esc(__("{0} moved to SLAs signed and portals given. Tick what happened there.", [row.company])), indicator: "blue" }, 5);
			});
		});
		$main.on("click.vxdr", ".vx-dr-send", function () {
			const missing = state.s[MEETINGS].rows.find((r) => r.outcome === RESCHEDULED && !r.new_date);
			if (missing) return frappe.show_alert({ message: esc(__("{0}: pick the new date.", [missing.company])), indicator: "orange" }, 5);
			const empty = state.s[WINS].rows.find(unticked);
			if (empty) return frappe.show_alert({ message: esc(`${empty.company}: ${__("Tick SLA signed or Portal given, or remove this company")}`), indicator: "orange" }, 6);
			const w = state.whatsapp;
			if (!w.cleared && !state.data.correction) return frappe.show_alert({ message: __("Answer: were all partner WhatsApp chats answered?"), indicator: "orange" }, 5);
			if (w.cleared === "No" && !(w.open > 0)) return frappe.show_alert({ message: __("Say how many WhatsApp chats are still open."), indicator: "orange" }, 5);
			const button = this;
			// the same checks as sending, nothing written (G1): shown when a row needs a look
			ui.busy(button, () => check_first())
				.then((go) => (go ? (state.data.correction || state.taken_out.length ? ask_reason() : "") : null))
				.then((why) => {
					if (why === null) return null;
					draft.sending = true;
					return ui.busy(button, () =>
						call("send_report", {
							rows: JSON.stringify(state.s[MEETINGS].rows),
							win_rows: JSON.stringify(state.s[WINS].rows),
							taken_out: JSON.stringify(state.taken_out),
							date: state.date,
							team,
							reason: why,
							whatsapp_cleared: w.cleared || "",
							whatsapp_open: w.open || 0,
						}, { freeze: true, freeze_message: __("Sending your report…") })
					);
				})
				.then((r) => {
					draft.sending = false;
					if (!r) return;
					stop_drafts(); // sent: the draft is gone
					done(r);
					if (opts.on_sent) opts.on_sent(r);
				});
		});
		const PREVIEW_TITLES = {
			unmatched: __("Can't be sent as they are"),
			other_owner: __("Another team's or Operations' companies"),
			twice: __("Already in the system or already counted"),
			blocked: __("Would move a company back (it stays where it is)"),
			new: __("New companies (added when you send)"),
			forward: __("Moves forward"),
		};
		function drop_row(item) {
			for (const sec of [MEETINGS, WINS]) {
				const m = state.s[sec];
				const i = m.rows.findIndex((r) => (item.key && r.key === item.key) || (!item.key && r.company === item.company && (!item.lead || r.lead === item.lead)));
				if (i < 0 || (item.section && item.section !== sec)) continue;
				const [row] = m.rows.splice(i, 1);
				if (row.key) m.removed = [...(m.removed || []), row.key];
				draw_rows(sec);
				changed();
				return true;
			}
			return false;
		}
		function use_existing(item) {
			for (const sec of [MEETINGS, WINS]) {
				const row = state.s[sec].rows.find((r) => r.key === item.key || (!r.lead && r.company === item.company));
				if (!row) continue;
				Object.assign(row, { lead: item.use, new: null, signed_partner: null, company: item.use_name, key: null });
				draw_rows(sec);
				changed();
				return true;
			}
			return false;
		}
		// Resolves true to send, false to go back to the rows
		function check_first() {
			return call("preview_report", {
				rows: JSON.stringify(state.s[MEETINGS].rows),
				win_rows: JSON.stringify(state.s[WINS].rows),
				date: state.date,
				team,
			}).then((p) => {
				if (!p) return false;
				const show = Object.keys(p.counts).some((g) => g !== "forward" && p.counts[g]);
				if (!show) return true;
				return new Promise((resolve) => {
					let answered = false;
					const fix = (it, i, g) => {
						const b = (label, act) => `<button type="button" class="vx-btn sm" data-pv="${act}" data-g="${g}" data-i="${i}">${label}</button>`;
						return (
							{
								take: b(__("Take"), "take"),
								skip: b(__("Skip"), "skip"),
								use: b(__("Use {0}", [esc(it.use_name)]), "use"),
								create: "",
								ask: `<small>${__("Operations can move it")}</small>`,
							}[it.fix] || ""
						);
					};
					const html = Object.keys(PREVIEW_TITLES)
						.filter((g) => p.groups[g].length)
						.map(
							(g) => `<h4>${esc(PREVIEW_TITLES[g])} <span class="tn">${p.groups[g].length}</span></h4>
							<ul class="vx-side-list">${p.groups[g]
								.map((it, i) => `<li><div><b>${esc(it.company)}</b> <small>${esc(it.reason)}</small></div><div class="vx-row-btns">${fix(it, i, g)}</div></li>`)
								.join("")}</ul>`
						)
						.join("");
					const d = new frappe.ui.Dialog({
						title: __("Check before sending"),
						size: "large",
						fields: [{ fieldtype: "HTML", options: `<div class="vertex-ui"><p>${__("{0} rows. Fix what needs it, or send as it is: rows that can't be sent are left out and listed.", [p.rows])}</p>${html}</div>` }],
						primary_action_label: __("Send the report"),
						primary_action() {
							answered = true;
							d.hide();
							resolve(true);
						},
						secondary_action_label: __("Back to the rows"),
						secondary_action() {
							answered = true;
							d.hide();
							resolve(false);
						},
					});
					d.onhide = () => !answered && resolve(false);
					d.$body.on("click", "[data-pv]", function () {
						const it = p.groups[this.dataset.g][Number(this.dataset.i)];
						const $li = $(this).closest("li");
						const act = this.dataset.pv;
						if (act === "skip" && drop_row(it)) $li.addClass("vx-done").find(".vx-row-btns").html(`<small>${__("Skipped")}</small>`);
						if (act === "use" && use_existing(it)) $li.addClass("vx-done").find(".vx-row-btns").html(`<small>${__("Using {0}", [esc(it.use_name)])}</small>`);
						if (act === "take")
							vertex_outreach.take_company(it.lead, (out) => out && out.taken && $li.addClass("vx-done").find(".vx-row-btns").html(`<small>${__("Taken")}</small>`));
					});
					ui.dialog(d).show();
				});
			});
		}

		$main.on("click.vxdr", ".vx-dr-again", () => load(state.date, { change: true }));
		$main.on("click.vxdr", ".vx-dr-ask", (e) => {
			e.preventDefault();
			ask_operations();
		});

		// sent: the list empties at once (no refresh), with when, by whom and what was sent
		function done(r) {
			const d = state.data || {};
			d.sent = { ...(d.sent || {}), at: r.sent_at, by: r.sent_by, done: r.ok };
			d.is_today = r.is_today;
			sent_view(d, r);
		}

		// sent from another laptop of the team: this screen stops saving and shows it was sent
		active = {
			sent_elsewhere(data) {
				const d = state.data;
				if (!d || draft.sending || !data || !data.done) return;
				if (data.team !== d.team || data.date !== state.date) return;
				if (!$main.find(".vx-dr-rows").length) return; // not on the rows (already sent view or left)
				stop_drafts();
				frappe.show_alert({ message: esc(sent_line(d, data.at, data.by)), indicator: "green" }, 6);
				load(state.date);
			},
		};

		load();
		return { reload: () => load(state.picked ? state.date : null) };
	};

	// for the Node tests
	vertex_outreach.daily_report.counts = counts;
	vertex_outreach.daily_report.meetings_text = meetings_text;
	vertex_outreach.daily_report.wins_text = wins_text;
	vertex_outreach.daily_report.tick = tick;
	vertex_outreach.daily_report.unticked = unticked;
	vertex_outreach.daily_report.shared_names = shared_names;
})();
