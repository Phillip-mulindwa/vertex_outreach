# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Turning what people type into daily reports into clean values.

Pure functions (no database) except where noted, so every case is easy to test. Dates are read
UK day-first: 03/04/2026 is 3 April.
"""

import re
from datetime import date, datetime, time, timedelta

from vertex_outreach.identifiers import normalize_email, normalize_phone

NEW, SECOND, FOLLOW_UP = "New", "Second", "Follow-up"
MEETING_TYPES = (NEW, SECOND, FOLLOW_UP)
HELD, NO_SHOW, RESCHEDULED, CANCELLED = "Held", "No-show", "Rescheduled", "Cancelled"
STATUSES = (HELD, NO_SHOW, RESCHEDULED, CANCELLED)

MEETING_TYPE_SYNONYMS = {
	"new": NEW,
	"first": NEW,
	"1st": NEW,
	"newmeeting": NEW,
	"firstmeeting": NEW,
	"1stmeeting": NEW,
	"initial": NEW,
	"intro": NEW,
	"second": SECOND,
	"2nd": SECOND,
	"secondmeeting": SECOND,
	"2ndmeeting": SECOND,
	"followup": FOLLOW_UP,
	"followupmeeting": FOLLOW_UP,
	"fu": FOLLOW_UP,
	"follow": FOLLOW_UP,
}
STATUS_SYNONYMS = {
	"held": HELD,
	"done": HELD,
	"met": HELD,
	"attended": HELD,
	"completed": HELD,
	"happened": HELD,
	"noshow": NO_SHOW,
	"didntshow": NO_SHOW,
	"didnotshow": NO_SHOW,
	"dns": NO_SHOW,
	"absent": NO_SHOW,
	"rescheduled": RESCHEDULED,
	"resched": RESCHEDULED,
	"moved": RESCHEDULED,
	"postponed": RESCHEDULED,
	"cancelled": CANCELLED,
	"canceled": CANCELLED,
	"cancel": CANCELLED,
}
TRUE_WORDS = {"yes", "y", "true", "t", "1", "x", "✓", "✔", "☑", "done", "signed", "given"}
FALSE_WORDS = {"no", "n", "false", "f", "0", "", "-", "✗", "✘", "none", "na", "n/a", "notyet"}

# Day-first first: a UK sheet's 03/04/2026 is 3 April
DATE_FORMATS = (
	"%d/%m/%Y",
	"%d/%m/%y",
	"%d-%m-%Y",
	"%d-%m-%y",
	"%d.%m.%Y",
	"%d.%m.%y",
	"%Y-%m-%d",
	"%Y/%m/%d",
	"%d %b %Y",
	"%d %B %Y",
	"%d %b %y",
	"%d %B %y",
	"%d-%b-%Y",
	"%d-%b-%y",
	"%d-%B-%Y",
	"%b %d %Y",
	"%B %d %Y",
	"%Y-%m-%d %H:%M:%S",
	"%Y-%m-%dT%H:%M:%S",
	"%d/%m/%Y %H:%M",
	"%d/%m/%Y %H:%M:%S",
)
ORDINAL_RE = re.compile(r"(\d{1,2})(st|nd|rd|th)\b", re.IGNORECASE)
WEEKDAY_RE = re.compile(
	r"^(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)[a-z]*\.?,?\s+", re.IGNORECASE
)
TIME_RE = re.compile(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\s*$", re.IGNORECASE)
EXCEL_EPOCH = date(1899, 12, 30)


def key(value) -> str:
	"""Lower case letters and digits only: ' Follow-Up ' -> 'followup'. Header and synonym matching."""
	return re.sub(r"[^0-9a-z✓✔☑✗✘]", "", str(value if value is not None else "").lower())


def text(value) -> str:
	if value is None:
		return ""
	if isinstance(value, float) and value.is_integer():
		value = int(value)
	if isinstance(value, datetime):
		return value.isoformat(sep=" ")
	return str(value).strip()


def parse_date(value) -> date | None:
	"""A date in any common format, read day-first; None for an empty cell.

	Raises ValueError for text that isn't a date (including 31/02/2026)."""
	if value is None or value == "":
		return None
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	if isinstance(value, int | float) and not isinstance(value, bool):
		# a spreadsheet serial number, as CSV exports of Excel dates sometimes are
		if 20000 < value < 80000:
			return EXCEL_EPOCH + timedelta(days=int(value))
		raise ValueError(f"{text(value)} is not a date")
	raw = text(value)
	if not raw:
		return None
	cleaned = WEEKDAY_RE.sub("", ORDINAL_RE.sub(r"\1", raw)).replace(",", " ")
	cleaned = re.sub(r"\s+", " ", cleaned).strip()
	if re.fullmatch(r"\d{5}(\.0+)?", cleaned):
		return parse_date(float(cleaned))
	for fmt in DATE_FORMATS:
		try:
			return datetime.strptime(cleaned, fmt).date()
		except ValueError:
			continue
	raise ValueError(f"{raw} is not a date (dates are read day first, like 27/11/2026)")


def parse_time(value) -> time | None:
	"""'14:30', '2.30pm', '9am', a spreadsheet time -> time; None when empty or unreadable."""
	if value is None or value == "":
		return None
	if isinstance(value, datetime):
		return value.time().replace(second=0, microsecond=0)
	if isinstance(value, time):
		return value.replace(second=0, microsecond=0)
	if isinstance(value, float) and 0 <= value < 1:  # a fraction of a day
		minutes = round(value * 24 * 60)
		return time(minutes // 60 % 24, minutes % 60)
	raw = text(value)
	# '10:00 - 10:30': the start
	raw = re.split(r"\s*[-–—]\s*", raw)[0]
	m = TIME_RE.match(raw)
	if not m:
		m = re.match(r"^\s*(\d{1,2})[:.](\d{2})[:.]\d{2}\s*$", raw)
		if not m:
			return None
		return time(int(m.group(1)) % 24, int(m.group(2)))
	hour, minute, meridiem = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
	if meridiem == "pm" and hour < 12:
		hour += 12
	if meridiem == "am" and hour == 12:
		hour = 0
	if hour > 23 or minute > 59:
		return None
	return time(hour, minute)


def parse_email(value) -> tuple[str | None, str | None]:
	"""(lower-cased email or None, problem or None)."""
	raw = text(value)
	if not raw:
		return None, None
	email = normalize_email(raw)
	if not email:
		return None, f"{raw} is not a valid email address"
	return email, None


def parse_phone(value, default_region: str | None = None) -> tuple[str | None, str | None]:
	"""(E.164 number or None, problem or None). Excel drops the + of 256772123456, so a long
	number not starting with 0 is read as international."""
	raw = text(value)
	if not raw:
		return None, None
	if re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?[eE][+-]?\d+", raw):
		return None, f"{raw} is in scientific notation, so its last digits are lost"
	phone = normalize_phone(raw, default_region)
	if not phone.e164 and re.fullmatch(r"[1-9]\d{10,14}", re.sub(r"[\s\-()]", "", raw)):
		phone = normalize_phone("+" + re.sub(r"[\s\-()]", "", raw))
	if not phone.e164:
		return None, f"{raw} is not a full international phone number"
	return phone.e164, None


def parse_bool(value) -> tuple[bool, str | None]:
	"""(value, problem or None). Yes/No/Y/N/True/1/✓ and friends; unreadable text is No with a
	problem."""
	if isinstance(value, bool):
		return value, None
	if isinstance(value, int | float):
		return bool(value), None
	raw = text(value).lower()
	compact = re.sub(r"\s+", "", raw)
	if compact in TRUE_WORDS:
		return True, None
	if compact in FALSE_WORDS:
		return False, None
	return False, f"'{text(value)}' is not Yes or No, so it was read as No"


def parse_meeting_type(value) -> str | None:
	"""'2nd', 'second meeting' -> Second; 'f/u', 'follow up' -> Follow-up; None when unknown."""
	return MEETING_TYPE_SYNONYMS.get(key(value))


def parse_status(value) -> str | None:
	return STATUS_SYNONYMS.get(key(value))


def split_headers(value) -> list[str]:
	"""An Import Template Column's accepted headers: one per line or comma separated."""
	return [h.strip() for h in re.split(r"[\n,;]", value or "") if h.strip()]
