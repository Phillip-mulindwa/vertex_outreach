// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// Runs public/js/meetings.js in Node with a minimal stand-in for the Frappe desk, with the Meeting
// Log meta read from its JSON, and checks the Log Meeting dialog's fields: the form's ten in its
// order and rows, a Search button right after Email and after Number, and one-click choices.
//
//	node vertex_outreach/tests/js/log_meeting_dialog.test.js
//
// Prints the dialog's field order as JSON, for test_meetings.

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const root = path.join(__dirname, "..", "..");
const meta = JSON.parse(
	fs.readFileSync(path.join(root, "vertex_outreach/doctype/meeting_log/meeting_log.json"))
);
const get_df = (fieldname) => meta.fields.find((f) => f.fieldname === fieldname);

const sandbox = { console };
const frappe = {
	provide: (name) => {
		let obj = sandbox;
		for (const part of name.split(".")) obj = obj[part] ||= {};
		return obj;
	},
	session: { user_fullname: "Ann Boss" },
	utils: {
		escape_html: (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`),
	},
};
Object.assign(sandbox, { frappe, __: (s) => s });
vm.createContext(sandbox);
const script = path.join(root, "public/js/meetings.js");
vm.runInContext(fs.readFileSync(script, "utf8"), sandbox, { filename: script });
const vo = sandbox.vertex_outreach;
// values made inside the sandbox have its own Array, which deepStrictEqual tells apart
const local = (value) => JSON.parse(JSON.stringify(value));

const options = {
	time_slots: ["09:00 - 09:30", "09:30 - 10:00"],
	default_time_slot: "09:30 - 10:00",
};
const fields = local(vo.meeting_dialog_fields(get_df, options, { company: "GRO Consult" }));
const names = fields.map((f) => f.fieldname);

// the form's ten fields, in its order
const form_fields = meta.fields
	// the daily report's fields (depends_on) show only on imported meetings, never in the dialog
	.filter((f) => !["Section Break", "Column Break"].includes(f.fieldtype) && !f.hidden && !f.depends_on)
	.map((f) => f.fieldname);
const dialog_fields = names.filter((n) => form_fields.includes(n));
assert.deepStrictEqual(dialog_fields, form_fields);
assert.strictEqual(form_fields.length, 10);

// in the form's rows: Date | Time, Email | Number, Company | Country, Contacted by, the choices
function rows(list, keep) {
	const out = [];
	for (const f of list) {
		if (f.fieldtype === "Section Break") out.push([[]]);
		else if (f.fieldtype === "Column Break") out.at(-1).push([]);
		else if (keep(f)) out.at(-1).at(-1).push(f.fieldname);
	}
	return out.map((r) => r.filter((c) => c.length)).filter((r) => r.length);
}
const in_form = (f) => form_fields.includes(f.fieldname);
assert.deepStrictEqual(
	rows(fields, in_form),
	rows(meta.fields, (f) => !f.hidden && !f.depends_on)
);

// a Search button right after Email and after Number, in the same column
for (const field of ["email", "number"]) {
	const next = fields[names.indexOf(field) + 1];
	assert.deepStrictEqual(
		[next.fieldname, next.fieldtype, next.label],
		[`search_${field}`, "Button", "Search"]
	);
}
// the search result line sits right above Company
assert.ok(names.indexOf("lookup") < names.indexOf("company"));
assert.ok(names.indexOf("lookup") > names.indexOf("search_number"));

// prefilled values and defaults
const by_name = Object.fromEntries(fields.map((f) => [f.fieldname, f]));
assert.strictEqual(by_name.company.default, "GRO Consult");
assert.strictEqual(by_name.time_slot.default, "09:30 - 10:00");
assert.strictEqual(by_name.time_slot.options, "\n09:00 - 09:30\n09:30 - 10:00");
assert.strictEqual(by_name.contacted_by.default, "Ann Boss");
assert.strictEqual(by_name.meeting_date.default, "Today");
for (const field of ["status", "follow_up", "outcome"]) {
	assert.strictEqual(by_name[field].fieldtype, "HTML");
}

// one-click choices: a radio group with exactly the one selected
const html = vo.choice_html(get_df("follow_up"), "Pending");
const radios = [...html.matchAll(/role="radio" aria-checked="(true|false)"/g)].map((m) => m[1]);
assert.deepStrictEqual(radios, ["true", "false", "false", "false"]);
assert.ok(html.includes('role="radiogroup" aria-label="Follow-up"'));
assert.deepStrictEqual(
	[...html.matchAll(/data-value="([^"]+)"/g)].map((m) => m[1]),
	["Pending", "Sent", "Replied", "Not needed"]
);

process.stdout.write(
	JSON.stringify({
		fields: dialog_fields,
		after_email: names[names.indexOf("email") + 1],
		after_number: names[names.indexOf("number") + 1],
	})
);
