// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Only a target for the Meetings workspace's "Log Meeting" shortcut (a shortcut can't open a
// dialog): shows the Meeting Log list with the Log Meeting dialog over it.
frappe.pages["log-meeting"].on_page_show = function () {
	setTimeout(() => {
		// replace, so Back doesn't come here again
		frappe.route_flags.replace_route = true;
		frappe.set_route("List", "Meeting Log").then(() => vertex_outreach.log_meeting());
	});
};
