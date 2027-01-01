"""Tests for core/status_sync: which invoices each 5-minute run checks.

Mocked, except test_every_selected_invoice_needs_work, which only reads.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.core.test_status_sync.run
"""

import unittest
from unittest.mock import patch

import frappe

from einvoice_erpgulf.core import status_sync

COVORO_FINAL = ("delivered", "failed", "rejected")


class FakeCache:
	def __init__(self):
		self.values = {}

	def get_value(self, key):
		return self.values.get(key)

	def set_value(self, key, value):
		self.values[key] = value

	def delete_value(self, key):
		self.values.pop(key, None)


def pending(count):
	return [frappe._dict(name=f"SINV-{i:04d}", custom_reporting_status="pending") for i in range(count)]


class TestBatchRotation(unittest.TestCase):
	def batches(self, rows, runs):
		"""Names of each run's batch, with _needs_work served from rows."""

		def needs_work(doctype, companies, final, since, after=None):
			return [r for r in rows if not after or r.name > after][: status_sync.SYNC_BATCH_SIZE]

		cache = FakeCache()
		with (
			patch.object(status_sync, "_needs_work", side_effect=needs_work),
			patch.object(frappe, "cache", return_value=cache),
		):
			return [
				[r.name for r in status_sync._next_batch("Sales Invoice", "ROW", ["C"], COVORO_FINAL, "2026-01-01")]
				for _ in range(runs)
			], cache

	def test_each_run_takes_the_next_invoices(self):
		(first, second), _cache = self.batches(pending(120), 2)
		self.assertEqual(first[0], "SINV-0000")
		self.assertEqual(second[0], "SINV-0050")
		self.assertEqual(len(second), status_sync.SYNC_BATCH_SIZE)

	def test_at_the_end_it_starts_again_from_the_first(self):
		(_first, _second, third), _cache = self.batches(pending(120), 3)
		self.assertEqual(third[:20], [f"SINV-{i:04d}" for i in range(100, 120)])
		self.assertEqual(third[20:], [f"SINV-{i:04d}" for i in range(30)])

	def test_fewer_invoices_than_a_batch_are_all_checked_each_run(self):
		(first, second), _cache = self.batches(pending(7), 2)
		self.assertEqual(first, second)
		self.assertEqual(len(first), 7)

	def test_nothing_to_check_clears_the_cursor(self):
		(_first,), cache = self.batches([], 1)
		self.assertEqual(cache.values, {})


class TestRowAction(unittest.TestCase):
	def act(self, status, final, attach_in_sync):
		adapter = type("Adapter", (), {"ATTACH_DOCUMENTS_IN_SYNC": attach_in_sync})()
		row = frappe._dict(name="SINV-0001", custom_reporting_status=status)
		with (
			patch.object(status_sync, "attach_missing_documents") as attach,
			patch.object(status_sync, "refresh_invoice_status") as refresh,
			patch.object(frappe.db, "commit"),
		):
			status_sync._sync_row("Sales Invoice", row, adapter, final)
		return attach.called, refresh.called

	def test_pending_invoice_gets_a_status_call(self):
		self.assertEqual(self.act("pending", COVORO_FINAL, False), (False, True))

	def test_covoro_reported_invoice_is_still_polled(self):
		self.assertEqual(self.act("reported", COVORO_FINAL, False), (False, True))

	def test_reported_invoice_missing_files_gets_them(self):
		final = status_sync.DEFAULT_FINAL_STATUSES
		self.assertEqual(self.act("reported", final, True), (True, False))

	def test_adapter_that_attaches_in_the_status_call_gets_that_call(self):
		final = status_sync.DEFAULT_FINAL_STATUSES
		self.assertEqual(self.act("reported", final, False), (False, True))


class TestGrouping(unittest.TestCase):
	def test_companies_are_grouped_by_their_settings_row(self):
		rows = {"A": "ROW-1", "B": "ROW-1", "C": None, "D": "ROW-2"}

		class Company:
			def __init__(self, name):
				self.name = name

			def settings_name(self):
				return rows[self.name]

		Company.enabled_names = staticmethod(lambda: list(rows))
		with patch.object(status_sync, "EInvoiceCompany", Company):
			self.assertEqual(status_sync._companies_by_settings(), {"ROW-1": ["A", "B"], "ROW-2": ["D"]})


class TestQuery(unittest.TestCase):
	def test_every_selected_invoice_needs_work(self):
		"""Read only: no final invoice is selected, except a reported one without its files."""
		since = frappe.utils.add_days(frappe.utils.nowdate(), -status_sync.SYNC_LOOKBACK_DAYS)
		for settings_name, companies in status_sync._companies_by_settings().items():
			adapter = status_sync.get_adapter(frappe.get_doc("E-Invoice Provider Settings", settings_name))
			final = status_sync._final_statuses(adapter)
			for doctype in status_sync.INVOICE_DOCTYPES:
				for row in status_sync._needs_work(doctype, companies, final, since):
					values = frappe.db.get_value(
						doctype, row.name, ["custom_reporting_status", "custom_document_xml", "custom_document_pdf"], as_dict=True
					)
					status = (values.custom_reporting_status or "").lower()
					missing = not values.custom_document_xml or not values.custom_document_pdf
					self.assertTrue(status not in final or (status == "reported" and missing), row.name)

	def test_an_old_invoice_sent_today_is_checked(self):
		"""Read only: dated before the lookback, found through the log of sent invoices."""
		since = frappe.utils.add_days(frappe.utils.nowdate(), -status_sync.SYNC_LOOKBACK_DAYS)
		for doctype in status_sync.INVOICE_DOCTYPES:
			sql = status_sync._sent_late(frappe.qb.DocType(doctype), ["A"], COVORO_FINAL, since, None).get_sql()
			for part in ("E-Invoice Success Log", "`creation`>=", "`posting_date`<", "DISTINCT"):
				self.assertIn(part, sql)

	def test_dated_and_late_invoices_share_one_batch(self):
		dated, late = pending(status_sync.SYNC_BATCH_SIZE), [frappe._dict(name="A-LATE")]
		query = patch.object(status_sync, "_open_invoices")
		with query as open_invoices, patch.object(status_sync, "_sent_late") as sent_late:
			sent_late.return_value.run.return_value = late
			open_invoices.return_value.where.return_value.run.return_value = dated
			rows = status_sync._needs_work("Purchase Invoice", ["A"], COVORO_FINAL, "2027-01-01")
		self.assertEqual(len(rows), status_sync.SYNC_BATCH_SIZE)
		self.assertEqual(rows[0].name, "A-LATE")

	def test_each_run_starts_the_senders_of_waiting_charges(self):
		with (
			patch.object(status_sync, "start_senders") as start,
			patch.object(status_sync, "_companies_by_settings", return_value={}),
		):
			status_sync.sync_pending_invoices()
		start.assert_called_once()


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
