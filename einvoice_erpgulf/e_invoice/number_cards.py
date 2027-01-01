import frappe
from einvoice_erpgulf.core.einvoice_company import EInvoiceCompany
from einvoice_erpgulf.core.invoice_roles import DEBIT_NOTE, sends_supplier_charges

# Purchase Invoice is the largest table of a retail site: count only recent ones.
SUPPLIER_CHARGE_DAYS = 60


def _count_field():
    """v16 wants the dict form for SQL functions; v15 only takes the string form."""
    if int(frappe.__version__.split(".")[0]) >= 16:
        return {"COUNT": "*", "as": "count"}
    return "count(name) as count"


def _start_date():
    """Earliest E-Invoicing Start Date. Older invoices were never meant to be sent, and
    the list behind the card must not offer them to the bulk send."""
    dates = frappe.get_all(
        "E-Invoice Provider Settings", filters={"enabled": 1, "start_date": ["is", "set"]}, pluck="start_date"
    )
    return min(dates, default=None)


@frappe.whitelist()
def get_not_submitted_sales_invoices(filters: str | dict | None = None):
    """Count submitted Sales Invoices not yet sent for e-invoicing.

    custom_einvoice_status defaults to "Not Submitted" on every invoice, so a plain
    count would include every company on the site. Count only companies that have
    e-invoicing enabled (own setup or the parent's), the same check submission uses.
    Invoices before the E-Invoicing Start Date are left out.
    """
    companies = EInvoiceCompany.enabled_names()
    route_filters = _not_submitted(companies)
    start = _start_date()
    if start:
        route_filters["posting_date"] = [">=", str(start)]
    return _card("Sales Invoice", route_filters, count=bool(companies))


@frappe.whitelist()
def get_not_submitted_supplier_charges(filters: str | dict | None = None):
    """Count the supplier charges (core/invoice_roles.py) of the last days that are
    not sent. The list behind the card is for Send E-Invoices, after the missing
    supplier data is filled in."""
    companies = [name for name in EInvoiceCompany.enabled_names() if sends_supplier_charges(name)]
    debit_notes = (
        frappe.get_all(DEBIT_NOTE, filters={"output_vat": 1}, pluck="name")
        if companies and frappe.db.exists("DocType", DEBIT_NOTE)
        else []
    )
    since = frappe.utils.getdate(frappe.utils.add_days(frappe.utils.nowdate(), -SUPPLIER_CHARGE_DAYS))
    route_filters = {
        **_not_submitted(companies),
        "is_return": 1,
        "debit_note": ["in", debit_notes],
        "posting_date": [">=", str(max(since, _start_date() or since))],
    }
    return _card("Purchase Invoice", route_filters, count=bool(debit_notes))


def _not_submitted(companies):
    return {
        "docstatus": 1,
        "custom_einvoice_status": "Not Submitted",
        "company": ["in", companies],
    }


def _card(doctype, route_filters, count):
    value = frappe.get_list(doctype, filters=route_filters, fields=[_count_field()])[0].count if count else 0
    return {
        "value": value,
        "fieldtype": "Int",
        "route": ["List", doctype],
        "route_options": route_filters,
    }
