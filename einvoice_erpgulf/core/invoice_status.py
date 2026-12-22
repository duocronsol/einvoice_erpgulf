"""A new invoice starts as not sent.

The e-invoice status fields are no_copy, but Frappe's Amend copies no_copy
fields, and so does frappe.copy_doc in server code. A copied draft then showed
the original invoice's Document ID, "Success" and "Delivered". Bulk send skipped
it as already sent, and when its own send failed, it kept the old Document ID,
whose status the status sync then read.

A Sales Invoice is never sent before it exists, so every new one is reset.
A Purchase Invoice is reset only when it is an amendment: core/incoming.py
creates Purchase Invoices with the received Document ID and statuses.
"""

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
