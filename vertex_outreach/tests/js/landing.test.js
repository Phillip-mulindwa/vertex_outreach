// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Landing on your own page (public/js/checker_routes.js): /app, the Welcome Workspace and the
// Outreach workspace open frappe.boot.vertex_home; every other page or form stays put.
//
//	node --test vertex_outreach/tests/js/landing.test.js

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const test = require("node:test");
const vm = require("vm");

function desk(boot, sub_path) {
	const calls = { set_route: [], route: 0, href: null };
	const handlers = {};
	const $ = (sel) => (sel === document_ ? { on: (ev, fn) => (handlers[ev] = fn) } : { attr: (_k, v) => (calls.href = v) });
	const document_ = {};
	const context = {
		document: document_,
		$,
		frappe: {
			boot,
			route_flags: {},
			router: { route() { calls.route += 1; }, get_sub_path: () => sub_path, routes: {} },
			set_route: (r) => calls.set_route.push(r),
			xcall: () => Promise.resolve(true),
		},
	};
	vm.createContext(context);
	vm.runInContext(fs.readFileSync(path.join(__dirname, "../../public/js/checker_routes.js"), "utf8"), context);
	context.frappe.router.route();
	handlers.toolbar_setup && handlers.toolbar_setup();
	return { calls, flags: context.frappe.route_flags };
}

const LEAD = { vertex_home: "my-work", vertex_home_from: ["", "welcome-workspace", "outreach"] };

test("the bare desk and the near-empty workspaces open the person's page, replacing the route", () => {
	for (const sub of ["", "welcome-workspace", "outreach"]) {
		const { calls, flags } = desk(LEAD, sub);
		assert.deepStrictEqual(calls.set_route, ["my-work"], sub);
		assert.strictEqual(calls.route, 0, sub); // the empty page is never drawn
		assert.strictEqual(flags.replace_route, true, sub);
	}
});

test("a page or form opened on purpose, or refreshed, stays", () => {
	for (const sub of ["my-work", "meeting-log", "meeting-log/ML-0001", "outreach-contact", "ops-dashboard", "outreach/extra"]) {
		const { calls } = desk(LEAD, sub);
		assert.deepStrictEqual(calls.set_route, [], sub);
		assert.strictEqual(calls.route, 1, sub);
	}
});

test("a System Manager keeps the Outreach workspace; no home means the normal desk", () => {
	assert.deepStrictEqual(desk({ vertex_home: "ops-dashboard", vertex_home_from: ["", "welcome-workspace"] }, "outreach").calls.set_route, []);
	const plain = desk({}, "");
	assert.deepStrictEqual(plain.calls.set_route, []);
	assert.strictEqual(plain.calls.href, "/app");
});

test("the navbar logo goes to the person's page", () => {
	assert.strictEqual(desk(LEAD, "meeting-log").calls.href, "/app/my-work");
	assert.strictEqual(desk({ vertex_home: "va-manager", vertex_home_from: ["", "welcome-workspace", "outreach"] }, "").calls.set_route[0], "va-manager");
});
