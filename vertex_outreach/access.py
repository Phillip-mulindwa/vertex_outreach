# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""What a checker (Outreach User without a manager role) sees: the Outreach workspace and Check Leads.

Permissions do the real work (DocType perms, workspace and page roles). The hooks here only keep
the desk from offering what a checker can't or shouldn't use.
"""

import frappe
from frappe.desk.utils import slug

OUTREACH_USER = "Outreach User"
ADMIN_ROLES = ("System Manager", "Outreach Manager")
WORKSPACE_ROLE = "System Manager"
OWN_MODULE = "Vertex Outreach"
# Frappe's fallback when a user may open no other workspace; never listed in the sidebar
FALLBACK_WORKSPACE = "Welcome Workspace"
CHECK_LEADS_PAGE = "check-leads"
CHECK_LEADS_ROUTE = f"/app/{CHECK_LEADS_PAGE}"
MEETING_LOGGER = "Meeting Logger"
# Roles that give a user more of the outreach desk than the Meeting Log
OUTREACH_ROLES = (OUTREACH_USER, *ADMIN_ROLES)
MEETING_LOG_PATH = "meeting-log"
MEETING_LOG_ROUTE = f"/app/{MEETING_LOG_PATH}"
# What the awesome bar ("Search or type a command") still offers a checker
CHECKER_SEARCH = ("Outreach Contact",)
CHECKER_PAGES = ("check-leads", "print")
DAILY_REPORTER = "Daily Reporter"
TEAM_LEAD = "Team Lead"
# Roles that see the whole operation, so land on the desk as usual
SEE_ALL_ROLES = ("Operations Director", "Outreach Manager", "System Manager")
MY_WORK_PAGE = "my-work"
MY_WORK_ROUTE = f"/app/{MY_WORK_PAGE}"
DASHBOARD_PAGE = "ops-dashboard"
DASHBOARD_ROUTE = f"/app/{DASHBOARD_PAGE}"
# land on the Operations Dashboard
MANAGER_ROLES = ("Operations Director", "Outreach Manager")
# use the Vertex pages, so the desk's workspaces (Frappe's own and Operations) are hidden from them,
# unless they are also System Manager
VERTEX_ROLES = (*MANAGER_ROLES, "Team Lead", "Daily Reporter")
# this app's workspace the Vertex pages replace (its lists are the raw Frappe ones)
REPLACED_WORKSPACES = ("Operations",)
# the managers' Vertex pages: team leads and daily reporters use My Work instead and are sent there
MANAGER_PAGES = ("ops-dashboard", "vertex-goals", "vertex-reports", "vertex-wins", "vertex-teams")
# A checker who also sends daily reports may open, besides Check Leads: My Work, their own Report
# Imports and Meeting Logs, and their own goals (read only). Every other operations list, form,
# page and workspace stays closed to them.
OPERATIONS_DOCTYPES = (
	"Report Import",
	"Report Import Row",
	"Partner Win",
	"Import Template",
	"Team",
	"Vertex Goal",
	"Staff Profile",
	"Meeting Log",
)
REPORTING_CHECKER_DOCTYPES = ("Report Import", "Meeting Log", "Vertex Goal")
REPORTING_CHECKER_CREATE = ("Report Import", "Meeting Log")
# records of these open only when the checker may read that one record (their own)
OWN_RECORD_DOCTYPES = REPORTING_CHECKER_DOCTYPES
CHECKER_HIDDEN_WORKSPACES = ("Operations",)


def is_va_reader(user: str | None = None) -> bool:
	"""The VA Manager's read-only access: Check Leads and the company panel."""
	from vertex_outreach.operations.panel import is_va_reader as va

	return va(user)


def is_checker(user: str | None = None) -> bool:
	"""Outreach User without Outreach Manager or System Manager. Administrator never is."""
	user = user or frappe.session.user
	if user == "Administrator":
		return False
	roles = frappe.get_roles(user)
	return OUTREACH_USER in roles and not any(role in roles for role in ADMIN_ROLES)


def is_meeting_logger_only(user: str | None = None) -> bool:
	"""Meeting Logger without Outreach User, Outreach Manager or System Manager: a boss who only
	logs meetings. Administrator never is."""
	user = user or frappe.session.user
	if user == "Administrator":
		return False
	roles = frappe.get_roles(user)
	return MEETING_LOGGER in roles and not any(role in roles for role in OUTREACH_ROLES)


def is_reporting_checker(user: str | None = None) -> bool:
	"""A checker who also sends daily reports (Daily Reporter)."""
	user = user or frappe.session.user
	return is_checker(user) and DAILY_REPORTER in frappe.get_roles(user)


def lands_on_my_work(user: str | None = None) -> bool:
	"""Daily Reporters and Team Leads who don't see the whole operation and aren't checkers.
	(A checker keeps Check Leads, with a shortcut to My Work when also a Daily Reporter.)"""
	user = user or frappe.session.user
	if user == "Administrator" or is_checker(user):
		return False
	roles = frappe.get_roles(user)
	return (DAILY_REPORTER in roles or TEAM_LEAD in roles) and not any(r in roles for r in SEE_ALL_ROLES)


def lands_on_dashboard(user: str | None = None) -> bool:
	"""The Operations Director and Outreach Managers (checkers never are: they have neither)."""
	user = user or frappe.session.user
	if user == "Administrator" or is_checker(user):
		return False
	return not set(MANAGER_ROLES).isdisjoint(frappe.get_roles(user))


def hidden_workspaces(user: str | None = None) -> set[str] | None:
	"""Workspaces kept out of the sidebar of someone who uses the Vertex pages: every workspace from
	another app (Frappe's own) and Operations. None: hide nothing (System Manager sees everything,
	and so does anyone without a Vertex role)."""
	user = user or frappe.session.user
	roles = frappe.get_roles(user)
	if user == "Administrator" or WORKSPACE_ROLE in roles or set(VERTEX_ROLES).isdisjoint(roles):
		return None
	others = frappe.get_all("Workspace", filters={"module": ["!=", OWN_MODULE]}, pluck="name")
	return {*others, FALLBACK_WORKSPACE, *REPLACED_WORKSPACES}


def without_hidden(pages, hidden: set[str] | None):
	if pages is None or not hidden:
		return pages
	return [p for p in pages if (p.get("name") if isinstance(p, dict) else p.name) not in hidden]


def home_route(user: str | None = None) -> str | None:
	"""Where this user lands after logging in, when it isn't the desk's default."""
	if is_checker(user) or is_va_reader(user):
		return CHECK_LEADS_ROUTE
	if lands_on_my_work(user):
		return MY_WORK_ROUTE
	if lands_on_dashboard(user):
		return DASHBOARD_ROUTE
	if is_meeting_logger_only(user):
		return MEETING_LOG_ROUTE
	return None


def restrict_standard_workspaces() -> list[str]:
	"""Give System Manager to every public workspace outside this app that has no roles yet.

	Idempotent. Run by a patch and after every migrate and app install, because syncing a
	workspace from its app resets its roles. Inserts the Has Role rows directly: saving a
	standard workspace in developer mode would export it into its app.
	"""
	workspaces = [
		ws.name
		for ws in frappe.get_all("Workspace", filters={"public": 1}, fields=["name", "module"])
		if ws.module != OWN_MODULE and ws.name != FALLBACK_WORKSPACE
	]
	with_roles = set(
		frappe.get_all(
			"Has Role",
			filters={"parenttype": "Workspace", "parent": ["in", workspaces or [""]]},
			pluck="parent",
		)
	)
	restricted = [ws for ws in workspaces if ws not in with_roles]
	for ws in restricted:
		doc = frappe.get_doc("Workspace", ws)
		doc.append("roles", {"role": WORKSPACE_ROLE}).db_insert()
	if restricted:
		frappe.cache.delete_key("bootinfo")
	return restricted


def after_app_install(app_name: str):
	restrict_standard_workspaces()


def set_login_home_page():
	"""before_request: land checkers on Check Leads, Daily Reporters and Team Leads on My Work and
	Meeting Loggers on the Meeting Log after logging in.

	Frappe sets the login response's home_page after the on_login and on_session_creation hooks,
	but before before_request hooks."""
	if frappe.request.path != "/api/method/login" and frappe.form_dict.get("cmd") != "login":
		return
	if frappe.local.response.get("message") == "Logged In" and (home := home_route()):
		frappe.local.response["home_page"] = home


def trim_checker_boot(bootinfo):
	"""boot_session: keep the awesome bar to the lead list and Check Leads.

	Doesn't change any permission: it stops offering other lists, "New ..." items and pages.
	Meeting Loggers only get the Meeting Log list as the page /app opens."""
	if lands_on_my_work():
		bootinfo["outreach_home"] = MY_WORK_PAGE  # read by checker_routes.js
		# staff upload on My Work and never open the Report Import form (checker_routes.js)
		bootinfo["uploads_on_my_work"] = True
		# nor the managers' pages: their team's place and goal are on My Work
		bootinfo["my_work_only"] = list(MANAGER_PAGES)
		if bootinfo.get("page_info"):
			bootinfo["page_info"] = {k: v for k, v in bootinfo["page_info"].items() if k not in MANAGER_PAGES}
	elif lands_on_dashboard():
		bootinfo["outreach_home"] = DASHBOARD_PAGE
	elif is_meeting_logger_only():
		bootinfo["outreach_home"] = MEETING_LOG_PATH
	hidden = hidden_workspaces()
	if hidden and bootinfo.get("allowed_workspaces") is not None:
		bootinfo["allowed_workspaces"] = without_hidden(bootinfo["allowed_workspaces"], hidden)
	if not is_checker():
		return
	reporting = is_reporting_checker()
	user = bootinfo["user"]
	user["can_search"] = [d for d in user["can_search"] if d in CHECKER_SEARCH]
	user["can_create"] = [d for d in user["can_create"] if d in REPORTING_CHECKER_CREATE] if reporting else []
	# their own User is shared with them; without this the desk opens /app/user
	closed = {"User", *(d for d in OPERATIONS_DOCTYPES if not reporting or d not in REPORTING_CHECKER_DOCTYPES)}
	if not reporting:
		closed.discard("Meeting Log")  # a checker who is also a Meeting Logger keeps it
	user["can_read"] = [d for d in user["can_read"] if d not in closed]
	pages = (*CHECKER_PAGES, MY_WORK_PAGE) if reporting else CHECKER_PAGES
	bootinfo["page_info"] = {name: p for name, p in bootinfo["page_info"].items() if name in pages}
	bootinfo["allowed_workspaces"] = checker_workspaces(bootinfo.get("allowed_workspaces"))
	# read by the route guard in checker_routes.js
	bootinfo["checker_routes"] = checker_routes(bootinfo)
	bootinfo["checker_own_records"] = [slug(d) for d in OWN_RECORD_DOCTYPES if d in user["can_read"]]
	bootinfo["checker_home"] = CHECK_LEADS_PAGE


def checker_workspaces(pages):
	"""The sidebar without the workspaces a checker never opens (Operations, which Daily Reporter
	would otherwise show them)."""
	if pages is None:
		return None
	return [p for p in pages if (p.get("name") if isinstance(p, dict) else p.name) not in CHECKER_HIDDEN_WORKSPACES]


@frappe.whitelist()
def workspace_sidebar_items():
	"""frappe.desk.desktop.get_workspace_sidebar_items, which the desk calls for the sidebar, with
	checker_workspaces applied for checkers."""
	from frappe.desk.desktop import get_workspace_sidebar_items

	items = get_workspace_sidebar_items()
	if is_checker():
		items["pages"] = checker_workspaces(items.get("pages"))
	items["pages"] = without_hidden(items.get("pages"), hidden_workspaces())
	return items


@frappe.whitelist()
def checker_can_open(doctype: str, name: str) -> bool:
	"""For checker_routes.js: may this checker open this one record (one of their own)?"""
	if doctype not in OWN_RECORD_DOCTYPES:
		return False
	return bool(frappe.db.exists(doctype, name)) and bool(frappe.has_permission(doctype, "read", name))


def checker_routes(bootinfo) -> list[str]:
	"""The first /app/<segment> of every route a checker's desk can open: readable DocTypes, pages, workspaces.

	Anything else the desk would look up as a Page, which needs read permission on Page."""
	routes = {slug(d) for d in bootinfo["user"]["can_read"]}
	routes.update(bootinfo["page_info"])
	routes.update(slug(ws["name"]) for ws in bootinfo.get("allowed_workspaces") or [])
	return sorted(routes)


def user_query_conditions(user: str, doctype: str | None = None) -> str:
	"""permission_query_conditions for User: a checker lists only themselves.

	Desk User's select permission on User otherwise lists every user's name."""
	if is_checker(user):
		return f"`tabUser`.`name` = {frappe.db.escape(user)}"
	return ""
