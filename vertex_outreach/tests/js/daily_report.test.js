// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Send today's report (public/js/daily_report.js): the live summary line and the Portal → SLA tick.
//
//	node --test vertex_outreach/tests/js/daily_report.test.js

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const test = require("node:test");
const vm = require("vm");

const context = {
	vertex_outreach: {},
	frappe: { provide() {} },
	__: (text, args = []) => text.replace(/\{(\d+)\}/g, (_m, i) => args[Number(i)]),
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, "../../public/js/daily_report.js"), "utf8"), context);
const DR = context.vertex_outreach.daily_report;

const row = (outcome, type, sla = false, portal = false) => ({ outcome, type, sla, portal });

test("the summary line counts only held meetings as meetings", () => {
	const rows = [
		...Array.from({ length: 9 }, () => row("Held", "New")),
		...Array.from({ length: 4 }, () => row("Held", "Second")),
		...Array.from({ length: 3 }, () => row("Held", "Follow-up")),
		row("No-show", "New"),
		row("No-show", "Second"),
		row("Rescheduled", "New"),
	];
	rows[0].sla = rows[1].sla = rows[2].sla = true;
	rows[0].portal = true;
	assert.strictEqual(
		DR.summary_text(DR.counts(rows)),
		"16 meetings: 9 new, 4 second, 3 follow-up · 2 no-shows · 1 rescheduled · 3 SLAs signed · 1 portal given"
	);
	assert.strictEqual(DR.summary_text(DR.counts([row("Held", "New", true)])), "1 meeting: 1 new, 0 second, 0 follow-up · 1 SLA signed · 0 portal given");
	assert.strictEqual(DR.summary_text(DR.counts([])), "0 meetings: 0 new, 0 second, 0 follow-up · 0 SLAs signed · 0 portal given");
});

test("ticking Portal ticks SLA too, unless the SLA is already counted", () => {
	const fresh = row("Held", "New");
	DR.tick(fresh, "portal", true);
	assert.deepStrictEqual([fresh.sla, fresh.portal], [true, true]);

	const counted = { ...row("Held", "Second"), sla_state: { state: "done" } };
	DR.tick(counted, "portal", true);
	assert.deepStrictEqual([counted.sla, counted.portal], [false, true]);

	const other = { ...row("Held", "New"), sla_state: { state: "other" } };
	DR.tick(other, "portal", true); // counted for another team: the SLA claim goes to review with it
	assert.strictEqual(other.sla, true);

	DR.tick(fresh, "portal", false);
	assert.deepStrictEqual([fresh.sla, fresh.portal], [true, false]);
});
