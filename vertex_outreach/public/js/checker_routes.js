// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Send a checker who opens an /app route they can't use (an old link or browser history, e.g.
// /app/user?enabled=1) to Check Leads. Otherwise the desk looks the route up as a Page and shows
// "No permission for Page". frappe.boot.checker_routes is set only for checkers, by
// vertex_outreach.access.trim_checker_boot.
//
// A checker who also sends daily reports may open My Work and their own Report Imports, Meeting
// Logs and goals. For a record of those (frappe.boot.checker_own_records) the server is asked
// whether it is one they may open; someone else's sends them to Check Leads too.
//
// A Meeting Logger with no other outreach role, or a Daily Reporter or Team Lead
// (frappe.boot.outreach_home), lands on their own page instead of a workspace when opening /app.
const route = frappe.router.route;

frappe.router.route = function () {
	const boot = frappe.boot || {};
	const allowed = boot.checker_routes;
	const parts = this.get_sub_path().split("/");
	const first = parts[0];
	const to_home = () => {
		// replace, so Back doesn't return to the blocked route
		frappe.route_flags.replace_route = true;
		return frappe.set_route(boot.checker_home);
	};
	if (allowed && first && !allowed.includes(first)) {
		return to_home();
	}
	const name = parts[1] && decodeURIComponent(parts[1].split("?")[0]);
	if (allowed && name && name !== "new" && name !== "view" && !name.startsWith("new-")
		&& (boot.checker_own_records || []).includes(first)) {
		const doctype = (frappe.router.routes[first] || {}).doctype;
		if (doctype) {
			const args = arguments;
			return frappe
				.xcall("vertex_outreach.access.checker_can_open", { doctype, name })
				.then((ok) => (ok ? route.apply(this, args) : to_home()));
		}
	}
	// staff (team leads, daily reporters) use My Work: the Report Import list and form and the
	// managers' pages (dashboard, goals, reports, partner wins, teams) send them there
	if (boot.uploads_on_my_work && (first === "report-import" || (boot.my_work_only || []).includes(first))) {
		frappe.route_flags.replace_route = true;
		return frappe.set_route(boot.outreach_home);
	}
	if (!first && boot.outreach_home) {
		frappe.route_flags.replace_route = true;
		return frappe.set_route(boot.outreach_home);
	}
	return route.apply(this, arguments);
};
