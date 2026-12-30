"""Validations hooked on Company and on Sales / Purchase Invoice."""
import frappe
from frappe import _
from einvoice_erpgulf.core.registry import adapter_class, assert_provider_registered, get_profile_for_country
from einvoice_erpgulf.core.einvoice_company import EInvoiceCompany, validate_use_parent

def validate_company_provider(doc, method=None):
    """Company.validate: the chosen provider must have an adapter registered
    in hooks.py for the company's country. Refuse here, on the Company form,
    rather than later on Provider Settings or at invoice submit."""
    validate_use_parent(doc)
    provider = doc.get("custom_einvoice_provider")
    if not provider:
        return
    profile = get_profile_for_country(doc.get("country"))
    assert_provider_registered(provider, country_code=profile.country_code)


def block_cancel_if_reported(doc, method=None):
    """before_cancel on Sales / Purchase Invoice: an invoice that reached the
    tax authority (or is on its way) cannot be cancelled in ERPNext; the only valid
    reversal is a credit / debit note that is itself reported."""
    reporting = (doc.get("custom_reporting_status") or "").strip().lower()
    einvoice = (doc.get("custom_einvoice_status") or "").strip().lower()

    # Never accepted by the tax authority -> safe to cancel
    if reporting in ("failed", "rejected"):
        return
    if einvoice != "success" and reporting not in ("reported", "pending"):
        return

    frappe.throw(
        _(
            "This invoice has already been sent for e-invoicing "
            "(reporting status: {0}) and cannot be cancelled. "
            "Create a Credit Note (Return) against it instead."
        ).format(reporting or "awaiting"),
        title=_("Cancellation not allowed"),
    )


def validate_accredited_service_provider(doc, method=None):
    """Runs before a Sales/Purchase Invoice is submitted. Provider and
    settings come from the company's e-invoicing setup (its own or its
    parent's); country rules from the invoice's own company."""
    ec = EInvoiceCompany(doc.company)

    if not ec.enabled:
        return

    provider = ec.provider
    if not provider:
        frappe.throw(_(
            "Select an E-Invoice Provider on {0} before submitting e-invoices."
        ).format(ec.setup_label))

    # Fail here, with a clear message, rather than deep inside submit.
    assert_provider_registered(provider, company=doc.company)

    if sent_on_submit(doc):
        check_document(doc)

    if not ec.settings_name():
        frappe.throw(_(
            "No enabled E-Invoice Provider Settings found for {0} under {1}. "
            "Set up its credentials before submitting e-invoices."
        ).format(provider, ec.setup_label))

    ec.check_trn()


def sent_on_submit(doc):
    """False for a Purchase Invoice whose provider sends it only by the Send Invoice
    button (self-billing). Most purchase invoices are then never sent, so
    their supplier needs no complete address."""
    if doc.doctype != "Purchase Invoice":
        return True
    return bool(getattr(adapter_class(doc.company), "AUTO_SEND_PURCHASE_ON_SUBMIT", True))


def check_document(doc):
    """What the invoice itself needs before it is sent."""
    # Country rules (profile.validate_document) before anything is sent.
    get_profile_for_country(EInvoiceCompany(doc.company).row.country).validate_document(doc)
    validate_party_address(doc)


def get_address_required_fields():
    return [
        ("address_line1", _("Address Line 1")),
        ("city", _("City")),
        ("pincode", _("Postal Code")),
        ("country", _("Country")),
        ("email_id", _("Email Address")),
        ("phone", _("Phone")),
    ]

def validate_party_address(doc):
    """Customer (Sales) / Supplier (Purchase) address must have every field
    e-invoicing needs. Lists all missing fields in one message."""
    if doc.doctype == "Sales Invoice":
        party_type, party = "Customer", doc.customer
        address_name = doc.get("customer_address") or frappe.db.get_value(
            "Customer", party, "customer_primary_address"
        )
    else:
        party_type, party = "Supplier", doc.supplier
        address_name = doc.get("supplier_address") or frappe.db.get_value(
            "Supplier", party, "supplier_primary_address"
        )

    if not address_name:
        frappe.throw(
            _("No address found for {0} <b>{1}</b>. Please add an address and select it on the invoice.").format(
                party_type, party
            ),
            title=_("Address Required"),
        )

    address = frappe.get_doc("Address", address_name)
    missing = [label for field, label in get_address_required_fields() if not (address.get(field) or "").strip()]

    # Emirate only for UAE addresses
    if (address.country or "").strip().lower() in ("united arab emirates", "uae") and not (
        address.get("emirate") or ""
    ).strip():
        missing.append(_("Emirate"))

    if missing:
        frappe.throw(
            _("Please fill these fields in {0} Address <b>{1}</b>:<br><br>• {2}").format(
                party_type, address.name, "<br>• ".join(missing)
            ),
            title=_("Address Details Missing"),
        )
  
def success_log(
    title=None,
    document_id=None,
    participant_id=None,
    invoice_number=None,
    reporting_status=None,
    exchange_status=None,
    status=None,
    submit_response=None,
):
    """Create E-Invoice Success Log"""

    try:
        log = frappe.get_doc(
            {
                "doctype": "E-Invoice Success Log",
                "title":  "E-Invoice Submitted Successfully",
                "document_id": document_id,
                "participant_id": participant_id,
                "invoice_number": invoice_number,
                "reporting_status": reporting_status,
                "exchange_status": exchange_status,
                "status": status,
                "submit_response": (
                    frappe.as_json(submit_response)
                    if isinstance(submit_response, (dict, list))
                    else submit_response
                ),
            }
        )

        log.insert(ignore_permissions=True)
        frappe.db.commit()

        return log.name

    except (
        ValueError,
        TypeError,
        KeyError,
        frappe.ValidationError,
    ) as e:
        frappe.log_error(
            title="E-Invoice Success Log Error",
            message=frappe.get_traceback(),
        )

        frappe.throw(_("Error in e-invoice success log: {0}").format(str(e)))