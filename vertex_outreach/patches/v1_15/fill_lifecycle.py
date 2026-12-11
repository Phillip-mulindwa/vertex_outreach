# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Fill each company's lifecycle fields (stage, next step, due date, To do group, WhatsApp group,
last met) from its records, in batches (central/recompute.py). Only those new fields and the dates
last_contacted_on / replied_on (moved later, never earlier) are written; company_status is left as
recorded. No Needs Checking item is closed here: that waits for the re-check preview. Safe to run twice: the second run changes nothing.
Preview first with: bench --site <site> vertex-recompute --dry-run"""

from vertex_outreach.central.recompute import recompute_all


def execute():
	result = recompute_all(log=False, close_items=False)
	print(f"Lifecycle filled: {result['changed']} of {result['companies']} companies changed")
	for field, n in sorted(result["by_field"].items()):
		print(f"  {field}: {n}")
