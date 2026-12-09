// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Numbers that update by themselves. After any change is committed, the server sends one
// "vo_numbers_changed" event (central/changes.py) carrying only the teams and what changed. Pages
// register here with vertex_outreach.live.watch(route, reload); when the event arrives (debounced)
// the page on screen reloads its data, which the server serves from a 30-second cache cleared by
// that same change. Numbers that changed get a short highlight and count to their new value.
// Without events (a lost connection), pages refresh every 60 seconds while the tab is visible.
frappe.provide("vertex_outreach.live");

(function (live) {
	const DEBOUNCE_MS = 800;
	const FALLBACK_MS = 60 * 1000;
	const watchers = {}; // route -> {reload, last}
	let timer = null;
	let pending = { teams: new Set(), what: new Set() };
	const reduced = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

	const current = () => (frappe.get_route() || [])[0];
	const visible = () => document.visibilityState === "visible";

	// route: the page's route name ("ops-dashboard"); reload(change) re-fetches and re-renders
	live.watch = function (route, reload) {
		watchers[route] = { reload, last: Date.now() };
	};

	function run(change) {
		const route = current();
		const w = watchers[route];
		if (w && visible()) {
			w.last = Date.now();
			w.reload(change);
		}
		// the company panel, wherever it is open
		if (vertex_outreach.reload_company_panel && $(".vx-cp-side").length) vertex_outreach.reload_company_panel();
	}

	function flush() {
		timer = null;
		const change = { teams: [...pending.teams], what: [...pending.what] };
		pending = { teams: new Set(), what: new Set() };
		run(change);
	}

	frappe.realtime.on("vo_numbers_changed", (data) => {
		(data.teams || []).forEach((t) => pending.teams.add(t));
		(data.what || []).forEach((w) => pending.what.add(w));
		clearTimeout(timer);
		timer = setTimeout(flush, DEBOUNCE_MS);
	});
	// a change made in this tab shows at once
	$(document).on("vx:company-changed vx:checks-changed", () => {
		clearTimeout(timer);
		timer = setTimeout(flush, DEBOUNCE_MS);
	});

	setInterval(() => {
		const w = watchers[current()];
		if (w && visible() && Date.now() - w.last >= FALLBACK_MS) {
			w.last = Date.now();
			w.reload({ teams: [], what: ["refresh"] });
		}
	}, 15 * 1000);

	// Every number on screen, keyed by what it counts (data-metric/user/team/day), or data-live
	function key(el) {
		const d = el.dataset;
		return d.live || (d.metric ? [d.metric, d.user || "", d.team || "", d.day || ""].join("|") : null);
	}
	live.snapshot = function ($root) {
		const out = {};
		$root.find("[data-live], [data-metric]").each(function () {
			const k = key(this);
			if (k) out[k] = (this.textContent || "").trim();
		});
		return out;
	};
	// after a re-render: highlight what changed and count to the new value
	live.highlight = function ($root, before) {
		if (!before) return;
		$root.find("[data-live], [data-metric]").each(function () {
			const k = key(this);
			if (!k || !(k in before)) return;
			const was = before[k];
			const now = (this.textContent || "").trim();
			if (was === now) return;
			this.classList.remove("vx-changed");
			void this.offsetWidth; // restart the highlight
			this.classList.add("vx-changed");
			const marked = this;
			setTimeout(() => marked.classList.remove("vx-changed"), 1700);
			const from = Number(was);
			const to = Number(now);
			if (reduced() || !Number.isFinite(from) || !Number.isFinite(to) || this.children.length) return;
			const el = this;
			const start = performance.now();
			const step = (t) => {
				const p = Math.min(1, (t - start) / 500);
				el.textContent = String(Math.round(from + (to - from) * p));
				if (p < 1) requestAnimationFrame(step);
			};
			requestAnimationFrame(step);
		});
	};
	// snapshot, run the page's render, highlight: live.around($root, () => render(data))
	live.around = function ($root, render) {
		const before = live.snapshot($root);
		const had = Object.keys(before).length > 0;
		render();
		if (had) live.highlight($root, before);
	};
})(vertex_outreach.live);
