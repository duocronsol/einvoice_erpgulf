"""Offline tests for core/invoice_status: unsaved invoices only.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.core.test_invoice_status.run
"""

import unittest

import frappe

from einvoice_erpgulf.core.invoice_status import STATUS_FIELDS, reset_on_amend, reset_on_insert

SENT = {
	"custom_document_id": "10c2807f-cf94-48c8-b24e-e42e73dfcac6",
	"custom_einvoice_status": "Success",
	"custom_reporting_status": "delivered",
	"custom_document_xml": "/private/files/sent.xml",
	"custom_submit_response": "{}",
	"custom_document_status_response": "{}",
}


def _invoice(doctype, **values):
	doc = frappe.new_doc(doctype)
	doc.update(SENT)
	doc.update(values)
	return doc


class TestInvoiceStatus(unittest.TestCase):
	def assertUnsent(self, doc):
		self.assertEqual(doc.custom_document_id, "Not Submitted")
		self.assertEqual(doc.custom_einvoice_status, "Not Submitted")
		for fieldname in set(STATUS_FIELDS) - {"custom_document_id", "custom_einvoice_status"}:
			self.assertFalse(doc.get(fieldname), fieldname)

	def test_copied_sales_invoice_starts_unsent(self):
		doc = _invoice("Sales Invoice")
		reset_on_insert(doc)
		self.assertUnsent(doc)

	def test_amended_purchase_invoice_starts_unsent(self):
		doc = _invoice("Purchase Invoice", amended_from="PINV-0001")
		reset_on_amend(doc)
		self.assertUnsent(doc)

	def test_incoming_purchase_invoice_keeps_its_document_id(self):
		doc = _invoice("Purchase Invoice")
		reset_on_amend(doc)
		self.assertEqual(doc.custom_document_id, SENT["custom_document_id"])
		self.assertEqual(doc.custom_reporting_status, "delivered")

	def test_json_lines_are_not_copied(self):
		self.assertEqual(frappe.get_meta("Sales Invoice").get_field("custom_einvoice_items").no_copy, 1)


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
