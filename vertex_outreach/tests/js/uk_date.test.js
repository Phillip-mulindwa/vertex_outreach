// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// UK dates on the Vertex pages (public/js/uk_date.js): shown and typed as dd/mm/yyyy, sent as ISO.
//
//	node --test vertex_outreach/tests/js/uk_date.test.js

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const test = require("node:test");
const vm = require("vm");

const context = {};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, "../../public/js/uk_date.js"), "utf8"), context);
const UK = context.vertex_outreach.uk_date;

test("shows ISO dates as dd/mm/yyyy", () => {
	assert.strictEqual(UK.format("2026-11-04"), "04/11/2026");
	assert.strictEqual(UK.format("2026-11-27 16:02:00"), "27/11/2026");
	assert.strictEqual(UK.format(new Date(2026, 0, 9)), "09/01/2026");
	assert.strictEqual(UK.format(""), "");
	assert.strictEqual(UK.format(null), "");
});

test("reads what people type, day first", () => {
	assert.strictEqual(UK.parse("04/11/2026"), "2026-11-04"); // 4 November, never 11 April
	assert.strictEqual(UK.parse("4/11/26"), "2026-11-04");
	assert.strictEqual(UK.parse(" 27-11-2026 "), "2026-11-27");
	assert.strictEqual(UK.parse("27.11.2026"), "2026-11-27");
	assert.strictEqual(UK.parse("2026-11-27"), "2026-11-27");
});

test("refuses dates that don't exist", () => {
	for (const bad of ["31/11/2026", "29/02/2026", "13/13/2026", "11/27/2026", "tomorrow", "", "2026/11/27"]) {
		assert.strictEqual(UK.parse(bad), null, bad);
	}
	assert.strictEqual(UK.parse("29/02/2028"), "2028-02-29");
});

test("knows when a date is outside the allowed range", () => {
	assert.strictEqual(UK.outside("2026-11-19", "2026-11-20", "2026-11-27"), "min");
	assert.strictEqual(UK.outside("2026-11-28", "2026-11-20", "2026-11-27"), "max");
	assert.strictEqual(UK.outside("2026-11-24", "2026-11-20", "2026-11-27"), null);
	assert.strictEqual(UK.outside("2026-11-24"), null);
});
