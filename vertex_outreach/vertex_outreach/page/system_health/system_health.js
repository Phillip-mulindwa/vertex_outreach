// Copyright (c) 2026, Vertex International Recruitment and contributors
// For license information, please see license.txt

// System health (J1), System Managers: errors of the last 24 hours grouped (page errors from the teams'
// browsers and inventory link failures among them), calls slower than a second, failed background jobs, the
// last nightly numbers check and the last re-check (central/system_health.py). Read only; each line opens
// the records behind it.

frappe.pages["system-health"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("System health"), single_column: true });
	const ui = vertex_outreach.ui;
	const esc = ui.esc;
	const $main = ui.shell(wrapper, page, "system-health");
	const { $when, $ctrl } = ui.top($main, __("System health"));
	ui.button(__("Refresh"), { click: () => load() }).appendTo($ctrl);
	const $body = $(`<div><section class="vx-row"><div class="vx-panel">${ui.skeleton(6)}</div></section></div>`).appendTo($main);

	const when = (d) => (d ? `${ui.date_in_words(String(d).slice(0, 10))} ${String(d).slice(11, 16)}` : __("never"));
	const empty = (text) => `<li class="vx-muted">${esc(text)}</li>`;
	const panel = (title, sub, items) => `<div class="vx-panel"><div class="vx-ph"><div><h3>${title}</h3><p>${sub}</p></div></div>
		<ul class="vx-side-list vx-health-list">${items}</ul></div>`;

	function render(d) {
		$when.text(__("The last 24 hours. Nothing here changes anything."));
		const errors = d.errors.length
			? d.errors
					.map(
						(e) => `<li><div><a class="vx-link" href="/app/error-log?method=${encodeURIComponent(e.title || "")}">${esc(e.title || __("(no title)"))}</a>
						<p class="vx-small vx-muted">${esc(__("last {0}", [when(e.last)]))}</p></div><span class="vx-pill warn tn">${e.count}</span></li>`
					)
					.join("")
			: empty(__("No errors in the last 24 hours."));
		const slow = d.slow.length
			? d.slow
					.map(
						(s) => `<li><div><b class="tn">${esc(s.what)}</b><p class="vx-small vx-muted">${esc(__("worst {0} s · average {1} s · last {2}", [s.worst, s.average, when(s.last)]))}</p></div>
						<span class="vx-pill ${s.worst >= 3 ? "miss" : "warn"} tn">${s.count}</span></li>`
					)
					.join("")
			: empty(__("No call took over a second (since the last deploy or cache clear)."));
		const jobs =
			(d.jobs.scheduled.length
				? d.jobs.scheduled
						.map(
							(j) => `<li><div><a class="vx-link" href="/app/scheduled-job-log?status=Failed&scheduled_job_type=${encodeURIComponent(j.job)}">${esc(j.job)}</a>
							<p class="vx-small vx-muted">${esc(__("last failed {0}", [when(j.last)]))}</p></div><span class="vx-pill miss tn">${j.count}</span></li>`
						)
						.join("")
				: empty(__("No scheduled job failed in the last 2 days."))) +
			`<li><div>${__("Failed jobs waiting in the queue")}</div><span class="vx-pill ${d.jobs.queued_failed ? "miss" : "in"} tn">${d.jobs.queued_failed ?? __("unknown")}</span></li>` +
			(d.scheduler_paused ? `<li><div><b>${__("The scheduler is paused on this site")}</b><p class="vx-small vx-muted">${__("Nightly jobs don't run until it is resumed.")}</p></div></li>` : "");
		const n = d.numbers;
		const checks =
			`<li><div><b>${__("Nightly numbers check")}</b><p class="vx-small vx-muted">${esc(when(n.on))}</p></div>
				<span class="vx-pill ${n.on ? (n.differences ? "miss" : "in") : "off"}">${n.on ? (n.differences ? __("{0} differences", [n.differences]) : __("All match")) : __("Not run yet")}</span></li>` +
			`<li><div><b>${__("Re-check of Needs Checking")}</b><p class="vx-small vx-muted">${esc(when(d.recheck.on))}${d.recheck.result ? ` · ${esc(d.recheck.result)}` : ""}</p></div></li>` +
			`<li><div><b>${__("Page errors from the teams")}</b></div><span class="vx-pill ${d.page_errors ? "warn" : "in"} tn">${d.page_errors}</span></li>` +
			(d.inventory ? `<li><div><b>${__("Inventory link failures")}</b></div><span class="vx-pill ${d.inventory_errors ? "warn" : "in"} tn">${d.inventory_errors}</span></li>` : "");
		// the scheduler: on or off, and each Vertex job's last run, its result and its next run
		const sc = d.scheduler || { jobs: [], not_registered: [] };
		const STATUS = { Complete: "in", Failed: "miss", Start: "warn", Scheduled: "off" };
		const sched =
			`<li><div><b>${__("Scheduler")}</b><p class="vx-small vx-muted">${sc.on ? __("On: background jobs run") : __("Off: no nightly job runs until it is turned on (System Settings, or ask Frappe Cloud support)")}</p></div>
				<span class="vx-pill ${sc.on && !sc.paused ? "in" : "miss"}">${sc.paused ? __("Paused") : sc.on ? __("On") : __("Off")}</span></li>` +
			sc.jobs
				.map(
					(j) => `<li><div><a class="vx-link" href="/app/scheduled-job-log?scheduled_job_type=${encodeURIComponent(j.job)}">${esc(j.label)}</a>
					<p class="vx-small vx-muted">${esc(__("{0} · last run {1} · next {2}", [__(j.frequency), when(j.last_run), j.stopped ? __("stopped") : when(j.next_due)]))}</p></div>
					<span class="vx-pill ${j.stopped ? "miss" : STATUS[j.last_status] || "off"}">${esc(j.stopped ? __("Stopped") : j.last_status ? __(j.last_status) : __("Not run yet"))}</span></li>`
				)
				.join("") +
			sc.not_registered.map((name) => `<li><div><b>${esc(name)}</b><p class="vx-small vx-muted">${__("Not registered: run bench migrate")}</p></div><span class="vx-pill miss">${__("Missing")}</span></li>`).join("");
		$body.html(`<section class="vx-row">${panel(__("Background jobs"), __("Whether the scheduler is on, and when each nightly job last ran"), sched)}</section>
			<section class="vx-row vx-r2">${panel(__("Checks"), __("The nightly jobs and what the pages reported"), checks)}
			${panel(__("Failed background jobs"), __("Scheduled jobs that stopped with an error"), jobs)}</section>
			<section class="vx-row vx-r2">${panel(__("Errors"), __("Grouped by what failed; most frequent first"), errors)}
			${panel(__("Slow calls"), __("Requests that took over a second"), slow)}</section>`);
	}

	function load() {
		frappe.call({ method: "vertex_outreach.central.system_health.get_system_health", type: "GET" }).then((r) => r.message && render(r.message));
	}
	load();
};
