"""Save the Company select fields at length 64 before the fixtures sync.

A migrate that failed with MariaDB error 1118 on Company leaves
Company-custom_einvoice_provider saved with length 0 (varchar(140)) and no
column. The next fixtures sync imports an earlier Company field first; that
re-syncs the whole Company table from the saved records and fails again,
before the fixture with length 64 is reached. Setting the saved length here
changes no table; the fixtures sync then adds the column at varchar(64).
"""

import frappe

FIELDS = ("custom_einvoice_provider", "custom_legal_registration_identifier_type")


def execute():
	for fieldname in FIELDS:
		name = frappe.db.get_value("Custom Field", {"dt": "Company", "fieldname": fieldname})
		if name and not frappe.db.get_value("Custom Field", name, "length"):
			frappe.db.set_value("Custom Field", name, "length", 64, update_modified=False)
	frappe.clear_cache(doctype="Company")
