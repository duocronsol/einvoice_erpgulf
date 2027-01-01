"""A new invoice starts as not sent.

The e-invoice status fields are no_copy, but Frappe's Amend copies no_copy
fields, and so does frappe.copy_doc in server code. A copied draft then showed
the original invoice's Document ID, "Success" and "Delivered". Bulk send skipped
it as already sent, and when its own send failed, it kept the old Document ID,
whose status the status sync then read.

A Sales Invoice is never sent before it exists, so every new one is reset.
A Purchase Invoice is reset only when it is an amendment or a supplier charge:
core/incoming.py creates Purchase Invoices with the received Document ID and statuses.

An invoice is sent once. It is sent again only after the provider refused it,
the same rule as the Send Invoice button (public/js). The server checks it too:
a second click, or bulk send, would otherwise send an accepted invoice again.
"""

from contextlib import contextmanager

import frappe
from frappe import _
from redis.exceptions import LockError

from einvoice_erpgulf.core.invoice_roles import is_supplier_charge

NOT_SENT = "Not Submitted"
RESEND_AFTER = ("failed", "rejected")
SEND_SECONDS = 600  # no send takes longer; then a lock left by a stopped worker is free again

STATUS_FIELDS = (
	"custom_document_id",
	"custom_einvoice_status",
	"custom_reporting_status",
	"custom_document_xml",
	"custom_document_pdf",
	"custom_submit_response",
	"custom_document_status_response",
)


def reset_on_insert(doc, method=None):
	"""Sales Invoice before_insert."""
	reset_status(doc)


def reset_on_amend(doc, method=None):
	"""Purchase Invoice before_insert."""
	if doc.get("amended_from") or is_supplier_charge(doc):
		reset_status(doc)


def reset_status(doc):
	"""Each status field back to its default ("Not Submitted" or empty)."""
	for fieldname in STATUS_FIELDS:
		df = doc.meta.get_field(fieldname)
		if df:
			doc.set(fieldname, df.default or None)


def can_send(einvoice_status, reporting_status):
	"""Never sent, or the provider refused it."""
	return (einvoice_status or NOT_SENT) == NOT_SENT or (reporting_status or "").lower() in RESEND_AFTER


@contextmanager
def sending(doc):
	"""One send of an invoice at a time. A row lock is not enough: saving the
	payload file commits before the request leaves, and that frees the row."""
	lock = frappe.cache().lock(_lock_key(doc), timeout=SEND_SECONDS)
	if not lock.acquire(blocking=False):
		_throw_sending(doc)
	try:
		yield
	finally:
		try:
			lock.release()
		except LockError:
			pass  # it expired


def refuse_while_sending(doc):
	"""before_cancel. Frappe has locked the row already, so a send that starts now
	waits for the cancel, and may_send() then finds the invoice cancelled."""
	if frappe.cache().exists(_lock_key(doc), shared=True):
		_throw_sending(doc)


def may_send(doc, method=None):
	"""True when the invoice may be sent now. Call it inside sending().

	It reads the latest status, with a row lock. On submit an invoice that has a
	Document ID (an incoming Purchase Invoice) is skipped quietly. Other callers
	get an error."""
	docstatus, einvoice_status, reporting_status = frappe.db.get_value(
		doc.doctype, doc.name, ["docstatus", "custom_einvoice_status", "custom_reporting_status"], for_update=True
	)
	if docstatus != 1:  # cancelled while it waited in the list of a sender
		frappe.throw(_("{0} is not submitted, so it was not sent.").format(doc.name))
	if can_send(einvoice_status, reporting_status):
		return True
	if method == "on_submit":
		return False
	frappe.throw(
		_("{0} was already sent for e-invoicing (status: {1}). Send it again only after the provider refuses it.").format(
			doc.name, reporting_status or einvoice_status
		),
		title=_("Already sent"),
	)


def _lock_key(doc):
	"""The full key. lock() takes no short one, so exists() gets shared=True."""
	return frappe.cache().make_key(f"einvoice_sending:{doc.doctype}:{doc.name}")


def _throw_sending(doc):
	frappe.throw(
		_("{0} is being sent now. Wait a minute, then reload the page.").format(doc.name),
		title=_("Already sending"),
	)
