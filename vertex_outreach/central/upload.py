# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""The Import data page (System Manager, Operations Director): upload the partner data export zip
or a team sheet update (.xlsx), kept as a private file; run a dry run as a background job and read
its report; then run the import (or apply the team sheet) as a background job. After it succeeds
the file is deleted; only the report is kept."""

import json

import frappe
from frappe import _
from frappe.utils import now_datetime

from vertex_outreach.central.constants import DATA_IMPORT, IMPORT_ROLES

QUEUE = "long"
EXPORT, TEAM_SHEET = "Partner data export", "Team sheet update"
KINDS = (EXPORT, TEAM_SHEET)
TIMEOUT = 60 * 60


def only_importers():
	if frappe.session.user != "Administrator" and set(IMPORT_ROLES).isdisjoint(frappe.get_roles()):
		raise frappe.PermissionError(_("Only a System Manager or the Operations Director can import data."))


def _file_path(doc) -> str:
	if not doc.file:
		frappe.throw(_("Upload the team sheet first.") if doc.kind == TEAM_SHEET else _("Upload the export zip first."))
	file = frappe.get_doc("File", {"file_url": doc.file, "attached_to_doctype": DATA_IMPORT,
		"attached_to_name": doc.name})
	if not file.is_private:
		file.is_private = 1
		file.save(ignore_permissions=True)
	return file.get_full_path()


@frappe.whitelist()
def list_imports() -> list[dict]:
	only_importers()
	rows = frappe.get_all(DATA_IMPORT, fields=["name", "kind", "status", "file", "file_deleted", "dry_run_by", "dry_run_on",
		"imported_by", "imported_on", "creation", "error_log"], order_by="creation desc", limit=20)
	for r in rows:
		r["has_dry_run"] = bool(frappe.db.get_value(DATA_IMPORT, r.name, "dry_run_report"))
		r["has_import"] = bool(frappe.db.get_value(DATA_IMPORT, r.name, "import_report"))
	return rows


@frappe.whitelist()
def get_report(name: str, which: str = "dry_run") -> dict:
	only_importers()
	field = "import_report" if which == "import" else "dry_run_report"
	text = frappe.db.get_value(DATA_IMPORT, name, field)
	return json.loads(text) if text else {}


@frappe.whitelist(methods=["POST"])
def new_import(kind: str = EXPORT) -> dict:
	only_importers()
	if kind not in KINDS:
		frappe.throw(_("Choose what you are uploading."))
	doc = frappe.get_doc({"doctype": DATA_IMPORT, "status": "Uploaded", "kind": kind}).insert()
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def start(name: str, dry_run: int | str = 1) -> dict:
	only_importers()
	dry = bool(int(dry_run))
	doc = frappe.get_doc(DATA_IMPORT, name)
	if doc.status in ("Dry run queued", "Dry run running", "Import queued", "Importing"):
		frappe.throw(_("This import is already running."))
	if not dry and doc.status not in ("Dry run done",):
		frappe.throw(_("Run a dry run and read its report first."), title=_("Dry run first"))
	if doc.status == "Imported":
		frappe.throw(_("This file has been imported already."))
	_file_path(doc)
	doc.db_set("status", "Dry run queued" if dry else "Import queued")
	frappe.enqueue("vertex_outreach.central.upload.run_job", queue=QUEUE, timeout=TIMEOUT, name=name, dry_run=dry,
		user=frappe.session.user, enqueue_after_commit=True)
	if dry:
		return {"message": _("Dry run started.")}
	return {"message": _("Applying the team sheet.") if doc.kind == TEAM_SHEET else _("Import started.")}


def run_job(name: str, dry_run: bool, user: str):
	from vertex_outreach.central import importer, team_sheet

	frappe.set_user(user)
	doc = frappe.get_doc(DATA_IMPORT, name)
	doc.db_set("status", "Dry run running" if dry_run else "Importing")
	frappe.db.commit()
	try:
		runner = team_sheet.run if doc.kind == TEAM_SHEET else importer.run
		report = runner(_file_path(doc), dry_run=dry_run)
	except Exception:
		frappe.db.rollback()
		doc.db_set({"status": "Failed", "error_log": frappe.get_traceback()})
		frappe.db.commit()
		return
	text = json.dumps(report, default=str)
	if dry_run:
		doc.db_set({"status": "Dry run done", "dry_run_report": text, "dry_run_by": user,
			"dry_run_on": now_datetime(), "error_log": None})
	else:
		doc.db_set({"status": "Imported", "import_report": text, "imported_by": user, "imported_on": now_datetime(),
			"error_log": None})
		delete_file(doc)
	frappe.db.commit()


def delete_file(doc):
	"""After a successful import only the report is kept."""
	for f in frappe.get_all("File", filters={"attached_to_doctype": DATA_IMPORT, "attached_to_name": doc.name},
		pluck="name"):
		frappe.delete_doc("File", f, ignore_permissions=True, force=True)
	doc.db_set({"file": None, "file_deleted": 1})
