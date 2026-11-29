### Vertex Outreach

Outreach lead dedup (email and WhatsApp) and partner blocking for Vertex International Recruitment

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch main
bench install-app vertex_outreach
```

### Leads

An **Outreach Lead** (DocType `Outreach Contact`) is one organisation or person to reach, identified
by its **email**, its **WhatsApp** number (stored as E.164, e.g. `+256772123456`), or both. Each is
unique; at least one is required. Company names are not unique and are never used for matching.
New leads are named `LEAD-#####`; leads created before this keep their email as their name, but
nothing relies on that.

A row is **ALREADY CONTACTED** when its email *or* WhatsApp matches a lead (the result says which).
Other verdicts: **SIGNED PARTNER**, **DO NOT CONTACT** (Unsubscribed / Bounced), **CONFLICT** (the
email is on one lead and the number on another: a manager should review), **EXCLUDED COUNTRY**,
**INVALID** and **FRESH**. A fresh row whose company name matches other leads (case-insensitive)
gets a note such as "2 other leads named Acme".

Statuses: Claimed, Contacted, Replied, In Discussion, Signed Partner, Not Interested,
Unsubscribed, Bounced. Claiming makes a lead **Claimed**; use **Mark as Contacted** on the form or
as a bulk action in the list once you have reached out. A daily job deletes leads still Claimed
and never contacted after 14 days so others can claim them.

**Outreach Settings** holds the release period (0 turns it off) and the excluded countries
(Uganda and South Africa by default). A number from an excluded country, an email on its ccTLD
(`.ug`, `.za`) or a row whose Country column names it is EXCLUDED COUNTRY: it cannot be claimed
and is left out of the clean file of a "New leads to check" upload.

Phone numbers may use spaces, dashes, brackets, a leading `+` or `00`, or be `wa.me` /
`api.whatsapp.com` links. Numbers without a country code need a default country; without one
they are INVALID ("needs country code").

### Checking leads

**Check Leads** (Outreach workspace, or the button on the Outreach Lead list) has two tabs:

- **Check one lead** (the default): Company name, Email, WhatsApp country (remembered per user)
  and WhatsApp number as separate fields, checked as you type. **Check** shows one result card,
  e.g. "ALREADY CONTACTED: matched on WhatsApp +256772123456, by Grace Achieng on 12 Oct 2026,
  company Acme Travel". **Check & Claim** claims a fresh lead as ONE lead with all three, then
  clears the fields.
- **Check many**: paste emails and numbers mixed in any format, choose a default country, then
  **Check**, or **Check & Claim Fresh**. A line with a company, an email and a number becomes one
  lead. **Copy fresh** copies the fresh inputs.

API (Outreach User, Outreach Manager and System Manager):

- `POST /api/method/vertex_outreach.api.check_one` with `company`, `email`, `whatsapp`,
  `whatsapp_country` and `claim` (0/1).
- `POST /api/method/vertex_outreach.api.check_leads` with `text`, `claim` (0/1) and optional
  `default_country`. `vertex_outreach.api.check_emails` (`emails`, `claim`) still works.

### Upload a list

**Upload a list** (DocType `Email Upload`). **Download template** gives an XLSX with the columns
Company, Email, WhatsApp, Country. In CSV/XLSX files with a header row naming an email or WhatsApp
column (common variants such as `E-mail`, `Phone`, `Mobile`, `Organisation`, `Company Name` are
accepted), each row is read as one lead. Other files and sheets are read line by line like Check
Leads. **Default Country** applies to numbers without a country code when the row has no Country.

- **New leads to check** claims the fresh leads and attaches a clean CSV of them.
- **Past contacts (history)** records leads not yet in the system as Contacted, and moves matching
  Claimed leads to Contacted.
- **Signed partners** marks the matching leads Signed Partner (creating them when missing) and
  creates or updates a Signed Partner record per row, including WhatsApp-only rows.

Conflicts are counted and attached as a CSV for a manager to review.

### Signed partners

Partners are kept in the **Signed Partner** list (`SP-#####`; System Manager and Outreach Manager
can edit it, Outreach User can read it), each with an email, a WhatsApp number or both, each
unique. Saving a partner upserts the Outreach Lead matched by email or WhatsApp: it becomes Signed
Partner and gets the organization and any identifier it lacks (an identifier it already holds a
different value for goes on a new Signed Partner lead, so every partner identifier is blocked).
If the email and the number are on two different leads, the save is blocked as a conflict.
Deleting a partner sets its leads back to Contacted.

### Weekly summary

The **Outreach Summary** report shows leads claimed, contacted, replied and signed per user
(credited to the user who claimed or uploaded the lead). The Auto Email Report
**Weekly outreach summary** sends the last 7 days every Monday; it is disabled until you set its
recipients and enable it.

### Bulk import a folder

Every .csv / .xlsx / .xlsm / .pdf / .txt file under the folder (recursively) becomes its own
upload, processed one at a time with a progress line per file:

```bash
bench --site <site> execute vertex_outreach.bulk.import_folder \
  --kwargs "{'path': '/path/to/folder', 'upload_type': 'Past contacts (history)', 'default_country': 'Kenya'}"
```

`upload_type` is `Past contacts (history)` (default), `New leads to check` or `Signed partners`
(the old names still work);
`source` defaults to each file's name.

### Daily reports and the Operations dashboard

Staff with the **Daily Reporter** role upload their daily meetings sheet (XLSX or CSV) as a
**Report Import**; download the ready-made sheet from the form or the "Daily Meetings v1" Import
Template. Columns are matched by header name (any order, case and spaces ignored), each row is
checked, and good rows become a Meeting Log, Partner Wins (SLA signed, portal access given; one
credit per partner and win type, later claims go to "Duplicate claims" for review) and a ToDo for
the next action. Processing runs on the `long` queue; the same file uploaded again is skipped, and
rows re-uploaded with the same date, staff, partner, type and time update their records.

`/app/ops-dashboard` (Operations Dashboard; "Open dashboard" on the Operations workspace) shows
per person per day, week or month: meetings held (New / Second / Follow-up), no-shows, SLAs
signed, portal access given and whether a report came in. Every number opens the records behind
it. Operations Director, Outreach Manager and System Manager see everyone; a Team Lead sees only
the staff whose Staff Profile names them, and everyone in a **Team** they lead. All numbers come
from `vertex_outreach/operations/metrics.py`.
The daily table lists every Active staff member in scope, with "Missing" for anyone without a
report (staff On leave are shown but never missing), missing staff first. Team cards show each
team's SLAs against its active SLA goal for the period shown (or "Default SLA target per team" in
Outreach Settings when it has none), each person with goals gets a status pill, and Needs
attention lists goals below their concern level.

### Teams and goals

Teams are **Team** records (name, team lead, active); Staff Profiles and Import Templates link to
them. A **Vertex Goal** is a target for a team or one person on one metric (meetings held, New,
Second, Follow-up, SLAs signed, portal given, reports submitted) per day, week (Monday to Sunday)
or calendar month, UK time. The Operations Director and Outreach Managers set any goal; a Team
Lead sets goals only for the people they lead. Progress compares the actual (from `metrics.py`)
with what is expected by today (target × working days elapsed ÷ working days in the period):
Met, On pace, Slightly behind (at least 80% of expected), Behind, or Below concern (under the
goal's concern level, pro rata). The people a goal is for get a notification when it is created
and when its target changes. "Copy last period's goals" (Goals page and goal list) copies goals
that ended last period into this one.

- `/app/vertex-goals` (Goals; managers): every current goal by team, with quick add, edit and copy.
- `/app/my-work` (My Work): where Daily Reporters and Team Leads land. Their goals with what is
  needed per working day, their team's goals with their own contribution, buttons to record an
  SLA or portal access, log a meeting or upload a report, and their entries of the last 14 days.

**Record SLA signed / Record portal given** find the company by name, email or WhatsApp across
leads and signed partners, or add it (email or WhatsApp required, matched like every import, so
it is never added twice). The win is a Partner Win credited to whoever records it, with source
Manual and optional evidence and note. Manual and imported wins share one rule: a company is
credited once per win type, and a later claim goes to the duplicate review list only with a
reason. Portal access needs a counted SLA first; a manager may override, and who and why is kept.
Dates can't be in the future, and staff may go back at most 7 days. Staff may change or delete
their own manual wins on the day they entered them; managers anytime. Every change is in the
version history.

Try it with `vertex_outreach/tests/fixtures/daily_report_fixture.xlsx` after creating its staff (never on production):

```bash
bench --site <site> execute vertex_outreach.operations.demo.load
```

#### Every team and Whole company goals

Besides one team or one person, a goal can be for **Every team** (the same metric, period and
target for each active team separately, including teams created later; a team's own goal for the
same metric and period replaces it for that team only) or the **Whole company** (one target
counted from all teams combined). Only the Operations Director and Outreach Managers can set
these, and every team lead is notified. `goals.resolve()` is the one place that decides which goal
applies; progress, My Work, the standings and the dashboard all use it. The dashboard's hero shows
the Whole company SLA goal, or the sum of the teams' goals when there is none.

#### Reports in, working days and the managers' pages

Each team lead reports for the whole team, so "Reports in" counts teams (a team has reported on a
day when any member has a counted row for it), and a missing report names the team after its lead
("Patience's team"). Staff without a team are listed only under "staff without a team". Saturdays
and Sundays (UK) never count as missing; on a weekend "Today" shows Friday's reports with a note.

The rail's Reports, Partner wins (with the duplicate review) and Teams are Vertex pages, and every
manager action opens in place, in a side panel, never a Frappe list or form. Selecting a team in
the standings opens its figures, goals, people and recent entries. The Operations Director and
Outreach Managers land on the Operations Dashboard; team leads and daily reporters on My Work.
Frappe's own workspaces and the Operations workspace are hidden from these roles unless they are
also System Manager. Pages show placeholders at once and fill in; the dashboard, standings and
Goals payloads are cached for 60 seconds (`tests/test_speed.py` prints each API's server time).

#### Team standings

The Operations Dashboard and My Work show a Team standings card (Day / Week / Month, the week by
default). Each team is scored per metric (meetings held, SLAs signed, portal given) as actual ÷
its Team goal pro-rated to the working days so far, capped at 150%; a team without a goal for a
metric shows "—" for it. A goal set for another period is scaled by working days. Overall is the
average of the team's scores; equal scores share a position unless the raw total separates them.
The last place is red and the rest green, except a last-placed team that is on pace, which is
amber. The cap, red places, on-pace level and that exception are in Outreach Settings. My Work
also says where you stand in your own team; only managers who see everyone can see other
people's positions.

### Demo data

```bash
bench --site <site> execute vertex_outreach.demo.load   # replaces any previous demo data
bench --site <site> execute vertex_outreach.demo.clear  # removes only the demo data
```

`load` prints a `try_in_check_leads` text to paste into Check Leads: it shows every verdict,
including a CONFLICT, a match on WhatsApp with a different email and a shared company name.

### Tests

```bash
bench --site <site> run-tests --module vertex_outreach.tests.test_leads
```

### Contributing

The desk helpers (`public/js/check_leads.js`) ship as `vertex_outreach.bundle.js`, so after changing
them run `bench build --app vertex_outreach`. The built file has a content hash in its name, so
browsers pick up the new version instead of a cached copy.


This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/vertex_outreach
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade

### License

mit
