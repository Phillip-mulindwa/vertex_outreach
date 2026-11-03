// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Runs public/js/meeting_sheet.js in Node with a minimal stand-in for the Frappe desk and checks
// the day grid: its columns in the spreadsheet's order, and one row per time slot, empty or not.
//
//	node vertex_outreach/tests/js/meeting_sheet.test.js [< day.json]
//
// With a day on stdin (what meeting_sheet.load_day returns, as test_meeting_sheet passes it), the
// rows are rendered from that day's slots. Prints what was rendered as JSON.

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SPREADSHEET_ORDER = [
	"time_slot",
	"country",
	"company_name",
	"email",
	"contact_person",
	"contacted_via",
	"contact_details",
	"note",
	"status",
	"follow_up_date",
	"follow_up_sent",
	"answered",
	"outcome",
	"from_email",
];

const sandbox = { console };
const frappe = {
	provide: (name) => {
		let obj = sandbox;
		for (const part of name.split(".")) obj = obj[part] ||= {};
		return obj;
	},
	utils: {
		escape_html: (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`),
	},
	datetime: { str_to_user: (s) => s },
};
Object.assign(sandbox, { frappe, __: (s, args) => s.replace(/\{(\d+)\}/g, (_m, i) => args[i]) });
vm.createContext(sandbox);
const script = path.join(__dirname, "..", "..", "public", "js", "meeting_sheet.js");
vm.runInContext(fs.readFileSync(script, "utf8"), sandbox, { filename: script });
const ms = sandbox.vertex_outreach.meeting_sheet;
// values made inside the sandbox have its own Array, which deepStrictEqual tells apart
const local = (value) => JSON.parse(JSON.stringify(value));

function read_day() {
	const input = process.stdin.isTTY ? "" : fs.readFileSync(0, "utf8").trim();
	if (input) return JSON.parse(input);
	const slots = ["07:00 - 07:30", "07:30 - 08:00", "08:00 - 08:30"];
	const meeting = {
		name: "ML-00001",
		time_slot: slots[1],
		company_name: "Acme",
		status: "Done",
		follow_up_sent: 0,
		lead: "LEAD-00001",
		lead_status: "In Discussion",
	};
	return {
		date: "2026-11-02",
		slots: slots.map((s) => ({ time_slot: s, meetings: s === slots[1] ? [meeting] : [] })),
	};
}

const day = read_day();
const ctx = {
	options: { status: ["Done", "No-show"] },
	today: "2026-11-03",
	can_open_leads: false,
};
const html = ms.table_html(ms.DAY_COLUMNS, ms.day_rows(day), ctx);

// columns: the header cells, in order
const labels = [...html.matchAll(/<th[^>]*>([^<]*)<\/th>/g)].map((m) => m[1]);
assert.deepStrictEqual(local(ms.DAY_COLUMNS.map((c) => c.fieldname)), SPREADSHEET_ORDER);
assert.deepStrictEqual(labels, local(ms.DAY_COLUMNS.map((c) => c.label)));
assert.strictEqual(labels[12], "Status 2");

// rows: one per meeting, and one for every slot without one, in the order of the settings
const rows = [
	...html.matchAll(
		/<tr data-key="([^"]+)"[^>]*>.*?<td class="ms-slot"><span[^>]*>([^<]*)<\/span>/g
	),
];
const rendered_slots = [...new Set(rows.map((m) => m[2]))];
assert.deepStrictEqual(
	rendered_slots,
	day.slots.map((s) => s.time_slot)
);
const expected_rows = day.slots.reduce((n, s) => n + Math.max(s.meetings.length, 1), 0);
assert.strictEqual(rows.length, expected_rows);
for (const slot of day.slots.filter((s) => !s.meetings.length)) {
	const row = rows.find((m) => m[2] === slot.time_slot);
	assert.ok(row[1].startsWith("new-"), `${slot.time_slot} renders as an empty row`);
}
// an empty slot is white, a Done meeting green
assert.ok(!/<tr data-key="new-1" class="ms/.test(html));
for (const slot of day.slots) {
	for (const meeting of slot.meetings) {
		if (meeting.status === "Done" && !meeting.follow_up_sent && !meeting.follow_up_date) {
			assert.ok(html.includes(`<tr data-key="${meeting.name}" class="ms-done"`));
		}
	}
}

// pasted Excel cells
assert.deepStrictEqual(local(ms.parse_tsv('a\tb\n"multi\nline"\tc\n')), [
	["a", "b"],
	["multi\nline", "c"],
]);

process.stdout.write(
	JSON.stringify({
		columns: ms.DAY_COLUMNS.map((c) => c.fieldname),
		labels,
		slots: rendered_slots,
		rows: rows.length,
	})
);
