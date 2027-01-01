"""Tests for the Not Submitted counter of the E-Invoice workspace. Nothing is saved.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.e_invoice.test_number_cards.run
"""

import unittest
from datetime import date
from unittest.mock import patch

import frappe

from einvoice_erpgulf.core.einvoice_company import EInvoiceCompany
from einvoice_erpgulf.e_invoice import number_cards


class TestNotSubmitted(unittest.TestCase):
	def card(self, dates, companies=("A",)):
		with (
			patch.object(EInvoiceCompany, "enabled_names", return_value=list(companies)),
			patch.object(frappe, "get_all", return_value=list(dates)),
			patch.object(frappe, "get_list", return_value=[frappe._dict(count=3)]) as get_list,
		):
			card = number_cards.get_not_submitted_sales_invoices()
		self.filters = get_list.call_args.kwargs["filters"] if get_list.called else None
		return card

	def test_counts_from_the_earliest_start_date(self):
		card = self.card([date(2027, 2, 1), date(2027, 1, 1)])
		self.assertEqual(self.filters["posting_date"], [">=", "2027-01-01"])
		self.assertEqual(card["value"], 3)

	def test_list_shows_what_the_card_counts(self):
		self.assertEqual(self.card([date(2027, 1, 1)])["route_options"], self.filters)

	def test_no_start_date_counts_all(self):
		self.card([])
		self.assertNotIn("posting_date", self.filters)

	def test_no_company_counts_nothing(self):
		self.assertEqual(self.card([], companies=())["value"], 0)
		self.assertIsNone(self.filters)


class TestSupplierCharges(unittest.TestCase):
	def card(self, sends=True, debit_notes=("Rebate",), start=None):
		with (
			patch.object(EInvoiceCompany, "enabled_names", return_value=["A"]),
			patch.object(number_cards, "sends_supplier_charges", return_value=sends),
			patch.object(number_cards, "_start_date", return_value=start),
			patch.object(frappe.utils, "nowdate", return_value="2027-03-31"),
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(frappe, "get_all", return_value=list(debit_notes)),
			patch.object(frappe, "get_list", return_value=[frappe._dict(count=4)]) as get_list,
		):
			card = number_cards.get_not_submitted_supplier_charges()
		return card, get_list.call_args.kwargs["filters"] if get_list.called else None

	def test_the_list_holds_the_three_conditions(self):
		card, filters = self.card()
		self.assertEqual(card["value"], 4)
		self.assertEqual((filters["is_return"], filters["debit_note"]), (1, ["in", ["Rebate"]]))
		self.assertEqual(card["route_options"], filters)

	def test_only_the_last_days_and_never_before_the_start_date(self):
		self.assertEqual(self.card()[1]["posting_date"], [">=", "2027-01-30"])
		self.assertEqual(self.card(start=date(2027, 1, 1))[1]["posting_date"], [">=", "2027-01-30"])
		self.assertEqual(self.card(start=date(2027, 3, 1))[1]["posting_date"], [">=", "2027-03-01"])

	def test_nothing_to_count(self):
		for values in ({"sends": False}, {"debit_notes": ()}):
			card, filters = self.card(**values)
			self.assertEqual(card["value"], 0)
			self.assertIsNone(filters)


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
