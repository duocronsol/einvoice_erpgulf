"""The lines an e-invoice is built from.

An integration that creates large Sales Invoices can keep one summary row in
the items table and put the full lines in custom_einvoice_items, as
{"items": [<line>, ...]}. A line may hold only LINE_FIELDS, the Sales Invoice
Item fields that Covoro's e-invoice line is built from. The setup company's E-Invoice Provider
Settings row decides which source the e-invoice uses (Invoice Lines From). An
invoice with no JSON lines uses its items table.

Every builder reads its lines through einvoice_lines(doc), never doc.items.
"""

import json

import frappe
from frappe import _
from frappe.utils import flt

from einvoice_erpgulf.core.einvoice_company import SETTINGS_DOCTYPE, EInvoiceCompany

JSON_FIELD = "custom_einvoice_items"
SOURCE_FIELD = "invoice_lines_from"
JSON_SOURCE = "JSON Field"
ROW_DOCTYPE = "Sales Invoice Item"
TOLERANCE = 0.01

# The Sales Invoice Item fields Covoro's e-invoice line needs (PINT AE line
# fields: name, description, quantity and unit, prices, net amount, tax category
# and rate, item type, HS and SAC codes). A line may hold no other field.
LINE_FIELDS = frozenset((
	"item_code", "item_name", "description", "qty", "uom", "rate", "amount", "net_rate", "net_amount",
	"item_tax_template", "barcode", "custom_item_type_codes", "custom_hs_code_", "custom_sac_code",
))

# An API caller may send these as numbers ("custom_hs_code_": 100630), but every builder reads text.
_TEXT_FIELDS = (
	"item_code", "item_name", "description", "uom", "item_tax_template", "barcode",
	"custom_item_type_codes", "custom_hs_code_", "custom_sac_code",
)

# Row keys a copied Sales Invoice Item may carry. They are dropped: the
# position in the list is the line number.
_DROPPED_KEYS = frozenset(("doctype", "name", "idx", "parent", "parentfield", "parenttype"))


def einvoice_lines(doc):
	"""The rows the e-invoice lists: the JSON lines when they apply, else the items table."""
	lines = JsonLines(doc)
	return lines.rows() if lines.applies() else doc.get("items")


def validate_json_lines(doc, method=None):
	"""Sales Invoice before_submit: the JSON lines must be well formed and add up to the invoice."""
	lines = JsonLines(doc)
	if lines.applies():
		lines.check_totals()


class JsonLines:
	"""The JSON lines of one invoice."""

	def __init__(self, doc):
		self.doc = doc

	def applies(self):
		"""True when the invoice has JSON lines and its settings row reads them."""
		return (
			self.doc.doctype == "Sales Invoice"
			and bool(self.doc.get(JSON_FIELD))
			and _line_source(self.doc.company) == JSON_SOURCE
		)

	def rows(self):
		"""Unsaved Sales Invoice Item docs. Kept on the invoice object, because one
		send reads the lines several times."""
		value = self.doc.get(JSON_FIELD)
		cached = self.doc.flags.einvoice_lines
		if not cached or cached[0] != value:
			rows = [self._row(idx, data) for idx, data in enumerate(self._data(value), start=1)]
			cached = self.doc.flags.einvoice_lines = (value, rows)
		return cached[1]

	def check_totals(self):
		"""The lines must match the invoice's Net Total and VAT within TOLERANCE."""
		from einvoice_erpgulf.core.registry import get_profile
		from einvoice_erpgulf.core.standards.ubl.builder import line_tax

		rows = self.rows()
		profile = get_profile(self.doc.company)
		net = sum(flt(row.net_amount) for row in rows)
		vat = sum(flt(row.net_amount) * line_tax(self.doc, row, profile)[1] / 100 for row in rows)
		gaps = [
			(label, ours, theirs)
			for label, ours, theirs in (
				(_("Net Total"), net, flt(self.doc.net_total)),
				(_("VAT"), vat, flt(self.doc.total_taxes_and_charges)),
			)
			if abs(flt(ours, 2) - flt(theirs, 2)) > TOLERANCE + 1e-9
		]
		if gaps:
			self._fail(
				_("the lines do not add up to the invoice. {0}. The difference may be at most {1}.").format(
					"; ".join(_("{0}: lines {1}, invoice {2}").format(*self._money(gap)) for gap in gaps),
					TOLERANCE,
				)
			)

	def _data(self, value):
		"""The row dicts out of the field value: {"items": [...]}, or a bare list."""
		if isinstance(value, str):
			try:
				value = json.loads(value)
			except ValueError as e:
				self._fail(_("the value is not valid JSON ({0})").format(str(e)))
		rows = value.get("items") if isinstance(value, dict) else value
		if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
			self._fail(_('send {"items": [...]} with one object per invoice line'))
		return rows

	def _row(self, idx, data):
		unknown = set(data) - LINE_FIELDS - _DROPPED_KEYS
		if unknown:
			self._fail(
				_("line {0} has fields the e-invoice does not use: {1}. Use only: {2}").format(
					idx, ", ".join(sorted(unknown)), ", ".join(sorted(LINE_FIELDS))
				)
			)
		data = {**data, **{key: str(data[key]).strip() for key in _TEXT_FIELDS if _given(data, key)}}
		values = {key: value for key, value in data.items() if key not in _DROPPED_KEYS}
		row = frappe.new_doc(ROW_DOCTYPE, parent_doc=self.doc, parentfield="items")
		row.update(values)
		row.update(_amounts(data))
		row.idx = idx
		row.item_name = row.item_name or row.item_code
		self._check_row(idx, row, data)
		row.item_tax_rate = _template_rates(row.item_tax_template)
		return row

	def _check_row(self, idx, row, data):
		missing = [
			label
			for label, present in (
				("item_code / item_name", row.item_name),
				("qty", flt(row.qty)),
				("uom", row.uom),
				("rate / amount", _given(data, "rate") or _given(data, "amount")),
				("item_tax_template", row.item_tax_template),
			)
			if not present
		]
		if missing:
			self._fail(_("line {0}: set {1}").format(idx, ", ".join(missing)))
		if not frappe.db.exists("Item Tax Template", row.item_tax_template):
			self._fail(_("line {0}: Item Tax Template {1} does not exist").format(idx, row.item_tax_template))

	def _money(self, gap):
		label, ours, theirs = gap
		currency = self.doc.get("currency")
		return label, frappe.utils.fmt_money(ours, 2, currency), frappe.utils.fmt_money(theirs, 2, currency)

	def _fail(self, message):
		frappe.throw(_("E-Invoice Lines (JSON): {0}").format(message), title=_("E-Invoice Lines"))


def _line_source(company):
	"""Invoice Lines From on the settings row this company's invoices use, or None."""
	company = EInvoiceCompany(company)
	name = company.settings_name() if company.enabled else None
	return frappe.db.get_value(SETTINGS_DOCTYPE, name, SOURCE_FIELD) if name else None


def _amounts(data):
	"""qty, rate, amount, net_rate and net_amount, each filled from the others
	when the line leaves it out, as ERPNext fills an items row."""
	qty = flt(data.get("qty"))
	rate = flt(data["rate"]) if _given(data, "rate") else (flt(data.get("amount")) / qty if qty else 0)
	amount = flt(data["amount"]) if _given(data, "amount") else qty * rate
	return {
		"qty": qty,
		"rate": rate,
		"amount": amount,
		"net_rate": flt(data["net_rate"]) if _given(data, "net_rate") else rate,
		"net_amount": flt(data["net_amount"]) if _given(data, "net_amount") else amount,
	}


def _given(data, key):
	return data.get(key) not in (None, "")


def _template_rates(template):
	"""item_tax_rate for an Item Tax Template, as ERPNext stores it on an items row."""
	doc = frappe.get_cached_doc("Item Tax Template", template)
	return json.dumps({row.tax_type: flt(row.tax_rate) for row in doc.taxes})

