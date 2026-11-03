// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The grid itself is vertex_outreach.meeting_sheet, in public/js/meeting_sheet.js.
frappe.pages["meeting-sheet"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Meeting Sheet"),
		single_column: true,
	});
	const sheet = new vertex_outreach.meeting_sheet.MeetingSheet(page);
	// save what was typed before leaving the page
	$(wrapper).on("hide", () => sheet.flush());
};
