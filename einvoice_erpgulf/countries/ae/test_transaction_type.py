"""Offline tests for the mandatory Invoice Transaction Type Code (BTAE-02).

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.countries.ae.test_transaction_type.run
"""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import frappe

import einvoice_erpgulf
from einvoice_erpgulf.countries.ae.profile import PROFILE, STANDARD_TRANSACTION_TYPE, transaction_type_flags

FIELD = "custom_invoice_transaction_type_code"
APP = Path(einvoice_erpgulf.__file__).parent
FIXTURES = ("fixtures/custom_field.json", "countries/ae/fixtures/custom_field.json")


def _doc(code):
	return frappe._dict(name="SINV-TEST", **{FIELD: code})


def _fields():
	for path in FIXTURES:
		for row in json.loads((APP / path).read_text()):
			if row["fieldname"] == FIELD:
				yield path, row


class TestTransactionType(unittest.TestCase):
	def setUp(self):
		self.enterContext(patch("einvoice_erpgulf.countries.ae.profile.check_branch_tin"))  # needs a Company

	def test_empty_is_refused(self):
		for code in (None, ""):
			with self.assertRaises(frappe.ValidationError):
				PROFILE.validate_document(_doc(code))

	def test_every_option_passes_and_only_standard_has_no_flag(self):
		for path, row in _fields():
			options = [o for o in row["options"].split("\n") if o]
			self.assertIn(STANDARD_TRANSACTION_TYPE, options, path)
			for option in options:
				PROFILE.validate_document(_doc(option))
				no_flag = transaction_type_flags(_doc(option)) == "00000000"
				self.assertEqual(no_flag, option == STANDARD_TRANSACTION_TYPE, option)

	def test_standard_is_sent_like_the_old_empty_code(self):
		self.assertEqual(transaction_type_flags(_doc(None)), transaction_type_flags(_doc(STANDARD_TRANSACTION_TYPE)))

	def test_fixtures_default_to_standard_and_are_mandatory(self):
		rows = list(_fields())
		self.assertEqual(len(rows), 4)  # Sales and Purchase Invoice, in both files
		for path, row in rows:
			self.assertEqual(row["default"], STANDARD_TRANSACTION_TYPE, path)
			self.assertIn("einvoice_companies", row["mandatory_depends_on"], path)


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
