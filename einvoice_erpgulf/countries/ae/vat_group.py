"""UAE VAT group: a sale between members of one VAT group is out of scope of
VAT. Members share the group TRN, so the rule compares Tax IDs.

Sales Invoice validate sets VAT Category "O - Not subject to VAT" when the
customer's Tax ID is the selling company's TRN. Covoro then sends 480 (81 for
a credit note). The invoice's taxes are not changed. A supplier charge (a
Purchase Invoice that is a sale to the supplier) follows the same rule.
"""

import frappe

from einvoice_erpgulf.core.einvoice_company import EInvoiceCompany

UAE = "United Arab Emirates"
FIELD = "custom_vat_category"
OUT_OF_SCOPE = "O - Not subject to VAT"


def set_vat_category(doc, method=None):
	"""Sales Invoice validate, and supplier charges (countries/ae/supplier_charge.py)."""
	if not doc.meta.has_field(FIELD):
		return
	if in_vat_group(doc.company, *_buyer(doc)):
		doc.set(FIELD, OUT_OF_SCOPE)
	elif doc.get(FIELD) == OUT_OF_SCOPE and _left_vat_group(doc):
		# The customer or company changed on a saved draft: undo the automatic O.
		doc.set(FIELD, doc.meta.get_field(FIELD).default)


def in_vat_group(company, buyer, buyer_type="Customer"):
	"""True when the buyer has the TRN of the selling company, and the
	company e-invoices in the UAE."""
	if not company or not buyer:
		return False
	seller = EInvoiceCompany(company)
	if seller.row.country != UAE or not seller.enabled:
		return False
	trn = _trn(seller.row.tax_id)
	return bool(trn) and trn == _trn(_buyer_trn(buyer, buyer_type))


def _left_vat_group(doc):
	before = doc.get_doc_before_save()
	return bool(before) and in_vat_group(before.company, *_buyer(before))


def _buyer(doc):
	"""(name, DocType). Only a supplier charge comes here as a Purchase Invoice."""
	if doc.get("supplier"):
		return doc.supplier, "Supplier"
	return doc.customer, "Customer"


def _buyer_trn(buyer, buyer_type):
	return frappe.get_cached_value(buyer_type, buyer, "tax_id")


def _trn(value):
	return "".join((value or "").split())
