# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The words the central company database uses, defined once."""

CONTACT = "Outreach Contact"
MEETING_LOG = "Meeting Log"
PARTNER_WIN = "Partner Win"
EVENT = "Company Event"
CHECK = "Needs Checking"
DNC = "Do Not Contact"
DATA_IMPORT = "Vertex Data Import"
TEAM = "Team"

# Permanent IDs: the export's series, continued by the system
COMPANY_SERIES = "CMP-"
MEETING_SERIES = "MTG-"
EVENT_SERIES = "INT-"
ID_DIGITS = 5
EVENT_DIGITS = 6

# Who owns a company
OWNER_TEAM = "Team"
OPERATIONS = "Operations"
UNASSIGNED = "Unassigned"
OWNER_TYPES = (OWNER_TEAM, OPERATIONS, UNASSIGNED)
OPERATIONS_LABEL = "Operations (Mercedes)"

# Why
BASIS_MET = "Met"
BASIS_ASSIGNED = "Assigned"
BASIS_OPERATIONS = "Operations"
BASIS_UNASSIGNED = "Unassigned"
BASIS_MANAGER = "Changed by manager"
BASES = (BASIS_MET, BASIS_ASSIGNED, BASIS_OPERATIONS, BASIS_UNASSIGNED, BASIS_MANAGER)

# Company status: one path, and three side statuses
NEW = "New"
CONTACTED = "Contacted"
REPLIED = "Replied"
MEETING_BOOKED = "Meeting booked"
MET = "Met"
SLA_SENT = "SLA sent"
SLA_SIGNED_STATUS = "SLA signed"
PORTAL_ACTIVE_STATUS = "Portal active"
ACTIVE_PARTNER = "Active partner"
NO_RESPONSE = "No response"
DECLINED = "Declined"
NEEDS_FOLLOW_UP = "Needs follow-up"
STATUS_PATH = (NEW, CONTACTED, REPLIED, MEETING_BOOKED, MET, SLA_SENT, SLA_SIGNED_STATUS, PORTAL_ACTIVE_STATUS,
	ACTIVE_PARTNER)
SIDE_STATUSES = (NO_RESPONSE, DECLINED, NEEDS_FOLLOW_UP)

# The export's relationship_status -> company status. Shown in the dry-run report before any import.
STATUS_MAP = {
	"Active partner": ACTIVE_PARTNER,
	"Onboarded": SLA_SIGNED_STATUS,
	"Awaiting documentation": SLA_SENT,
	"Meeting scheduled": MEETING_BOOKED,
	"Follow-up required": NEEDS_FOLLOW_UP,
	"Unresponsive": NO_RESPONSE,
	"Responded": REPLIED,
	"Contacted": CONTACTED,
	"Requires verification": NEEDS_FOLLOW_UP,
	"Declined": DECLINED,
}
STATUS_MAP_NOTES = {
	"Active partner": "SLA and portal in place",
	"Onboarded": "SLA signed, portal not active yet",
	"Awaiting documentation": "SLA sent or unclear, waiting for the signed copy",
	"Meeting scheduled": "a meeting is booked, none held",
	"Follow-up required": "met or contacted, follow-up needed",
	"Unresponsive": "no reply to outreach",
	"Responded": "the partner replied by email",
	"Contacted": "outbound email only",
	"Requires verification": "weak evidence: needs checking before outreach",
	"Declined": "the partner declined",
}
# Export statuses that put an Operations company on the Operations follow-ups list
OPS_FOLLOW_UP_EXPORT = ("Follow-up required", "Requires verification", "Awaiting documentation")
# The pool shows these first
POOL_FIRST_EXPORT = ("Active partner", "Awaiting documentation")

# Meeting outcomes (Meeting Log.status). "Done" is stored and shown as "Held" everywhere.
HELD = "Done"
NO_SHOW = "No-show"
RESCHEDULED = "Rescheduled"
CANCELLED = "Cancelled"
UPCOMING = "Upcoming"
NOT_RECORDED = "Not recorded"
OUTCOME_LABELS = {HELD: "Held", NO_SHOW: "No-show", RESCHEDULED: "Rescheduled", CANCELLED: "Cancelled",
	UPCOMING: "Upcoming", NOT_RECORDED: "Not recorded"}
NOT_HELD = (NO_SHOW, RESCHEDULED, CANCELLED)
NO_OUTCOME = (UPCOMING, NOT_RECORDED)
OUTCOME_MAP = {
	"Held": HELD,
	"No-show": NO_SHOW,
	"Rescheduled or cancelled": RESCHEDULED,
	"Upcoming": UPCOMING,
	"Today, not yet recorded": NOT_RECORDED,
	"Unknown": NOT_RECORDED,
}

# Export team codes that are never owners
LEGAL_TEAM_ID = "TEAM-LEGAL"
OPS_TEAM_ID = "TEAM-OPS"
LEGAL_LABEL = "Legal"

# Teams and their VA pairs, seeded once (left alone when someone has edited them)
TEAM_SEED = {
	"Team 1": {"export_team_id": "TEAM-RE", "va_team": "Rienette & Elisabeth"},
	"Team 2": {"export_team_id": "TEAM-AS", "va_team": "Ange & Sarah"},
	"Team 3": {"export_team_id": "TEAM-ED", "va_team": "Enari & Danielle"},
	"Team 4": {"export_team_id": "TEAM-CP", "va_team": "Channe & Paige"},
}

# Roles
MANAGER_ROLES = ("Operations Director", "Outreach Manager", "System Manager")
IMPORT_ROLES = ("System Manager", "Operations Director")

POOL_RETURN_DAYS = 7
ATTENTION_HOUR = 10  # UK time, on the next working day

# Needs Checking
SEVERITY_ORDER = {"High": 0, "Medium": 1, "Low": 2}
CHECK_OPEN = "Open"
CHECK_RESOLVED = "Resolved"
CHECK_NOT_A_PROBLEM = "Not a problem"
