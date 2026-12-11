# vertex_outreach

Outreach for Vertex International Recruitment: the company database (Outreach Contact), meetings,
wins, daily reports, Needs Checking, Ops Dashboard and My Work. Shares one site and one login with
vertex_inventory ("Vertex Operations").

## Stack and sites
- Frappe v15. Live: vertex-outreach.l.frappe.cloud ($25 plan: little CPU, 1 GB DB), apps
  vertex_outreach + vertex_inventory. Live System time zone Europe/London (leave it); teams work in
  Uganda (UTC+3).
- Dev bench ~/frappe-bench, branch ops-fixes (from main). Sites:
  - vertex.localhost: manual testing and the live copy. NEVER run tests here.
  - tests.localhost: automated tests ONLY. `bench --site tests.localhost run-tests --app vertex_outreach`
    (the before_tests hook refuses any other site).
  - vertex.localhost is also the live copy ("livecopy" in the brief means vertex.localhost; there is
    no livecopy.localhost): restored from the live backup, with `pause_scheduler 1` and
    `mute_emails 1` set before anything runs on it. Backups live in ~/vertex_data/backups and are
    never committed. Dry runs and click-throughs happen here; tests never do.
- Fresh install: `bench new-site X --install-app vertex_outreach`, then vertex_inventory. Inventory's
  `required_apps = ["vertex_outreach"]` makes Frappe look the name up on GitHub (frappe/ and erpnext/
  orgs) and fail with InvalidRemoteException until inventory changes it to
  "Phillip-mulindwa/vertex_outreach". This app has no required_apps and must never require inventory.
- Redis may be down: from the bench dir `redis-server config/redis_cache.conf --daemonize yes`
  (and redis_queue.conf) before migrate or tests.
- `bench backup` deletes older backups in private/backups: copy what you need out first.

## Hard rules
- Commits: one per brief item, plain English sentences, no `feat:` prefixes, no Co-Authored-By or
  Claude attribution. Never push; the user pushes.
- Never modify vertex_inventory (read it freely). Anything inventory needs goes in PROGRESS.md
  under "For the inventory session". No hard dependency either way: check
  `"vertex_inventory" in frappe.get_installed_apps()` and wrap every inventory call.
- Every `frappe.db.commit()` in app code is guarded with `if not frappe.flags.in_test`.
- No Playwright, browsers or large installs. No ruff on the VM: wrap lines by hand (110 cols, tabs).
- Never hardcode team or person names in code; read them from Team / Staff Profile.
- Track progress in PROGRESS.md (resume from the first unchecked item), choices in DECISIONS.md.

=====================================================================
2. PRINCIPLES AND ARCHITECTURE (this is what stops future conflicts)
=====================================================================
P1. One source of truth. The records are the truth: Outreach Contact (company), Meeting Log, Partner Win, Company Event, Needs Checking, Report Import rows. Every number shown anywhere is calculated from them by one shared metrics module (vertex_outreach/metrics.py or similar). No page computes its own totals, and no number is typed by hand when it can be derived.

P2. One company lifecycle. Define one ordered state machine in one place, used by every page, import, report and test.
- Main path: New → Contacted → Responding → Met → Following up → SLA sent → SLA signed → Portal active.
- Side states: Declined, Do Not Contact, Not a company, Merged.
- Write down the rules for each move, and what evidence moves a company forward (meeting logged, reply, SLA marked, portal given, report row, import).
- Never downgrade automatically. Only Operations can correct a status backwards, with a reason, and it writes a Company Event.
- Map the existing fields (company_status, sla_status, portal_status, etc.) onto this lifecycle. Add a migration only if a field must change, and make it reversible.

P3. One recompute function. recompute_company(lead) is the only place that derives company-level fields:
- status and journey step
- last_contacted_on, replied_on, responding flag
- WhatsApp group flag
- next step and due date
- counts per owner
It also closes Needs Checking items that are no longer true (each with a Company Event giving the reason), clears the cached totals for the affected owners, and sends one realtime event. It is called from doc_events (after_insert/on_update/on_trash) of every source doctype, from every import and report apply, from resolve/undo, and from Take. It is safe to run any number of times. Any change anywhere, in any way, updates every number everywhere at once.

P4. Identity and duplicates. Normalise on save:
- phones to E.164 (accept +44 7…, 07…, spaces, dashes, and Ugandan/other formats)
- emails lowercased
- websites reduced to their domain
- company names trimmed (with a normalised copy for matching)
Index those fields. Matching anywhere (search, imports, reports, Check Leads) uses the same matcher, in priority order: email, phone, domain, then name (name-only matches are always "possible", never automatic). Provide a Merge tool for Operations: pick the surviving company, move every linked record, keep the old IDs as aliases so links never break, and write a Company Event. Never delete company records; mark them Merged or Not a company.

P5. Ownership is history, not a single field. Keep owner_type/owner_team/owner_basis on the company plus an ownership history (who, when, why, from → to). Wins are credited to the owner at the time of the win, and that never changes later.

P6. Reports are cross-checked, never trusted blindly. Every daily report or upload goes through the same pipeline: match each row to a company (P4), then show a preview before applying:
- new companies
- status moves forward
- would-be downgrades (blocked)
- rows on another team's or Operations' company
- duplicates / already counted
- unmatched rows
Applying is idempotent (source_fingerprint): re-uploading the same file changes nothing. Afterwards, every row is linked to the company it updated. Reported numbers are reconciled against the system: "Team said 3 SLAs today, the system has 2. Here is the one that didn't match." Mercy sees mismatches on the Ops Dashboard and can click through.

P7. Everything is audited and reversible. Every action writes a Company Event (who, what, old → new, why). Track changes on key doctypes. Every one-click action can be undone for 10 minutes. Risky automatic behaviour sits behind a switch in Outreach Settings (default OFF) with a Preview mode.

P8. Permissions in layers.
- Records: team users can read and write only their own team's records (permission_query_conditions + has_permission, team taken from Staff Profile). Operations can access everything. VA Manager is read only.
- Safe status search: anyone can see any company's status (workstream F).
- Contact values: visible to the owning team and Operations only, plus VAs if "Share contacts with VAs" is ON (default OFF).
- Every action goes through a whitelisted method that checks the same rules on the server and returns a plain refusal message.
- Never use Role Profiles for team users. A patch ensures the Custom DocPerm rows in 1c exist and never removes rows.

P9. People in one place. Staff Profile is the single registry of people → team → role, shared with vertex_inventory. When someone leaves: disable the user (don't delete them), reassign their open work to their team, keep their history under their name, and offer the inventory "leaving" checklist if inventory is installed. Changing a team lead or IT partner happens on the Team record only, and every page reads it from there. Team display names always come from the Team record.

P10. Time. Use one business-day definition everywhere (site time zone), so "today", due dates, "today's report" and streaks agree on every page and in every report. Show dates in clear words ("today", "yesterday", "3 Dec").

P11. Performance on a small plan.
- Index the fields used in filters and matches.
- Paginate every list.
- Avoid one query per row.
- Cache the heavy totals (~30 s, cleared by recompute events).
- Keep scheduler jobs light and batched.
- Measure slow endpoints (log anything over 1 s) and fix them.
- No page should need more than about 3 requests to load.

P12. Safe changes. Every patch is idempotent, prints what it changed, has a dry run where it touches data, and is tested on livecopy (vertex.localhost) before live. A fresh install of both apps on an empty site must always work. The CI-style check is: new site → install → migrate → run tests.

=====================================================================
3. QUALITY BAR (check every screen before saying done)
=====================================================================
The system exists to make everyone's work easier. If something takes more than one obvious click, or the user has to think about how the system works, it's a bug.
- Navigation:
  - Every company name, person, number and count is clickable and goes somewhere useful.
  - Back returns to exactly where the user was (same tab, filters, scroll).
  - There are no dead ends: every page has a clear way home.
  - Login and refresh land each role on its own page.
- Refresh and realtime:
  - Update data in place only.
  - Never change route, tab, filters, scroll, focus, open panels or dialogs, ticked boxes or half-typed text.
  - Never re-render while a dialog or panel is open, or within 30 s of typing.
  - Use a stable sort, so items never swap places.
- No bouncing: no button reopens what is already open, jumps to the top, or redirects unexpectedly.
- Feedback:
  - Every button shows "working…", then the result in place (card updates, count changes).
  - Errors are in plain English, shown once, and say what to do next.
  - Never show field names or tracebacks, and never fail silently.
- After any action, everything that depends on it updates immediately everywhere (P3).
- Only show actions that make sense for the record's current state.
- Show people and companies by name, in clear cards. Codes are small and secondary.
- Empty states say what to do next.
- Help: a small "?" on each page explains it in two lines.
- Works on a laptop and a phone, keyboard friendly, and respects reduced motion. Keep the calm, consistent Vertex look shared with inventory (green sidebar, logo, Manrope).

=====================================================================
4. MISTAKES WE MADE BEFORE (don't repeat them)
=====================================================================
- Shipping buttons whose permissions the roles didn't have (everything clicked, nothing saved).
- Running tests on the manual-testing site with commits, which wiped data.
- Auto-refresh that changed route, tab and scroll.
- Testing on a site with no data, so key flows were never really clicked.
- Role Profiles silently resetting roles.
- Buttons with no real function behind them ("Edit" that reopened the panel).
- Actions that created records without required fields (Partner Win "Credited to").
- Lists that never clear because doing the work didn't update the data.
- Saying "done" without clicking through as each role.
