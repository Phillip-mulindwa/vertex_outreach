// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Page errors (J2): unhandled errors and failed server calls on any desk page are sent, a few at a time, to
// central/system_health.report_client_errors, so the bugs the teams hit show on System health without
// anyone having to tell us. Nothing changes on the page. A refusal or a message for the user (403, 417)
// is not a bug and is not sent; neither are the reporter's own failures.
(function () {
	const URL = "/api/method/vertex_outreach.central.system_health.report_client_errors";
	const queue = [];
	const seen = new Set();
	let timer = null;
	let sent = 0;

	function add(e) {
		if (!frappe.session || !frappe.session.user || frappe.session.user === "Guest") return;
		const key = `${e.kind}|${e.message}|${e.source || ""}`;
		if (seen.has(key) || sent >= 30) return; // once per page load, at most 30 per page load
		seen.add(key);
		queue.push({ ...e, route: (frappe.get_route_str && frappe.get_route_str()) || location.pathname, agent: navigator.userAgent });
		if (!timer) timer = setTimeout(flush, 5000);
	}

	function flush() {
		timer = null;
		if (!queue.length) return;
		const errors = queue.splice(0, 10);
		sent += errors.length;
		$.ajax({
			url: URL,
			type: "POST",
			global: false, // never reported by our own ajaxError handler
			headers: { "X-Frappe-CSRF-Token": frappe.csrf_token },
			data: { errors: JSON.stringify(errors) },
		});
		if (queue.length) timer = setTimeout(flush, 5000);
	}

	window.addEventListener("error", (ev) => {
		if (!ev.message) return; // a broken image or script tag: no message to act on
		add({ kind: "error", message: String(ev.message), source: `${ev.filename || ""}:${ev.lineno || ""}:${ev.colno || ""}`, stack: ev.error && ev.error.stack });
	});
	window.addEventListener("unhandledrejection", (ev) => {
		const r = ev.reason;
		if (!r || !(r instanceof Error)) return; // a rejected frappe.call carries the response, already reported below
		add({ kind: "promise", message: String(r.message || r), stack: r.stack });
	});
	$(document).ajaxError((_ev, xhr, settings) => {
		const status = xhr && xhr.status;
		if (!(status >= 500 || status === 404)) return; // 0: offline or cancelled; 4xx: refusals and messages
		const url = String((settings && settings.url) || "");
		if (url.includes("report_client_errors")) return;
		add({ kind: "call", message: __("{0} failed ({1})", [url.split("?")[0].replace("/api/method/", ""), status]), status, source: url.slice(0, 300) });
	});
	window.addEventListener("pagehide", flush);
})();
