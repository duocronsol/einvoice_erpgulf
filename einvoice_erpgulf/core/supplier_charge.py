"""Send a supplier charge (core/invoice_roles.py) as our tax invoice to the supplier.

Integrations submit thousands of these in a day, a provider needs seconds for
each, and Frappe stops a bulk submit after 1,000 seconds. So the submit only marks
the invoice as waiting, and a few background senders work through the list. More
of them would keep the workers from other users' jobs.

Missing supplier data does not stop the submit: the reason is saved on the
invoice (Submit Response), and Send Invoice works after the correction.
"""

import time
from zlib import crc32

import frappe
from frappe import _
from frappe.utils import add_days, formatdate, getdate, now_datetime, strip_html
from frappe.utils.background_jobs import is_job_enqueued

from einvoice_erpgulf.core.einvoice_company import SETTINGS_DOCTYPE, EInvoiceCompany
from einvoice_erpgulf.core.invoice_roles import InvoiceRoles, sends_supplier_charges
from einvoice_erpgulf.core.invoice_status import NOT_SENT
from einvoice_erpgulf.core.provider_settings import get_active_provider_settings
from einvoice_erpgulf.core.registry import get_adapter, get_profile
from einvoice_erpgulf.core.validation import check_document

REASON_FIELD = "custom_submit_response"
WAITING = "Waiting to be sent."  # stored, so it is not translated
SENDERS = 3
RUN_SECONDS = 20 * 60  # then the 5-minute scheduler starts the sender again
JOB_TIMEOUT = 25 * 60
WAITING_DAYS = 7


# ---------------------------------------------------------------- document events
def fill_on_save(doc, method=None):
	"""Purchase Invoice validate: the e-invoice fields that nobody enters on these."""
	if InvoiceRoles(doc).is_supplier_charge and EInvoiceCompany(doc.company).enabled:
		get_profile(doc.company).complete_supplier_charge(doc)


def tell_form(doc, method=None):
	"""Purchase Invoice onload. A user may not be allowed to read the Debit Note."""
	doc.set_onload("einvoice_supplier_charge", InvoiceRoles(doc).is_supplier_charge)


# ---------------------------------------------------------------- sending
def send_later(doc):
	doc.db_set(REASON_FIELD, WAITING)
	frappe.db.after_commit.add(lambda: _start_sender(_sender_of(doc.name)))


def start_senders():
	"""Every 5 minutes, with the status sync: what a stopped worker or a full run left."""
	for sender in {_sender_of(name) for name in _waiting()}:
		_start_sender(sender)


def send_waiting(sender):
	"""One background sender. Each invoice is tried once in a run."""
	stop_at = time.monotonic() + RUN_SECONDS
	done = set()
	while names := [name for name in _waiting() if _sender_of(name) == sender and name not in done]:
		for name in names:
			if time.monotonic() > stop_at:
				return
			done.add(name)
			_send(name)


def _start_sender(sender):
	"""The invoice is saved and in the list, so a problem here must not reach the
	user: the scheduler starts the sender again. Frappe's duplicate check raises
	when the last job ends at this moment."""
	job_id = f"einvoice_supplier_charges_{sender}"
	try:
		if not is_job_enqueued(job_id):
			frappe.enqueue(
				"einvoice_erpgulf.core.supplier_charge.send_waiting",
				queue="long",
				timeout=JOB_TIMEOUT,
				job_id=job_id,
				deduplicate=True,
				sender=sender,
			)
	except Exception:
		frappe.logger("einvoice").warning(f"{job_id} not started", exc_info=True)


def _sender_of(name):
	return crc32(name.encode()) % SENDERS


def _waiting():
	"""The oldest first. The modified date keeps the query small on a large table."""
	companies = [name for name in EInvoiceCompany.enabled_names() if sends_supplier_charges(name)]
	if not companies:
		return []
	return frappe.get_all(
		"Purchase Invoice",
		filters={
			"docstatus": 1,
			"is_return": 1,
			"modified": [">=", add_days(now_datetime(), -WAITING_DAYS)],
			"company": ["in", companies],
			"custom_einvoice_status": NOT_SENT,
			REASON_FIELD: WAITING,
		},
		pluck="name",
		order_by="modified",
	)


def _send(name):
	from einvoice_erpgulf.core.send_purchase import generate_and_send_einvoice

	doc = frappe.get_doc("Purchase Invoice", name)
	if doc.docstatus != 1 or doc.get(REASON_FIELD) != WAITING:
		return  # cancelled or sent in the meantime
	try:
		if not InvoiceRoles(doc).is_supplier_charge:  # Output VAT was turned off after the submit
			doc.db_set(REASON_FIELD, None)
		else:
			generate_and_send_einvoice(doc)
	except frappe.ValidationError:
		pass  # check_before_send saved the reason, or another send is running
	except Exception as error:
		frappe.db.rollback()
		frappe.log_error(frappe.get_traceback(), f"E-Invoice supplier charge: {name}")
		save_reason(doc, error)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit
	doc.notify_update()  # an open form shows the result


def submit_or_queue(doc):
	"""Bulk send. The on_submit hook queues a draft. Each invoice is committed, so
	that a long list does not keep its locks until the end."""
	frappe.db.savepoint("supplier_charge")
	try:
		if doc.docstatus == 1:
			send_later(doc)
		else:
			doc.submit()
	except Exception:
		frappe.db.rollback(save_point="supplier_charge")
		raise
	frappe.db.commit()  # nosemgrep: frappe-manual-commit


def check_before_send(doc):
	"""Everything the e-invoice needs. Raises the reason, and keeps it on the invoice."""
	try:
		_fill_submitted(doc)
		_check_start_date(doc)
		check_document(doc)
		_check_company_address(doc)
		get_adapter(get_active_provider_settings(doc.company)).build_payload(doc)
	except frappe.ValidationError as error:
		save_reason(doc, error)
		raise


def save_reason(doc, error):
	"""Commits, because the error that follows rolls the request back."""
	text = strip_html(str(error).replace("<br>", "\n")).strip()
	doc.db_set(REASON_FIELD, _("Not sent: {0}").format(text))
	frappe.db.commit()  # nosemgrep: frappe-manual-commit


# ---------------------------------------------------------------- checks
def _fill_submitted(doc):
	"""An invoice submitted before its company had e-invoicing has none of the fields."""
	changed = get_profile(doc.company).complete_supplier_charge(doc)
	if changed:
		doc.db_set(changed)


def _check_start_date(doc):
	settings = EInvoiceCompany(doc.company).settings_name()
	start = frappe.db.get_value(SETTINGS_DOCTYPE, settings, "start_date") if settings else None
	if start and getdate(doc.posting_date) < start:
		frappe.throw(
			_("The invoice is dated {0}, before the E-Invoicing Start Date {1} in E-Invoice Provider Settings.").format(
				formatdate(doc.posting_date), formatdate(start)
			)
		)


def _check_company_address(doc):
	if not InvoiceRoles(doc).seller.address:
		frappe.throw(_("No address found for Company {0}. Add one, or select the Billing Address on the invoice.").format(doc.company))
