# Progress — ops brief of 10–11 Dec 2026

Branch ops-fixes. Resume from the first unchecked item. One commit per item. Choices go in DECISIONS.md.

## Blocked on the user
- tests.localhost and livecopy.localhost don't exist, and MariaDB root is not reachable from this
  session (root needs a password; no sudo). The user must create them or give the root password.
- No live backup in ~/vertex_data/backups. The 1 Dec vertex.localhost backup was deleted on 10 Dec
  by `bench backup`; the only one left (10 Dec 09:47) is from after the test wipe. Restoring
  vertex.localhost needs the live backup instead (user to decide).

## A. Foundations
- [x] Docs: CLAUDE.md (sections 2–4), PROGRESS.md, DECISIONS.md
- [ ] A1 Fresh install works (reproduce on tests.localhost); test-site guard [guard done]; restore vertex.localhost
- [ ] A2 Lifecycle (P2), recompute_company (P3), one metrics module (P1); Check numbers command/button/nightly
- [ ] A3 Identity: normalisation, indexes, shared matcher, Merge tool, dry-run patch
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
(nothing yet)
