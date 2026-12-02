// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Partner wins: every SLA signed and portal access given, with filters (what, team, status,
// dates, company), and the duplicate review in a side panel (vertex_outreach.operations.manage).
// Open with ?review=1 to start on the review. Operations can "Cancel this win" on any counted
// win, with a reason: it stops counting and stays listed as Cancelled with who, when and why.
// Cancelling an SLA whose portal win came after it offers to cancel the portal win too.

frappe.pages["vertex-wins"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Partner wins"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const state = { win_type: "", team: "", status: "", search: "", from_date: "", to_date: "", start: 0, rows: [], data: null, win: "" };
	const WINS = "vertex_outreach.operations.wins.";

	const $main = ui.shell(wrapper, page, "vertex-wins");
	const { $when, $ctrl } = ui.top($main, __("Partner wins"));
	const $review = ui.button(__("Claims to decide"), { click: () => vertex_outreach.review_panel(reload) }).appendTo($ctrl);

	const $filters = $(`<section class="vx-row"><div class="vx-panel vx-filters">
		<label class="vx-s-field"><span>${__("Company")}</span><input type="search" class="vx-f-search" placeholder="${__("Search by name")}"></label>
		<label class="vx-s-field"><span>${__("What")}</span><select class="vx-f-type"><option value="">${__("SLAs and portal")}</option>
			<option value="SLA signed">${__("SLA signed")}</option><option value="Portal access given">${__("Portal given")}</option></select></label>
		<label class="vx-s-field"><span>${__("Team")}</span><select class="vx-f-team"><option value="">${__("All teams")}</option></select></label>
		<label class="vx-s-field"><span>${__("Status")}</span><select class="vx-f-status"><option value="">${__("Any")}</option>
			<option value="counted">${__("Counted")}</option><option value="review">${__("Waiting for review")}</option><option value="not_counted">${__("Not counted")}</option><option value="cancelled">${__("Cancelled")}</option></select></label>
		<label class="vx-s-field vx-f-from-slot"><span>${__("From")}</span></label>
		<label class="vx-s-field vx-f-to-slot"><span>${__("To")}</span></label>
	</div></section>`).appendTo($main);
	const $panel = $(`<section class="vx-row"><div class="vx-panel">${ui.skeleton(8)}</div></section>`).appendTo($main).find(".vx-panel");
	// dd/mm/yyyy, whatever the browser's locale
	for (const [slot, key, label] of [["vx-f-from-slot", "from_date", __("From")], ["vx-f-to-slot", "to_date", __("To")]]) {
		ui.uk_date_input({
			label,
			on_change: (iso) => {
				state[key] = iso;
				reload();
			},
		}).$el.appendTo($filters.find(`.${slot}`));
	}

	let timer = null;
	$filters.on("input change", "input, select", function () {
		const map = { "vx-f-search": "search", "vx-f-type": "win_type", "vx-f-team": "team", "vx-f-status": "status" };
		const key = Object.keys(map).find((c) => this.classList.contains(c));
		if (!key) return; // the date boxes report through on_change
		state[map[key]] = this.value.trim();
		state.win = ""; // any filter shows the whole list again
		clearTimeout(timer);
		timer = setTimeout(reload, key === "vx-f-search" ? 300 : 0);
	});

	function render() {
		const d = state.data;
		const $team = $filters.find(".vx-f-team");
		if ($team.children().length === 1) for (const t of d.teams) $team.append(`<option value="${esc(t.value)}">${esc(t.label)}</option>`);
		$when.text(d.total === 1 ? __("1 win") : __("{0} wins", [d.total]));
		$review.html(`${esc(__("Claims to decide"))}${d.pending ? ` <span class="vx-pill warn">${d.pending}</span>` : ""}`);
		const rows = state.rows
			.map((w, i) => {
				const status = w.review
					? `<button type="button" class="vx-link vx-decide">${esc(w.status)}</button>`
					: `<span class="vx-pill ${w.counted ? "in" : "off"}">${esc(w.status)}</span>`;
				const cancelled = w.cancelled
					? `<div class="s vx-muted">${esc(__("By {0} on {1} at {2}", [w.cancelled.by, ui.uk_date(w.cancelled.on.slice(0, 10)), w.cancelled.at]))}</div>
						<div class="s">${esc(__("Why: {0}", [w.cancelled.reason]))}</div>`
					: "";
				const cancel = d.can_cancel && w.counted ? `<button type="button" class="vx-btn sm ghost vx-cancel-win" data-i="${i}">${__("Cancel this win")}</button>` : "";
				return `<tr>
					<td><div class="n">${esc(w.company)}</div><div class="s vx-muted">${esc(w.how)}</div></td>
					<td>${esc(w.what)}</td>
					<td class="tn">${esc(ui.uk_date(w.date))}</td>
					<td><div>${esc(w.by)}</div><div class="s vx-muted">${esc(w.team)}</div></td>
					<td>${status}${cancelled}</td>
					<td class="r">${cancel}</td>
				</tr>`;
			})
			.join("");
		$panel.html(
			state.rows.length
				? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("Company")}</th><th>${__("What")}</th><th>${__("Date")}</th>
					<th>${__("Counted for")}</th><th>${__("Status")}</th><th><span class="sr-only">${__("Actions")}</span></th></tr></thead><tbody>${rows}</tbody></table></div>
					${state.rows.length < d.total ? `<button type="button" class="vx-btn vx-more">${__("Show more")}</button>` : ""}`
				: `<div class="vx-empty">${__("No wins match.")}</div>`
		);
	}

	function load(append) {
		const { win_type, team, status, search, from_date, to_date, start, win } = state;
		frappe
			.call({
				method: "vertex_outreach.operations.manage.get_wins",
				args: { win_type, team, status, search, from_date: from_date && to_date ? from_date : "", to_date: from_date && to_date ? to_date : "", start, win },
			})
			.then((r) => {
				if (!r || !r.message) return;
				state.data = r.message;
				state.rows = append ? state.rows.concat(r.message.wins) : r.message.wins;
				render();
			});
	}
	function reload() {
		state.start = 0;
		load(false);
	}

	$panel.on("click", ".vx-more", () => {
		state.start = state.rows.length;
		load(true);
	});
	$panel.on("click", ".vx-decide", () => vertex_outreach.review_panel(reload));
	$panel.on("click", ".vx-cancel-win", function () {
		const w = state.rows[Number(this.dataset.i)];
		frappe.call({ method: WINS + "cancel_info", args: { name: w.id } }).then((r) => r && r.message && cancel_dialog(r.message));
	});

	// "Cancel this win": a reason is required; an SLA with a portal win after it warns and offers
	// to cancel the portal win too (ticked: portal access comes only after a counted SLA)
	function cancel_dialog(info) {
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
					frappe.call({ method: WINS + "cancel_win", args: { name: info.name, reason: v.reason, also_portal: v.also_portal ? 1 : 0 } }).then((r) => r && r.message)
				).then((r) => {
					if (!r) return;
					d.hide();
					frappe.show_alert({ message: esc(r.message), indicator: "green" }, 5);
					reload();
				});
			},
		});
		d.show();
	}
	// from a request about one win (Needs attention): just that win
	function take_route_win() {
		if (frappe.route_options && frappe.route_options.win) {
			state.win = frappe.route_options.win;
			frappe.route_options = null;
		}
	}
	wrapper.vo_reload = () => {
		take_route_win();
		if (state.data) reload();
	};
	take_route_win();
	reload();
	if (frappe.utils.get_query_params().review) vertex_outreach.review_panel(reload);
};

frappe.pages["vertex-wins"].on_page_show = function (wrapper) {
	if (wrapper.vo_reload) wrapper.vo_reload();
};
