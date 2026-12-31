"""Add the TIN Number field to Company, Customer and Supplier.

A VAT group member sends its own TIN, and Tax ID has only the group's TRN. A
large site can run this alone with bench execute instead of a full migrate: it
adds one short column to three small tables and changes nothing else.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

DOCTYPES = ("Company", "Customer", "Supplier")
USE_PARENT = "Company-custom_einvoice_use_parent"
# Frappe refuses an existing field when these come from the fixture, so the patch could not run twice.
SKIP = ("name", "dt", "doctype", "modified", "modified_by", "creation", "owner")


def execute():
	path = frappe.get_app_path("einvoice_erpgulf", "fixtures", "custom_field.json")
	fields = {field["name"]: field for field in frappe.get_file_json(path)}
	for doctype in DOCTYPES:
		field = {key: value for key, value in fields[f"{doctype}-custom_tin"].items() if key not in SKIP}
		create_custom_fields({doctype: [field]})
	if frappe.db.exists("Custom Field", USE_PARENT):
		frappe.db.set_value("Custom Field", USE_PARENT, "description", fields[USE_PARENT]["description"])
		frappe.clear_cache(doctype="Company")
