"""Offline tests for countries/ae/supplier_charge.py: unsaved invoices.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.countries.ae.test_supplier_charge.run
"""

import unittest
from datetime import date
from unittest.mock import patch

import frappe

from einvoice_erpgulf.countries.ae import supplier_charge, vat_group
from einvoice_erpgulf.countries.ae.profile import STANDARD_TRANSACTION_TYPE, transaction_type_flags
from einvoice_erpgulf.countries.ae.supplier_charge import CONTINUOUS, STANDARD, SUMMARY, TYPE_FIELD, complete
from einvoice_erpgulf.patches.v4_0.supplier_charges import TYPES

RECORDS = {"Rebate": SUMMARY, "Shelf Rent": CONTINUOUS, "Price Drop": STANDARD, "New record": None}
JANUARY = (date(2027, 1, 1), date(2027, 1, 31))


def charge(debit_note="Rebate", before=None, **values):
	doc = frappe.new_doc("Purchase Invoice")
	doc.update({"company": "Co", "supplier": "Sup", "is_return": 1, "posting_date": "2027-01-15", "debit_note": debit_note, **values})
	if before:
		doc._doc_before_save = frappe._dict(before)
	return doc


class TestFields(unittest.TestCase):
	in_group = False

	def setUp(self):
		self.enterContext(patch.object(supplier_charge, "_type_of", side_effect=RECORDS.get))
		self.enterContext(patch.object(vat_group, "in_vat_group", side_effect=lambda *_args: self.in_group))

	def assertType(self, doc, expected):
		complete(doc)
		self.assertEqual(doc.get(TYPE_FIELD), expected)

	def test_type_comes_from_the_debit_note(self):
		for debit_note, expected in (*RECORDS.items(), ("New record", STANDARD)):
			self.assertType(charge(debit_note), expected or STANDARD)

	def test_period_is_the_month_of_the_posting_date(self):
		for debit_note in ("Rebate", "Shelf Rent"):
			doc = charge(debit_note)
			complete(doc)
			self.assertEqual((doc.from_date, doc.to_date), JANUARY)
			self.assertEqual(doc.custom_frequency_billing_code_list, "MTH")

	def test_a_standard_invoice_has_no_period(self):
		doc = charge("Price Drop")
		complete(doc)
		self.assertIsNone(doc.from_date or doc.to_date)

	def test_entered_values_stay(self):
		entered = {
			TYPE_FIELD: "1XXXXXX : Free trade zone transaction",
			"from_date": "2026-10-01",
			"to_date": "2026-12-31",
			"custom_frequency_billing_code_list": "QTR",
			"custom_payment_means_codes": "20 - Cheque",
		}
		doc = charge(**entered)
		complete(doc)
		self.assertEqual({field: doc.get(field) for field in entered}, entered)

	def test_payment_means_is_set(self):
		doc = charge()
		doc.custom_payment_means_codes = None
		complete(doc)
		self.assertEqual(doc.custom_payment_means_codes, "1 - Instrument not defined")

	def test_returns_only_the_changed_fields(self):
		doc = charge()
		self.assertIn(TYPE_FIELD, complete(doc))
		self.assertEqual(complete(doc), {})

	def test_debit_note_changed_on_a_draft(self):
		self.assertType(charge("Shelf Rent", before={"debit_note": "Rebate"}, **{TYPE_FIELD: SUMMARY}), CONTINUOUS)

	def test_posting_date_changed_on_a_draft(self):
		before = {"debit_note": "Rebate", "posting_date": "2026-12-31"}
		doc = charge(before=before, from_date="2026-12-01", to_date="2026-12-31", **{TYPE_FIELD: SUMMARY})
		complete(doc)
		self.assertEqual((doc.from_date, doc.to_date), JANUARY)

	def test_vat_group_supplier(self):
		self.in_group = True
		doc = charge()
		self.assertType(doc, STANDARD)  # Covoro refuses a summary that is out of scope
		self.assertEqual(doc.custom_vat_category, vat_group.OUT_OF_SCOPE)
		self.assertType(charge("Shelf Rent"), CONTINUOUS)


class TestOptions(unittest.TestCase):
	def test_types_are_options_of_both_fields(self):
		options = frappe.get_meta("Purchase Invoice").get_field(TYPE_FIELD).options
		path = frappe.get_app_path("einvoice_erpgulf", "countries", "ae", "fixtures", "debit_note.json")
		field = frappe.get_file_json(path)["Debit Note"][0]
		self.assertEqual(field["options"], options)
		self.assertEqual(field["fieldname"], supplier_charge.DEBIT_NOTE_TYPE_FIELD)
		self.assertEqual(STANDARD, STANDARD_TRANSACTION_TYPE)
		for transaction_type in {*TYPES.values(), STANDARD, SUMMARY, CONTINUOUS}:
			self.assertIn(transaction_type, options.split("\n"))

	def test_flags(self):
		flags = [transaction_type_flags({TYPE_FIELD: value}) for value in (STANDARD, SUMMARY, CONTINUOUS)]
		self.assertEqual(flags, ["00000000", "00010000", "00001000"])


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
