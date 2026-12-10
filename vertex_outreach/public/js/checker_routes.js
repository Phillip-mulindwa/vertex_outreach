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
// Everyone with a page of their own (frappe.boot.vertex_home, from access.get_vertex_home) lands on
// it instead of the bare desk, Frappe's welcome page or the Outreach workspace
// (frappe.boot.vertex_home_from). The route is replaced before anything is drawn, so the empty page
// never shows, and Back doesn't return to it. Any other page or form, opened or refreshed, stays.
// The logo in the navbar and in the Vertex rail goes to the same page.
const route = frappe.router.route;

// the route to replace with the person's own page: one of vertex_home_from, never a deeper route
function landing_route(boot, parts) {
	if (!boot.vertex_home || parts.length > 1) return false;
	const first = decodeURIComponent(parts[0] || "");
	return first !== boot.vertex_home && (boot.vertex_home_from || [""]).includes(first);
}

function home_href(boot) {
	return boot.vertex_home ? `/app/${boot.vertex_home}` : "/app";
}

// the navbar logo ("Home")
$(document).on("toolbar_setup", () => {
	$(".navbar-home").attr("href", home_href(frappe.boot || {}));
});

frappe.router.route = function () {
	const boot = frappe.boot || {};
	const allowed = boot.checker_routes;
	const parts = this.get_sub_path().split("/").filter((p, i) => i === 0 || p);
	const first = parts[0];
	if (landing_route(boot, parts)) {
		frappe.route_flags.replace_route = true;
		return frappe.set_route(boot.vertex_home);
	}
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
	return route.apply(this, arguments);
};
