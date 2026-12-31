"""Offline tests for core/incoming_match: mocked reads, nothing saved.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.core.test_incoming_match.run
"""

import unittest
from unittest.mock import patch

import frappe

from einvoice_erpgulf.core import incoming_match as im

SUPPLIER_TRN, BUYER_TRN = "100472231800003", "100219338900003"
COMPANIES = {BUYER_TRN: ["BRANCH A", "BRANCH B"]}  # a VAT group: one TRN, many companies
SUPPLIERS = {SUPPLIER_TRN: ["SUP1"]}


def received(**values):
	row = frappe._dict(
		name="u-1", document_type="Invoice", supplier_invoice_no="S-1", supplier_trn=SUPPLIER_TRN, buyer_trn=BUYER_TRN,
		invoice_date="2026-12-30", currency="AED", grand_total=105.0, match_status="To Match",
	)
	row.update(values)
	row.db_set = row.update
	return row


def pi(name, total=105.0, company="BRANCH B", supplier="SUP1", currency="AED"):
	return frappe._dict(
		name=name, supplier=supplier, company=company, currency=currency, grand_total=total, base_grand_total=total
	)


def match(row, invoices=(), linked=None, same_total=()):
	"""Run the match with these purchase invoices found by number, and by total."""
	queries = []

	def find(self, filters):
		queries.append(filters)
		if "bill_no" not in filters:
			return list(same_total)
		allowed = filters.get("supplier", ["in", None])[1]
		return [d for d in invoices if allowed is None or d.supplier in allowed]

	def with_trn(doctype, trn):
		return list((COMPANIES if doctype == "Company" else SUPPLIERS).get(trn, []))

	with (
		patch.object(im, "_with_trn", side_effect=with_trn),
		patch.object(im.IncomingMatch, "_purchase_invoices", find),
		patch.object(im.frappe.db, "get_value", return_value=linked),
		patch.object(im.frappe.db, "exists", return_value=None),
		patch.object(im.frappe, "get_cached_value", return_value="AED"),
	):
		im.IncomingMatch(row).run()
	return row


class TestIncomingMatch(unittest.TestCase):
	def test_same_number_and_total(self):
		row = match(received(), [pi("INV-1")])
		self.assertEqual((row.match_status, row.purchase_invoice, row.company), ("Matched", "INV-1", "BRANCH B"))
		self.assertIsNone(row.match_note)

	def test_one_fils_is_allowed_two_are_not(self):
		self.assertEqual(match(received(), [pi("INV-1", 105.01)]).match_status, "Matched")
		self.assertEqual(match(received(), [pi("INV-1", 105.02)]).match_status, "Amount Differs")

	def test_different_total_is_linked_with_a_note(self):
		row = match(received(), [pi("INV-1", 126)])
		self.assertEqual((row.match_status, row.purchase_invoice), ("Amount Differs", "INV-1"))
		self.assertIn("126", row.match_note)

	def test_return_total_is_negative_in_erpnext(self):
		row = match(received(document_type="Credit Note"), [pi("RET-1", -105)])
		self.assertEqual(row.match_status, "Matched")

	def test_foreign_currency_uses_the_company_currency_total(self):
		invoice = pi("INV-1", 28.61, currency="USD")
		invoice.base_grand_total = 105.0
		self.assertEqual(match(received(), [invoice]).match_status, "Matched")

	def test_not_there_yet(self):
		row = match(received())
		self.assertEqual((row.match_status, row.purchase_invoice, row.supplier), ("To Match", None, "SUP1"))
		self.assertIsNone(row.company)  # two companies share the TRN
		self.assertIn("yet", row.match_note)

	def test_vat_group_shows_the_company_that_received_it(self):
		self.assertEqual(match(received(company="BRANCH A")).company, "BRANCH A")
		self.assertIsNone(match(received(company="NOT THE BUYER")).company)

	def test_own_trn_of_a_vat_group_member(self):
		with patch.object(im.frappe, "get_all", return_value=["M"]) as get_all:
			self.assertEqual(im._with_trn("Company", "104111478400003"), ["M"])
			self.assertEqual(im._with_trn("Company", None), [])
		get_all.assert_called_once_with(
			"Company", or_filters={"tax_id": "104111478400003", "custom_tin": "1041114784"}, pluck="name"
		)

	def test_two_with_one_number(self):
		row = match(received(), [pi("INV-1"), pi("INV-2", company="BRANCH A")])
		self.assertEqual((row.match_status, row.purchase_invoice), ("To Match", None))
		self.assertIn("INV-1, INV-2", row.match_note)

	def test_number_of_another_supplier(self):
		row = match(received(), [pi("INV-1", supplier="SUP9")])
		self.assertEqual(row.match_status, "To Match")
		self.assertIn("SUP9", row.match_note)

	def test_unknown_trn(self):
		self.assertIn("No Supplier", match(received(supplier_trn="1")).match_note)
		self.assertIn("No Company", match(received(buyer_trn="1")).match_note)

	def test_credit_note_names_the_return_with_the_same_total(self):
		row = match(received(document_type="Credit Note"), same_total=[pi("RET-7", -105)])
		self.assertEqual((row.match_status, row.purchase_invoice), ("To Match", None))
		self.assertIn("RET-7", row.match_note)

	def test_linked_only_once(self):
		row = match(received(), [pi("INV-1")], linked="u-0")
		self.assertEqual((row.match_status, row.purchase_invoice), ("To Match", None))
		self.assertIn("u-0", row.match_note)

	def test_our_own_self_billed_document(self):
		row = match(received(document_type="Self-billed Invoice"), linked=pi("S-1"))
		self.assertEqual((row.match_status, row.purchase_invoice), ("Self-billed", "S-1"))
		row = match(received(document_type="Self-billed Invoice"))
		self.assertEqual(row.match_status, "To Match")

	def test_nothing_is_saved_when_nothing_changed(self):
		row = match(received())
		row.db_set = lambda values: self.fail("saved again")
		match(row)

	def test_link_by_hand_is_checked(self):
		row = received(document_type="Credit Note")
		ok = frappe._dict(name="RET-1", docstatus=1, is_return=1, company="C", supplier="S")
		names = {"Company": ["C"], "Supplier": ["S"]}
		with patch.object(im, "_with_trn", side_effect=lambda doctype, trn: names[doctype]):
			im._check_link(row, ok)
			for wrong in ({"docstatus": 0}, {"is_return": 0}):
				with self.assertRaises(frappe.ValidationError):
					im._check_link(row, frappe._dict(ok, **wrong))
			names["Supplier"] = []
			with self.assertRaisesRegex(frappe.ValidationError, "TRN of Supplier"):
				im._check_link(row, ok)
			with self.assertRaises(frappe.ValidationError):
				im._check_link(received(document_type="Self-billed Invoice"), ok)
		frappe.clear_messages()


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	return unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful()
