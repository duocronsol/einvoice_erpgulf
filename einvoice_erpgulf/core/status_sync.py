"""Common e-invoice status sync: every country, every provider."""

import json
import frappe
from einvoice_erpgulf.core.provider_settings import get_active_provider_settings
from einvoice_erpgulf.core.registry import get_adapter
from einvoice_erpgulf.core.einvoice_company import EInvoiceCompany
from einvoice_erpgulf.core.supplier_charge import start_senders

INVOICE_DOCTYPES = ("Sales Invoice", "Purchase Invoice")
DEFAULT_FINAL_STATUSES = ("reported", "delivered", "rejected", "failed")
SYNC_LOOKBACK_DAYS = 7
SYNC_BATCH_SIZE = 50
NOT_SUBMITTED = "Not Submitted"


def _flag(adapter, name, default):
    return getattr(adapter, name, default)


def _final_statuses(adapter):
    """Adapter flag first, then the country profile, then the default."""
    profile_default = getattr(getattr(adapter, "profile", None), "final_reporting_statuses", DEFAULT_FINAL_STATUSES)
    return tuple(s.lower() for s in _flag(adapter, "FINAL_REPORTING_STATUSES", profile_default))


def _adapter_for(doc):
    return get_adapter(get_active_provider_settings(doc.company))


def attach_missing_documents(doctype, invoice_name):
    """Fetch only the XML / PDF this invoice doesn't have yet. attach.py
    logs failures to the Error Log; here they are swallowed (and their popup
    messages dropped) so a sync, poll or webhook is never interrupted."""
    from einvoice_erpgulf.core.attach import attach_document_pdf as get_document_pdf, attach_document_xml as get_document_xml

    current = frappe.db.get_value(
        doctype, invoice_name, ["custom_document_xml", "custom_document_pdf"], as_dict=True
    ) or {}

    for attached_field, fetch_fn in (
        ("custom_document_xml", get_document_xml),
        ("custom_document_pdf", get_document_pdf),
    ):
        if current.get(attached_field):
            continue
        messages_before = len(frappe.local.message_log)
        try:
            fetch_fn(doctype, invoice_name)
        except Exception:
            del frappe.local.message_log[messages_before:]


def refresh_invoice_status(doctype, invoice_name):
    """Same steps as the Get Status button: ask the adapter, store the
    response, set custom_reporting_status. Once reported, attach any missing
    XML / PDF. Returns the status (lower case) or None."""
    doc = frappe.get_doc(doctype, invoice_name)
    adapter = _adapter_for(doc)

    result = adapter.get_document_status(doctype, doc)
    if isinstance(result, dict) and "http_status" in result:
        body = result.get("response")
    else:
        body = result

    doc.db_set("custom_document_status_response", json.dumps(body, default=str), update_modified=False)

    status = result.get("reporting_status") if isinstance(result, dict) else None
    if not status:
        status = adapter.get_status_from_document_status(body)
    status = (status or "").strip().lower() or None

    if status and status != (doc.get("custom_reporting_status") or "").lower():
        doc.db_set("custom_reporting_status", status)

    if status == "reported" and _flag(adapter, "ATTACH_DOCUMENTS_IN_SYNC", True):
        attach_missing_documents(doctype, invoice_name)

    frappe.db.commit()  # nosemgrep: frappe-manual-commit
    return status


def sync_pending_invoices():
    """Scheduled every 5 minutes (hooks.py). For each Provider Settings row:
    the submitted invoices dated or sent in the last SYNC_LOOKBACK_DAYS days that
    still need work, SYNC_BATCH_SIZE at a time.

    Invoices that need no work are not selected. They used to fill the batch:
    Covoro never gives a PDF, so every delivered invoice matched "PDF not set",
    and once 50 of them existed no pending invoice was checked any more."""
    start_senders()  # supplier charges still waiting, for example after a restart
    since = frappe.utils.add_days(frappe.utils.nowdate(), -SYNC_LOOKBACK_DAYS)
    for settings_name, companies in _companies_by_settings().items():
        try:
            adapter = get_adapter(frappe.get_doc("E-Invoice Provider Settings", settings_name))
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"E-Invoice Status Sync Error - {settings_name}")
            continue
        if not _flag(adapter, "STATUS_SYNC_ENABLED", True):
            continue

        final = _final_statuses(adapter)
        for doctype in INVOICE_DOCTYPES:
            for row in _next_batch(doctype, settings_name, companies, final, since):
                _sync_row(doctype, row, adapter, final)


def _companies_by_settings():
    """{Provider Settings row: [companies]} for every e-invoicing company.
    A company without an enabled row sent nothing that needs checking."""
    groups = {}
    for company in EInvoiceCompany.enabled_names():
        settings_name = EInvoiceCompany(company).settings_name()
        if settings_name:
            groups.setdefault(settings_name, []).append(company)
    return groups


def _next_batch(doctype, settings_name, companies, final, since):
    """The next SYNC_BATCH_SIZE invoices by name after the last one checked,
    starting again from the first at the end. Invoices that stay pending for
    days then cannot keep the others out of the batch."""
    key = f"einvoice_status_sync:{doctype}:{settings_name}"
    after = frappe.cache().get_value(key)
    rows = _needs_work(doctype, companies, final, since, after)
    if after and len(rows) < SYNC_BATCH_SIZE:
        seen = {row.name for row in rows}
        rows += [row for row in _needs_work(doctype, companies, final, since) if row.name not in seen][
            : SYNC_BATCH_SIZE - len(rows)
        ]
    if rows:
        frappe.cache().set_value(key, rows[-1].name)
    else:
        frappe.cache().delete_value(key)
    return rows


def _needs_work(doctype, companies, final, since, after=None):
    """Sent invoices whose status is not final, and final "reported" ones that
    still miss their XML or PDF (only where "reported" is final)."""
    inv = frappe.qb.DocType(doctype)
    rows = _open_invoices(inv, companies, final, after).where(inv.posting_date >= since).run(as_dict=True)
    rows += _sent_late(inv, companies, final, since, after).run(as_dict=True)
    return sorted(rows, key=lambda row: row.name)[:SYNC_BATCH_SIZE]


def _sent_late(inv, companies, final, since, after):
    """Older invoices that were sent in the last days: a rebate is booked weeks
    after its date, and a refused invoice is sent again after a correction. The
    log finds them without reading the large invoice table."""
    log = frappe.qb.DocType("E-Invoice Success Log")
    return (
        _open_invoices(inv, companies, final, after)
        .join(log)
        .on(log.invoice_number == inv.name)
        .where(log.creation >= since)
        .where(inv.posting_date < since)
        .distinct()
    )


def _open_invoices(inv, companies, final, after):
    status = inv.custom_reporting_status
    needs_status = _unset(status) | status.notin(final)
    if "reported" in final:
        missing_file = _unset(inv.custom_document_xml) | _unset(inv.custom_document_pdf)
        needs_status = needs_status | ((status == "reported") & missing_file)

    query = (
        frappe.qb.from_(inv)
        .select(inv.name, status.as_("custom_reporting_status"))
        .where(inv.docstatus == 1)
        .where(inv.company.isin(companies))
        # custom_document_id defaults to "Not Submitted": that is not a sent invoice.
        .where(inv.custom_document_id.notin(["", NOT_SUBMITTED]))
        .where(needs_status)
        .orderby(inv.name)
        .limit(SYNC_BATCH_SIZE)
    )
    if after:
        query = query.where(inv.name > after)
    return query


def _unset(field):
    return field.isnull() | (field == "")


def _sync_row(doctype, row, adapter, final):
    """A final row here is a reported invoice missing XML / PDF. Adapters that
    attach files inside get_document_status get the status call instead."""
    try:
        status = (row.custom_reporting_status or "").lower()
        if status in final and _flag(adapter, "ATTACH_DOCUMENTS_IN_SYNC", True):
            attach_missing_documents(doctype, row.name)
            frappe.db.commit()  # nosemgrep: frappe-manual-commit
        else:
            refresh_invoice_status(doctype, row.name)
    except Exception:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), f"E-Invoice Status Sync Error - {row.name}")
