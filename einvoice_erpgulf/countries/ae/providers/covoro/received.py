"""Supplier e-invoices received through Covoro (Technical Document v1.1, p. 44 and 49).

Every hour: read the list, download the invoices not stored yet, save each one
as an E-Invoice Incoming Invoice and match it to its Purchase Invoice
(core/incoming_match.py). The list also has the self-billed documents we sent.
"""

import base64
from datetime import UTC, datetime, timedelta

import frappe
from frappe import _
from frappe.utils import flt, now_datetime, time_diff_in_seconds
from frappe.utils.file_manager import save_file

from einvoice_erpgulf.core.incoming_match import INCOMING, TO_MATCH, IncomingMatch
from einvoice_erpgulf.countries.ae import pint_ae
from einvoice_erpgulf.countries.ae.providers.covoro.attachments import MIME_TYPES

FIRST_PULL_HOURS = 7 * 24
OVERLAP_HOURS = 24  # Covoro lists an invoice by the time it was created, which can be before we receive it
MAX_PULL_HOURS = 30 * 24
DOCUMENT_TYPES = {
	"380": "Invoice",
	"480": "Invoice",
	"381": "Credit Note",
	"81": "Credit Note",
	"389": "Self-billed Invoice",
	"261": "Self-billed Credit Note",
}


class ReceivedInvoices:
	def __init__(self, adapter):
		self.adapter = adapter
		self.settings = adapter.settings
		self.created, self.failed = [], []

	def pull(self, hours=None):
		"""Store the new invoices. Without hours: everything since the last complete
		run. A run with a failed invoice is not complete, so the next one tries it again."""
		started = now_datetime()
		for row in self.adapter.received_rows(hours or self._hours_since_last_pull()):
			if not frappe.db.exists(INCOMING, {"document_id": row["uuid"]}):
				self._pull_one(row)
		if self.failed:
			frappe.log_error("\n\n".join(self.failed), f"Covoro received invoices: {self.settings.name}")
		elif not hours:
			self.settings.db_set("last_incoming_pull", started, update_modified=False)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		return self.created

	def _pull_one(self, row):
		"""Each invoice is saved by itself, so one bad invoice does not stop the others."""
		try:
			name = self.store(row, self.adapter.received_xml(row["uuid"]))
			frappe.db.commit()  # nosemgrep: frappe-manual-commit
			self.created.append(name)
		except frappe.DuplicateEntryError:  # another pull stored it at the same time
			frappe.db.rollback()
			frappe.clear_messages()
		except Exception:
			frappe.db.rollback()
			self.failed.append(f"{row.get('invNum')} ({row['uuid']})\n{frappe.get_traceback()}")

	def store(self, row, xml):
		invoice = pint_ae.parse_received_ubl(xml)
		number, seller = invoice["document_id"], invoice["supplier_name"] or invoice["vat_number"]
		if not (number and seller):
			frappe.throw(_("The received document {0} has no invoice number or no supplier.").format(row["uuid"]))
		doc = frappe.get_doc({
			"doctype": INCOMING,
			"document_id": row["uuid"],
			"match_status": TO_MATCH,
			"company": self.settings.company,
			"document_type": DOCUMENT_TYPES.get(invoice["type_code"], invoice["type_code"]),
			"supplier_name": invoice["supplier_name"],
			"supplier_trn": invoice["vat_number"],
			"buyer_trn": invoice["buyer_vat_number"],
			"supplier_invoice_no": number,
			"original_invoice_no": invoice["original_invoice"],
			"invoice_date": invoice["posting_date"],
			"currency": invoice["currency"],
			"tax_amount": flt(invoice["tax_amount"], 2),
			"grand_total": flt(invoice["grand_total"], 2),
			"submit_response": frappe.as_json({"settings": self.settings.name, **row})[:1000],
		}).insert(ignore_permissions=True)
		self._attach(doc, xml)
		IncomingMatch(doc).run()
		return doc.name

	def _attach(self, doc, xml):
		"""The XML itself, and the files the supplier sent inside it."""
		file = _save(doc, f"{_file_safe(doc.supplier_invoice_no)}.xml", xml)
		doc.db_set("incoming_invoice_file", file.file_url)
		for name, content in _embedded_files(xml):
			frappe.db.savepoint("supplier_file")
			try:
				_save(doc, name, content)
			except Exception:  # Frappe refuses a damaged PDF; it is still in the XML
				frappe.db.rollback(save_point="supplier_file")
				frappe.clear_messages()
				frappe.log_error(frappe.get_traceback(), f"Covoro received file {name}: {doc.name}")

	def _hours_since_last_pull(self):
		last = self.settings.get("last_incoming_pull")
		if not last:
			return FIRST_PULL_HOURS
		return min(time_diff_in_seconds(now_datetime(), last) / 3600 + OVERLAP_HOURS, MAX_PULL_HOURS)


def utc_window(hours):
	"""(from, to) of the last hours, as Covoro writes a time."""
	to_date = datetime.now(UTC)
	return tuple(d.strftime("%Y-%m-%dT%H:%M:%SZ") for d in (to_date - timedelta(hours=float(hours)), to_date))


def _embedded_files(xml):
	"""(name, bytes) of each attachment of an accepted type."""
	root = pint_ae.parse_xml(xml.encode("utf-8"))
	for node in root.iterfind("cac:AdditionalDocumentReference/cac:Attachment/cbc:EmbeddedDocumentBinaryObject", pint_ae.NS):
		name = _file_safe(node.get("filename") or "")
		if name.lower().endswith(tuple(MIME_TYPES)):
			yield name, base64.b64decode("".join(node.itertext()))


def _save(doc, name, content):
	return save_file(fname=name, content=content, dt=doc.doctype, dn=doc.name, is_private=1)


def _file_safe(name):
	return name.replace("/", "-").replace("\\", "-")
