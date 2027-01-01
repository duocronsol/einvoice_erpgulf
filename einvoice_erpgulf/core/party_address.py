"""The fields that an e-invoice needs on the Address of the buyer or the supplier."""

import frappe
from frappe import _

UAE = ("united arab emirates", "uae")


def missing_fields(name):
	"""Labels of the empty fields on this Address."""
	address = frappe.get_cached_doc("Address", name)
	required = {
		"address_line1": _("Address Line 1"),
		"city": _("City"),
		"pincode": _("Postal Code"),
		"country": _("Country"),
		"email_id": _("Email Address"),
		"phone": _("Phone"),
	}
	if (address.country or "").strip().lower() in UAE:
		required["emirate"] = _("Emirate")
	return [label for field, label in required.items() if not (address.get(field) or "").strip()]
