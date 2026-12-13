# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The company lifecycle and the follow-up journey, defined once (P2).

Every page, import, report and test reads a company's stage and next step from here. These are pure
functions of a company's facts (see Facts below): no database access, so the rules can be tested and
read on their own. central/recompute.py gathers the facts from the records and stores the results.

Main path, in order:

	New -> Contacted -> Responding -> Met -> Following up -> SLA sent -> SLA signed -> Portal active

Side states: Declined, Do Not Contact, Not a company, Merged.

What moves a company forward (each is a record, never a typed number):

	Contacted     an email or WhatsApp sent (last_contacted_on, an outbound Company Event, Check Leads),
	              or the company status says so
	Responding    they replied (replied_on, an inbound Company Event) or a meeting is booked
	Met           a meeting was held (Meeting Log status Done), or a report row / import says so
	Following up  met, and a follow-up step is done (follow-up email sent, WhatsApp group created,
	              a second meeting)
	SLA sent      SLA status Sent, an "SLA sent" event, or the company status says so
	SLA signed    SLA status Signed or a counted "SLA signed" Partner Win
	Portal active portal status Account activated or a counted "Portal access given" Partner Win

Rules:
- A company is at the furthest stage its evidence supports, and never moves back on its own: the stored
  stage is a floor (furthest(stored, derived)).
- company_status is not derived: it is what was recorded (by hand, an import, the pool) and counts as
  evidence. lifecycle_stage is the derived stage every page reads.
- Only Operations move a company backwards (correct_stage in central/recompute.py), with a reason and a
  Company Event, and only once the evidence that holds it there (a win, a held meeting) is corrected.
- Not a company and Merged always win: those records leave every count.
- Do Not Contact and Declined apply below SLA signed. A signed partner never becomes Declined or
  Do Not Contact by itself ("Not interested" never downgrades a signed company).
- A declined company that later meets us again moves forward on the main path (real progress wins).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

NEW = "New"
CONTACTED = "Contacted"
RESPONDING = "Responding"
MET = "Met"
FOLLOWING_UP = "Following up"
SLA_SENT = "SLA sent"
SLA_SIGNED = "SLA signed"
PORTAL_ACTIVE = "Portal active"
MAIN_PATH = (NEW, CONTACTED, RESPONDING, MET, FOLLOWING_UP, SLA_SENT, SLA_SIGNED, PORTAL_ACTIVE)

DECLINED = "Declined"
DO_NOT_CONTACT = "Do Not Contact"
NOT_A_COMPANY = "Not a company"
MERGED = "Merged"
SIDE_STATES = (DECLINED, DO_NOT_CONTACT, NOT_A_COMPANY, MERGED)
STAGES = MAIN_PATH + SIDE_STATES
# Records that leave every count and search
GONE = (NOT_A_COMPANY, MERGED)

# The existing company_status values (Outreach Contact) -> the stage they are evidence of
COMPANY_STATUS_STAGE = {
	"New": NEW,
	"Contacted": CONTACTED,
	"No response": CONTACTED,
	"Replied": RESPONDING,
	"Meeting booked": RESPONDING,
	"Met": MET,
	"Needs follow-up": None,  # a pool return, not evidence of a stage
	"SLA sent": SLA_SENT,
	"SLA signed": SLA_SIGNED,
	"Portal active": PORTAL_ACTIVE,
	"Active partner": PORTAL_ACTIVE,
	"Declined": DECLINED,
}
# The follow-up journey after a meeting (C1), in order
STEP_EMAIL = "Follow-up email"
STEP_WHATSAPP = "WhatsApp group"
STEP_SECOND = "Second meeting"
STEP_SLA_SENT = "SLA sent"
STEP_SLA_SIGNED = "SLA signed"
STEP_PORTAL = "Portal access"
JOURNEY = (STEP_EMAIL, STEP_WHATSAPP, STEP_SECOND, STEP_SLA_SENT, STEP_SLA_SIGNED, STEP_PORTAL)
OPTIONAL_STEPS = (STEP_SECOND,)

# What the "Next step" button says for each step
NEXT_LABELS = {
	STEP_EMAIL: "Send the follow-up email",
	STEP_WHATSAPP: "Create the WhatsApp group",
	STEP_SLA_SENT: "Send the SLA",
	STEP_SLA_SIGNED: "Chase the signed SLA",
	STEP_PORTAL: "Give portal access",
}

# Due dates (C4), in days
EMAIL_DUE_DAYS = 0
WHATSAPP_DUE_DAYS = 1
SLA_CHASE_DAYS = (3, 7)
COLD_DAYS = 14

# My Work's groups
DUE_TODAY = "Due today"
OVERDUE = "Overdue"
WAITING = "Waiting on partner"
COLD = "Cold"


@dataclass
class Facts:
	"""What the records say about one company (its main record and every record grouped with it)."""

	company_status: str | None = None
	merged: bool = False
	not_a_company: bool = False
	do_not_contact: bool = False
	partner_ended: bool = False  # Operations: "Partner stopped working with us"
	contacted_on: date | None = None  # last outbound contact
	replied_on: date | None = None  # last inbound reply
	meeting_booked: bool = False  # an upcoming meeting
	met_on: date | None = None  # last held meeting
	first_met_on: date | None = None
	held_meetings: int = 0
	follow_up_email_on: date | None = None  # the held meeting it was sent after
	whatsapp_group: bool = False
	sla_sent_on: date | None = None
	sla_signed: bool = False
	portal: bool = False
	snoozed_until: date | None = None
	extra: dict = field(default_factory=dict)


def rank(stage: str | None) -> int:
	"""Position on the main path (-1 for a side state or nothing)."""
	return MAIN_PATH.index(stage) if stage in MAIN_PATH else -1


def furthest(*stages: str | None) -> str:
	"""The furthest main-path stage of those given (New when none)."""
	best = NEW
	for s in stages:
		if rank(s) > rank(best):
			best = s
	return best


def path_stage(f: Facts) -> str:
	"""The furthest main-path stage the evidence supports, ignoring side states."""
	from_status = COMPANY_STATUS_STAGE.get(f.company_status or "")
	if f.portal:
		evidence = PORTAL_ACTIVE
	elif f.sla_signed:
		evidence = SLA_SIGNED
	elif f.sla_sent_on:
		evidence = SLA_SENT
	elif f.met_on and (f.follow_up_email_on or f.whatsapp_group or f.held_meetings > 1):
		evidence = FOLLOWING_UP
	elif f.met_on or f.held_meetings:
		evidence = MET
	elif f.replied_on or f.meeting_booked:
		evidence = RESPONDING
	elif f.contacted_on:
		evidence = CONTACTED
	else:
		evidence = NEW
	return furthest(evidence, from_status if from_status in MAIN_PATH else None)


def stage(f: Facts, stored: str | None = None) -> str:
	"""The company's stage: side states first, then the furthest of the evidence and the stored stage.

	The stored stage is a floor, so nothing moves back on its own. A stored side state (Declined, Do
	Not Contact) is kept until real progress past it is recorded."""
	if f.merged:
		return MERGED
	if f.not_a_company:
		return NOT_A_COMPANY
	if f.partner_ended:
		return DECLINED  # only Operations sets it, with a reason; its wins stay counted
	derived = path_stage(f)
	floor = stored if stored in MAIN_PATH else None
	on_path = furthest(derived, floor)
	if rank(on_path) >= rank(SLA_SIGNED):
		return on_path  # a signed partner is never Declined or Do Not Contact by itself
	if f.do_not_contact:
		return DO_NOT_CONTACT
	if f.company_status == "Declined":
		# company_status is where "they said no" is recorded; real progress after it (a meeting logged)
		# moves company_status on (owner.advance_status), and the company back onto the path
		return DECLINED
	return on_path


def is_forward(current: str | None, new: str) -> bool:
	"""True when moving `current` -> `new` is not a downgrade (side states are not on the path)."""
	if new in SIDE_STATES or current not in MAIN_PATH:
		return True
	return rank(new) >= rank(current)


# The journey after a meeting
# ---------------------------


def steps_done(f: Facts) -> dict[str, bool]:
	"""Which journey steps are done ({step: bool})."""
	return {
		STEP_EMAIL: bool(f.follow_up_email_on) or bool(f.sla_sent_on) or f.sla_signed or f.portal,
		STEP_WHATSAPP: f.whatsapp_group,
		STEP_SECOND: f.held_meetings > 1,
		STEP_SLA_SENT: bool(f.sla_sent_on) or f.sla_signed or f.portal,
		STEP_SLA_SIGNED: f.sla_signed or f.portal,
		STEP_PORTAL: f.portal,
	}


# once the SLA is signed (or the portal is active) the steps before it are optional: never the next step, never
# overdue or due today; the card shows them as quiet "Optional" ticks
BEFORE_SIGNING = (STEP_EMAIL, STEP_WHATSAPP, STEP_SECOND, STEP_SLA_SENT)


def is_optional(f: Facts, step: str) -> bool:
	return step in OPTIONAL_STEPS or (step in BEFORE_SIGNING and (f.sla_signed or f.portal))


def next_step(f: Facts, current_stage: str) -> str | None:
	"""The next journey step to do, or None before a meeting, when done, or for a side state."""
	if current_stage in SIDE_STATES or rank(current_stage) < rank(MET):
		return None
	done = steps_done(f)
	for step in JOURNEY:
		if is_optional(f, step) or done[step]:
			continue
		return step
	return None


def due_date(f: Facts, step: str | None, today: date) -> date | None:
	"""When the step is due: email the day of the meeting, WhatsApp group a day later, the SLA chased 3
	and then 7 days after it was sent. Portal access and sending the SLA follow the WhatsApp group."""
	if not step:
		return None
	met = f.met_on or today
	if step == STEP_EMAIL:
		return met + timedelta(days=EMAIL_DUE_DAYS)
	if step == STEP_WHATSAPP:
		return met + timedelta(days=WHATSAPP_DUE_DAYS)
	if step == STEP_SLA_SIGNED and f.sla_sent_on:
		first, second = SLA_CHASE_DAYS
		chase = f.sla_sent_on + timedelta(days=first)
		return chase if today <= chase else f.sla_sent_on + timedelta(days=second)
	return met + timedelta(days=WHATSAPP_DUE_DAYS)


def is_cold(f: Facts, current_stage: str, today: date) -> bool:
	"""No reply for COLD_DAYS since we last reached out, before an SLA is signed."""
	if current_stage in SIDE_STATES or rank(current_stage) >= rank(SLA_SIGNED) or rank(current_stage) < rank(CONTACTED):
		return False
	last_ours = max(filter(None, [f.contacted_on, f.met_on, f.sla_sent_on, f.follow_up_email_on]), default=None)
	last_theirs = max(filter(None, [f.replied_on, f.met_on]), default=None)
	if not last_ours or (last_theirs and last_theirs >= last_ours):
		return False
	return (today - last_ours).days >= COLD_DAYS


def group_of(f: Facts, current_stage: str, step: str | None, due: date | None, today: date) -> str | None:
	"""My Work's group for the company: Due today, Overdue, Waiting on partner or Cold (None when there
	is nothing to do). Snoozed companies wait until the snooze ends."""
	if f.snoozed_until and f.snoozed_until > today:
		return WAITING if step else None
	if is_cold(f, current_stage, today):
		return COLD
	if not step or not due:
		return None
	if step == STEP_SLA_SIGNED and due > today:
		return WAITING
	if due < today:
		return OVERDUE
	if due == today:
		return DUE_TODAY
	return WAITING


def sentence(current_stage: str) -> str:
	"""A short plain phrase for the stage, used in the status search's one-line summary."""
	return {
		NEW: "Not contacted yet",
		CONTACTED: "Contacted, no reply yet",
		RESPONDING: "Talking to us",
		MET: "Met",
		FOLLOWING_UP: "Met, follow-up under way",
		SLA_SENT: "SLA sent, waiting for the signed copy",
		SLA_SIGNED: "Signed, portal access still to give",
		PORTAL_ACTIVE: "Signed and on the portal",
		DECLINED: "Declined",
		DO_NOT_CONTACT: "Do not contact",
		NOT_A_COMPANY: "Not a company",
		MERGED: "Merged into another company",
	}.get(current_stage, current_stage)


def day_words(day: date | None, today: date) -> str:
	""""today", "yesterday", "tomorrow", else "3 Dec" (P10)."""
	if not day:
		return ""
	if day == today:
		return "today"
	if day == today - timedelta(days=1):
		return "yesterday"
	if day == today + timedelta(days=1):
		return "tomorrow"
	return f"{day.day} {day.strftime('%b')}"
