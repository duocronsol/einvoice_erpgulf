"""Link a received supplier e-invoice to the Purchase Invoice that is already here.

GOLD creates the Purchase Invoices, so a received e-invoice never creates one.
It is matched by the supplier's invoice number (bill_no), the supplier's TRN,
the TRN of the buying company, and invoice or credit note.

GOLD puts its own number on a purchase return, not the supplier's credit note
number. So a credit note often finds no number. Then the note names the return
with the same total, and a user links it (Link Purchase Invoice).

Nothing here changes a Purchase Invoice.
"""

import frappe
from frappe import _
from frappe.utils import add_days, flt, fmt_money, getdate, nowdate

from einvoice_erpgulf.core.permissions import load_invoice

INCOMING = "E-Invoice Incoming Invoice"
TO_MATCH, MATCHED, AMOUNT_DIFFERS, SELF_BILLED = "To Match", "Matched", "Amount Differs", "Self-billed"
CREDIT_NOTE = "Credit Note"
SELF_BILLED_TYPES = ("Self-billed Invoice", "Self-billed Credit Note")
TOLERANCE = 0.01
RETRY_DAYS = 60  # an invoice not matched by then needs a user
SAME_TOTAL_DAYS = 45  # how far a purchase return may be from the credit note date
PI_FIELDS = ("name", "supplier", "company", "currency", "grand_total", "base_grand_total")


class IncomingMatch:
	def __init__(self, incoming):
		self.row = incoming

	def run(self):
		"""Find the Purchase Invoice and save the result on the received invoice."""
		self.companies = _with_trn("Company", self.row.buyer_trn)
		self.suppliers = _with_trn("Supplier", self.row.supplier_trn)
		if self.row.document_type in SELF_BILLED_TYPES:
			return self._own_document()

		found = self._by_number({"supplier": ["in", self.suppliers]}) if self.suppliers else []
		if len(found) == 1:
			return self.link(found[0])
		if found:
			note = _("{0} purchase invoices have this number: {1}").format(len(found), _names(found))
		else:
			note = self._why_not_found()
		self._save(TO_MATCH, None, note)

	def link(self, pi):
		"""Link one Purchase Invoice and compare the totals."""
		taken = frappe.db.get_value(INCOMING, {"purchase_invoice": pi.name, "name": ["!=", self.row.name]}, "name")
		if taken:
			return self._save(
				TO_MATCH, None, _("{0} is already linked to another received invoice: {1}").format(pi.name, taken)
			)
		total = self._total_of(pi)
		if total is not None and abs(abs(flt(total)) - abs(flt(self.row.grand_total))) <= TOLERANCE + 1e-6:
			return self._save(MATCHED, pi, None)
		note = _("The e-invoice total is {0}. The total of {1} is {2}.").format(
			fmt_money(self.row.grand_total, currency=self.row.currency),
			pi.name,
			fmt_money(abs(flt(pi.grand_total)), currency=pi.currency),
		)
		self._save(AMOUNT_DIFFERS, pi, note)

	# ---------------------------------------------------------- search
	def _own_document(self):
		"""A self-billed document we issued: its number is the Purchase Invoice name."""
		pi = frappe.db.get_value(
			"Purchase Invoice",
			{"name": self.row.supplier_invoice_no, "company": ["in", self.companies]},
			PI_FIELDS,
			as_dict=True,
		) if self.companies else None
		if pi:
			self._save(SELF_BILLED, pi, None)
		else:
			self._save(TO_MATCH, None, _("This self-billed document was not created in this ERPNext."))

	def _by_number(self, filters):
		if not (self.companies and self.row.supplier_invoice_no):
			return []
		return self._purchase_invoices({"bill_no": self.row.supplier_invoice_no, **filters})

	def _purchase_invoices(self, filters):
		return frappe.get_all(
			"Purchase Invoice",
			filters={
				"docstatus": 1,
				"is_return": int(self.row.document_type == CREDIT_NOTE),
				"company": ["in", self.companies],
				**filters,
			},
			fields=list(PI_FIELDS),
			limit=5,
		)

	def _why_not_found(self):
		if not self.companies:
			return _("No Company has the buyer TRN {0}.").format(self.row.buyer_trn or "-")
		other = self._by_number({})
		if other:
			return _("{0} has this number, but the TRN of its supplier {1} is not {2}.").format(
				other[0].name, other[0].supplier, self.row.supplier_trn or "-"
			)
		if not self.suppliers:
			return _("No Supplier has the TRN {0}.").format(self.row.supplier_trn or "-")
		same_total = self._returns_with_same_total() if self.row.document_type == CREDIT_NOTE else []
		if same_total:
			return _("No purchase return has this number. Same supplier and total: {0}. Check it, then link it.").format(
				_names(same_total)
			)
		return _("No submitted Purchase Invoice has this number yet.")

	def _returns_with_same_total(self):
		date = getdate(self.row.invoice_date)
		total = abs(flt(self.row.grand_total))
		found = self._purchase_invoices({
			"supplier": ["in", self.suppliers],
			"posting_date": ["between", [add_days(date, -SAME_TOTAL_DAYS), add_days(date, SAME_TOTAL_DAYS)]],
			"grand_total": ["between", [-total - TOLERANCE, -total + TOLERANCE]],
		})
		return [pi for pi in found if not frappe.db.exists(INCOMING, {"purchase_invoice": pi.name})]

	# ---------------------------------------------------------- result
	def _total_of(self, pi):
		if pi.currency == self.row.currency:
			return pi.grand_total
		if frappe.get_cached_value("Company", pi.company, "default_currency") == self.row.currency:
			return pi.base_grand_total
		return None

	def _company(self):
		"""The buying company while no Purchase Invoice is linked. In a VAT group many
		companies have the buyer's TRN: then the company whose login received it."""
		if len(self.companies) == 1:
			return self.companies[0]
		return self.row.company if self.row.company in self.companies else None

	def _save(self, status, pi, note):
		company = pi.company if pi else self._company()
		supplier = pi.supplier if pi else (self.suppliers[0] if len(self.suppliers) == 1 else None)
		values = {
			"match_status": status,
			"purchase_invoice": pi.name if pi else None,
			"match_note": note,
			"company": company,
			"supplier": supplier,
		}
		if any((self.row.get(field) or None) != value for field, value in values.items()):
			self.row.db_set(values)


# ---------------------------------------------------------------- jobs and events
def match_open():
	"""Try the unmatched received invoices again: the Purchase Invoice may have come later."""
	names = frappe.get_all(
		INCOMING,
		filters={"match_status": TO_MATCH, "creation": [">", add_days(nowdate(), -RETRY_DAYS)]},
		pluck="name",
		order_by="creation desc",
	)
	for name in names:
		try:
			IncomingMatch(frappe.get_doc(INCOMING, name)).run()
			frappe.db.commit()  # nosemgrep: frappe-manual-commit
		except Exception:
			frappe.db.rollback()
			frappe.log_error(frappe.get_traceback(), f"Received invoice match: {name}")


def release_on_cancel(doc, method=None):
	"""Purchase Invoice on_cancel: its received invoice looks for the amended one."""
	name = frappe.db.get_value(INCOMING, {"purchase_invoice": doc.name, "match_status": ["!=", SELF_BILLED]}, "name")
	if name:
		frappe.db.set_value(
			INCOMING,
			name,
			{"match_status": TO_MATCH, "purchase_invoice": None, "match_note": _("{0} was cancelled.").format(doc.name)},
		)


# ---------------------------------------------------------------- called from the forms
@frappe.whitelist(methods=["GET", "POST"])
def get_received(purchase_invoice: str):
	"""The received invoice linked to this Purchase Invoice, for the line at the top of the form."""
	load_invoice("Purchase Invoice", purchase_invoice)
	return frappe.db.get_value(
		INCOMING,
		{"purchase_invoice": purchase_invoice, "match_status": ["is", "set"]},
		["name", "match_status", "supplier_invoice_no", "invoice_date", "match_note"],
		as_dict=True,
	)


@frappe.whitelist(methods=["POST"])
def link_purchase_invoice(incoming: str, purchase_invoice: str):
	"""Link Purchase Invoice button, for what the numbers alone cannot match."""
	row = frappe.get_doc(INCOMING, incoming)
	row.check_permission("read")
	pi = load_invoice("Purchase Invoice", purchase_invoice, "write")
	_check_link(row, pi)

	match = IncomingMatch(row)
	match.companies, match.suppliers = [pi.company], [pi.supplier]
	match.link(frappe._dict({field: pi.get(field) for field in PI_FIELDS}))
	if row.purchase_invoice != pi.name:
		frappe.throw(row.match_note)
	return row.match_status


def _check_link(row, pi):
	if not row.match_status or row.document_type in SELF_BILLED_TYPES:
		frappe.throw(_("This received document cannot be linked by hand."))
	if pi.docstatus != 1:
		frappe.throw(_("Submit {0} first.").format(pi.name))
	if bool(pi.is_return) != (row.document_type == CREDIT_NOTE):
		frappe.throw(_("Link a credit note to a purchase return, and an invoice to a normal purchase invoice."))
	for doctype, name, trn in (("Company", pi.company, row.buyer_trn), ("Supplier", pi.supplier, row.supplier_trn)):
		if name not in _with_trn(doctype, trn):
			frappe.throw(_("The TRN of {0} {1} is not {2}, the TRN on the e-invoice.").format(_(doctype), name, trn or "-"))


# ---------------------------------------------------------------- helpers
def _with_trn(doctype, trn):
	"""Companies or suppliers with this TRN. A VAT group member has the group's TRN in
	Tax ID, but the e-invoice can name its own TRN: that one starts with its TIN."""
	if not trn:
		return []
	return frappe.get_all(doctype, or_filters={"tax_id": trn, "custom_tin": trn[:10]}, pluck="name")


def _names(rows):
	return ", ".join(row.name for row in rows)
