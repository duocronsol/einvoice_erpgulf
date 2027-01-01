"""Who sells and who buys on an invoice, and whether it is a credit note.

Sales Invoice: our company sells to the customer.
Purchase Invoice: self-billed. The supplier sells to our company.
Supplier charge: a Purchase Invoice with Is Return on and a Debit Note whose
Output VAT is on (rebate, shelf rent, listing fee). ERPNext books it as a
return, but our company sells a service to the supplier. So its e-invoice is a
tax invoice with positive amounts, and not a credit note.

Read the seller, the buyer and "is it a credit note" only through this module.
"""

from typing import NamedTuple

import frappe
from frappe.contacts.doctype.address.address import get_default_address
from frappe.utils import cint

from einvoice_erpgulf.core.party_address import missing_fields
from einvoice_erpgulf.core.registry import adapter_class

DEBIT_NOTE = "Debit Note"  # a DocType of the customer's own app; other sites do not have it


class Party(NamedTuple):
	doctype: str
	name: str
	address: str | None


class InvoiceRoles:
	def __init__(self, doc):
		self.doc = doc
		self.is_supplier_charge = is_supplier_charge(doc)
		self.self_billed = doc.doctype == "Purchase Invoice" and not self.is_supplier_charge
		self.is_credit_note = bool(cint(doc.get("is_return"))) and not self.is_supplier_charge

	@property
	def seller(self):
		if self.self_billed:
			return self._supplier()
		if self.is_supplier_charge:
			return Party("Company", self.doc.company, self.doc.get("billing_address") or self._default_address("Company"))
		return Party("Company", self.doc.company, self.doc.get("company_address"))

	@property
	def buyer(self):
		if self.self_billed:
			return Party("Company", self.doc.company, self.doc.get("billing_address"))
		if self.is_supplier_charge:
			return self._charged_supplier()
		return Party("Customer", self.doc.customer, self.doc.get("customer_address"))

	def _supplier(self):
		return Party("Supplier", self.doc.supplier, self.doc.get("supplier_address"))

	def _charged_supplier(self):
		"""The address with the least missing data. An integration puts the address
		of that day on the invoice, or none. What the e-invoice needs is often filled
		in later, on a new primary address, and a submitted invoice keeps the old one."""
		supplier = self._supplier()
		addresses = filter(
			None,
			(
				supplier.address,
				frappe.db.get_value("Supplier", supplier.name, "supplier_primary_address"),
				self._default_address("Supplier"),
			),
		)
		return supplier._replace(address=min(addresses, key=lambda name: len(missing_fields(name)), default=None))

	def _default_address(self, doctype):
		return get_default_address(doctype, self.doc.get(doctype.lower()))


def is_supplier_charge(doc):
	"""All three: Is Return, a Debit Note, and Output VAT on that Debit Note.

	The tick is read from the Debit Note itself: Output VAT on the invoice is
	a copy, and old invoices have a copy of an earlier setting. A provider that
	cannot send these keeps its own behavior."""
	if doc.doctype != "Purchase Invoice" or not cint(doc.get("is_return")) or not doc.get("debit_note"):
		return False
	if not cint(frappe.db.get_value(DEBIT_NOTE, doc.debit_note, "output_vat")):
		return False
	return sends_supplier_charges(doc.company)


def sends_supplier_charges(company):
	return bool(getattr(adapter_class(company), "SENDS_SUPPLIER_CHARGES", False))
