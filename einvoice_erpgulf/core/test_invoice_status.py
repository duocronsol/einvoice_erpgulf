"""Offline tests for core/invoice_status: unsaved invoices and mocked reads only.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.core.test_invoice_status.run
"""

import unittest
from unittest.mock import patch

import frappe

from einvoice_erpgulf.core.invoice_status import (
	STATUS_FIELDS,
	can_send,
	may_send,
	reset_on_amend,
	reset_on_insert,
)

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


class TestSendOnce(unittest.TestCase):
	"""The server applies the Send Invoice button's rule."""

	def test_rule_matches_the_button(self):
		self.assertTrue(can_send("Not Submitted", None))
		self.assertTrue(can_send(None, None))
		self.assertTrue(can_send("Success", "failed"))
		self.assertTrue(can_send("Success", "Rejected"))
		self.assertFalse(can_send("Success", "pending"))
		self.assertFalse(can_send("Success", "delivered"))
		self.assertFalse(can_send("Success", "Delivered"))  # an incoming Purchase Invoice

	def test_status_is_read_under_a_row_lock(self):
		doc = frappe._dict(doctype="Sales Invoice", name="SINV-T-1")
		with patch.object(frappe.db, "get_value", return_value=(1, "Not Submitted", None)) as get_value:
			self.assertTrue(may_send(doc))
		self.assertTrue(get_value.call_args.kwargs.get("for_update"))

	def test_submit_skips_a_sent_invoice_quietly(self):
		doc = frappe._dict(doctype="Purchase Invoice", name="PINV-T-1")
		with patch.object(frappe.db, "get_value", return_value=(1, "Success", "Delivered")):
			self.assertFalse(may_send(doc, "on_submit"))

	def test_button_on_an_accepted_invoice_is_refused(self):
		doc = frappe._dict(doctype="Sales Invoice", name="SINV-T-2")
		with patch.object(frappe.db, "get_value", return_value=(1, "Success", "pending")):
			with self.assertRaisesRegex(frappe.ValidationError, "already sent"):
				may_send(doc)

	def test_a_cancelled_invoice_is_not_sent(self):
		doc = frappe._dict(doctype="Purchase Invoice", name="PINV-T-4", docstatus=1)  # read before the cancel
		with patch.object(frappe.db, "get_value", return_value=(2, "Not Submitted", None)):
			with self.assertRaisesRegex(frappe.ValidationError, "not submitted"):
				may_send(doc)

	def test_refused_send_never_calls_the_provider(self):
		from einvoice_erpgulf.core import submit_sales

		doc = frappe._dict(doctype="Sales Invoice", name="SINV-T-3", company="C")
		with (
			patch.object(submit_sales, "EInvoiceCompany", return_value=frappe._dict(enabled=True)),
			patch.object(submit_sales, "get_active_provider_settings") as settings,
			patch.object(frappe.db, "get_value", return_value=(1, "Success", "delivered")),
		):
			with self.assertRaises(frappe.ValidationError):
				submit_sales.generate_and_send_einvoice(doc)
		settings.assert_not_called()


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
