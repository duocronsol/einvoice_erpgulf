"""Offline tests for core/supplier_charge.py and the send lock. Nothing is saved.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.core.test_supplier_charge.run
"""

import unittest
from datetime import date
from unittest.mock import MagicMock, patch

import frappe
from rq.exceptions import InvalidJobOperation

from einvoice_erpgulf.core import send_purchase, supplier_charge
from einvoice_erpgulf.core.invoice_status import sending
from einvoice_erpgulf.core.supplier_charge import REASON_FIELD, SENDERS, WAITING
from einvoice_erpgulf.core.validation import block_cancel_if_reported


class Invoice(frappe._dict):
	"""A Purchase Invoice that remembers what was written to the database."""

	def db_set(self, field, value=None):
		self.update(field if isinstance(field, dict) else {field: value})

	def notify_update(self):
		self.notified = True


def invoice(name="INC/CO/27/000001", **values):
	return Invoice(
		doctype="Purchase Invoice", name=name, company="Co", docstatus=1, posting_date="2027-01-31",
		custom_einvoice_status="Not Submitted", **values
	)


class ChargeTestCase(unittest.TestCase):
	is_charge = True

	def setUp(self):
		roles = lambda _doc: frappe._dict(is_supplier_charge=self.is_charge, seller=frappe._dict(address="A"))  # noqa: E731
		for target, name, value in (
			(supplier_charge, "InvoiceRoles", roles),
			(send_purchase, "InvoiceRoles", roles),
			(send_purchase, "EInvoiceCompany", lambda _company: frappe._dict(enabled=True)),
			(frappe.db, "commit", lambda: None),
			(frappe.db, "rollback", lambda **_k: None),
		):
			self.enterContext(patch.object(target, name, side_effect=value))
		after_commit = frappe._dict(add=lambda callback: callback())
		self.enterContext(patch.object(frappe.db, "after_commit", after_commit))
		self.addCleanup(frappe.clear_messages)


class TestSubmit(ChargeTestCase):
	def test_submit_marks_the_invoice_and_sends_nothing(self):
		doc = invoice()
		with patch.object(supplier_charge, "_start_sender") as start, patch.object(send_purchase, "_generate_and_send") as send:
			send_purchase.generate_and_send_einvoice(doc, "on_submit")
		self.assertEqual(doc[REASON_FIELD], WAITING)
		start.assert_called_once()
		send.assert_not_called()

	def test_other_purchase_invoices_are_not_marked(self):
		self.is_charge = False
		doc = invoice()
		with patch.object(supplier_charge, "_start_sender") as start, patch.object(send_purchase, "_generate_and_send"):
			send_purchase.generate_and_send_einvoice(doc, "on_submit")
		self.assertIsNone(doc.get(REASON_FIELD))
		start.assert_not_called()


	def test_a_queue_problem_does_not_stop_the_submit(self):
		for step in ("is_job_enqueued", "frappe.enqueue"):
			doc = invoice()
			module, name = (frappe, "enqueue") if "." in step else (supplier_charge, step)
			with (
				patch.object(supplier_charge, "is_job_enqueued", return_value=False),
				patch.object(module, name, side_effect=InvalidJobOperation),
			):
				supplier_charge.send_later(doc)
			self.assertEqual(doc[REASON_FIELD], WAITING)


class TestSender(ChargeTestCase):
	def send(self, doc, **generate):
		with (
			patch.object(frappe, "get_doc", return_value=doc),
			patch.object(send_purchase, "generate_and_send_einvoice", **generate) as sent,
			patch.object(frappe, "log_error") as log,
		):
			supplier_charge._send(doc.name)
		return sent, log

	def test_every_invoice_has_one_sender(self):
		names = [f"INC/CO/27/{i:06d}" for i in range(90)]
		tried = []
		with patch.object(supplier_charge, "_waiting", return_value=names), patch.object(supplier_charge, "_send", side_effect=tried.append):
			for sender in range(SENDERS):
				supplier_charge.send_waiting(sender)
		self.assertEqual(sorted(tried), names)  # each once, although the list never gets shorter

	def test_a_run_ends_before_its_job_is_stopped(self):
		self.assertLess(supplier_charge.RUN_SECONDS, supplier_charge.JOB_TIMEOUT)
		with (
			patch.object(supplier_charge, "_waiting", return_value=["A", "B", "C"]),
			patch.object(supplier_charge, "_sender_of", return_value=0),
			patch.object(supplier_charge.time, "monotonic", side_effect=[0, 1, supplier_charge.RUN_SECONDS + 1]),
			patch.object(supplier_charge, "_send") as send,
		):
			supplier_charge.send_waiting(0)
		self.assertEqual(send.call_count, 1)

	def test_an_invoice_sent_by_the_button_is_left_alone(self):
		sent, _log = self.send(invoice(**{REASON_FIELD: "{}"}))
		sent.assert_not_called()

	def test_an_invoice_cancelled_while_it_waited_is_not_sent(self):
		doc = invoice(**{REASON_FIELD: WAITING})
		doc.docstatus = 2
		sent, _log = self.send(doc)
		sent.assert_not_called()

	def test_output_vat_turned_off_after_the_submit(self):
		self.is_charge = False
		doc = invoice(**{REASON_FIELD: WAITING})
		sent, _log = self.send(doc)
		sent.assert_not_called()  # it would go out as self-billed
		self.assertIsNone(doc[REASON_FIELD])

	def test_missing_data_writes_no_error_log(self):
		_sent, log = self.send(invoice(**{REASON_FIELD: WAITING}), side_effect=frappe.ValidationError("x"))
		log.assert_not_called()

	def test_an_unexpected_error_does_not_stop_the_others(self):
		doc = invoice(**{REASON_FIELD: WAITING})
		_sent, log = self.send(doc, side_effect=KeyError("boom"))
		log.assert_called_once()
		self.assertIn("boom", doc[REASON_FIELD])
		self.assertTrue(doc.notified)


class TestBulk(ChargeTestCase):
	def run_bulk(self, docs):
		with (
			patch.object(send_purchase, "load_invoice", side_effect=lambda _doctype, name, _permission: docs[name]),
			patch.object(supplier_charge, "_start_sender") as start,
			patch.object(send_purchase, "_generate_and_send") as send,
			patch.object(frappe.db, "savepoint"),
			patch.object(frappe, "log_error"),
		):
			result = send_purchase.bulk_send_invoices(list(docs))
		send.assert_not_called()
		return result, start

	def test_every_result(self):
		draft, refused = invoice("DRAFT"), invoice("REFUSED")
		draft.update(docstatus=0, submit=MagicMock())
		refused.update(docstatus=0, submit=MagicMock(side_effect=frappe.ValidationError("No permission")))
		sent = invoice("SENT")
		sent.update(custom_einvoice_status="Success", custom_reporting_status="delivered")
		docs = {doc.name: doc for doc in (draft, refused, sent, invoice("OPEN"))}
		result, start = self.run_bulk(docs)
		self.assertEqual((result["queued"], result["skipped"]), (["DRAFT", "OPEN"], ["SENT"]))
		self.assertEqual(result["failed"], ["REFUSED : No permission"])
		self.assertEqual(docs["OPEN"][REASON_FIELD], WAITING)
		draft.submit.assert_called_once()
		start.assert_called_once()  # the draft is queued by its own submit


class TestChecks(ChargeTestCase):
	def check(self, doc, start=None, **document):
		profile = MagicMock()
		profile.complete_supplier_charge.return_value = {"custom_frequency_billing_code_list": "MTH"}
		with (
			patch.object(supplier_charge, "get_profile", return_value=profile),
			patch.object(supplier_charge, "EInvoiceCompany", return_value=MagicMock()),
			patch.object(frappe.db, "get_value", return_value=start),
			patch.object(supplier_charge, "check_document", **document),
			patch.object(supplier_charge, "get_active_provider_settings"),
			patch.object(supplier_charge, "get_adapter") as adapter,
		):
			supplier_charge.check_before_send(doc)
		return adapter

	def test_a_complete_invoice_passes_and_gets_its_fields(self):
		doc = invoice()
		self.check(doc, start=date(2027, 1, 31)).return_value.build_payload.assert_called_once_with(doc)
		self.assertEqual(doc.custom_frequency_billing_code_list, "MTH")
		self.assertIsNone(doc.get(REASON_FIELD))

	def test_before_the_start_date_it_is_not_sent(self):
		doc = invoice()
		with self.assertRaisesRegex(frappe.ValidationError, "E-Invoicing Start Date"):
			self.check(doc, start=date(2027, 2, 1))
		self.assertIn("E-Invoicing Start Date", doc[REASON_FIELD])

	def test_the_reason_is_plain_text(self):
		doc = invoice()
		with self.assertRaises(frappe.ValidationError):
			self.check(doc, side_effect=frappe.ValidationError("Fill <b>S-Billing</b>:<br><br>• City<br>• Phone"))
		self.assertEqual(doc[REASON_FIELD], "Not sent: Fill S-Billing:\n\n• City\n• Phone")


class TestSendLock(unittest.TestCase):
	def test_one_send_at_a_time(self):
		first, other = invoice("LOCK-TEST-1"), invoice("LOCK-TEST-2")
		with sending(first):
			with self.assertRaisesRegex(frappe.ValidationError, "being sent now"):
				with sending(first):
					pass
			with sending(other):
				pass
		with sending(first):  # free again
			pass
		frappe.clear_messages()

	def test_no_cancel_during_a_send(self):
		doc = invoice("LOCK-TEST-4")
		with sending(doc), self.assertRaisesRegex(frappe.ValidationError, "being sent now"):
			block_cancel_if_reported(doc)
		block_cancel_if_reported(doc)
		frappe.clear_messages()

	def test_an_error_frees_the_lock(self):
		doc = invoice("LOCK-TEST-3")
		with self.assertRaises(KeyError):
			with sending(doc):
				raise KeyError
		with sending(doc):
			pass


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
