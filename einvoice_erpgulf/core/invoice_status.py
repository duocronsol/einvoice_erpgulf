"""A new invoice starts as not sent.

The e-invoice status fields are no_copy, but Frappe's Amend copies no_copy
fields, and so does frappe.copy_doc in server code. A copied draft then showed
the original invoice's Document ID, "Success" and "Delivered". Bulk send skipped
it as already sent, and when its own send failed, it kept the old Document ID,
whose status the status sync then read.

A Sales Invoice is never sent before it exists, so every new one is reset.
A Purchase Invoice is reset only when it is an amendment: core/incoming.py
creates Purchase Invoices with the received Document ID and statuses.

An invoice is sent once. It is sent again only after the provider refused it,
the same rule as the Send Invoice button (public/js). The server checks it too:
a second click, or bulk send, would otherwise send an accepted invoice again.
"""

import frappe
from frappe import _

NOT_SENT = "Not Submitted"
RESEND_AFTER = ("failed", "rejected")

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
	if doc.get("amended_from"):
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


def may_send(doc, method=None):
	"""Lock the invoice row; True when the invoice may be sent now.

	With the row locked, a second Send Invoice click or a bulk send waits until
	the first send commits, then reads "Success". On submit the row is already
	locked by the submit itself, and an invoice that has a Document ID (an
	incoming Purchase Invoice) is skipped quietly. Other callers get an error."""
	einvoice_status, reporting_status = frappe.db.get_value(
		doc.doctype, doc.name, ["custom_einvoice_status", "custom_reporting_status"], for_update=True
	)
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
