# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The central company database: every partner company, its contacts, meetings, SLAs, portals
and follow-ups, each with a permanent ID, where it came from, and who changed what, when and why.

    bench --site <site> execute vertex_outreach.central.import_v2 \\
        --kwargs "{'path': '/home/frappe/vertex_data/v2', 'dry_run': True}"
"""


def import_v2(path: str, dry_run: bool = True, report_path: str | None = None) -> dict:
	"""Import the partner data export from a folder or zip (dry run by default). The report is
	returned, and written as JSON to `report_path` when given."""
	import json

	import frappe

	from vertex_outreach.central import importer

	report = importer.run(path, dry_run=dry_run)
	if not dry_run:
		frappe.db.commit()
	if report_path:
		with open(report_path, "w") as f:
			json.dump(report, f, indent=1, default=str)
	return report
