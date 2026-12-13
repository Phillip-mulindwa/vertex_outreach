app_name = "vertex_outreach"
app_title = "Vertex Outreach"
app_publisher = "Vertex International Recruitment"
app_description = "Outreach email dedup and partner blocking for Vertex International Recruitment"
app_email = "p.mulindwa@alustudent.com"
app_license = "mit"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "vertex_outreach",
# 		"logo": "/assets/vertex_outreach/logo.png",
# 		"title": "Vertex Outreach",
# 		"route": "/vertex_outreach",
# 		"has_permission": "vertex_outreach.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# Scoped under .vertex-ui: the Operations Dashboard, My Work, Goals and the win dialogs only
app_include_css = "vertex_ui.bundle.css"
app_include_js = "vertex_outreach.bundle.js"

# include js, css files in header of web template
# web_include_css = "/assets/vertex_outreach/css/vertex_outreach.css"
# web_include_js = "/assets/vertex_outreach/js/vertex_outreach.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "vertex_outreach/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "vertex_outreach/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "vertex_outreach.utils.jinja_methods",
# 	"filters": "vertex_outreach.utils.jinja_filters"
# }

# Installation
# ------------

before_install = "vertex_outreach.install.ensure_role"
before_migrate = "vertex_outreach.install.ensure_role"
after_migrate = "vertex_outreach.install.after_migrate"
after_app_install = "vertex_outreach.access.after_app_install"
after_install = "vertex_outreach.install.after_install"

# Checkers' awesome bar
# the inventory flag runs after the trim, so it sees the pages the user keeps
boot_session = ["vertex_outreach.access.trim_checker_boot", "vertex_outreach.operations.inventory.boot",
	"vertex_outreach.central.whats_new.boot"]
# the sidebar the desk loads leaves out what checkers never open
override_whitelisted_methods = {
	"frappe.desk.desktop.get_workspace_sidebar_items": "vertex_outreach.access.workspace_sidebar_items",
}

# Uninstallation
# ------------

# before_uninstall = "vertex_outreach.uninstall.before_uninstall"
# after_uninstall = "vertex_outreach.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "vertex_outreach.utils.before_app_install"
# after_app_install = "vertex_outreach.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "vertex_outreach.utils.before_app_uninstall"
# after_app_uninstall = "vertex_outreach.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "vertex_outreach.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

permission_query_conditions = {
	"User": "vertex_outreach.access.user_query_conditions",
	# Team Leads see their own team's records only
	"Meeting Log": "vertex_outreach.operations.scope.meeting_log_conditions",
	"Partner Win": "vertex_outreach.operations.scope.partner_win_conditions",
	"Report Import Row": "vertex_outreach.operations.scope.import_row_conditions",
	# staff see their own and their team's goals
	"Vertex Goal": "vertex_outreach.operations.goals.goal_query_conditions",
	# team users read and write their own team's company records only (P8)
	"Outreach Contact": "vertex_outreach.operations.scope.company_conditions",
	"Needs Checking": "vertex_outreach.operations.scope.check_conditions",
	"Company Event": "vertex_outreach.operations.scope.event_conditions",
}
has_permission = {
	"Meeting Log": "vertex_outreach.operations.scope.meeting_log_permission",
	"Partner Win": "vertex_outreach.operations.scope.partner_win_permission",
	"Report Import Row": "vertex_outreach.operations.scope.import_row_permission",
	"Vertex Goal": "vertex_outreach.operations.goals.goal_permission",
	"Outreach Contact": "vertex_outreach.operations.scope.company_permission",
	"Needs Checking": "vertex_outreach.operations.scope.check_permission",
	"Company Event": "vertex_outreach.operations.scope.event_permission",
}
# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# Every change updates every number: one shared after-change hook (central/changes.py)
_CHANGES = "vertex_outreach.central.changes."
doc_events = {
	# a renamed person: every cached list of people and teams is read again (credited_to, team labels)
	"User": {"after_rename": "vertex_outreach.operations.metrics.clear_cache",
		# disabled in the desk: the person leaves as from the Teams page (central/leaving.py)
		"on_update": "vertex_outreach.central.leaving.on_user_update"},
	# after_delete, not on_trash: the record is gone when the company is worked out again
	"Outreach Contact": {"on_update": _CHANGES + "on_company", "after_delete": _CHANGES + "on_company"},
	"Meeting Log": {"on_update": _CHANGES + "on_meeting", "after_delete": _CHANGES + "on_meeting"},
	"Partner Win": {"on_update": _CHANGES + "on_win", "after_delete": _CHANGES + "on_win"},
	"Company Event": {"after_insert": _CHANGES + "on_event", "after_delete": _CHANGES + "on_event"},
	"Needs Checking": {"on_update": _CHANGES + "on_check"},
}

scheduler_events = {
	"daily": [
		"vertex_outreach.contacts.release_stale_claims",
		# companies assigned from the follow-up pool with no contact in 7 days go back to it
		"vertex_outreach.central.pool.daily",
		# searches are kept 30 days (F4)
		"vertex_outreach.central.status.clean_search_log",
		# drafts of reports already sent (a late autosave) are deleted
		"vertex_outreach.operations.daily_report.clear_sent_drafts",
	],
	# the long queue (no 5-minute limit) for the two that read every company: safe on a small plan
	"daily_long": [
		# Needs Checking items the records have already answered: closed only while Auto re-check is on,
		# otherwise previewed (central/recheck.py)
		"vertex_outreach.central.recheck.daily",
		# every total checked against the records, then every company worked out for the new day
		"vertex_outreach.central.numbers.nightly",
	],
}

# scheduler_events = {
# 	"all": [
# 		"vertex_outreach.tasks.all"
# 	],
# 	"daily": [
# 		"vertex_outreach.tasks.daily"
# 	],
# 	"hourly": [
# 		"vertex_outreach.tasks.hourly"
# 	],
# 	"weekly": [
# 		"vertex_outreach.tasks.weekly"
# 	],
# 	"monthly": [
# 		"vertex_outreach.tasks.monthly"
# 	],
# }

# Testing
# -------

# tests refuse to run on any site but tests.localhost
before_tests = "vertex_outreach.tests.guard.only_on_test_site"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "vertex_outreach.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "vertex_outreach.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
before_request = ["vertex_outreach.central.system_health.start_timer", "vertex_outreach.access.set_login_home_page"]
# calls over a second go on System health's list (central/system_health.py)
after_request = ["vertex_outreach.central.system_health.note_slow"]
# after_request = ["vertex_outreach.utils.after_request"]

# Job Events
# ----------
# before_job = ["vertex_outreach.utils.before_job"]
# after_job = ["vertex_outreach.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"vertex_outreach.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }
