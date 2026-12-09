// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

frappe.listview_settings["Outreach Contact"] = {
	// the company name opens the company panel for those who may open it (company_panel.js);
	// Ctrl/Cmd-click still opens the form. The name sits inside the row's form link, so it is
	// marked with data-open-company rather than being a link of its own.
	formatters: {
		organization(value, _df, doc) {
			const text = frappe.utils.escape_html(value || "");
			if (!(vertex_outreach.can_open_panel && vertex_outreach.can_open_panel())) return text;
			return `<span data-open-company="${frappe.utils.escape_html(doc.company_group || doc.name)}">${text}</span>`;
		},
	},
	add_fields: ["company_group"],
	get_indicator(doc) {
		const colours = {
			Claimed: "yellow",
			Contacted: "orange",
			Replied: "green",
			"In Discussion": "cyan",
			"Signed Partner": "blue",
			"Not Interested": "gray",
			Bounced: "red",
			Unsubscribed: "red",
		};
		return [__(doc.status), colours[doc.status] || "gray", `status,=,${doc.status}`];
	},
	onload(listview) {
		if (vertex_outreach.can_check_leads()) {
			listview.page.add_inner_button(__("Check Leads"), () =>
				vertex_outreach.show_check_leads_dialog()
			);
		}
		listview.page.add_actions_menu_item(
			__("Mark as Contacted"),
			() => {
				const names = listview.get_checked_items(true);
				if (names.length) {
					vertex_outreach.mark_contacted(names).then(() => listview.refresh());
				}
			},
			false
		);
	},
};

// The list's Dashboard view fails for everyone but System Managers: Frappe's own Dashboard Chart
// permission query breaks for those roles (`report_name IN ()`). It holds no charts for this list,
// so it sends them back to the list instead of showing an error.
(function () {
	const away = () => {
		const r = frappe.get_route() || [];
		if (r[0] === "List" && r[1] === "Outreach Contact" && r[2] === "Dashboard" && !frappe.user.has_role("System Manager")) {
			frappe.set_route("List", "Outreach Contact", "List");
		}
	};
	frappe.router.on("change", away);
	away();
})();
