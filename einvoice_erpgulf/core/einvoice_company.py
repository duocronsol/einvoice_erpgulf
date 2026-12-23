"""Which company's e-invoicing setup an invoice uses.

A company in its parent's VAT group can tick "Use Parent Company's
E-Invoicing". Its invoices then use the parent's enabled flag, provider and
E-Invoice Provider Settings row. The seller on the invoice (name, TRN,
address) stays the company itself. One level only, like the branch rule in
zatca_erpgulf.

Read the Company e-invoice setup only through this module.
"""

import frappe
from frappe import _

USE_PARENT_FIELD = "custom_einvoice_use_parent"
ENABLED_FIELD = "custom_einvoice_enabled"
PROVIDER_FIELD = "custom_einvoice_provider"
SETTINGS_DOCTYPE = "E-Invoice Provider Settings"

_FIELDS = ("name", "parent_company", "is_group", "country", "tax_id", ENABLED_FIELD, PROVIDER_FIELD, USE_PARENT_FIELD)


class EInvoiceCompany:
	"""E-invoicing view of one Company."""

	def __init__(self, company):
		self.name = company
		self.row = _company(company)
		self.uses_parent = _uses_parent(self.row)
		self.setup_company = self.row.parent_company if self.uses_parent else company

	@property
	def setup_row(self):
		return _company(self.setup_company) if self.uses_parent else self.row

	@property
	def enabled(self):
		return bool(self.setup_row.get(ENABLED_FIELD))

	@property
	def provider(self):
		return self.setup_row.get(PROVIDER_FIELD)

	@property
	def setup_label(self):
		"""Setup company for messages; names this company too when they differ."""
		if not self.uses_parent:
			return self.name
		return _("{0} (setup used by {1})").format(self.setup_company, self.name)

	def settings_name(self):
		"""Name of the enabled Provider Settings row for the setup company, or None."""
		if not self.provider:
			return None
		return frappe.db.get_value(
			SETTINGS_DOCTYPE,
			{"company": self.setup_company, "provider": self.provider, "enabled": 1},
			"name",
		)

	def check_trn(self):
		"""A company on its parent's setup must be in the parent's VAT group:
		the provider's token is bound to one TIN."""
		if not self.uses_parent:
			return
		own = _trn(self.row)
		parent = _trn(self.setup_row)
		if not own:
			frappe.throw(_("Set the Tax ID (TRN) on Company {0}.").format(self.name))
		if own != parent:
			frappe.throw(
				_(
					"{0} uses the e-invoicing setup of {1}, but its TRN {2} is not {1}'s TRN {3}. "
					"Only members of the parent's VAT group can use it."
				).format(self.name, self.setup_company, own, parent or _("(empty)"))
			)

	@classmethod
	def enabled_names(cls):
		"""Companies whose invoices are e-invoiced: own flag, or the parent's flag
		through the tick."""
		rows = frappe.get_all("Company", fields=list(_FIELDS))
		by_name = {row.name: row for row in rows}
		names = []
		for row in rows:
			setup = by_name.get(row.parent_company) if _uses_parent(row) else row
			if setup and setup.get(ENABLED_FIELD):
				names.append(row.name)
		return names


def validate_use_parent(doc):
	"""Company.validate: the tick needs a parent in the same country and, when
	the company has a TRN, the parent's TRN."""
	if not doc.get(USE_PARENT_FIELD):
		return
	if doc.is_group or not doc.parent_company:
		frappe.throw(_("Use Parent Company's E-Invoicing needs a Parent Company, and the company must not be a group."))
	parent = _company(doc.parent_company)
	if parent.country != doc.country:
		frappe.throw(
			_("Use Parent Company's E-Invoicing: {0} is in {1}, but {2} is in {3}.").format(
				doc.name, doc.country, parent.name, parent.country
			)
		)
	own = _trn(doc)
	if own and own != _trn(parent):
		frappe.throw(
			_("Use Parent Company's E-Invoicing: the TRN {0} is not the TRN of {1} ({2}).").format(
				own, parent.name, _trn(parent) or _("empty")
			)
		)


def extend_bootinfo(bootinfo):
	"""Forms show e-invoice buttons only for these companies (public/js).

	einvoice_countries and einvoice_company_countries drive the depends_on of the
	country fields: a Kuwait invoice shows no UAE or Oman field. Invoices keep no
	reliable country of their own (custom_company_country is empty on old ones).
	"""
	from einvoice_erpgulf.core.registry import _countries

	bootinfo.einvoice_companies = EInvoiceCompany.enabled_names()
	countries = list(_countries())
	bootinfo.einvoice_countries = countries
	bootinfo.einvoice_company_countries = dict(
		frappe.get_all("Company", filters={"country": ["in", countries]}, fields=["name", "country"], as_list=True)
	)


def _uses_parent(row):
	return bool(row.get(USE_PARENT_FIELD) and row.get("parent_company") and not row.get("is_group"))


def _trn(row):
	return (row.get("tax_id") or "").strip()


def _company(name):
	row = frappe.get_cached_value("Company", name, _FIELDS, as_dict=True)
	if not row:
		frappe.throw(_("Company {0} not found.").format(name), frappe.DoesNotExistError)
	return row
