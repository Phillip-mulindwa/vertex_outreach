// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// UK dates (dd/mm/yyyy) on the Vertex pages, whatever the browser's locale or the site's date
// format. Values travel as ISO (yyyy-mm-dd); people see and type dd/mm/yyyy. No dependencies, so
// tests/js/uk_date.test.js runs it in Node.
(function (root) {
	const ns = (root.vertex_outreach = root.vertex_outreach || {});
	const pad = (n) => String(n).padStart(2, "0");

	function valid(y, m, d) {
		const date = new Date(Date.UTC(y, m - 1, d));
		return date.getUTCFullYear() === y && date.getUTCMonth() === m - 1 && date.getUTCDate() === d;
	}

	ns.uk_date = {
		// "2026-11-24" (or a Date) -> "24/11/2026"; anything else -> ""
		format(value) {
			if (!value) return "";
			if (typeof value.getFullYear === "function") return `${pad(value.getDate())}/${pad(value.getMonth() + 1)}/${value.getFullYear()}`;
			const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value));
			return m ? `${m[3]}/${m[2]}/${m[1]}` : "";
		},
		// "24/11/2026", "24/11/26", "24-11-2026", "24.11.2026" or "2026-11-24" -> "2026-11-24"; else null
		parse(text) {
			const s = String(text || "").trim();
			let y, mo, d;
			let m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(s);
			if (m) [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
			else if ((m = /^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2}|\d{4})$/.exec(s))) {
				[d, mo, y] = [Number(m[1]), Number(m[2]), Number(m[3])];
				if (y < 100) y += 2000;
			} else return null;
			return valid(y, mo, d) ? `${y}-${pad(mo)}-${pad(d)}` : null;
		},
		// "min", "max" or null: where an ISO date falls against the allowed range
		outside(iso, min, max) {
			if (min && iso < min) return "min";
			if (max && iso > max) return "max";
			return null;
		},
	};
})(typeof window !== "undefined" ? window : globalThis);
