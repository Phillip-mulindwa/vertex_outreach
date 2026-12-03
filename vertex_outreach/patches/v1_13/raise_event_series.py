# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Start the INT- series of timeline events after the partner data export's interaction IDs, so
no live event takes a number the import needs. Idempotent."""

from vertex_outreach.central.constants import EVENT_SERIES
from vertex_outreach.central.ids import raise_series

# the partner data export (v2) numbers interactions up to INT-007448
EXPORT_LAST_EVENT = 7448


def execute():
	raise_series(EVENT_SERIES, EXPORT_LAST_EVENT)
