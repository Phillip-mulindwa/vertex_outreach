# Copyright (c) 2026, Vertex International Recruitment and contributors
# For license information, please see license.txt

"""Reading a pasted list of companies (Send today's report and the paste lists on My Work).

Each line can hold a company name, one or more emails and phone numbers in any order, separated
by tabs (columns copied from Excel or Google Sheets), commas, semicolons, dashes, pipes or spaces.
Emails and phone numbers are found by their patterns; what is left is the company name.
Numbering ("1.", "1)"), bullets, quotes and filler like "meeting with" are taken off; blank lines
and header rows ("Company", "Email", "Phone") are skipped. Lines for the same company (the same
email, phone or name) are merged.

A company is then found by its email first, then its WhatsApp/phone number, then its exact name
(ignoring case, punctuation and words like Ltd); a name alone that fits several companies is a
choice.

Phone numbers are read in the PARTNER's country, never guessed from the team's: a number with its
country code (+254…, 00254…, 254…) is matched as it is; one without (07…, 7…) is matched against
existing companies by its last 9 digits, read in each company's stored country (a company in
another country whose number happens to end the same is never taken). For a new company, a
number without a country code is read in a country written on the line (a "Kenya" column), else
the team's default country (last resort, may be blank); with neither, the preview asks for the
country. The preview shows every number as the international number it was read as."""

import re

import frappe
from frappe import _

from vertex_outreach.contacts import CONTACT, country_name, country_region, find_leads, find_partner_records
from vertex_outreach.identifiers import normalize_email, normalize_phone, organization_key

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# a run of digits with the usual separators inside, 7 to 15 digits in all
PHONE_RE = re.compile(r"(?<![\w@])(?:\+|00)?\d[\d ().-]{5,}\d(?![\w@])")
# "1. ", "12) ", "(3) ", bullets
NUMBERING_RE = re.compile(r"^\s*(?:\(?\d{1,3}[.)]\s+|[-*•·●▪◦‣>]+\s*)")
# tabs, commas, semicolons, pipes, a dash between spaces, or a wide gap
SEPARATORS_RE = re.compile(r"\t|,|;|\||\s+[-–—]\s+|\s{2,}")
QUOTES = "\"'“”‘’`«»"
FILLER_RE = re.compile(r"^(?:(?:had\s+a\s+)?(?:meeting|meetings|call|calls|met|spoke)\s+(?:with\s+)?|with\s+)", re.I)
HEADER_WORDS = {
	"company", "company name", "companies", "name", "names", "organisation", "organization", "school",
	"partner", "email", "emails", "e-mail", "email address", "mail", "phone", "phones", "phone number", "number",
	"whatsapp", "whatsapp number", "mobile", "tel", "telephone", "contact", "contacts", "no", "no.", "#", "s/n",
	"sn", "country",
}
MIN_DIGITS, MAX_DIGITS = 7, 15
LOCAL_DIGITS = 9  # a number without its country code is matched on its last 9 digits


def digits(text: str) -> int:
	return sum(ch.isdigit() for ch in text)


def clean_name(text: str) -> str:
	text = re.sub(r"\s+", " ", text or "").strip(" " + QUOTES + "-–—:.")
	text = FILLER_RE.sub("", text).strip(" " + QUOTES + "-–—:.")
	return text


def parse_line(line: str) -> dict | None:
	"""{"name", "emails", "phones", "line"} for one pasted line; None for a blank or header line."""
	raw = (line or "").strip()
	text = NUMBERING_RE.sub("", raw).strip()
	if not text:
		return None
	parts = [p.strip() for p in SEPARATORS_RE.split(text) if p and p.strip()]
	if parts and all(p.strip(QUOTES + " :").lower() in HEADER_WORDS for p in parts):
		return None  # a header row
	emails, phones, names = [], [], []
	country = None
	for part in parts:
		part = part.strip(QUOTES + " ")
		if len(parts) > 1 and not country and country_of(part):
			country = country_of(part)  # a country column ("Kenya", "UG")
			continue
		for email in EMAIL_RE.findall(part):
			clean = normalize_email(email)
			if clean and clean not in emails:
				emails.append(clean)
		part = EMAIL_RE.sub(" ", part)
		for found in PHONE_RE.findall(part):
			if MIN_DIGITS <= digits(found) <= MAX_DIGITS:
				number = re.sub(r"[^\d+]", "", found)
				if number not in phones:
					phones.append(number)
				part = part.replace(found, " ")
		if name := clean_name(part):
			names.append(name)
	name = clean_name(" ".join(names))
	if not (name or emails or phones):
		return None
	return {"line": raw, "name": name, "emails": emails, "phones": phones, "country": country}


def country_of(text: str | None) -> str | None:
	"""The Country (its name) a text names exactly ("Kenya", "UK", "ug"), else None."""
	text = (text or "").strip(QUOTES + " :.")
	if not text or any(ch.isdigit() for ch in text) or len(text) > 40:
		return None
	region = country_region(text)
	return country_name(region) if region else None


def parse_text(text: str | None) -> tuple[list[dict], int]:
	"""(the parsed lines, how many duplicate lines were merged into an earlier one)."""
	out, seen, merged = [], {}, 0
	for raw in (text or "").splitlines():
		parsed = parse_line(raw)
		if not parsed:
			continue
		keys = [f"e:{e}" for e in parsed["emails"]] + [f"p:{p.lstrip('+')}" for p in parsed["phones"]]
		if not keys and parsed["name"]:
			keys = [f"n:{organization_key(parsed['name']) or parsed['name'].lower()}"]
		earlier = next((seen[k] for k in keys if k in seen), None)
		if earlier is not None:
			merged += 1
			first = out[earlier]
			first["emails"] += [e for e in parsed["emails"] if e not in first["emails"]]
			first["phones"] += [p for p in parsed["phones"] if p not in first["phones"]]
			first["name"] = first["name"] or parsed["name"]
			first["country"] = first.get("country") or parsed.get("country")
			for k in keys:
				seen.setdefault(k, earlier)
			continue
		for k in keys:
			seen[k] = len(out)
		out.append(parsed)
	return out, merged


def team_country(team: str | None) -> str | None:
	"""The team's default country: the last resort for a new company's number without a country
	code (blank: ask for the country instead)."""
	return frappe.db.get_value("Team", team, "country") if team else None


def has_country_code(phone: str) -> bool:
	"""+254…, 00254…, or a long number not starting with 0 (Excel drops the +: 254712345678)."""
	from vertex_outreach.meetings import INTERNATIONAL_RE

	phone = re.sub(r"[^\d+]", "", phone or "")
	return phone.startswith(("+", "00")) or bool(INTERNATIONAL_RE.match(phone))


def read_number(phone: str, country: str | None = None) -> str | None:
	"""The E.164 number for a phone: as it is with a country code, else read in `country`."""
	from vertex_outreach.meetings import clean_number

	if not has_country_code(phone) and not country:
		return None
	try:
		_stored, number = clean_number(phone, None if has_country_code(phone) else country)
	except frappe.ValidationError:
		frappe.clear_messages()
		return None
	return number


def international(number: str | None) -> str:
	"""'+254 712 345678' for an E.164 number, as shown in the preview."""
	import phonenumbers

	if not number:
		return ""
	try:
		return phonenumbers.format_number(phonenumbers.parse(number, None), phonenumbers.PhoneNumberFormat.INTERNATIONAL)
	except phonenumbers.NumberParseException:
		return number


def stored_country(record) -> str | None:
	"""A company's country: the one stored on it, else the one its WhatsApp number is from."""
	country = record.get("country") or record.get("whatsapp_country")
	if country:
		return country
	region = normalize_phone(record.get("whatsapp")).region if record.get("whatsapp") else None
	return country_name(region) if region else None


def local_matches(phone: str) -> tuple[list[dict], list[dict]]:
	"""(leads, signed partners) whose WhatsApp number ends with the number's last 9 digits AND is
	that number read in the company's own stored country."""
	from vertex_outreach.contacts import SIGNED_PARTNER_DOCTYPE
	from vertex_outreach.operations import wins

	tail = re.sub(r"\D", "", phone)[-LOCAL_DIGITS:]
	if len(tail) < LOCAL_DIGITS:
		return [], []
	out = []
	for doctype, fields in ((CONTACT, [*wins.LEAD_FIELDS, "country", "whatsapp_country"]),
		(SIGNED_PARTNER_DOCTYPE, ["name", "email", "whatsapp", "organization", "whatsapp_country"])):
		found = []
		for record in frappe.get_all(doctype, filters={"whatsapp": ["like", f"%{tail}"]},
			fields=list(dict.fromkeys(fields)), limit=20):
			if read_number(phone, stored_country(record)) == record.whatsapp:
				found.append(record)
		out.append(found)
	return out[0], out[1]


def numbers_of(parsed: dict, country: str | None = None) -> list[str]:
	"""The E.164 numbers the line's phones are read as: with a country code as they are, else in
	`country` (the country on the line, a matched company's, or the team's default)."""
	out = []
	for phone in parsed["phones"]:
		number = read_number(phone, parsed.get("country") or country)
		if number and number not in out:
			out.append(number)
	return out


def find(parsed: dict, country: str | None = None) -> list[dict]:
	"""The companies for one parsed line: by email, then WhatsApp/phone (with a country code as it
	is; without, by its last 9 digits in each company's own country), then exact name."""
	from vertex_outreach.operations import wins

	if parsed["emails"]:
		leads = find_leads(parsed["emails"], [], fields=wins.LEAD_FIELDS)[0]
		partners = find_partner_records(parsed["emails"], [])[0]
		for email in parsed["emails"]:
			if email in leads or email in partners:
				return wins.merge_matches([leads[email]] if email in leads else [],
					[partners[email]] if email in partners else [])
	coded = [n for n in (read_number(p) for p in parsed["phones"] if has_country_code(p)) if n]
	if parsed.get("country"):  # a country on the line reads the others too
		coded += [n for n in numbers_of(parsed) if n not in coded]
	if coded:
		leads = find_leads([], coded, fields=wins.LEAD_FIELDS)[1]
		partners = find_partner_records([], coded)[1]
		for number in coded:
			if number in leads or number in partners:
				return wins.merge_matches([leads[number]] if number in leads else [],
					[partners[number]] if number in partners else [])
	for phone in parsed["phones"]:
		if has_country_code(phone):
			continue
		leads, partners = local_matches(phone)
		if leads or partners:
			return wins.merge_matches(leads, partners)
	if parsed["name"]:
		return wins.similar_companies(parsed["name"])
	return []


def understood(parsed: dict, country: str | None = None) -> dict:
	"""What was read on the line, for the preview: name / email / the phone as the international
	number it was read as. A number without a country code and no country to read it in asks for
	one (add.needs_country) instead of guessing; `country` is the team's default (last resort)."""
	numbers = numbers_of(parsed, country)
	unread = [p for p in parsed["phones"] if not read_number(p, parsed.get("country") or country)]
	phone_text = [international(n) for n in numbers] + [_("{0} (country needed)").format(p) for p in unread]
	return {
		"name": parsed["name"],
		"email": ", ".join(parsed["emails"]),
		"phone": ", ".join(phone_text),
		"country": parsed.get("country") or "",
		# the details a new company would be added with
		"add": {
			"company": parsed["name"],
			"email": parsed["emails"][0] if parsed["emails"] else "",
			"whatsapp": numbers[0] if numbers else (parsed["phones"][0] if parsed["phones"] else ""),
			"country": parsed.get("country") or "",
			"needs_country": bool(parsed["phones"]) and not numbers,
		},
	}


@frappe.whitelist()
def countries() -> list[str]:
	"""Every country's name, for the "country needed" box."""
	return frappe.get_all("Country", pluck="name", order_by="name")


def choice_details(match: dict) -> dict:
	"""For a quick pick among several companies: the email domain and the country."""
	email = match.get("email") or ""
	region = normalize_phone(match["whatsapp"]).region if match.get("whatsapp") else None
	return {"domain": email.split("@")[-1] if "@" in email else "", "country": country_name(region) or ""}


def merged_text(merged: int) -> str:
	if not merged:
		return ""
	return _("1 duplicate line merged") if merged == 1 else _("{0} duplicate lines merged").format(merged)


# One pasted list, read and looked up (Send today's report and My Work's paste list)
# -----------------------------------------------------------------------------------

MAX_LINES = 200


def plain(parsed: dict) -> dict:
	"""What a line was read as, sent back with a re-check (a merged line keeps every detail)."""
	return {"name": parsed["name"], "emails": parsed["emails"], "phones": parsed["phones"],
		"country": parsed.get("country") or ""}


def from_client(item: dict) -> dict | None:
	"""A line sent back by the page: its text read again, or what it was read as before (checked
	the same way: valid emails and 7 to 15 digit numbers only)."""
	raw = (item.get("line") or "").strip()
	sent = item.get("parsed")
	if isinstance(sent, dict):
		emails = [e for e in (normalize_email(x) for x in (sent.get("emails") or [])[:10] if isinstance(x, str)) if e]
		phones = [re.sub(r"[^\d+]", "", x) for x in (sent.get("phones") or [])[:10] if isinstance(x, str)]
		phones = [x for x in phones if MIN_DIGITS <= digits(x) <= MAX_DIGITS]
		name = clean_name(str(sent.get("name") or ""))[:140]
		country = country_of(str(sent.get("country") or ""))
		if name or emails or phones:
			return {"line": raw or name or (emails + phones)[0], "name": name, "emails": emails, "phones": phones,
				"country": country}
	return parse_line(raw)


def read(text: str | None = None, lines=None) -> tuple[list[dict], int]:
	"""([{"line", "parsed", "pick"?, "add"?}], merged): a pasted text read line by line (duplicate
	lines merged), or the lines the page sends back (with the user's picks and added details)."""
	if lines:
		items = []
		for item in (frappe.parse_json(lines) if isinstance(lines, str) else lines)[: MAX_LINES + 1]:
			parsed = from_client(item)
			if parsed:
				items.append({**item, "line": (item.get("line") or "").strip() or parsed["line"], "parsed": parsed})
		merged = 0
	else:
		if len((text or "").splitlines()) > MAX_LINES * 3:
			frappe.throw(_("Paste up to {0} companies at a time.").format(MAX_LINES))
		parsed_lines, merged = parse_text(text)
		items = [{"line": p["line"], "parsed": p} for p in parsed_lines]
	if len(items) > MAX_LINES:
		frappe.throw(_("Paste up to {0} companies at a time.").format(MAX_LINES))
	return items, merged


def lookup(item: dict, country: str | None) -> list[dict]:
	"""The companies for one line: the one the user picked, else by email, phone, then name."""
	from vertex_outreach.operations import quick

	pick = item.get("pick") or {}
	if pick.get("lead") or pick.get("signed_partner"):
		return quick.picked(pick)
	return find(item["parsed"], country)


def choice(match: dict) -> dict:
	"""One option of "More than one match": the company, its contact, email domain and country."""
	from vertex_outreach.operations import quick

	return {**quick._choice(match), **choice_details(match)}


def described(item: dict, country: str | None) -> dict:
	"""For the preview: the line, what was understood and how to send it back."""
	return {"line": item["line"], "understood": understood(item["parsed"], country), "parsed": plain(item["parsed"])}

