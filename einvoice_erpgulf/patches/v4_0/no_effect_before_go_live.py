"""Bring field settings on installed sites in line with the fixture.

The settings changed ordinary invoices while e-invoicing was still off.
Only the Custom Field records change, never a table, so a large site can run
this alone with bench execute instead of a full migrate.
"""

import frappe

SETTINGS = {
	"custom_om_credit_note_reason_code": "mandatory_depends_on",
	"custom_skip_validation_for_credit_note": "depends_on",
	# ZATCA ships this field too. A different length rebuilt the table on every migrate.
	"custom_company_country": "length",
}
DOCTYPES = ("Sales Invoice", "Purchase Invoice")


def execute():
	path = frappe.get_app_path("einvoice_erpgulf", "fixtures", "custom_field.json")
	for field in frappe.get_file_json(path):
		setting = SETTINGS.get(field["fieldname"])
		if setting and field["dt"] in DOCTYPES:
			frappe.db.set_value("Custom Field", field["name"], setting, field[setting])

	for doctype in DOCTYPES:
		frappe.clear_cache(doctype=doctype)
