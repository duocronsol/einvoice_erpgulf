import frappe
from einvoice_erpgulf.core.einvoice_company import EInvoiceCompany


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
    route_filters = {
        "docstatus": 1,
        "custom_einvoice_status": "Not Submitted",
        "company": ["in", companies],
    }
    start = _start_date()
    if start:
        route_filters["posting_date"] = [">=", str(start)]

    value = 0
    if companies:
        value = frappe.get_list(
            "Sales Invoice",
            filters=route_filters,
            fields=[_count_field()],
        )[0].count

    return {
        "value": value,
        "fieldtype": "Int",
        "route": ["List", "Sales Invoice"],
        "route_options": route_filters,
    }
