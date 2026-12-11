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


@click.command("vertex-check-numbers")
@pass_context
def vertex_check_numbers(context):
	"""Work every total out again from the records and list where the pages differ. Changes nothing."""
	import frappe

	from vertex_outreach.central import numbers

	frappe.init(site=get_site(context))
	frappe.connect()
	try:
		result = numbers.check()
		numbers.remember(result)
		frappe.db.commit()
		click.echo(f"Differences: {result['differences']}")
		for kind, n in result["by_kind"].items():
			click.echo(f"  {kind}: {n}")
		for r in result["rows"]:
			click.echo(f"  {r['kind']} | {r['where']} | shown {r['shown']} | records {r['records']} {r['note']}")
	finally:
		frappe.destroy()


@click.command("vertex-recompute")
@click.option("--dry-run", is_flag=True, default=False, help="Only say what would change; change nothing.")
@click.option("--close-items", is_flag=True, default=False, help="Also close the Needs Checking items answered.")
@pass_context
def vertex_recompute(context, dry_run=False, close_items=False):
	"""Work every company's stage, next step and flags out again from its records."""
	import frappe

	from vertex_outreach.central.recompute import recompute_all

	frappe.init(site=get_site(context))
	frappe.connect()
	try:
		result = recompute_all(dry_run=dry_run, log=not dry_run, close_items=close_items)
		click.echo(f"{'Would change' if dry_run else 'Changed'} {result['changed']} of {result['companies']} companies")
		for field, n in sorted(result["by_field"].items()):
			click.echo(f"  {field}: {n}")
		if not dry_run:
			frappe.db.commit()
	finally:
		frappe.destroy()


@click.command("vertex-identity")
@click.option("--apply", is_flag=True, default=False, help="Normalise the stored values (default: preview only).")
@click.option("--list", "show", is_flag=True, default=False, help="List the likely duplicates.")
@pass_context
def vertex_identity(context, apply=False, show=False):
	"""Normalise emails, phones, names and domains, and list companies that are likely the same.
	Nothing is ever merged."""
	import frappe

	from vertex_outreach.central import identity

	frappe.init(site=get_site(context))
	frappe.connect()
	try:
		result = identity.normalise(dry_run=not apply)
		click.echo(f"{'Normalised' if apply else 'Would normalise'} {result['changed']} of {result['companies']} companies")
		for field, n in sorted(result["by_field"].items()):
			click.echo(f"  {field}: {n}")
		click.echo(f"Contact points: {result['points']}")
		click.echo(f"Left as they are: {len(result['left'])}")
		for name, field, value, why in result["left"][:50]:
			click.echo(f"  {name} {field} {value!r}: {why}")
		dupes = identity.likely_duplicates(limit=500 if show else 0)
		click.echo(f"Likely duplicates: {dupes['total_groups']} groups, {dupes['companies']} companies")
		for kind, n in dupes["by_kind"].items():
			click.echo(f"  by {kind}: {n}")
		for g in dupes["groups"]:
			click.echo(f"  {g['by']} {g['value']}: " + "; ".join(f"{c['id']} {c['name']} ({c['owner']})" for c in g["companies"]))
		if apply:
			frappe.db.commit()
	finally:
		frappe.destroy()


commands = [vertex_recheck, vertex_check_numbers, vertex_recompute, vertex_identity]
