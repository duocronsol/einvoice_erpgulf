"""The UAE e-invoice fields of a supplier charge (core/invoice_roles.py).

Integrations create these invoices with only the booking data. Each Debit Note
record has the transaction type of its charges: a monthly rebate is a summary
invoice, and shelf rent is a continuous supply. Both need a period, and it is the
month of the posting date. A value that somebody entered stays.
"""

import frappe
from frappe.utils import get_first_day, get_last_day, getdate

from einvoice_erpgulf.core.invoice_roles import DEBIT_NOTE
from einvoice_erpgulf.countries.ae import vat_group

TYPE_FIELD = "custom_invoice_transaction_type_code"  # on the invoice
DEBIT_NOTE_TYPE_FIELD = "custom_einvoice_transaction_type"  # on the Debit Note
STANDARD = "XXXXXXXX : Standard invoice"
SUMMARY = "XXX1XXX : Summary tax invoice"
CONTINUOUS = "XXXX1XX : Continuous / repeated supply"
PERIOD_TYPES = (SUMMARY, CONTINUOUS)
MONTHLY = "MTH"
NO_INSTRUMENT = "1 - Instrument not defined"  # a rebate is set off against what we owe the supplier

FIELDS = (
	TYPE_FIELD,
	"from_date",
	"to_date",
	"custom_frequency_billing_code_list",
	"custom_payment_means_codes",
	vat_group.FIELD,
)


def complete(doc):
	"""Fill the empty fields. Returns the changed ones."""
	before = {field: doc.get(field) for field in FIELDS}
	earlier = doc.get_doc_before_save() or frappe._dict()
	vat_group.set_vat_category(doc)
	_set_type(doc, earlier)
	_set_period(doc, earlier)
	if not doc.get("custom_payment_means_codes"):
		doc.set("custom_payment_means_codes", NO_INSTRUMENT)
	return {field: doc.get(field) for field in FIELDS if doc.get(field) != before[field]}


def _set_type(doc, earlier):
	"""Standard is the field's default, so it says nothing about what a user wants."""
	automatic = (None, "", STANDARD, _type_of(earlier.get("debit_note")))
	if doc.get(TYPE_FIELD) in automatic:
		doc.set(TYPE_FIELD, _type_of(doc.debit_note) or STANDARD)
	if doc.get(TYPE_FIELD) == SUMMARY and doc.get(vat_group.FIELD) == vat_group.OUT_OF_SCOPE:
		doc.set(TYPE_FIELD, STANDARD)  # Covoro refuses a summary invoice that is out of scope of VAT


def _set_period(doc, earlier):
	if _has_month_of(doc, earlier.get("posting_date")):  # the posting date changed on a draft
		doc.update({"from_date": None, "to_date": None})
	if doc.get(TYPE_FIELD) not in PERIOD_TYPES or doc.get("from_date") or doc.get("to_date"):
		return
	doc.update({"from_date": get_first_day(doc.posting_date), "to_date": get_last_day(doc.posting_date)})
	if not doc.get("custom_frequency_billing_code_list"):
		doc.set("custom_frequency_billing_code_list", MONTHLY)


def _has_month_of(doc, date):
	if not (date and doc.get("from_date") and doc.get("to_date")) or getdate(date) == getdate(doc.posting_date):
		return False
	return (getdate(doc.from_date), getdate(doc.to_date)) == (get_first_day(date), get_last_day(date))


def _type_of(debit_note):
	return frappe.db.get_value(DEBIT_NOTE, debit_note, DEBIT_NOTE_TYPE_FIELD) if debit_note else None
