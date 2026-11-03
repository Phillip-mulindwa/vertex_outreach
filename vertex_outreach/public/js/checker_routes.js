// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Send a checker who opens an /app route they can't use (an old link or browser history, e.g.
// /app/user?enabled=1) to Check Leads. Otherwise the desk looks the route up as a Page and shows
// "No permission for Page". frappe.boot.checker_routes is set only for checkers, by
// vertex_outreach.access.trim_checker_boot.
//
// A Meeting Logger with no other outreach role (frappe.boot.outreach_home) lands on the Meeting
// Log list instead of a workspace when opening /app.
const route = frappe.router.route;

frappe.router.route = function () {
	const allowed = frappe.boot && frappe.boot.checker_routes;
	const first = this.get_sub_path().split("/")[0];
	if (allowed && first && !allowed.includes(first)) {
		// replace, so Back doesn't return to the blocked route
		frappe.route_flags.replace_route = true;
		return frappe.set_route(frappe.boot.checker_home);
	}
	if (!first && frappe.boot && frappe.boot.outreach_home) {
		frappe.route_flags.replace_route = true;
		return frappe.set_route(frappe.boot.outreach_home);
	}
	return route.apply(this, arguments);
};
