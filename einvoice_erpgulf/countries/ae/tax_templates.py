"""VAT Category on the UAE Item Tax Templates that were made before the field
existed. Without it a zero-rated or exempt line has no category of its own and
the e-invoice is refused.

Only templates whose rate and name leave no doubt are filled, and only when the
field is empty. "NO VAT" can mean zero rated, exempt or out of scope, so
finance sets it.
"""

import frappe
from frappe.utils import flt

UAE = "United Arab Emirates"
STANDARD, ZERO, EXEMPT = "S - Standard rated", "Z - Zero rated", "E - Exempt from tax"


def category_for(name, rates):
	"""The category for a template name and its tax rates, or None when unsure."""
	name, rates = name.upper(), {flt(rate) for rate in rates}
	if rates == {5.0} and "VAT" in name:
		return STANDARD
	if rates == {0.0} and "EXEMPT" in name:
		return EXEMPT
	if rates == {0.0} and "ZERO" in name:
		return ZERO
	return None


def fill_vat_categories():
	"""after_migrate. Returns the templates it filled."""
	if not frappe.db.has_column("Item Tax Template", "custom_vat_category"):
		return []
	companies = frappe.get_all("Company", filters={"country": UAE}, pluck="name")
	templates = frappe.get_all(
		"Item Tax Template",
		filters={"company": ["in", companies], "custom_vat_category": ["is", "not set"]},
		pluck="name",
	)
	filled = []
	for name in templates:
		rates = frappe.get_all("Item Tax Template Detail", filters={"parent": name}, pluck="tax_rate")
		category = category_for(name, rates)
		if category:
			frappe.db.set_value("Item Tax Template", name, "custom_vat_category", category)
			filled.append(name)
	return filled
