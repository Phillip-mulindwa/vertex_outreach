# Progress — ops brief of 10–11 Dec 2026

Branch ops-fixes. Resume from the first unchecked item. One commit per item. Choices go in DECISIONS.md.

## Sites
- tests.localhost: automated tests only (both apps installed; inventory installed with the GitHub
  lookup bypassed in a console, see A1).
- "livecopy" = vertex.localhost (user's decision, 11 Dec): restore it from the live backup, set
  pause_scheduler 1 and mute_emails 1, then migrate. No livecopy.localhost.

## Blocked on the user
- The live backup is not on the VM yet (~/vertex_data/backups does not exist). The user's file is
  20261210_231520-vertex-outreach_l_frappe_cloud-stream-database.sql.gz on their own machine. Until it
  arrives, vertex.localhost is not restored and the livecopy dry runs and click-through wait.

## A. Foundations
- [x] Docs: CLAUDE.md (sections 2–4), PROGRESS.md, DECISIONS.md
- [x] A1 Test-site guard (c999075). Fresh-install cause found: it is inventory's required_apps (see "For the
  inventory session"); outreach alone installs fine. Inventory installed on tests.localhost through a console
  that bypasses the GitHub lookup. [ ] Restore vertex.localhost from the live backup: waits for the backup
  (see Blocked).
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
- [ ] A4 Permissions in code; patch for Custom DocPerm rows; no role_profile_name; JSON matches live
- [ ] A5 Patience → Jordan (code already clean as of 0c70285); team lead / IT partner from Team only

## B. Taking companies
- [ ] B1 "Take this company" everywhere  - [ ] B2 reason picks  - [ ] B3 applies immediately
- [ ] B4 30-day warning + Ownership item  - [ ] B5 Recently taken  - [ ] B6 works straight after

## C. Follow-up journey
- [ ] C1 journey definition  - [ ] C2 step bar + Next step  - [ ] C3 moves on its own
- [ ] C4 due dates, Snooze, Not interested  - [ ] C5 WhatsApp badge/filters  - [ ] C6 batch  - [ ] C7 counts into report

## D. My Work
- [ ] D1 one To do  - [ ] D2 no-show / SLA actions  - [ ] D3 in-place counts + undo strip  - [ ] D4 compact rest

## E. Needs Checking
- [ ] E1 Edit dialog  - [ ] E2 Signed when signed  - [ ] E3 Credited to  - [ ] E4 stale re-check preview
- [ ] E5 valid actions only  - [ ] E6 no-name rows  - [ ] E7 Not a company

## F. Status search
- [ ] F1 global search  - [ ] F2 safe status view  - [ ] F3 contact values by ownership  - [ ] F4 search log

## G. Reports
- [ ] G1 preview pipeline  - [ ] G2 prefilled numbers  - [ ] G3 drafts cleared  - [ ] G4 Reports vs system

## H. Ops Dashboard
- [ ] H1 new sections  - [ ] H2 Data health  - [ ] H3 click-through

## I. Landing and navigation
- [ ] I1 get_vertex_home  - [ ] I2 sidebar  - [ ] I3 sweep  - [ ] I4 verify earlier fixes  - [ ] I5 What's new

## J. Monitoring
- [ ] J1 System health page  - [ ] J2 front-end error reporting

## K. Inventory harmony
- [ ] K1–K8 (see brief)

## Testing (section 6)
- [ ] Seeded dataset fixture  - [ ] role tests  - [ ] livecopy click-through and dry runs

## For the inventory session
- Fresh installs fail because of inventory's hooks.py `required_apps = ["vertex_outreach"]`: Frappe's
  installer (parse_app_name -> find_org) looks a bare name up as github.com/frappe/vertex_outreach and
  github.com/erpnext/vertex_outreach, gets 404 and raises InvalidRemoteException, even though the app is
  on the bench. Change it to `required_apps = ["Phillip-mulindwa/vertex_outreach"]`: an "org/repo"
  value is parsed without any network call, and the installer then finds vertex_outreach already
  installed (or installs it from the bench).
