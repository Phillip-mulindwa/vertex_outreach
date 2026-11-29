// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Partner wins: every SLA signed and portal access given, with filters (what, team, status,
// dates, company), and the duplicate review in a side panel (vertex_outreach.operations.manage).
// Open with ?review=1 to start on the review.

frappe.pages["vertex-wins"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Partner wins"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const state = { win_type: "", team: "", status: "", search: "", from_date: "", to_date: "", start: 0, rows: [], data: null };

	const $main = ui.shell(wrapper, page, "vertex-wins");
	const { $when, $ctrl } = ui.top($main, __("Partner wins"));
	const $review = ui.button(__("Claims to decide"), { click: () => vertex_outreach.review_panel(reload) }).appendTo($ctrl);

	const $filters = $(`<section class="vx-row"><div class="vx-panel vx-filters">
		<label class="vx-s-field"><span>${__("Company")}</span><input type="search" class="vx-f-search" placeholder="${__("Search by name")}"></label>
		<label class="vx-s-field"><span>${__("What")}</span><select class="vx-f-type"><option value="">${__("SLAs and portal")}</option>
			<option value="SLA signed">${__("SLA signed")}</option><option value="Portal access given">${__("Portal given")}</option></select></label>
		<label class="vx-s-field"><span>${__("Team")}</span><select class="vx-f-team"><option value="">${__("All teams")}</option></select></label>
		<label class="vx-s-field"><span>${__("Status")}</span><select class="vx-f-status"><option value="">${__("Any")}</option>
			<option value="counted">${__("Counted")}</option><option value="review">${__("Waiting for review")}</option><option value="not_counted">${__("Not counted")}</option></select></label>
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
			.map(
				(w) => `<tr>
					<td><div class="n">${esc(w.company)}</div><div class="s vx-muted">${esc(w.how)}</div></td>
					<td>${esc(w.what)}</td>
					<td class="tn">${esc(ui.uk_date(w.date))}</td>
					<td><div>${esc(w.by)}</div><div class="s vx-muted">${esc(w.team)}</div></td>
					<td>${w.review ? `<button type="button" class="vx-link vx-decide">${esc(w.status)}</button>` : `<span class="vx-pill ${w.status === __("Counted") ? "in" : "off"}">${esc(w.status)}</span>`}</td>
				</tr>`
			)
			.join("");
		$panel.html(
			state.rows.length
				? `<div class="vx-table-wrap"><table class="vx-table"><thead><tr><th>${__("Company")}</th><th>${__("What")}</th><th>${__("Date")}</th>
					<th>${__("Counted for")}</th><th>${__("Status")}</th></tr></thead><tbody>${rows}</tbody></table></div>
					${state.rows.length < d.total ? `<button type="button" class="vx-btn vx-more">${__("Show more")}</button>` : ""}`
				: `<div class="vx-empty">${__("No wins match.")}</div>`
		);
	}

	function load(append) {
		const { win_type, team, status, search, from_date, to_date, start } = state;
		frappe
			.call({
				method: "vertex_outreach.operations.manage.get_wins",
				args: { win_type, team, status, search, from_date: from_date && to_date ? from_date : "", to_date: from_date && to_date ? to_date : "", start },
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
	wrapper.vo_reload = () => state.data && reload();
	reload();
	if (frappe.utils.get_query_params().review) vertex_outreach.review_panel(reload);
};

frappe.pages["vertex-wins"].on_page_show = function (wrapper) {
	if (wrapper.vo_reload) wrapper.vo_reload();
};
