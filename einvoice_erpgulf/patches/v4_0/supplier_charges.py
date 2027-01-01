"""Output VAT debit notes go to the e-invoice portal (core/invoice_roles.py).

Adds the e-invoice transaction type to the Debit Note record, fills it for the
known charges, and adds the new counter to the E-Invoice page. A large site can
run this alone with bench execute instead of a full migrate: the only table it
changes is Debit Note, which has a few rows. It may run twice.
"""

import frappe
from frappe.modules.import_file import import_file_by_path

from einvoice_erpgulf.core.invoice_roles import DEBIT_NOTE
from einvoice_erpgulf.core.setup import install_debit_note_field
from einvoice_erpgulf.countries.ae.supplier_charge import CONTINUOUS, DEBIT_NOTE_TYPE_FIELD, STANDARD, SUMMARY

# From the Grand Hyper tax mapping sheet (use cases 1.5.1.1.2 and 1.6.1.1.2).
# The sheet has no row for Price Drop and Non Return.
TYPES = {
	"Debit Note Rebates M": SUMMARY,
	"Debit Note Prog. Rebates Y": SUMMARY,
	"Debit Note Shelf Rent": CONTINUOUS,
	"Debit Note Listing Fee": CONTINUOUS,
	"Debit Note Promotion": CONTINUOUS,
	"Debit Note Registration": CONTINUOUS,
	"Debit Note Other support": CONTINUOUS,
	"Debit Note-Branding": CONTINUOUS,
	"Debit Note Price Drop": STANDARD,
	"Debit Note Non Return": STANDARD,
}


def execute():
	if install_debit_note_field():
		for name, transaction_type in TYPES.items():
			if frappe.db.exists(DEBIT_NOTE, name) and not frappe.db.get_value(DEBIT_NOTE, name, DEBIT_NOTE_TYPE_FIELD):
				frappe.db.set_value(DEBIT_NOTE, name, DEBIT_NOTE_TYPE_FIELD, transaction_type, update_modified=False)
	for folder, name in (("number_card", "e_invoice_debit_notes_not_submitted"), ("workspace", "e_invoice")):
		import_file_by_path(frappe.get_app_path("einvoice_erpgulf", "e_invoice", folder, name, f"{name}.json"), force=True)
