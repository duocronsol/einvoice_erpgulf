"""Set "Standard invoice" on the UAE drafts that have no Invoice Transaction Type Code.

The field is now mandatory. Empty was the standard invoice before, so the
e-invoice of these drafts does not change. Submitted invoices stay as they are:
an empty code is still sent as 00000000.
"""

import frappe

from einvoice_erpgulf.countries.ae.profile import STANDARD_TRANSACTION_TYPE

FIELD = "custom_invoice_transaction_type_code"


def execute():
	companies = frappe.get_all("Company", filters={"country": "United Arab Emirates"}, pluck="name")
	if not companies:
		return
	for doctype in ("Sales Invoice", "Purchase Invoice"):
		if not frappe.db.has_column(doctype, FIELD):
			continue
		frappe.db.set_value(
			doctype,
			{"docstatus": 0, "company": ["in", companies], FIELD: ["is", "not set"]},
			FIELD,
			STANDARD_TRANSACTION_TYPE,
			update_modified=False,
		)
