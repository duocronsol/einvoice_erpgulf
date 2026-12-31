"""UAE Tax Identification Number (TIN), the electronic address of a party.

The TIN is the first 10 digits of the party's own TRN. A member of a VAT group
has the group's TRN in Tax ID, and the group's TIN must not be used (Ministry
of Finance, Electronic Invoicing Guidelines v1.1, p. 3 and 38). So a member's
own TIN is filled in the TIN Number field of the Company, Customer or Supplier.
"""

import re

import frappe
from frappe import _

from einvoice_erpgulf.core.einvoice_company import EInvoiceCompany

FIELD = "custom_tin"


def tin_from_trn(trn):
	"""The first 10 digits of the 15-digit TRN."""
	return "".join(c for c in (trn or "") if c.isdigit())[:10]


def tin_of(party):
	"""TIN of a Customer or Supplier: the TIN field, else from the Tax ID."""
	return filled_tin(party) or tin_from_trn(party.get("tax_id"))


def filled_tin(party):
	return (party.get(FIELD) or "").strip()


def filled_company_tin(company):
	"""The TIN field of a Company. A branch on its parent's setup has the parent's TIN."""
	own = filled_tin(frappe.get_cached_doc("Company", company))
	setup = EInvoiceCompany(company).setup_company
	return own or (filled_tin(frappe.get_cached_doc("Company", setup)) if setup != company else "")


def company_tin(company, trn=None):
	"""TIN a company logs in with. trn: the TRN on its Provider Settings."""
	tin = filled_company_tin(company)
	if tin:
		return tin
	trn = (trn or frappe.db.get_value("Company", company, "tax_id") or "").strip()
	if frappe.db.count("Company", {"tax_id": trn}) > 1:
		frappe.throw(
			_("Enter the TIN Number on Company {0}. Its TRN {1} is also on other companies, so ERPNext cannot take the TIN from it.").format(
				company, trn
			)
		)
	return tin_from_trn(trn)


def check_branch_tin(company):
	"""A company on its parent's setup sends with the parent's login, which is for one TIN."""
	setup = EInvoiceCompany(company).setup_company
	if setup == company:
		return
	own, parent = (filled_tin(frappe.get_cached_doc("Company", name)) for name in (company, setup))
	if own and own != parent:
		frappe.throw(
			_("{0} uses the e-invoicing setup of {1}, but its TIN {2} is not the TIN of {1} ({3}). It needs its own setup.").format(
				company, setup, own, parent or _("empty")
			)
		)


def validate_tin(doc, method=None):
	"""Company, Customer and Supplier validate."""
	tin = filled_tin(doc)
	if not tin:
		return
	if not re.fullmatch(r"[0-9]{10}", tin):
		frappe.throw(_("TIN Number must have 10 digits. {0} is not a TIN. The 15-digit TRN goes in Tax ID.").format(tin))
	doc.set(FIELD, tin)
