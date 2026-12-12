# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""What's new (I5): a banner shown once per person after a deploy, with a few plain lines on what changed for
them. Dismissing it is remembered per person and per release (a user default), so the next release shows its
own lines once again."""

import frappe
from frappe import _

RELEASE = "2026-12-ops"
SEEN_KEY = "vo_whats_new_seen"

# role -> lines; a person sees the lines of the first group they belong to
LINES = (
	(("Operations Director", "Outreach Manager"), (
		"The Ops Dashboard now shows follow-up health per team and a Data health card. Every number opens the "
		"companies behind it.",
		"Reports vs system shows where a team's report differs from the records, and why.",
		"Preview re-check lists the items the records already answer. Nothing closes until you say so.",
		"Likely duplicates are listed biggest first, each with a Merge button. Nothing is merged by itself.",
	)),
	(("Team Lead", "Daily Reporter"), (
		"My Work starts with one To do: a card per company with the one next step.",
		"Each company shows its follow-up journey. Next step marks it done and moves the card on.",
		"Another team's company: use Take this company, with a reason, to work it.",
		"Your daily report is checked before sending, with a fix for any row that needs one.",
	)),
	(("VA Manager", "Outreach User"), (
		"Search any company to see where it stands, in one sentence.",
		"Company names in Check Leads open the company, or its status, instead of a form.",
	)),
)


def lines_for(user: str | None = None) -> list[str]:
	roles = set(frappe.get_roles(user or frappe.session.user))
	return next((list(map(_, lines)) for group, lines in LINES if roles & set(group)), [])


def boot(bootinfo):
	"""boot_session: the banner's lines, unless this person has already closed this release's banner."""
	user = frappe.session.user
	if user in ("Guest", "Administrator"):
		return
	if frappe.defaults.get_user_default(SEEN_KEY, user) == RELEASE:
		return
	if lines := lines_for(user):
		bootinfo["vertex_whats_new"] = {"release": RELEASE, "lines": lines}


@frappe.whitelist(methods=["POST"])
def seen(release: str | None = None):
	"""The person closed the banner: never shown again for this release."""
	frappe.defaults.set_user_default(SEEN_KEY, release or RELEASE)
	return {"ok": True}
