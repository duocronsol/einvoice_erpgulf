"""Offline tests for core/invoice_roles.py and for the document built from the
roles. Nothing is saved.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.core.test_invoice_roles.run
"""

import itertools
import unittest
from unittest.mock import patch

import frappe
from lxml import etree

from einvoice_erpgulf.core import codes, invoice_roles
from einvoice_erpgulf.core.invoice_roles import InvoiceRoles, Party
from einvoice_erpgulf.core.standards.ubl import builder
from einvoice_erpgulf.countries.ae.pint_ae import NS
from einvoice_erpgulf.countries.ae.profile import PROFILE
from einvoice_erpgulf.countries.ae.providers.covoro.adapter import CovoroAdapter
from einvoice_erpgulf.countries.ae.providers.kgrn.adapter import KgrnAdapter

TICKS = {"Rebate": 1, "Purchase Return": 0}
MISSING = {"Old": ["Phone", "City"], "New": ["City"], "Complete": [], "Sup-Default": ["City"]}


def purchase_invoice(**values):
	return frappe._dict(
		{"doctype": "Purchase Invoice", "name": "INC/CO/27/000001", "company": "Co", "supplier": "Sup", **values}
	)


def charge(**values):
	return purchase_invoice(**{"is_return": 1, "debit_note": "Rebate", **values})


class RolesTestCase(unittest.TestCase):
	provider = CovoroAdapter
	primary_address = None

	def setUp(self):
		def get_value(doctype, name, field):
			return TICKS.get(name) if doctype == "Debit Note" else self.primary_address

		for patcher in (
			patch.object(invoice_roles, "adapter_class", side_effect=lambda _company: self.provider),
			patch.object(frappe.db, "get_value", side_effect=get_value),
			patch.object(invoice_roles, "missing_fields", side_effect=lambda name: MISSING.get(name, [])),
			patch.object(invoice_roles, "get_default_address", side_effect=lambda doctype, name: f"{name}-Default"),
			patch.object(codes, "uom_common_code", return_value=""),  # reads the database when the cache is empty
		):
			patcher.start()
			self.addCleanup(patcher.stop)


class TestRule(RolesTestCase):
	def test_all_three_conditions_are_needed(self):
		for is_return, debit_note in itertools.product((1, 0), ("Rebate", "Purchase Return", None, "Deleted record")):
			doc = purchase_invoice(is_return=is_return, debit_note=debit_note)
			expected = is_return == 1 and debit_note == "Rebate"
			self.assertEqual(InvoiceRoles(doc).is_supplier_charge, expected, (is_return, debit_note))

	def test_the_copy_on_the_invoice_does_not_count(self):
		self.assertFalse(InvoiceRoles(charge(debit_note="Purchase Return", output_vat=1)).is_supplier_charge)
		self.assertTrue(InvoiceRoles(charge(output_vat=0)).is_supplier_charge)

	def test_sales_invoice_is_never_one(self):
		doc = frappe._dict(doctype="Sales Invoice", is_return=1, debit_note="Rebate", company="Co", customer="C")
		roles = InvoiceRoles(doc)
		self.assertFalse(roles.is_supplier_charge or roles.self_billed)
		self.assertTrue(roles.is_credit_note)

	def test_other_providers_stay_as_they_are(self):
		for provider in (KgrnAdapter, None):
			self.provider = provider
			roles = InvoiceRoles(charge())
			self.assertEqual((roles.is_supplier_charge, roles.self_billed, roles.is_credit_note), (False, True, True))


class TestParties(RolesTestCase):
	def test_our_company_sells_on_a_supplier_charge(self):
		roles = InvoiceRoles(charge(billing_address="Co-Billing", supplier_address="Sup-Billing"))
		self.assertEqual(roles.seller, Party("Company", "Co", "Co-Billing"))
		self.assertEqual(roles.buyer, Party("Supplier", "Sup", "Sup-Billing"))
		self.assertFalse(roles.self_billed or roles.is_credit_note)

	def test_empty_addresses_use_the_defaults(self):
		roles = InvoiceRoles(charge())
		self.assertEqual((roles.seller.address, roles.buyer.address), ("Co-Default", "Sup-Default"))

	def test_the_address_with_the_least_missing_data(self):
		buyer = lambda **values: InvoiceRoles(charge(**values)).buyer.address  # noqa: E731
		self.primary_address = "Complete"  # added after the submit
		self.assertEqual(buyer(supplier_address="Old"), "Complete")
		self.assertEqual(buyer(supplier_address="Sup-Billing"), "Sup-Billing")  # complete: it stays
		self.primary_address = "New"
		self.assertEqual(buyer(supplier_address="Old"), "New")  # the message names this one
		self.primary_address = None
		with patch.object(invoice_roles, "get_default_address", return_value=None):
			self.assertIsNone(buyer())

	def test_self_billed_parties(self):
		roles = InvoiceRoles(purchase_invoice(is_return=1, supplier_address="S", billing_address="B"))
		self.assertEqual((roles.seller, roles.buyer), (Party("Supplier", "Sup", "S"), Party("Company", "Co", "B")))
		self.assertTrue(roles.is_credit_note)


class TestDocument(RolesTestCase):
	def build(self, doc, self_billing=False):
		party = {"name": "P", "endpoint_id": "1", "endpoint_scheme": "0235"}
		root = etree.fromstring(builder.build_ubl(doc, PROFILE, party, party, self_billing=self_billing))
		return lambda path: root.findtext(path, namespaces=NS)

	def doc(self, net=-100.0, vat=-5.0, **values):
		row = frappe._dict(idx=1, item_name="REBATE", qty=-1, uom="Nos", rate=abs(net), net_rate=abs(net), net_amount=net)
		tax = frappe._dict(charge_type="Actual", rate=0, tax_amount=vat)
		return charge(
			posting_date="2027-01-31", due_date="2027-01-31", net_total=net, items=[row], taxes=[tax],
			custom_payment_means_codes="1 - Instrument not defined", return_against="INV-1", **values
		)

	def test_a_supplier_charge_is_an_invoice_with_positive_amounts(self):
		get = self.build(self.doc())
		self.assertEqual(get("cbc:InvoiceTypeCode"), "380")
		self.assertEqual(get("cbc:DueDate"), "2027-01-31")
		self.assertIsNone(get("cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID"))
		self.assertEqual(get("cac:TaxTotal/cbc:TaxAmount"), "5.00")
		self.assertEqual(get("cac:LegalMonetaryTotal/cbc:PayableAmount"), "105.00")
		self.assertEqual(get("cac:InvoiceLine/cbc:LineExtensionAmount"), "100.00")
		self.assertEqual(float(get("cac:InvoiceLine/cbc:InvoicedQuantity")), 1)

	def test_a_purchase_return_stays_a_self_billed_credit_note(self):
		doc = self.doc()
		doc.debit_note = "Purchase Return"
		get = self.build(doc, self_billing=True)
		self.assertEqual(get("cbc:CreditNoteTypeCode"), "396")
		self.assertEqual(get("cac:LegalMonetaryTotal/cbc:PayableAmount"), "105.00")

	def test_a_tab_after_the_trn_is_not_sent(self):
		supplier = frappe._dict(name="Sup", supplier_name="Sup", tax_id="100611262500003\t")
		with patch.object(frappe, "get_doc", return_value=supplier):
			info = builder.party_from_customer("Sup", PROFILE, None, doctype="Supplier")
		self.assertEqual((info["tax_id"], info["endpoint_id"]), ("100611262500003", "1006112625"))

	def test_vat_below_one_fils_is_standard_rated(self):
		rate = lambda **values: builder.line_tax(self.doc(**values), frappe._dict(), PROFILE)  # noqa: E731
		self.assertEqual(rate(net=-0.09, vat=0.0), ("S", 5.0))
		self.assertEqual(rate(net=-100.0, vat=0.0), ("S", 0.0))  # refused later: standard rated at 0%
		no_vat_row = self.doc(net=-0.09)
		no_vat_row.taxes = []
		self.assertEqual(builder.line_tax(no_vat_row, frappe._dict(), PROFILE), ("S", 0.0))


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
