"""Document-level rules of Covoro's XML, each one from a refusal by the sandbox
or a wrong amount found on 2026-12-23. Offline: no invoice, no network.

    bench --site <site> execute einvoice_erpgulf.countries.ae.providers.covoro.test_covoro_document.run
"""

import unittest
from unittest.mock import patch

import frappe

from einvoice_erpgulf.core.standards.ubl.builder import line_tax
from einvoice_erpgulf.countries.ae import pint_ae
from einvoice_erpgulf.countries.ae.pint_ae import NS
from einvoice_erpgulf.countries.ae.profile import PROFILE
from einvoice_erpgulf.countries.ae.providers.covoro import covoro_document as cd
from einvoice_erpgulf.countries.ae.providers.covoro.covoro_xml import _apply_tax_rules, _apply_type_code
from einvoice_erpgulf.countries.ae.tax_templates import category_for

XML = """<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="{cac}" xmlns:cbc="{cbc}">
<cbc:ProfileExecutionID>{flags}</cbc:ProfileExecutionID><cbc:ID>T-1</cbc:ID>
<cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode><cbc:DocumentCurrencyCode>AED</cbc:DocumentCurrencyCode>
<cac:AccountingCustomerParty><cac:Party>{endpoint}</cac:Party></cac:AccountingCustomerParty>
<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode></cac:PaymentMeans>
<cac:TaxTotal><cbc:TaxAmount currencyID="AED">{tax}</cbc:TaxAmount><cac:TaxSubtotal><cac:TaxCategory><cbc:ID>{cat}</cbc:ID>
<cbc:Percent>{rate}</cbc:Percent><cbc:TaxExemptionReasonCode>DL8.46.2</cbc:TaxExemptionReasonCode></cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal>
<cac:LegalMonetaryTotal><cbc:TaxExclusiveAmount currencyID="AED">{net}</cbc:TaxExclusiveAmount>
<cbc:TaxInclusiveAmount currencyID="AED">{gross}</cbc:TaxInclusiveAmount></cac:LegalMonetaryTotal>
<cac:InvoiceLine><cbc:ID>1</cbc:ID><cbc:InvoicedQuantity>{qty}</cbc:InvoicedQuantity>
<cbc:LineExtensionAmount currencyID="AED">{net}</cbc:LineExtensionAmount>
<cac:Item><cac:ClassifiedTaxCategory><cbc:ID>{cat}</cbc:ID><cbc:Percent>{rate}</cbc:Percent></cac:ClassifiedTaxCategory></cac:Item>
<cac:Price><cbc:PriceAmount currencyID="AED">1</cbc:PriceAmount><cac:AllowanceCharge><cbc:BaseAmount currencyID="AED">1</cbc:BaseAmount></cac:AllowanceCharge></cac:Price>
<cac:ItemPriceExtension><cbc:Amount currencyID="AED">{gross}</cbc:Amount><cac:TaxTotal><cbc:TaxAmount currencyID="AED">{tax}</cbc:TaxAmount></cac:TaxTotal></cac:ItemPriceExtension>
</cac:InvoiceLine></Invoice>"""


def document(flags="00000000", cat="S", rate="5", net="100.00", tax="5.00", gross="105.00", qty="1", endpoint=True):
	endpoint = '<cbc:EndpointID schemeID="0235">1006112625</cbc:EndpointID>' if endpoint else ""
	return pint_ae.parse_xml(
		XML.format(cac=NS["cac"], cbc=NS["cbc"], flags=flags, cat=cat, rate=rate, net=net, tax=tax, gross=gross, qty=qty, endpoint=endpoint).encode()
	)


def invoice(**values):
	doc = frappe._dict(doctype="Sales Invoice", customer="C", company="Co", currency="AED", conversion_rate=1,
		net_total=100, total_taxes_and_charges=5, grand_total=105)
	doc.update(values)
	return doc


class TestDocument(unittest.TestCase):
	def refused(self, text, fn, *args):
		with self.assertRaisesRegex(frappe.ValidationError, text):
			fn(*args)
		frappe.clear_messages()

	def test_amounts_must_match_the_invoice(self):
		cd.check_against_invoice(document(), invoice())
		cd.check_against_invoice(document(), invoice(net_total=-100, total_taxes_and_charges=-5, grand_total=-105))
		self.refused("does not match", cd.check_against_invoice, document(), invoice(total_taxes_and_charges=20, grand_total=120))
		self.refused("standard rated", cd.check_against_invoice, document(rate="0"), invoice())

	def test_foreign_currency(self):
		root = document(tax="10.00")
		cd._apply_currency(root, invoice(currency="USD", conversion_rate=3.6725))
		self.assertEqual(root.findtext("cbc:DocumentCurrencyCode", namespaces=NS), "USD")
		self.assertEqual(root.findtext("cbc:TaxCurrencyCode", namespaces=NS), "AED")
		self.assertEqual(float(root.findtext("cac:TaxExchangeRate/cbc:CalculationRate", namespaces=NS)), 3.6725)
		totals = root.findall("cac:TaxTotal/cbc:TaxAmount", NS)
		self.assertEqual([(t.text, t.get("currencyID")) for t in totals], [("10.00", "USD"), ("36.73", "AED")])  # half up
		self.assertEqual(root.find("cac:InvoiceLine/cac:ItemPriceExtension/cbc:Amount", NS).get("currencyID"), "AED")
		self.refused("exchange rate", cd._apply_currency, document(), invoice(currency="USD"))

	def test_purchase_order(self):
		root = document()
		currency = root.find("cbc:DocumentCurrencyCode", NS)
		currency.addnext(pint_ae.el("cac", "AccountingSupplierParty"))
		currency.addnext(pint_ae.el("cbc", "BuyerReference", "PO-7"))
		cd._apply_order_reference(root)
		cd._apply_period(root, invoice(from_date="2026-12-01", to_date="2026-12-31"), "00010000")
		self.assertIsNone(root.find("cbc:BuyerReference", NS))
		self.assertEqual(root.findtext("cac:OrderReference/cbc:ID", namespaces=NS), "PO-7")
		order = [n.tag.split("}")[1] for n in root][4:7]
		self.assertEqual(order, ["InvoicePeriod", "OrderReference", "AccountingSupplierParty"])
		cd._apply_order_reference(root)  # no purchase order: nothing to add

	def test_period(self):
		self.refused("From Date", cd._apply_period, document(), invoice(), "00010000")
		self.refused("before From Date", cd._apply_period, document(), invoice(from_date="2026-12-31", to_date="2026-12-01"), "0" * 8)
		root = document()
		cd._apply_period(root, invoice(from_date="2026-12-01", to_date="2026-12-31", custom_frequency_billing_code_list="MTH"), "00010000")
		self.assertEqual([n.text for n in root.find("cac:InvoicePeriod", NS)], ["2026-12-01", "2026-12-31", "MTH"])

	def test_beneficiary(self):
		with patch.object(frappe.db, "get_value", return_value="B-1"):
			root = document()
			cd._apply_beneficiary(root, invoice(), "10000000")
		self.assertEqual(root.findtext("cac:BuyerCustomerParty/cac:Party/cac:PartyIdentification/cbc:ID", namespaces=NS), "B-1")
		with patch.object(frappe.db, "get_value", return_value=None):
			self.refused("Beneficiary", cd._apply_beneficiary, document(), invoice(), "10000000")

	def test_buyer_endpoint(self):
		root = document(endpoint=False)
		cd._apply_buyer_endpoint(root, invoice(), "00000001")
		self.assertEqual(root.findtext("cac:AccountingCustomerParty/cac:Party/cbc:EndpointID", namespaces=NS), "9900000099")
		self.refused("Tax ID", cd._apply_buyer_endpoint, document(endpoint=False), invoice(), "00000000")

	def test_credit_note_needs_the_original(self):
		self.refused("Return Against", cd._check_preceding_invoice, document(), invoice(is_return=1, custom_credit_note_reason_code="DL8.61.1.A-Cancellation"))
		cd._check_preceding_invoice(document(), invoice(is_return=1, custom_credit_note_reason_code="VD-Volume Discount"))

	def test_no_payment_details_on_credit_note_and_deemed_supply(self):
		for doc, flags in ((invoice(is_return=1, custom_credit_note_reason_code="VD-Volume Discount"), "00000000"), (invoice(), "01000000")):
			root = document(flags=flags)
			cd.apply_transaction_details(root, doc)
			self.assertIsNone(root.find("cac:PaymentMeans", NS))

	def test_quantity_has_two_decimals(self):
		root = document(qty="2.375", net="32.04")
		cd.limit_quantity_decimals(root)
		self.assertEqual(root.findtext("cac:InvoiceLine/cbc:InvoicedQuantity", namespaces=NS), "2.38")
		price = float(root.findtext("cac:InvoiceLine/cac:Price/cbc:PriceAmount", namespaces=NS))
		self.assertEqual(round(price * 2.38, 2), 32.04)
		self.refused("0.01", cd.limit_quantity_decimals, document(qty="0.001"))

	def test_exempt_line(self):
		root = document(cat="E", rate="0", tax="0.00", gross="100.00")
		_apply_tax_rules(root)
		_apply_type_code(root)
		self.assertEqual(root.findtext("cbc:InvoiceTypeCode", namespaces=NS), "480")
		category = root.find("cac:InvoiceLine/cac:Item/cac:ClassifiedTaxCategory", NS)
		self.assertIsNone(category.find("cbc:Percent", NS))
		self.assertEqual(category.findtext("cbc:TaxExemptionReasonCode", namespaces=NS), "DL8.46.2")
		self.assertIsNone(root.find("cac:InvoiceLine/cac:ItemPriceExtension/cac:TaxTotal", NS))


class TestVatRate(unittest.TestCase):
	def rate(self, vat, **item):
		item = frappe._dict(item_tax_rate='{"VAT": 0}', **item)
		doc = frappe._dict(net_total=100, items=[item], taxes=[frappe._dict(charge_type="Actual", tax_amount=vat, rate=0)])
		return line_tax(doc, item, PROFILE)

	def test_vat_booked_as_an_amount(self):
		self.assertEqual(self.rate(5), ("S", 5.0))
		self.assertEqual(self.rate(3), ("S", 0.0))  # not 5%: refused later, never guessed
		self.assertEqual(self.rate(0), ("S", 0.0))

	def test_zero_template_stays_zero(self):
		with patch.object(frappe.db, "get_value", return_value="Z - Zero rated"):
			self.assertEqual(self.rate(5, item_tax_template="ZERO"), ("Z", 0.0))

	def test_template_categories(self):
		self.assertEqual(category_for("ZERO VAT - SALES - RTG", [0]), "Z - Zero rated")
		self.assertEqual(category_for("UAE VAT Exempted - GFE", [0]), "E - Exempt from tax")
		self.assertEqual(category_for("Sales - UAE VAT 5%- RTG", [5]), "S - Standard rated")
		self.assertIsNone(category_for("NO VAT - ALH", [0]))  # finance decides
		self.assertIsNone(category_for("UAE Excise 50% - GFE", [50]))


def run():
	"""bench execute entry point; returns True when every test passes."""
	loader = unittest.defaultTestLoader
	suite = unittest.TestSuite(loader.loadTestsFromTestCase(case) for case in (TestDocument, TestVatRate))
	return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
