"""Offline tests for core/invoice_lines: unsaved invoices, the settings lookup faked.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.core.test_invoice_lines.run
"""

import json
import unittest
from unittest.mock import patch

import frappe

from einvoice_erpgulf.core import invoice_lines
from einvoice_erpgulf.core.invoice_lines import JSON_SOURCE, einvoice_lines, validate_json_lines
from einvoice_erpgulf.core.registry import get_profile_for_country

VAT = '{"VAT 5% - X": 5.0}'
TEMPLATE = "UAE VAT 5%"


def _invoice(lines=None, net_total=0, vat=0, doctype="Sales Invoice"):
	doc = frappe.new_doc(doctype)
	doc.company = "Any Company"
	doc.append("items", {"item_code": "SALES", "item_name": "SALES", "qty": 1, "uom": "Nos", "rate": net_total})
	doc.net_total = net_total
	doc.total_taxes_and_charges = vat
	doc.currency = "AED"
	if lines is not None:
		doc.custom_einvoice_items = lines
	return doc


def _line(**values):
	return {"item_code": "A1", "item_name": "Apple", "qty": 2, "uom": "Nos", "rate": 50, "item_tax_template": TEMPLATE, **values}


class LinesTestCase(unittest.TestCase):
	source = JSON_SOURCE

	def setUp(self):
		patches = (
			patch.object(invoice_lines, "_line_source", return_value=self.source),
			patch(
				"einvoice_erpgulf.core.registry.get_profile",
				return_value=get_profile_for_country("United Arab Emirates"),
			),
			patch.object(invoice_lines, "_template_rates", return_value=VAT),
			patch.object(frappe.db, "exists", return_value=True),
		)
		for p in patches:
			p.start()
			self.addCleanup(p.stop)

	def assertFails(self, doc, text):
		with self.assertRaises(frappe.ValidationError) as caught:
			validate_json_lines(doc)
		self.assertIn(text, str(caught.exception))


class TestSource(LinesTestCase):
	def test_json_lines_replace_the_items_table(self):
		doc = _invoice({"items": [_line(), _line(item_code="B2", qty=1, rate=10)]}, net_total=110)
		rows = einvoice_lines(doc)
		self.assertEqual([r.item_code for r in rows], ["A1", "B2"])
		self.assertEqual([r.idx for r in rows], [1, 2])
		self.assertEqual(rows[0].doctype, "Sales Invoice Item")

	def test_no_json_uses_the_items_table(self):
		doc = _invoice()
		self.assertIs(einvoice_lines(doc), doc.items)

	def test_purchase_invoice_uses_its_items_table(self):
		doc = _invoice({"items": [_line()]}, doctype="Purchase Invoice")
		self.assertIs(einvoice_lines(doc), doc.items)

	def test_json_text_and_bare_list_are_read(self):
		for value in (json.dumps({"items": [_line()]}), json.dumps([_line()])):
			self.assertEqual(einvoice_lines(_invoice(value))[0].item_name, "Apple")

	def test_rows_are_built_once_until_the_value_changes(self):
		doc = _invoice({"items": [_line()]})
		first = einvoice_lines(doc)
		self.assertIs(einvoice_lines(doc), first)
		doc.custom_einvoice_items = {"items": [_line(), _line()]}
		self.assertEqual(len(einvoice_lines(doc)), 2)


class TestItemsTableSetting(LinesTestCase):
	source = "Items Table"

	def test_setting_items_table_ignores_the_json(self):
		doc = _invoice({"items": [_line()]})
		self.assertIs(einvoice_lines(doc), doc.items)
		validate_json_lines(doc)  # no check: the JSON is not used


class TestAmounts(LinesTestCase):
	def test_missing_amounts_are_filled_from_qty_and_rate(self):
		row = einvoice_lines(_invoice({"items": [_line()]}))[0]
		self.assertEqual((row.amount, row.net_rate, row.net_amount), (100, 50, 100))

	def test_rate_is_filled_from_amount(self):
		row = einvoice_lines(_invoice({"items": [_line(rate=None, amount=30, qty=3)]}))[0]
		self.assertEqual(row.rate, 10)

	def test_given_net_amount_is_kept(self):
		row = einvoice_lines(_invoice({"items": [_line(net_amount=90)]}))[0]
		self.assertEqual((row.amount, row.net_amount), (100, 90))

	def test_item_name_falls_back_to_item_code(self):
		row = einvoice_lines(_invoice({"items": [_line(item_name=None)]}))[0]
		self.assertEqual(row.item_name, "A1")

	def test_template_fills_item_tax_rate(self):
		row = einvoice_lines(_invoice({"items": [_line()]}))[0]
		self.assertEqual(row.item_tax_rate, VAT)


class TestShape(LinesTestCase):
	def test_unknown_field_is_named(self):
		self.assertFails(_invoice({"items": [_line(hs_code="0808")]}, net_total=100), "hs_code")

	def test_item_field_covoro_does_not_use_is_named(self):
		for field in ("warehouse", "item_tax_rate"):
			self.assertFails(_invoice({"items": [_line(**{field: "x"})]}, net_total=100), field)

	def test_covoro_fields_are_accepted(self):
		line = _line(description="Red apple", custom_item_type_codes="G - Goods", custom_hs_code_="0808",
			custom_sac_code="", amount=100, net_rate=50, net_amount=100)
		validate_json_lines(_invoice({"items": [line]}, net_total=100, vat=5))

	def test_codes_sent_as_numbers_become_text(self):
		line = _line(item_code=100234, barcode=6291041500213, custom_item_type_codes="G - Goods", custom_hs_code_=100630)
		row = einvoice_lines(_invoice({"items": [line]}, net_total=100))[0]
		self.assertEqual((row.item_code, row.barcode, row.custom_hs_code_), ("100234", "6291041500213", "100630"))

	def test_missing_template_is_named(self):
		self.assertFails(_invoice({"items": [_line(item_tax_template=None)]}), "item_tax_template")

	def test_unknown_template_is_named(self):
		with patch.object(frappe.db, "exists", return_value=False):
			self.assertFails(_invoice({"items": [_line()]}), "does not exist")

	def test_missing_uom_and_qty(self):
		self.assertFails(_invoice({"items": [_line(uom="", qty=0)]}), "line 1: set qty, uom")

	def test_rate_or_amount_is_required(self):
		self.assertFails(_invoice({"items": [_line(rate=None)]}), "rate / amount")

	def test_invalid_json_text(self):
		self.assertFails(_invoice('{"items": ['), "not valid JSON")

	def test_empty_list(self):
		self.assertFails(_invoice({"items": []}), '{"items": [...]}')

	def test_copied_row_keys_are_dropped(self):
		row = _line(doctype="Sales Invoice Item", name="x1", idx=9)
		self.assertEqual(einvoice_lines(_invoice({"items": [row]}))[0].idx, 1)


class TestTotals(LinesTestCase):
	def test_totals_match(self):
		validate_json_lines(_invoice({"items": [_line()]}, net_total=100, vat=5))

	def test_one_cent_is_allowed(self):
		validate_json_lines(_invoice({"items": [_line()]}, net_total=100.01, vat=4.99))

	def test_net_total_gap_fails(self):
		self.assertFails(_invoice({"items": [_line()]}, net_total=100.02, vat=5), "Net Total")

	def test_vat_gap_fails(self):
		self.assertFails(_invoice({"items": [_line()]}, net_total=100, vat=4.5), "VAT")

	def test_zero_rated_line_counts_no_vat(self):
		with patch.object(invoice_lines, "_template_rates", return_value='{"VAT 0% - X": 0}'):
			self.assertFails(_invoice({"items": [_line()]}, net_total=100, vat=5), "VAT")


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
