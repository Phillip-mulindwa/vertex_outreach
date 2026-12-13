# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""What a checker (Outreach User without a manager role) sees: the Outreach workspace and Check Leads.

Permissions do the real work (DocType perms, workspace and page roles). The hooks here only keep
the desk from offering what a checker can't or shouldn't use.
"""

import frappe
from frappe.desk.utils import slug
from werkzeug.exceptions import HTTPException
from werkzeug.utils import redirect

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
# the managers' pages a team user never opens (the dashboard, goals and reports have a team view)
TEAM_HIDDEN_PAGES = ("vertex-wins", "vertex-teams")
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
VA_MANAGER = "VA Manager"
# the VA Manager's own workspace, when his user record names none
VA_MANAGER_WORKSPACE = "VA Manager"
INVENTORY_ROLES = ("Inventory Manager", "Inventory Approver", "Inventory Clerk", "Inventory Team Lead")
# any of these makes someone an outreach user, so inventory roles alone don't decide their landing
ANY_OUTREACH_ROLE = (*MANAGER_ROLES, TEAM_LEAD, DAILY_REPORTER, VA_MANAGER, OUTREACH_USER, MEETING_LOGGER)
DEVICES_ROUTE = "/app/devices"
# the near-empty pages Frappe would open instead of the user's own: the bare desk, Frappe's welcome
# page and the Outreach workspace (System Managers keep Outreach, it's their admin entry point)
LANDING_ROUTES = ("", "welcome-workspace", "outreach")
SYSTEM_LANDING_ROUTES = ("", "welcome-workspace")


def is_va_reader(user: str | None = None) -> bool:
	"""The VA Manager's read-only access: Check Leads and the company panel."""
	from vertex_outreach.operations.panel import is_va_reader as va

	return va(user)


def is_checker(user: str | None = None) -> bool:
	"""A lead checker only: Outreach User without Outreach Manager or System Manager, and without Team Lead or
	Daily Reporter (a team user who also checks leads keeps the team's pages: My Work, the company page, Check
	Leads, the Ops Dashboard's team view, goals and reports). Administrator never is."""
	user = user or frappe.session.user
	if user == "Administrator":
		return False
	roles = frappe.get_roles(user)
	return OUTREACH_USER in roles and not any(role in roles for role in (*ADMIN_ROLES, TEAM_LEAD, DAILY_REPORTER))


def is_meeting_logger_only(user: str | None = None) -> bool:
	"""Meeting Logger without Outreach User, Outreach Manager or System Manager: a boss who only
	logs meetings. Administrator never is."""
	user = user or frappe.session.user
	if user == "Administrator":
		return False
	roles = frappe.get_roles(user)
	return MEETING_LOGGER in roles and not any(role in roles for role in OUTREACH_ROLES)


def is_reporting_checker(user: str | None = None) -> bool:
	"""No longer exists: a checker who also sends daily reports is a team user (is_checker). Kept for callers."""
	return False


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


def get_vertex_home(user: str | None = None) -> str | None:
	"""The person's own page (_home_route), but never a page they can't open: then the first page of
	FALLBACK_HOMES they can, else the normal desk."""
	user = user or frappe.session.user
	route = _home_route(user)
	if not route or not route.startswith("/app/"):
		return route
	allowed = allowed_pages(user)
	if allowed is None or _page_of(route) in allowed or not frappe.db.exists("Page", _page_of(route)):
		return route  # a workspace or list, not a Page
	return next((f"/app/{p}" for p in FALLBACK_HOMES if p in allowed), None)


FALLBACK_HOMES = ("my-work", "ops-dashboard", "check-leads", "devices")


def _page_of(route: str) -> str:
	return route.removeprefix("/app/").split("/")[0].split("?")[0]


def allowed_pages(user: str) -> set[str] | None:
	"""The pages Frappe lets `user` open (Page roles, or a Custom Role that replaces them); None if unknown."""
	from frappe.boot import get_allowed_pages

	if user != frappe.session.user:
		return None  # Frappe works it out for the person signed in only
	try:
		return set(get_allowed_pages(cache=False))
	except Exception:
		return None


def _home_route(user: str) -> str | None:
	"""The one rule for where someone lands: after logging in, on the bare site address, on /app or
	Frappe's near-empty workspaces, and from the logo. First match wins:

	Operations Director, Outreach Manager -> the Operations Dashboard
	Team Lead, Daily Reporter -> My Work
	System Manager (with none of those) -> the normal desk (None)
	VA Manager -> his own workspace ("VA Manager"), else Check Leads
	inventory roles and no outreach role -> Devices, when vertex_inventory is installed
	Outreach User (the VAs) -> Check Leads
	Meeting Logger -> the Meeting Log
	Administrator, and anyone else -> the normal desk (None)"""
	if user in ("Administrator", "Guest"):
		return None
	roles = set(frappe.get_roles(user))
	if roles & set(MANAGER_ROLES):
		return DASHBOARD_ROUTE
	if roles & {TEAM_LEAD, DAILY_REPORTER}:
		return MY_WORK_ROUTE
	if WORKSPACE_ROLE in roles:
		return None
	if VA_MANAGER in roles:
		return va_manager_home(user)
	if roles & set(INVENTORY_ROLES) and roles.isdisjoint(ANY_OUTREACH_ROLE):
		from vertex_outreach.operations import inventory

		return DEVICES_ROUTE if inventory.installed() else None
	if OUTREACH_USER in roles:
		return CHECK_LEADS_ROUTE
	if MEETING_LOGGER in roles:
		return MEETING_LOG_ROUTE
	return None


def va_manager_home(user: str) -> str:
	"""The VA Manager's workspace as it is set up (his user record's, else "VA Manager"); Check
	Leads if there is none."""
	name = frappe.db.get_value("User", user, "default_workspace") or VA_MANAGER_WORKSPACE
	if frappe.db.exists("Workspace", name):
		return f"/app/{slug(frappe.db.get_value('Workspace', name, 'title') or name)}"
	return CHECK_LEADS_ROUTE


# the older name, used by the tests and other modules
home_route = get_vertex_home


def restrict_standard_workspaces() -> list[str]:
	"""Give System Manager to every public workspace outside this app that has no roles yet.

	Idempotent. Run by a patch and after every migrate and app install, because syncing a
	workspace from its app resets its roles. Inserts the Has Role rows directly: saving a
	standard workspace in developer mode would export it into its app.
	"""
	workspaces = [
		ws.name
		for ws in frappe.get_all("Workspace", filters={"public": 1}, fields=["name", "module"])
		if ws.module != OWN_MODULE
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


def hide_welcome_workspace() -> list[str]:
	"""Frappe's Welcome Workspace (a header and a paragraph) only for System Managers: its roles
	become exactly System Manager. Returns what changed; a second run changes nothing. Inserts and
	deletes the Has Role rows directly, like restrict_standard_workspaces, so nothing is exported."""
	if not frappe.db.exists("Workspace", FALLBACK_WORKSPACE):
		return []
	rows = frappe.get_all("Has Role", filters={"parenttype": "Workspace", "parent": FALLBACK_WORKSPACE},
		fields=["name", "role"])
	changed = []
	for row in rows:
		if row.role != WORKSPACE_ROLE:
			frappe.db.delete("Has Role", {"name": row.name})
			changed.append(f"removed role {row.role}")
	if WORKSPACE_ROLE not in {r.role for r in rows}:
		frappe.get_doc("Workspace", FALLBACK_WORKSPACE).append("roles", {"role": WORKSPACE_ROLE}).db_insert()
		changed.append(f"added role {WORKSPACE_ROLE}")
	if changed:
		frappe.cache.delete_key("bootinfo")
	return changed


def after_app_install(app_name: str):
	restrict_standard_workspaces()


class _Found(HTTPException):
	"""A plain 302 (never a cached permanent redirect: one browser may be shared by two people)."""

	code = 302

	def __init__(self, location: str):
		super().__init__()
		self.location = location

	def get_response(self, environ=None, scope=None):
		return redirect(self.location, 302)


def set_login_home_page():
	"""before_request: send each person to their own page (get_vertex_home).

	- Logging in: Frappe v15 logs in while building the request (HTTPRequest, in init_request), so
	  the login response, with home_page set by LoginManager.set_user_info (the user's
	  default_workspace, else get_default_path() or "/app"), is already there when before_request
	  hooks run; only home_page is replaced. The login page itself still prefers a ?redirect-to=
	  link someone clicked, so those keep working.
	- The bare site address: Frappe would render its "My Account" page for a desk user; a logged-in
	  desk user with a page of their own is sent there instead."""
	request = frappe.request
	if request.path == "/api/method/login" or frappe.form_dict.get("cmd") == "login":
		if frappe.local.response.get("message") == "Logged In" and (home := get_vertex_home()):
			frappe.local.response["home_page"] = home
		return
	if request.method == "GET" and request.path in ("/", "/index") and frappe.session.user != "Guest" \
		and frappe.get_cached_value("User", frappe.session.user, "user_type") == "System User" \
		and (home := get_vertex_home()):
		raise _Found(home)


def trim_checker_boot(bootinfo):
	"""boot_session: keep the awesome bar to the lead list and Check Leads.

	Doesn't change any permission: it stops offering other lists, "New ..." items and pages.
	Meeting Loggers only get the Meeting Log list as the page /app opens.

	vertex_home (the page, without /app/) and vertex_home_from (the routes it replaces) are read
	by checker_routes.js, so /app, Frappe's welcome page and the Outreach workspace open the
	person's own page, and by the logo links."""
	if home := get_vertex_home():
		bootinfo["vertex_home"] = home.removeprefix("/app/")
		system = WORKSPACE_ROLE in frappe.get_roles()
		bootinfo["vertex_home_from"] = list(SYSTEM_LANDING_ROUTES if system else LANDING_ROUTES)
	if lands_on_my_work():
		bootinfo["outreach_home"] = MY_WORK_PAGE  # read by checker_routes.js
		# staff upload on My Work and never open the Report Import form (checker_routes.js)
		bootinfo["uploads_on_my_work"] = True
		# nor the managers' pages: their team's place and goal are on My Work
		bootinfo["my_work_only"] = list(TEAM_HIDDEN_PAGES)
		if bootinfo.get("page_info"):
			bootinfo["page_info"] = {k: v for k, v in bootinfo["page_info"].items() if k not in TEAM_HIDDEN_PAGES}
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
