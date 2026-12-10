# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""bench commands of this app."""

import click
from frappe.commands import get_site, pass_context


@click.command("vertex-recheck")
@click.option("--dry-run", is_flag=True, default=False, help="Only say what would be closed; change nothing.")
@click.option("--list", "show", is_flag=True, default=False, help="Also list each item with its reason.")
@pass_context
def vertex_recheck(context, dry_run=False, show=False):
	"""Close the open Needs Checking items that the records have already answered."""
	import frappe

	from vertex_outreach.central.recheck import recheck

	site = get_site(context)
	frappe.init(site=site)
	frappe.connect()
	try:
		result = recheck(dry_run=dry_run)
		head = "Would close" if dry_run else "Closed"
		click.echo(f"Open items: {result['open']}")
		click.echo(f"{head}: {result['closing'] if dry_run else len(result['closed'])}")
		click.echo("By kind:")
		for kind, n in result["by_kind"].items():
			click.echo(f"  {kind}: {n}")
		click.echo("By reason:")
		for reason, n in result["by_reason"].items():
			click.echo(f"  {reason}: {n}")
		if show:
			for item in result["items"]:
				click.echo(f"  {item['name']}  {item['kind']}  {item['company']}: {item['reason']}")
	finally:
		frappe.destroy()


commands = [vertex_recheck]
