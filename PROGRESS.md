# Progress — ops brief of 10–11 Dec 2026

Branch ops-fixes. Resume from the first unchecked item. One commit per item. Choices go in DECISIONS.md.

## Sites
- tests.localhost: automated tests only (both apps installed; inventory installed with the GitHub
  lookup bypassed in a console, see A1).
- "livecopy" = vertex.localhost (user's decision, 11 Dec): restore it from the live backup, set
  pause_scheduler 1 and mute_emails 1, then migrate. No livecopy.localhost.

## Notes
- The 84 errors after A4 were not a code bug: staff_profile.json was edited while the suite ran, a tested
  patch reload_doc'd it, and the DDL committed the fixture users. Never edit doctype JSON during a run.

## Blocked on the user
- Nothing: the live backup arrived on 11 Dec and vertex.localhost was restored from it.

## A. Foundations
- [x] Docs: CLAUDE.md (sections 2–4), PROGRESS.md, DECISIONS.md
- [x] A1 Test-site guard (c999075). Fresh-install cause found: it is inventory's required_apps (see "For the
  inventory session"); outreach alone installs fine. Inventory installed on tests.localhost through a console
  that bypasses the GitHub lookup. [x] vertex.localhost restored from the live backup of 10 Dec
  (~/vertex_data/backups/live-db.sql.gz; 8,763 companies, 1,668 meetings; scheduler paused, emails muted).
- [x] A2 lifecycle.py (P2), central/recompute.py (P3), central/numbers.py (check numbers: bench
  vertex-check-numbers, Ops Dashboard button + attention line, nightly), Auto re-check switch, patch
  v1_15.fill_lifecycle, dashboard counts made one with the portfolio / My Work, search shows the one stage.
  Still to move onto lifecycle_stage: the company page's own 4-step JOURNEY bar (operations/company.py) —
  replaced in C2 by the step bar.
- [x] A3 vertex_outreach/matcher.py (email > phone in any format > business domain > name, name only
  "possible"), central/identity.py (normalise + likely duplicates; bench vertex-identity [--apply] [--list];
  patch v1_15.normalise_identity), Merge = link_records + "Merged" Company Event + recompute; merged records
  stay as aliases (stage Merged). Fields used were already indexed. The report pipeline (G1), Take (B) and
  the global search (F1) adopt the matcher in their own items.
- [x] A4 operations/scope.py company/check/event conditions + has_permission (team users = Team Lead /
  Daily Reporter without a see-everyone role: own teams' records, plus companies they added); doctype JSON
  carries the 1c rows (+ Operations Director rw on Outreach Contact); central/docperms.py + patch
  v1_15.ensure_team_permissions adds missing Custom DocPerm rows/rights, never removes. No role_profile
  usage existed in code.
- [x] A5 No "Patience" left in code, fixtures or seed data (xlsx checked). Team is the one place a lead is
  set: Staff Profile.team_lead is read-only and copied from its Team on save; a Team lead change updates its
  members' profiles; patch v1_15.team_leads_from_team brings existing profiles in line (prints each).

## B. Taking companies
- [x] B1 Take on the panel, the full page, search results and Check Leads (also on the "not your team"
  view, which used to be a dead end)  - [x] B2 reason picks (Other needs a note)
- [x] B3 central/take.py: owner via owner.set_owner (+ Company Owner Change history row for every owner
  change), open items moved, recompute + caches cleared, Company Event "Taken"
- [x] B4 no approval; 30-day activity of another team warns by name in the dialog + Ownership item
- [x] B5 Ops Dashboard attention item -> Recently taken panel: Give back (once) / Move to another team
- [x] B6 refusals on a takeable company say to Take it; actions work right after (tests)

## C. Follow-up journey
- [x] C1 lifecycle.JOURNEY + central/journey.py (steps read from the records via recompute.gather)
- [x] C2 step bar + one Next step button on the panel and the full page (My Work cards come with D1);
  the step writes its record, recompute moves the card on
- [x] C3 moves on its own via recompute; done steps write directed events, so plain follow-up items close
- [x] C4 due dates in lifecycle.due_date; Snooze (3 days) and Not interested (-> Declined, refused once
  signed) on every card; the My Work groups themselves come with D1
- [x] C5 WhatsApp badge in search and on the panel/page; whatsapp_group + todo_group are list filters; Ops
  Dashboard "WhatsApp groups: X of Y met companies" per team opens the missing ones
- [x] C6 batch: tick several -> WhatsApp groups created / Follow-up emails sent (journey.do_step_many)
- [x] C7 the step is the same Meeting Log flag the metrics and the daily report pre-fill already count

## D. My Work
- [x] D1 central/todo.py + My Work: one To do right after the greeting, one card per company (questions,
  journey with Next step, no-show, SLA waiting), chips with counts, 10 + Show more, stable order; replaces
  "Needs your answer" and the portfolio's own To do; the rail counts the same companies
- [x] D2 No-show: Rebooked (Log Meeting prefilled) / Not interested / Try again later; SLA sent, no reply:
  Chased / Signed / Not interested
- [x] D3 actions refresh only the To do in place (header and rail counts too; portfolio/targets follow the
  realtime refresh); answers go on "Recently resolved" with Undo for 10 minutes
- [x] D4 buttons, team work, portfolio, devices, targets, standings, goal and recently added sit below

## E. Needs Checking
- [x] E1 central/edit.py + "Edit company" (panel, page, and the items' Edit button): pre-filled, one save,
  never back (Operations with a reason -> "Corrected backwards"), contacts add/remove, one "Edited" event;
  recompute closes what the edit answers
- [x] E2 "Signed"/"Portal given" on a company already won: no new win, closed; another team's win -> an
  Ownership item for Operations
- [x] E3 a win by someone with no team counts for the company's owning team (P5); cached people/team lists
  are cleared when a User is renamed (the likely Jordan/Team 4 failure; to confirm on the live copy)
- [x] E4 items close on every recompute; Ops Dashboard "Preview re-check" (counts by kind and team, first
  50 with reasons, changes nothing); "Close these now" for System Manager / Operations Director; the daily
  sweep stays behind Auto re-check (OFF); test_recompute proves it touches only items and events
- [x] E5 panel actions and item buttons hide what no longer applies (no SLA sent/signed once signed, no
  portal twice)
- [x] E6 nameless companies show their domain / contact / email / number, else "Company CMP-…", with an
  "Add company name" button
- [x] E7 already in place (junk.py, Not a company hides from counts and search, undo); checked

## F. Status search
- [x] F1 one search for everyone: your own companies first; every other match below as "Other teams'
  companies (status only)" (no contact values), opening the status view
- [x] F2 central/status.py: safe status view with one sentence ("Being followed up — owned by Jordan's team,
  last contact yesterday — you can take it."), owner, stage, SLA, portal, WhatsApp group, last contact
  (date, who), next meeting, also met by, journey; Take button when allowed. Nameless: domain, never address
- [x] F3 contacts only for the owning team and Operations; VAs only with Outreach Settings "Share contacts
  with VAs" (default off); actions already follow ownership (A4, B)
- [x] F4 Company Search Log (one row per run of typing, kept 30 days by the daily clean-up)
- Live copy (11 Dec): a Team 2 lead finds MHC Manpower (Team 4) as status only, no contacts; warm search
  0.09-0.19 s, status 0.3 s

## G. Reports
- [x] G1 daily report "Check before sending": daily_report.preview_report runs the same checks as sending
  (shared check_rows) and writes nothing; groups: can't be sent, other owners' companies (Take), already in
  the system or counted (Use <company> / Skip), would move back (stays), new companies, moves forward.
  Shown only when something other than moves forward needs a look. Uploads already had their dry run.
- [x] G2 already in place: meeting rows tick WhatsApp group / email from the day's Meeting Log, SLA and
  portal rows from the day's wins ("Recorded today")
- [x] G3 already in place (draft deleted in the send call, realtime to other screens, sent line + Request a
  correction; no browser copies kept). Live copy: the sent drafts the brief named are gone (v1_14 patch);
  one never-sent draft left: "Team 3 2026-12-04"
- [x] G4 metrics.reports_vs_system (7 days, 30 s cache): per team and day, held / WhatsApp / emails / SLAs /
  portals reported vs recorded, with the companies behind each difference and why a win doesn't count;
  Ops Dashboard item + panel. Live copy: 4 differences, all wins already counted earlier (e.g. Win-Stone,
  SLA counted 10 Nov, reported again 10 Dec, waiting for review)

## H. Ops Dashboard
- [x] H1 Ops Dashboard keeps everything it had; adds per team "Follow-ups: N due today · N overdue · N waiting
  on the partner · N cold · N steps done today" (central/health.followup_by_team), next to Needs checking
  open/cleared today and WhatsApp groups X of Y; Recently taken and Reports vs system items (B, G); Data health
- [x] H2 Data health card (central/health.py), Operations only, loaded after the dashboard: % of companies with
  nothing to fix; likely duplicates (528 groups on the live copy, biggest first, each with Merge… =
  link_records; nothing merged by itself), no name (25), no way to contact (36), no owner (138), numbers that
  don't match (4). No name / no owner count only companies being worked (past New). Placeholder names
  "(no name recorded)" count as no name and never group as duplicates. Live copy: 88%.
- [x] H3 every number opens the records behind it: follow-up numbers, Data health lines, "signed but no portal"
  (new list), no-show rate (the no-show meetings), Team reports in (Reports page); the rest already did

## I. Landing and navigation
- [x] I1 already in place (access.get_vertex_home: one rule, the real v15 login redirect, ?redirect-to= kept,
  /app and empty workspaces redirect, Welcome Workspace hidden except for System Manager); checked
- [x] I2 one rail for every role (same order and names, current page highlighted); its count beside My Work
  now says "companies on your To do"
- [x] I3 sweep as each role on vertex.localhost (mercedes, supportvertexintern, jordan, jason, galila): every
  page endpoint called as that user. Fixed: the rail refused the VA Manager (challenge read goals he can't
  read); a team lead's follow-up numbers and "signed, no portal" on the Ops Dashboard were Operations-only
  (now their own team). Added a "?" with two lines on every page.
- [x] I4 verified on real data: Number Cards run for every role (no `IN ()` error; Jason gets 0); Jason can
  write no company; held of booked equals the records (9 Dec: 29 of 40, the 41st is an imported meeting,
  which counts nowhere by design)
- [x] I5 What's new (central/whats_new.py): 2-4 plain lines per role group, shown once per person per
  release ("Got it" stores it as a user default); RELEASE = "2026-12-ops"

## J. Monitoring
- [x] J1 System health page (/app/system-health, System Manager only; central/system_health.py): Error Log of
  the last 24 h grouped by title, calls over 1 s (before/after_request timer, kept in Redis, last 500, no DB
  write per request), failed scheduled jobs (2 days) and failed jobs in the queue, last numbers check, last
  re-check, page errors from the teams, inventory link failures. Each line opens the records behind it.
- [x] J2 page errors (public/js/errors.js): unhandled errors, rejected promises and failed calls (5xx, 404) sent
  in batches of up to 10 every 5 s; each kept once an hour per person, at most 30 an hour per person; refusals
  (403/417) and offline (0) are not bugs and are not sent

## K. Inventory harmony
- [x] K1 no hard dependency: installed-app checks kept; the summary call is wrapped (a refusal hides the card
  quietly, any other fault hides it and is logged to System health as "Vertex inventory link")
- [x] K2 no design tokens changed (noted for inventory); assets are content-hashed bundles
- [x] K3 vertex_outreach.api.get_vertex_home -> {"route"} for inventory's "Back to Operations" (noted for inventory)
- [x] K4 people and teams: inventory reads holders as User, names from User.full_name, team labels from Team
  (display_name first) and team membership from outreach's team_of_user/members. Drift listed for inventory.
- [x] K5 Someone is leaving (central/leaving.py, Teams page button, and a user disabled in the desk): Staff Profile
  Left, user disabled (never deleted), upcoming meetings to the team lead with a Company Event, a lead/IT partner
  named for a new pick, inventory's checklist link /app/devices?person=... when inventory is installed
- [ ] K6 skipped: inventory has no read-only API a team user may call for a team's active numbers or a line's
  blocked status. Noted for the inventory session.
- [x] K7 no page-level shortcut that could take typing (side panel Escape now ignores open dialogs); no count on
  a Single DocType shortcut (test); sideways scroll checked in the click-through
- [x] K8 deploy order: back up; deploy Vertex Outreach only (inventory's develop has only the required_apps line,
  which goes with the next inventory deploy)

## Testing (section 6)
- [x] Seeded dataset fixture (tests/seed.py): Team 1 companies New -> SLA signed and Declined, Team 2's, Operations',
  one Needs Checking item per kind, all recorded through the pages' own calls
- [x] Role tests (tests/test_roles.py): as team lead, daily reporter, other team, Operations and VA Manager, every
  button the server offers (panel actions, next steps, To do cards, answers + undo) is pressed and must save;
  what isn't offered must be refused in plain words. Found and fixed: Portal given was offered before the SLA
  was signed and could only answer "needs its SLA first" (live copy: ~1,170 companies showed that dead button)
- [x] Livecopy server-side click-through (12 Dec, and 14 Dec as each real team lead: To do, questions and panels
  load, read only) and dry runs (Preview re-check, recompute dry run, identity list). A browser click-through at
  360-1600 px still needs a person (no browser on the VM).

## Past reports (addendum, 12 Dec)
- [x] My Work: "‹ Yesterday" and a Pick a day calendar next to the report line, and a Past reports list (last two
  weeks, working days: Sent at <time> by <name> / Sent late on <date> / Not sent / Correction requested)
- [x] A sent day opens read only with the companies it updated (each opens the company) and Request a correction
  (the existing Report Correction flow; Operations' correction recomputes everything)
- [x] A missed day up to 7 days back can be sent (team leads), goes through the same check, counts for its own
  day, its draft is cleared, and it shows "Sent late on <date>" (late: first sent after 12:00 UK on the next
  working day, the team lead's cutoff)
- [x] Ops Dashboard: Daily reports calendar per team (on time / late / missing, outlined when a correction is
  asked); each day opens that report on the Reports page
- [x] Switching days in the report saves half-typed rows as that day's draft first; "Back to today"
- Live copy (backup of 10 Dec): Team 3's 4 Dec is missing and 8 days back today, so only Operations can enter it
  (Correct report); every team sent 7 Dec late.

## Stopped here (12 Dec)
- Done and committed: A-K (K6 skipped: inventory exposes no read-only numbers API; noted for inventory), the
  sweep fixes, and the server-side click-through as each role on vertex.localhost.
- Not done: a browser click-through (no browser on the VM), so layout and sideways scroll at 360-1600 px still need a
  look by a person (checklist in the final report).
- vertex.localhost: migrated and rebuilt 12 Dec; pause_scheduler 1 and mute_emails 1 still set.

## Check on live after deploy
- Run Preview re-check on live first (the live copy of 10 Dec showed 286 of 1,497: Follow-up 217, SLA
  unclear 69; Operations 193, Gilbert's 54, Cornelius's 29, Jordan's 6, Jude's 4). Only then Close these now.
- Review the 4 "Reports vs system" differences (all wins already counted earlier: Win-Stone, Civesther,
  Right Resource Kenya, Rawaj Egypt).
- The VM bench runs Frappe 15.79; live runs 15.130. Update the bench to match live later (the live copy
  migrated fine, but dropped 12 doctypes that exist only in the newer Frappe).
- Nothing merged automatically: the likely-duplicate groups (528 groups, 885 companies on 12 Dec, once placeholder
  names stopped grouping) are listed in Data health.
- System health: after deploy, open /app/system-health as a System Manager; expect the scheduler running.

## Live check fixes (13 Dec, as Dorothy and as admin) — one commit each
- [x] 1 Page access: team users are no longer treated as lead checkers; Custom Roles on our pages get their
  pages' own roles back (patch v1_16.page_roles_back, and on every migrate; adds only); home never a closed page
- [x] 2 Signed / portal-active companies: earlier steps optional, never overdue; patch closes old follow-ups
  (live copy: 211 companies, 266 items closed)
- [x] 3 One question per thing: a journey step hides the follow-up/SLA questions it covers; doing it closes them
- [x] 4 Real fix buttons per category; "Resolve with a note" under More
- [x] 5 Only actions that fit; "Partner stopped working with us" (Operations, under More, with Undo)
- [x] 6 Chips: Overdue separate from Due today; Data checks only data; counts match lists
- [x] 7 Speed: get_todo ~0.2 s cold / ~0.04 s cached on the live copy (was 5.8 s there, 1.34 s live); no freeze
- [x] 8 Search placeholder; likely duplicates folded as "+n similar records"
- [x] 9 Race board (built from the brief's summary; the full race-board text never arrived)
- [x] 10 Partner journey never over 100%; portals as counts
- [x] 11 Teams table fits 1280px; unique badges and colours
- [x] 12 ‹ Yesterday · Today ›; morning strip of yesterday's reports
- [x] 13 Scheduler: heavy jobs on the long queue; System health shows scheduler on/off and each job's runs
- [x] 14 Width sweep (rules checked by test_width_sweep; no browser on the VM)
- After deploy: migrate prints "Page access: ..." and "Finished companies: ..."; then open System health and
  check the scheduler reads On and the numbers check has a last run the next morning.
- Live hand-fix for item 1 (13 Dec): roles added by hand to the Custom Roles on vertex-company (3er3og701u) and
  check-leads (8eqv87osrl), VA Manager kept. The patch runs safely on top: it adds only roles still missing,
  never removes one, never adds one twice (test_safe_on_top_of_the_hand_fix_done_on_live).

## For the inventory session
- K4 drift: (1) inventory's team_label falls back to "<IT partner/lead>'s team" when Team.display_name is empty;
  outreach now shows the Team's own name there (DECISIONS: team names). Same on live today, as every team has
  a display name, but call outreach's vertex_outreach.operations.setup.team_label instead. (2) count_day.py
  matches people by exact User.full_name: a rename (patience@ -> jordan@) flows, as both read User, but a
  Staff Profile alias is not used; consider outreach's Staff Alias table for matching.
- K5: outreach's "Someone is leaving" links to /app/devices?person=<user>; please keep that link opening the
  person's panel with the leaving checklist.
- K6 needs, if wanted: a whitelisted read-only inventory method a team user may call, e.g.
  team_numbers(team) -> [{line, number, status}], and line_status(line) -> status. Outreach would store the
  line on the company and warn when it is Blocked; it never writes to inventory tables.
- K3: outreach now offers `vertex_outreach.api.get_vertex_home` (GET, any logged-in user) -> {"route": ...}.
  Inventory's "Back to Operations" link should call it and go to that route instead of always
  /app/ops-dashboard (team leads land on /app/my-work). Wrap the call: on any error keep /app/ops-dashboard.
- K2: no design tokens changed. New outreach components use existing tokens only: .vx-whats-new (mint-2
  banner), .vx-health-list, .vx-tm-fu. Nothing for inventory to copy unless it wants the What's new banner.
- Done 11 Dec (allowed one-line change, vertex_inventory develop f4a9396, not pushed): hooks.py
  required_apps = ["Phillip-mulindwa/vertex_outreach"], so a fresh install no longer fails with
  InvalidRemoteException. On tests.localhost install-app now resolves vertex_outreach as installed.
- Fresh installs fail because of inventory's hooks.py `required_apps = ["vertex_outreach"]`: Frappe's
  installer (parse_app_name -> find_org) looks a bare name up as github.com/frappe/vertex_outreach and
  github.com/erpnext/vertex_outreach, gets 404 and raises InvalidRemoteException, even though the app is
  on the bench. Change it to `required_apps = ["Phillip-mulindwa/vertex_outreach"]`: an "org/repo"
  value is parsed without any network call, and the installer then finds vertex_outreach already
  installed (or installs it from the bench).
