# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Store every company's email, WhatsApp number, name, name key, domain and contact points in the form
every lookup compares (central/identity.py), and print how many companies are likely the same. Nothing
is merged or deleted; a value whose normal form another company holds is left as it is and printed.
Safe to run twice: the second run changes nothing.
Preview first with: bench --site <site> vertex-identity --list"""

from vertex_outreach.central import identity


def execute():
	result = identity.normalise(dry_run=False)
	print(f"Identity: normalised {result['changed']} of {result['companies']} companies {result['by_field']}, "
		f"{result['points']} contact points")
	for name, field, value, why in result["left"]:
		print(f"  left as is: {name} {field} {value!r}: {why}")
	dupes = identity.likely_duplicates(limit=0)
	print(f"Likely duplicates (not merged): {dupes['total_groups']} groups, {dupes['companies']} companies, "
		f"{dupes['by_kind']}")
