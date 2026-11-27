"""Generate daily_report_fixture.xlsx: 20 realistic daily-report rows for the Operations import.

Run from the app folder with the bench env python:
	../../env/bin/python vertex_outreach/tests/fixtures/make_daily_report.py

The columns are deliberately in a different order from the template and some use other accepted
names (Staff name, E-mail, Phone, Next step...), because columns are matched by header name.

What is in it (the staff are created by vertex_outreach.operations.demo.load):
- mixed meeting types written many ways (New, first meeting, 2nd, f/u, follow up, New meeting)
- row 13: a duplicate SLA claim (Amina claims Nile Valley, which Chloe signed on row 6)
- row 11: a bad date (31/02/2026)
- row 10: an unknown staff name (Zed Unknown)
- row 5: Lakeview College matched only by its WhatsApp number (no email, a different company
  spelling, and the + lost as Excel does)
- row 4: "Bri" is Brian Mutua's alias
"""

import os
from datetime import datetime, time

from openpyxl import Workbook

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "daily_report_fixture.xlsx")

HEADER = [
	"Staff name",
	"Date",
	"Meeting type",
	"Company",
	"E-mail",
	"Phone",
	"Status",
	"Time",
	"Outcome",
	"SLA",
	"Portal access",
	"Next step",
	"Next step date",
]


def d(day):
	return datetime(2026, 11, day)


# staff, date, type, company, email, phone, status, time, outcome, sla, portal, next, next date
ROWS = [
	("Amina Okello", d(23), "New", "Sunrise Academy", "Info@Sunrise-vo.example ", None, "Held", time(9, 0),
	 "Interested", "No", "No", "Send brochure", d(25)),
	("Amina Okello", d(23), "New", "Green Hills School", "admin@greenhills-vo.example", None, "No-show",
	 time(10, 0), None, None, None, "Reschedule the call", d(24)),
	("Bri", "23/11/2026", "first meeting", "Kilimanjaro Institute", "office@kili-vo.example",
	 "+255 754 123 456", "held", "11:30", "Keen to partner", "n", "n", None, None),
	("Brian Mutua", d(23), "2nd", "Lakeview Coll.", None, 254712000001, "Held", "14:00", "Ready to sign",
	 "Yes", "No", None, None),
	("Chloe Nakato", d(24), "New", "Nile Valley Academy", "hello@nilevalley-vo.example", None, "Held",
	 time(9, 30), "Signed the SLA", "Y", "N", "Set up portal access", d(27)),
	("Chloe Nakato", d(24), "follow up", "Delta Learning", "contact@delta-vo.example", None, "Rescheduled",
	 time(13, 0), None, "N", "N", None, None),
	("Amina Okello", d(24), "Second", "Sunrise Academy", "info@sunrise-vo.example", None, "Held",
	 time(10, 30), "Positive", "No", "No", "Prepare the SLA", d(26)),
	("Amina Okello", "24/11/2026", "New", "Bright Future Centre", "bf@brightfuture-vo.example", None,
	 "Cancelled", time(15, 0), None, None, None, None, None),
	("Zed Unknown", d(24), "New", "Mystery Ltd", "m@mystery-vo.example", None, "Held", time(11, 0),
	 "Interested", "No", "No", None, None),
	("Brian Mutua", "31/02/2026", "New", "Bad Date School", "bad@baddate-vo.example", None, "Held",
	 time(12, 0), None, "No", "No", None, None),
	("Brian Mutua", d(25), "f/u", "Kilimanjaro Institute", "office@kili-vo.example", None, "Held",
	 time(9, 0), "Signed", "✓", "No", None, None),
	("Amina Okello", d(25), "Follow-up", "Nile Valley Academy", "hello@nilevalley-vo.example", None,
	 "Held", time(11, 0), "Says they signed", "Yes", "No", None, None),
	("Chloe Nakato", d(25), "follow-up", "Nile Valley Academy", "hello@nilevalley-vo.example", None,
	 "Held", time(14, 30), "Portal set up", "No", "Yes", None, None),
	("Chloe Nakato", d(25), "New", "Ocean View School", "principal@oceanview-vo.example", None, "No-show",
	 time(15, 0), None, None, None, None, None),
	("Brian Mutua", d(25), "New meeting", "Green Hills School", "admin@greenhills-vo.example", None,
	 "Held", time(10, 0), "Interested", "No", "No", None, None),
	("Amina Okello", d(26), "New", "Sunrise Academy", "info@sunrise-vo.example", None, "Held",
	 time(9, 0), "Wants pricing", "No", "No", None, None),
	("Brian Mutua", d(26), "Second", "Savannah College", "admissions@savannah-vo.example", None, "Held",
	 time(11, 0), "Interested", "No", "No", None, None),
	("Chloe Nakato", d(26), "Follow-up", "Delta Learning", "contact@delta-vo.example", None, "Held",
	 time(13, 30), "Interested", "No", "No", "Send the contract", d(30)),
	("Amina Okello", d(26), "New", "Rift Valley Academy", "rv@riftvalley-vo.example", None, "Held",
	 time(15, 30), "Signed on the call", "Yes", "Yes", None, None),
	("Brian Mutua", d(26), "Follow-up", "Kilimanjaro Institute", "office@kili-vo.example", None,
	 "Rescheduled", time(14, 0), None, "No", "No", "Call back", d(28)),
]


def build(path=PATH):
	wb = Workbook()
	ws = wb.active
	ws.title = "Daily report"
	ws.append(HEADER)
	for row in ROWS:
		ws.append(list(row))
	for r in range(2, len(ROWS) + 2):
		for c in (2, 13):
			ws.cell(row=r, column=c).number_format = "DD/MM/YYYY"
	wb.save(path)
	return path


if __name__ == "__main__":
	print(build())
