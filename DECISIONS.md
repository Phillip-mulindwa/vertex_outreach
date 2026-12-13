# Decisions

Choices made where the brief left room. One line each: decision — why.

## Ops brief of 10–11 Dec 2026
- The test guard is a `before_tests` hook that refuses any site but tests.localhost — Frappe runs it for
  `--app` and `--module` runs alike, before any test module is imported.
- Fresh-install failure is in vertex_inventory, not here: its `required_apps = ["vertex_outreach"]` makes
  Frappe look the bare name up on GitHub (frappe/ and erpnext/ orgs) and raise InvalidRemoteException.
  Inventory must say "Phillip-mulindwa/vertex_outreach" (no network call). Noted for the inventory session;
  this app keeps no required_apps.

## A2 lifecycle, recompute, numbers
- The lifecycle lives in vertex_outreach/lifecycle.py as pure functions of a company's facts — so the rules
  are readable and tested without a database.
- New read-only fields on Outreach Contact hold what recompute works out: lifecycle_stage, next_step,
  next_step_due, todo_group, whatsapp_group, responding, met_on, snoozed_until, recomputed_on — additive, no
  existing field changes, so nothing to migrate back.
- company_status is NOT rewritten by recompute — it also carries the pool's and the import's "Needs
  follow-up" markers that lists depend on. It stays the recorded status and counts as evidence;
  lifecycle_stage is the derived stage pages read.
- The stored stage is a floor: evidence that reads lower never moves a company back. Operations correct a
  stage backwards only after correcting the evidence (cancel the win, change the meeting).
- Merged = a record grouped under another (company_group): the existing grouping is the merge.
- Recompute runs synchronously in the after-change hook (not before_commit), so a button's reply already has
  the new values, and it works inside tests (which never commit). A per-request set stops it re-entering for
  the same company when its own Company Event fires the hook.
- Deletes use after_delete instead of on_trash, so the deleted record no longer counts.
- Recompute closes stale Needs Checking items on every change, except while an answer is being saved
  (the answer closes what it answers itself and keeps them for Undo) or a re-check is closing items. A
  newly raised item is never closed on the spot (Needs Checking changes don't trigger a recompute).
- The scheduled re-check is now behind Outreach Settings "Auto re-check" (default OFF; it used to run on
  live unconditionally). Off, it previews and records the counts.
- A nightly job runs the numbers check, then recomputes every company (To do groups and due dates move
  with the date). It closes items only while Auto re-check is on.
- The numbers check compares: stored lifecycle fields vs the records; the Ops Dashboard's cached payload vs a
  fresh build; the portfolio's signed counts vs stored stages; open Needs Checking per team on the dashboard
  vs My Work.
- Two counts that disagreed were made one: the dashboard's "Signed, no portal" now reads the portfolio's
  "Signed, portal pending" (it used Partner Wins only), and its open Needs Checking per team now leaves out
  companies hidden as "Not a company", like My Work.
- "Signed, no portal" on the dashboard counts stored lifecycle_stage = "SLA signed" (one indexed count);
  reading the whole portfolio doubled the dashboard's time. The numbers check keeps it equal to the portfolio.
- The test fixture (operations/demo.setup_staff) now sets Team 1's team_lead on the Team record when empty:
  on a fresh site nothing else did, and every page reads the lead from Team (P9). Earlier runs passed only
  because vertex.localhost already had one.

## A3 identity
- The matcher builds on contacts.find_leads (the existing exact email/phone rule used by Check Leads and
  uploads, contact points included) and adds phone forms, business domain and name — one rule, no second copy.
- A local number ("07…") is tried for the given country, then Uganda, then the UK; it matches only when one
  company has one of those forms. Digits typed without "+" ("254712…") are tried as international first.
- A domain matches for certain only when exactly one company holds it; free email domains never match.
- There is no website field: domains come from emails (domain_of also reduces a pasted website for matching).
- Normalisation never overwrites a value whose normal form another company already holds; it is listed.
- Merge reuses company grouping (link_records): nothing is deleted, old IDs stay as members, a "Merged"
  Company Event is written and the surviving company recomputed. Unlink writes "Unmerged".

## A4 permissions
- "Team user" = Team Lead or Daily Reporter without a see-everyone role. They read/write companies owned by
  their teams, plus companies they added themselves (uploaded_by/owner), so Check Leads claims stay theirs.
  Outreach Users without those roles (checkers, VAs) keep the role permissions as before.
- Operations Director gets read/write on Outreach Contact: P8 says Operations access everything, and the
  JSON had no row for that role.
- The Custom DocPerm patch only runs where a doctype already has custom rows (live); on a fresh site the
  JSON applies. It adds rows or switches rights on, never off.

## A5 people
- Staff Profile.team_lead stays (scope and roles read it) but is now read-only and derived from the Team
  record — one place to set a lead, no second copy to drift.

## B Take
- central/take.py is the one Take path; owner fields move through owner.set_owner, which now also writes a
  Company Owner Change row (P5 history: who, when, from -> to, basis, why, warning shown) for every owner
  change, not only takes. New owner_basis "Taken".
- "Team user" (Team Lead / Daily Reporter, no see-everyone role) takes for their Staff Profile team, else the
  single team they pair. Operations don't take: they use Change owner / Recently taken.
- Another team's activity in 30 days = their meetings, their Company Events, or their own take/ownership
  starting in that window. The dialog shows the warning up front, so "Take anyway" sends confirm=1 directly.
- Open items move with the company except Ownership items (those stay with Operations).
- Team users can't open another team's company; the panel and full page now show who has it plus Take,
  instead of a dead end. Search results only list other teams' companies once F widens the search.

## C follow-up journey
- A step is never ticked on its own: Follow-up email / WhatsApp group set the flag on the company's latest
  held meeting (and write a Company Event); SLA sent/signed and Portal go through the panel's existing
  actions. A company met before the system (no held meeting) gets the event, which recompute also reads.
- C7: the metrics count those meeting flags by the meeting's date (unchanged), so a step done today for
  Monday's meeting counts in Monday's figures. Recorded as is; changing it would move past totals.
- Not interested sets company_status Declined (lifecycle reads it); refused once the SLA is signed.
- The batch is limited to the two steps that need no date or dialog; each company is checked on its own and
  refusals are listed, never undoing the others (savepoint per company).

## D My Work
- The To do is built from the records on each load (team items + recompute's todo_group + recent no-shows);
  only the journeys of the page shown are worked out. Ownership items stay with Operations, so the
  Ownership chip only shows when it has something (it is hidden at 0).
- A no-show counts until a later meeting is booked or held (30 days back); Try again later snoozes 3 days.
- "Chased" records an outbound "SLA chased" event and snoozes 3 days; the 3/7-day chase dates still come
  from when the SLA was sent.
- Undo covers answers to questions (the existing 10-minute undo). Journey steps, Snooze and Not interested
  have no one-click undo yet; Operations can correct them (noted for J/P7 follow-up).
- The rail's count is the number of To do companies (30 s cache, none under tests).

## E Needs Checking
- Edit company: SLA "Signed" and portal "Account activated" never change here except by Operations with a
  reason. A contact already on another company (same email or number) is refused with "merge instead"; a
  shared email domain is not.
- E3: P5 is applied where the team was missing (someone with no team). A team recording a win on a company
  another team owns still gets it, as before; B (Take) is the way to move a company first.
- E3 "Jordan/Team 4", checked on the live copy (11 Dec): new wins on Team 4 companies save for Jordan and
  for Operations (team Team 4). The failure was the 306 imported wins with a team but no person (Team 4:
  15): any later save (cancel, review, edit) failed "credited_to is required". Credited to is now required
  only for wins not imported. No person was invented for them: crediting them all to a team lead would have
  inflated one person's own numbers. They keep counting for their team.

## F Status search
- Search stays one box: the viewer's own companies keep their full rows; other matches are added below as
  status-only rows. No second search page to learn.
- The status view never shows an email, number, note or timeline. A nameless company shows its email
  domain (a domain is public), never the address.
- Search log: the box searches as you type, so a query that carries on the same person's last one within
  20 s updates that row. The search is a GET (Frappe rolls GET writes back), so the log commits its own row
  (guarded under tests).
- Team names (confirmed by the user, 11 Dec): teams are named after their IT partner (Gilbert, Cornelius,
  Jude, Jordan); Team.team_lead is the scraper lead (Dorothy, Damalie, Brivia, Jordan). Both are right and
  stay as they are. Every team name shown must come from Team.display_name, else the team's own name, never
  from the lead or any person (setup.team_label, panel.owner_text). Test teams get a display_name in the
  shared test base (TEST_TEAM_NAMES), as live teams have.
- Search log kept as built (one row per search, 30 days), confirmed by the user.

## G Reports that cross-check
- The preview dialog appears only when a row needs a look (anything but moves forward), so a clean report
  still sends in one click. Rows that can't be sent were already left out and listed by sending.
- Reports vs system compares only days a team sent a report; a missing report is already its own item.
  WhatsApp group and email ticks count whatever the meeting's outcome, as the report ticks them (a no-show
  can still get its group). Companies are compared by their main record, so linked records match.

## H Ops Dashboard
- Data health counts "no name" and "no owner" only for companies being worked (stage past New): an
  untouched pool lead normally has neither, and counting the 7,000 of them made the figure meaningless (12%).
- Data health loads in its own call after the dashboard (the dashboard stays fast); duplicate groups are kept
  5 minutes (cleared by any merge or unlink), the rest 30 s like every heavy total.
- Merge from Data health is the existing link_records (P4: the merged records stay as aliases, a Company Event
  is written); the user confirmed nothing is merged automatically.

## J System health
- Slow calls live in Redis, not a table: an after_request hook runs after Frappe's commit, and a table write
  per slow request would cost the small plan more than it tells us. A deploy or cache clear empties the list.
- Inventory faults are Error Logs with defer_insert (the summary runs in GET requests, whose writes Frappe
  rolls back); a refusal (PermissionError) is normal and is not logged.

## Past reports
- "Late" means first sent after the team lead's cutoff (12:00 UK on the next working day), the same line that
  makes a sent report read only. A late report counts for the day it was about, never the day it was sent.
- Only those who may pick a day (team leads, Operations) get the day switcher and can send a missed day, as
  before; on live every daily reporter is also a team lead.

## Page access (live, 13 Dec)
- A lead checker is only someone with Outreach User and no team role: Team Lead or Daily Reporter makes them a team
  user, with My Work, the company page, Check Leads, the Ops Dashboard (team view), Goals and Reports (their own
  team's, read only). Wins and Teams stay Operations'.
- A Custom Role for a page replaces the page's own roles in Frappe. Every migrate puts the page's own roles back
  into any Custom Role on our pages and inventory's (central/page_access.py); it only adds.
- get_vertex_home never sends anyone to a page Frappe won't open for them: it falls back to the next page they can.

## Fix buttons per category (live, 13 Dec)
- The category says what fixes an item (central/actions.fix_kind). Meeting sequence: Change to New / Add the
  earlier meeting / It's right. Contact details: Fix contact. Duplicates: side by side, Same company — merge /
  Different companies (split again when already joined). Ownership: Keep it / Give to <team> / Take it
  (Operations). No follow-up after meeting: the follow-up buttons. Portal inconsistent: Portal is active / No
  portal yet. Wrong date: a date picker. Policy: the rule and Done. "Resolve with a note" and "Not a problem" sit
  under More.
- A fix finds its record from the item's words (MTG-/ML-/LEAD-/CMP- ids, or the date it names), changes it
  through the answer's Undo record, and writes a Company Event.
- "Incomplete or conflicting contact details" is the team's data, not an ownership question (it matched on
  "conflict"): the owning team now sees and fixes it. "Duplicated outreach" (two teams met one company) stays an
  ownership question for Operations.
- Merging, splitting, and taking a counted portal back are Operations only; a portal with a recorded win must be
  cancelled on the Wins page first.

## Only actions that fit (live, 13 Dec)
- A signed or portal-active company never offers Signed, SLA sent or Not interested (journey, To do card, SLA
  question: "Yes, it is signed" only). Operations alone may record "Partner stopped working with us", under More,
  with a reason: a new read-only Check partner_ended on Outreach Contact (additive, default 0) makes the stage
  Declined; sla_status, wins and their credit stay as they were (P5). Undo (partner_back) clears it.

## My Work speed (live, 13 Dec)
- get_todo was 1.34 s live (5.8 s on the live copy): the person's teams were looked up per item and each item's
  main record read one by one. Both are read once per list now; the card list is also kept 30 s per person and
  dropped the moment any company changes (changes.bump_todo moves a generation on). Live copy, Dorothy: ~0.2 s
  cold, ~0.03–0.05 s cached.
- get_home shares one read of each figure (metrics.shared_reads), reads the portfolio once (and keeps it 30 s,
  cleared by any change), and no longer builds the full "Needs your answer" list (the To do has it): only its
  count. Inventory's Devices line is kept 30 s per person (inventory's summary costs ~0.4 s and has no hook
  into our cache). ~0.55–0.75 s, from 1.3–4.6 s.
- My Work draws placeholders at once (no freeze) and asks for the To do alongside the page.

## Race board (live, 13 Dec; built from the brief's summary, as the full race-board text never arrived)
- Rows by place with 1st–4th badges (gold, silver, bronze, teal), the zone colouring each badge's ring; the pace
  line and goal line as before. On an update rows slide to their new place and bars grow from where they were;
  nothing moves for prefers-reduced-motion.
- A daily goal is that number × the working days of the week or month, also when the day looked at is a
  Saturday (it scaled to 0 before). Other goals scale by working days as before.
- Today with nothing recorded by any team yet shows This week instead, with a line saying so.
- My Work's card is a small race: every team's place badge and colour; only the person's own team has its bar
  (against the pace mark) and numbers, as other teams' figures stay private to Operations.

## Scheduler (live, 13 Dec: the nightly numbers check showed "never")
- The live copy's backup is from 10 Dec, before the numbers check, the re-check and two clean-ups were deployed,
  so it can't show why live said "never". All six Vertex jobs are registered (a test checks hooks against the
  job list). On the live copy the whole nightly job takes ~21 s (check 9 s, recompute of 8,763 companies 12 s).
- The two that read every company (numbers check, re-check) now run on the long queue ("daily_long"), so a slow
  night on the small plan can't hit the default queue's 5-minute limit.
- System health shows the scheduler On, Off or Paused, and each job's last run, how it ended, and its next run,
  so the reason is visible on live itself.

## Race board, checked against the full spec (13 Dec)
- A bar's colour is now against the dashed pace line (goal × share of the working period gone): green on or
  ahead, amber up to 15% behind, red further behind. The place badge's ring keeps the rank colour (bottom red).
- The line under each bar: "9 of 16 today · 3 behind pace" (this week / this month for the other periods).
- Clicking a bar opens the records behind it (that team, the tab's metric, the period); elsewhere on the lane
  opens the team's panel. On My Work the own bar opens the race.
- My Work: "You're 2nd, 3 meetings behind <team above>" (measured in meetings held, the race's first tab);
  "level with" on a tie, "ahead of" when 1st.
