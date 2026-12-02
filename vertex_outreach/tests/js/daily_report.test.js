// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Send today's report (public/js/daily_report.js): the live summary of both sections, the empty-ticks
// check and the Portal → SLA tick.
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
const win = (sla = false, portal = false) => ({ sla, portal });

test("the summary shows meetings and SLAs separately", () => {
	const rows = [
		...Array.from({ length: 10 }, () => row("Held", "New")),
		...Array.from({ length: 4 }, () => row("Held", "Second")),
		row("No-show", "New"),
		row("No-show", "Second"),
	];
	const wins = [win(true, true), win(true), win(true), win(false, true)];
	const c = DR.counts(rows, wins);
	assert.strictEqual(DR.meetings_text(c), "Meetings today: 14 (10 new, 4 second, 0 follow-up) · 2 no-shows");
	assert.strictEqual(DR.wins_text(c), "SLAs signed: 3 · Portals given: 2");
	assert.strictEqual(DR.meetings_text(DR.counts([row("Held", "New"), row("Rescheduled", "New")]), false), "Meetings: 1 (1 new, 0 second, 0 follow-up) · 1 rescheduled");
	assert.strictEqual(DR.wins_text(DR.counts([])), "SLAs signed: 0 · Portals given: 0");
});

test("only Today's meetings count as meetings, only SLAs and portals as wins", () => {
	// a meeting row's leftover ticks never count; a win row never counts as a meeting
	const c = DR.counts([row("Held", "New", true, true)], [{ outcome: "Held", type: "New", sla: true }]);
	assert.deepStrictEqual([c.held, c.slas, c.portal], [1, 1, 0]);
});

test("a row of SLAs and portals needs a tick", () => {
	assert.strictEqual(DR.unticked(win()), true);
	assert.strictEqual(DR.unticked(win(true)), false);
	assert.strictEqual(DR.unticked(win(false, true)), false);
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

test("rows sharing a company name are the ones that show who had the meeting", () => {
	const rows = [{ company: "Twin Academy" }, { company: "twin academy " }, { company: "Elm" }, { company: "" }, { company: "" }];
	assert.deepStrictEqual([...DR.shared_names(rows)], ["twin academy"]);
	assert.strictEqual(DR.shared_names([{ company: "Elm" }]).size, 0);
});
