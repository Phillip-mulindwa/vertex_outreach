// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// The dashboard's team race (public/js/standings.js): the lanes follow the selected metric's
// ranking.
//
//	node --test vertex_outreach/tests/js/standings.test.js

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const test = require("node:test");
const vm = require("vm");

const context = { vertex_outreach: {}, frappe: { provide() {} }, __: (text) => text };
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, "../../public/js/standings.js"), "utf8"), context);
const order = context.vertex_outreach.race_order;

const lane = (position, target = 10) => ({ position, target });
// the server's overall order: Ash 1st, Birch 2nd, Cedar 3rd, Dune unranked
const rows = [
	{ team: "Ash", race: { meetings_held: lane(2), slas_signed: lane(3) } },
	{ team: "Birch", race: { meetings_held: lane(1), slas_signed: lane(null, null) } },
	{ team: "Cedar", race: { meetings_held: lane(2), slas_signed: lane(1) } },
	{ team: "Dune" }, // staff see no lanes for other teams
];
const teams = (list) => list.map((r) => r.team);

test("lanes are sorted by the selected metric's place, 1st at the top", () => {
	assert.deepStrictEqual(teams(order(rows, "meetings_held")), ["Birch", "Ash", "Cedar", "Dune"]);
	assert.deepStrictEqual(teams(order(rows, "slas_signed")), ["Cedar", "Ash", "Birch", "Dune"]);
});

test("a team with no goal on the metric goes last; ties keep the overall order", () => {
	const tied = [{ team: "X", race: { new: lane(1) } }, { team: "Y", race: { new: lane(1) } }, { team: "Z", race: { new: lane(3, null) } }];
	assert.deepStrictEqual(teams(order(tied, "new")), ["X", "Y", "Z"]);
});

test("without a metric the overall order is kept and the rows aren't changed", () => {
	assert.deepStrictEqual(teams(order(rows, null)), ["Ash", "Birch", "Cedar", "Dune"]);
	order(rows, "slas_signed");
	assert.deepStrictEqual(teams(rows), ["Ash", "Birch", "Cedar", "Dune"]);
});
