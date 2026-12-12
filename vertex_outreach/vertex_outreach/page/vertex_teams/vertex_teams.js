// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Teams: each team as a pair, its lead (the scraper) and its IT partner, both changed in place and
// equal in the system; an optional Team name shown everywhere instead of "<IT partner>'s team";
// members, goals and today's report, and the staff without a team (put in a team with one pick). "Figures" opens the team's side panel
// (vertex_outreach.operations.manage and .standings).

frappe.pages["vertex-teams"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Teams"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const API = "vertex_outreach.operations.manage.";
	const state = { data: null };

	const $main = ui.shell(wrapper, page, "vertex-teams");
	const { $when, $ctrl } = ui.top($main, __("Teams"));
	ui.button(__("Goals"), { click: () => frappe.set_route("vertex-goals") }).appendTo($ctrl);
	ui.button(__("Someone is leaving"), { click: () => leaving() }).appendTo($ctrl);
	const $body = $(`<div><section class="vx-row"><div class="vx-panel">${ui.skeleton(6)}</div></section></div>`).appendTo($main);

	const toast = (message) => frappe.show_alert({ message: esc(message), indicator: "green" });

	function team_card(t) {
		const options = [`<option value="">${__("No lead")}</option>`]
			.concat(t.members.map((m) => `<option value="${esc(m.user)}" ${m.user === t.lead ? "selected" : ""}>${esc(m.name)}</option>`))
			.join("");
		const people = state.data.people.some((p) => p.user === t.it_partner) || !t.it_partner
			? state.data.people
			: [{ user: t.it_partner, name: t.it_partner_name || t.it_partner }, ...state.data.people];
		const partners = [`<option value="">${__("No IT partner")}</option>`]
			.concat(people.filter((p) => p.user !== t.lead).map((p) => `<option value="${esc(p.user)}" ${p.user === t.it_partner ? "selected" : ""}>${esc(p.name)}</option>`))
			.join("");
		const report = t.report
			? `<span class="vx-pill ${t.report.in ? "in" : "miss"}">${t.report.in ? __("Report in") : __("Report missing")}</span>`
			: `<span class="vx-pill off">${__("Not expected")}</span>`;
		const goals = t.goals.length
			? t.goals
					.map(
						(g) => `<li><div><b>${esc(g.metric_label)}</b> <small>${esc(__(g.period))}${g.inherited_from ? " · " + __("every team") : ""}</small></div>
							${ui.goal_bar(g.actual, g.target_value, ui.status_bar_class(g.status))}</li>`
					)
					.join("")
			: `<li class="vx-muted">${__("No goals yet")}</li>`;
		return `<div class="vx-panel vx-team-card">
			<div class="vx-ph"><div><h3>${esc(t.label)}</h3><p>${t.lead_line ? `${esc(t.lead_line)} · ` : ""}${t.members.length === 1 ? __("1 person") : __("{0} people", [t.members.length])} · ${report}</p></div>
				<button type="button" class="vx-btn sm" data-figures="${esc(t.team)}">${__("Figures")}</button></div>
			<label class="vx-s-field"><span>${__("Lead")}</span><select data-lead="${esc(t.team)}">${options}</select></label>
			<label class="vx-s-field"><span>${__("IT partner")}</span><select data-partner="${esc(t.team)}">${partners}</select></label>
			<label class="vx-s-field"><span>${__("Team name (optional, shown instead of the IT partner's name)")}</span>
				<input type="text" maxlength="140" data-team-name="${esc(t.team)}" value="${esc(t.display_name)}" placeholder="${esc(t.label)}"></label>
			<p class="vx-small vx-muted">${esc(t.members.map((m) => m.name).join(", ") || __("No members yet"))}</p>
			<ul class="vx-side-list">${goals}</ul>
		</div>`;
	}

	// Someone is leaving (central/leaving.py): they can no longer log in, their upcoming meetings move to their
	// team, their history keeps their name; with vertex_inventory, its leaving checklist for them is offered.
	function leaving() {
		if (!state.data) return;
		const people = state.data.people.filter((p) => p.user !== frappe.session.user);
		const d = new frappe.ui.Dialog({
			title: __("Someone is leaving"),
			fields: [
				{ fieldname: "user", fieldtype: "Select", label: __("Who is leaving"), reqd: 1, options: [{ value: "", label: "" }, ...people.map((p) => ({ value: p.user, label: p.name }))] },
				{ fieldtype: "HTML", options: `<p class="vx-small">${__("They can no longer log in. Their upcoming meetings move to their team's lead; their wins and history keep their name.")}</p>` },
			],
			primary_action_label: __("Mark as left"),
			primary_action(v) {
				ui.busy(d.get_primary_btn(), () => frappe.xcall("vertex_outreach.central.leaving.mark_left", { user: v.user })).then((r) => {
					if (!r) return;
					d.hide();
					const devices = r.devices
						? `<p><a class="vx-link" href="${esc(r.devices)}">${__("Collect their devices and move company eSIMs off their personal phone")} →</a></p>`
						: "";
					frappe.msgprint({ title: __("Done"), message: `<p>${esc(r.message)}</p>${devices}`, indicator: "green" });
					load();
				});
			},
		});
		ui.dialog(d).show();
	}

	function render() {
		const d = state.data;
		$when.text(d.weekend_note || __("Reports for {0}", [ui.date_in_words(d.report_day)]));
		const team_options = `<option value="">${__("Pick a team")}</option>${d.teams.map((t) => `<option value="${esc(t.team)}">${esc(t.label)}</option>`).join("")}`;
		const no_team = d.no_team.length
			? `<section class="vx-row"><div class="vx-panel"><div class="vx-ph"><div><h3>${__("Staff without a team")}</h3><p>${__("Pick a team and it is saved")}</p></div></div>
				<ul class="vx-side-list">${d.no_team
					.map((p) => `<li><div><b>${esc(p.name)}</b></div><label class="vx-s-field"><span class="sr-only">${__("Team for {0}", [esc(p.name)])}</span><select data-assign="${esc(p.user)}">${team_options}</select></label></li>`)
					.join("")}</ul></div></section>`
			: "";
		$body.html(`<section class="vx-row vx-team-grid">${d.teams.map(team_card).join("") || `<div class="vx-empty">${__("No active teams.")}</div>`}</section>${no_team}`);
	}

	function load() {
		frappe.call({ method: API + "get_teams" }).then((r) => {
			if (!r || !r.message) return;
			state.data = r.message;
			vertex_outreach.live.keep(render);
		});
	}

	$body.on("change", "[data-lead]", function () {
		frappe.call({ method: API + "set_team_lead", args: { team: this.dataset.lead, user: this.value } }).then((r) => {
			if (r && r.message) toast(r.message.message);
			load();
		});
	});
	$body.on("change", "[data-partner]", function () {
		frappe.call({ method: API + "set_it_partner", args: { team: this.dataset.partner, user: this.value } }).then((r) => {
			if (r && r.message) toast(r.message.message);
			load();
		});
	});
	$body.on("change", "[data-team-name]", function () {
		frappe.call({ method: API + "set_team_name", args: { team: this.dataset.teamName, name: this.value } }).then((r) => {
			if (r && r.message) toast(r.message.message);
			load();
		});
	});
	$body.on("change", "[data-assign]", function () {
		if (!this.value) return;
		frappe.call({ method: API + "assign_team", args: { user: this.dataset.assign, team: this.value } }).then((r) => {
			if (r && r.message) toast(r.message.message);
			load();
		});
	});
	$body.on("click", "[data-figures]", function () {
		vertex_outreach.team_panel(this.dataset.figures, { period: "Week" });
	});
	wrapper.vo_reload = () => state.data && load();
	vertex_outreach.live.watch("vertex-teams", () => state.data && load());
	load();
};

frappe.pages["vertex-teams"].on_page_show = function (wrapper) {
	if (wrapper.vo_reload) wrapper.vo_reload();
};
