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


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
