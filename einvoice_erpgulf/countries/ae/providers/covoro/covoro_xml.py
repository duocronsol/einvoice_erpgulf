"""Covoro's shape of the PINT-AE document (Technical Document v1.1).

Covoro takes the same UBL 2.1 PINT-AE XML as the other UAE providers
(countries/ae/pint_ae.py), with these differences from their samples:
- no CustomizationID / ProfileID: Covoro adds them;
- every document is an <Invoice>; a credit note has InvoiceTypeCode 381
  (261 when self-billed) and DiscrepancyResponse/ResponseCode (Master A9);
- a document whose lines are all exempt or out of scope of tax (categories E
  and O) is an "invoice out of scope of tax" (480), and its credit note is a "credit note
  related to goods or services" (81), as in Covoro's mapping for Grand Hyper;
- every item has CommodityClassification (item type, RCM nature, HS code)
  and, for services, AdditionalItemIdentification (SAC). Validation rules
  12-15: item type always; HS for goods, SAC for services, both for "Both";
  the RCM nature only on reverse charge lines.
- tax categories per rules 8-10: reverse charge carries the VAT rate (the
  tax amount stays 0) and the item's barcode (GTIN), "not subject to tax" and
  exempt have no rate, and only exempt lines carry an exemption reason.
- a party registered by trade licence needs the issuing authority, and a
  bank transfer needs the payee's IBAN (checked before sending);
- the payee account has schemeID="IBAN" when it is an IBAN, as in Covoro's samples.
"""

import re

import frappe
from frappe import _
from lxml import etree

from einvoice_erpgulf.core.codes import split_code
from einvoice_erpgulf.countries.ae import pint_ae
from einvoice_erpgulf.countries.ae.pint_ae import NS, el
from einvoice_erpgulf.countries.ae.providers.covoro.covoro_document import (
	apply_transaction_details,
	check_against_invoice,
	limit_quantity_decimals,
)
from einvoice_erpgulf.core.invoice_lines import einvoice_lines

INVOICE_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
REVERSE_CHARGE_RATE = "5"  # UAE VAT rate; Covoro rule 9 wants it on AE categories
# Covoro's master A5. The sandbox refuses the others in our list (31, 42, 48, 58).
PAYMENT_MEANS_CODES = ("1", "10", "20", "21", "30", "49", "54", "55", "68")
BANK_TRANSFER_CODES = ("30", "31", "42", "58")  # need PayeeFinancialAccount/ID
IBAN = re.compile(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}")  # ISO 13616 shape; AE is 23 characters
NO_AUTHORITY_BUYERS = ("9900000098", "9900000099")  # Covoro's endpoints for buyers without a TIN
OUT_OF_SCOPE_TYPES = {"380": "480", "381": "81"}  # invoice / credit note when no line is taxable
UNTAXED = {"E", "O"}
SELF_BILLED_CREDIT_NOTE = {"396": "261"}  # UNCL1001 code -> Covoro's Master A1
RENAMED = {
	"CreditNoteTypeCode": "InvoiceTypeCode",
	"CreditNoteLine": "InvoiceLine",
	"CreditedQuantity": "InvoicedQuantity",
}
# DiscrepancyResponse goes before the first of these that is present
AFTER_DISCREPANCY = (
	"OrderReference", "BillingReference", "DespatchDocumentReference", "ReceiptDocumentReference",
	"ContractDocumentReference", "AdditionalDocumentReference", "ProjectReference",
	"AccountingSupplierParty",
)
# Item children that come after the identifications, in UBL order
AFTER_IDENTIFICATION = ("CatalogueDocumentReference", "ItemSpecificationDocumentReference", "OriginCountry")
AFTER_CLASSIFICATION = ("TransactionConditions", "HazardousItem", "ClassifiedTaxCategory")


def build_covoro_xml(adapter, doc):
	"""UTF-8 XML bytes for doc in Covoro's shape. Throws a clear message
	before anything is built when an item or a credit note misses a code
	Covoro requires."""
	item_codes = [ItemCodes.of(doc, row) for row in einvoice_lines(doc)]
	reason = credit_note_reason(doc)

	root = pint_ae.parse_xml(pint_ae.build_pint_ae(adapter, doc))
	for tag in ("CustomizationID", "ProfileID"):
		node = root.find(f"cbc:{tag}", NS)
		if node is not None:
			root.remove(node)
	if etree.QName(root).localname == "CreditNote":
		root = _as_invoice(root)
	if reason:
		_insert_before_first(root, _discrepancy(reason), AFTER_DISCREPANCY)
	_apply_tax_rules(root)
	_apply_type_code(root)
	_mark_iban(root)

	lines = root.findall("cac:InvoiceLine", NS)
	for line, codes in zip(lines, item_codes, strict=True):  # the builder writes one line per item, in order
		codes.apply(line)
	limit_quantity_decimals(root)
	apply_transaction_details(root, doc)
	check_own_tin(root, doc, adapter.tin())
	check_parties_and_payment(root, doc)
	check_against_invoice(root, doc)
	return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def check_own_tin(root, doc, login_tin):
	"""Our company on the document must be the one that logs in at Covoro."""
	role = "AccountingCustomerParty" if doc.doctype == "Purchase Invoice" else "AccountingSupplierParty"
	tin = root.findtext(f"cac:{role}/cac:Party/cbc:EndpointID", namespaces=NS)
	if tin != login_tin:
		frappe.throw(
			_("The e-invoice of {0} has TIN {1}, but the Covoro login is for TIN {2}. Enter the TIN Number on Company {0}.").format(
				doc.company, tin or "-", login_tin
			),
			title=_("Covoro e-invoice"),
		)


def check_parties_and_payment(root, doc):
	"""Covoro rules on parties and payment, all problems in one message."""
	problems = _missing_authorities(root, doc)
	means = root.findtext("cac:PaymentMeans/cbc:PaymentMeansCode", namespaces=NS)
	if means and means not in PAYMENT_MEANS_CODES:
		problems.append(
			_("Covoro does not accept Payment Means Code {0}. Set one of these on the {1}: {2}.").format(
				means,
				_("Mode of Payment") if doc.doctype == "Sales Invoice" else _("Purchase Invoice"),
				", ".join(PAYMENT_MEANS_CODES),
			)
		)
	elif means in BANK_TRANSFER_CODES and root.find("cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID", NS) is None:
		problems.append(
			_("Payment means {0} is a bank transfer, so Covoro needs the IBAN: add a Bank Account with IBAN for {1} and tick Is Company Account.").format(
				means, doc.company
			)
			if doc.doctype == "Sales Invoice"
			else _("Payment means {0} is a bank transfer, so Covoro needs the IBAN: add a Bank Account with IBAN for supplier {1}.").format(
				means, doc.supplier
			)
		)
	if problems:
		frappe.throw("<br>".join(problems), title=_("Covoro e-invoice"))


def _missing_authorities(root, doc):
	"""Parties registered by trade licence (TL) without the issuing authority."""
	if doc.doctype == "Purchase Invoice":  # self-billed: the supplier sells
		parties = (("Supplier", doc.supplier), ("Company", doc.company))
	else:
		parties = (("Company", doc.company), ("Customer", doc.customer))
	out = []
	for (doctype, name), role in zip(parties, ("AccountingSupplierParty", "AccountingCustomerParty")):
		party = root.find(f"cac:{role}/cac:Party", NS)
		registration = party.find("cac:PartyLegalEntity/cbc:CompanyID", NS) if party is not None else None
		if registration is None or registration.get("schemeAgencyID") != "TL" or registration.get("schemeAgencyName"):
			continue
		if role == "AccountingCustomerParty" and party.findtext("cbc:EndpointID", namespaces=NS) in NO_AUTHORITY_BUYERS:
			continue
		out.append(
			_("{0} {1}: set Legal Registration Authority (who issued the trade licence).").format(_(doctype), name)
		)
	return out


def credit_note_reason(doc):
	"""Credit note reason code (Master A9) for a return, else None."""
	if not doc.get("is_return"):
		return None
	code = split_code(doc.get("custom_credit_note_reason_code"))[0]
	if not code:
		frappe.throw(
			_("Set Credit Note Reason Code on {0}: Covoro needs it for a credit note.").format(doc.name),
			title=_("Covoro e-invoice"),
		)
	return code


class ItemCodes:
	"""Item type (G/S/B), HS code, SAC code and RCM nature of one invoice row."""

	def __init__(self, idx, item_name, item_type, hs, sac, rcm, gtin=None):
		self.idx, self.item_name, self.gtin = idx, item_name, gtin
		self.item_type, self.hs, self.sac, self.rcm = item_type, hs, sac, rcm

	@classmethod
	def of(cls, doc, row):
		"""Row values first; the Item master fills rows saved before the fields existed."""
		master = frappe.get_cached_value(
			"Item", row.item_code, ["custom_item_type_codes", "custom_hs_code_", "custom_sac_code"], as_dict=True
		) if row.get("item_code") else None
		master = master or frappe._dict()
		codes = cls(
			row.idx,
			row.item_name or row.item_code,
			split_code(row.get("custom_item_type_codes") or master.custom_item_type_codes)[0],
			_clean(row.get("custom_hs_code_") or master.custom_hs_code_),
			_clean(row.get("custom_sac_code") or master.custom_sac_code),
			_rcm_nature(doc, row),
			_gtin(row),
		)
		codes.check()
		return codes

	def check(self):
		"""Covoro validation rules 12-15."""
		if self.item_type not in ("G", "S", "B"):
			self._fail(_("set Item Type (Goods / Services / Both)"))
		if self.item_type in ("G", "B") and not self.hs:
			self._fail(_("set the HS code"))
		if self.item_type in ("S", "B") and not self.sac:
			self._fail(_("set the SAC code"))

	def apply(self, line):
		"""Write the codes into one cac:InvoiceLine."""
		item = line.find("cac:Item", NS)
		if self.sac and item.find("cac:AdditionalItemIdentification", NS) is None:
			ident = el("cac", "AdditionalItemIdentification")
			ident.append(el("cbc", "ID", self.sac, schemeID="SAC"))
			_insert_before_first(item, ident, AFTER_IDENTIFICATION + ("CommodityClassification",) + AFTER_CLASSIFICATION)
		if item.find("cac:CommodityClassification", NS) is None:
			_insert_before_first(item, self._classification(line), AFTER_CLASSIFICATION)

	def _classification(self, line):
		# Covoro's order: CommodityCode, NatureCode, ItemClassificationCode
		node = el("cac", "CommodityClassification")
		node.append(el("cbc", "CommodityCode", self.item_type))
		category = line.find("cac:Item/cac:ClassifiedTaxCategory/cbc:ID", NS)
		if category is not None and category.text == "AE":
			if not self.rcm:
				self._fail(_("reverse charge: set RCM Nature Code on the Item Tax Template or the invoice"))
			node.append(el("cbc", "NatureCode", self.rcm))
			self._add_gtin(line.find("cac:Item", NS))
		if self.hs:
			node.append(el("cbc", "ItemClassificationCode", self.hs, listID="HS", listVersionID="1.0"))
		return node

	def _add_gtin(self, item):
		if not self.gtin:
			self._fail(_("reverse charge: set the barcode (GTIN)"))
		node = el("cac", "StandardItemIdentification")
		node.append(el("cbc", "ID", self.gtin, schemeID="0160"))
		_insert_before_first(item, node, ("AdditionalItemIdentification", *AFTER_IDENTIFICATION, "CommodityClassification", *AFTER_CLASSIFICATION))

	def _fail(self, what):
		frappe.throw(
			_("Row {0} ({1}): {2} on the invoice line or on the Item. Covoro needs it.").format(self.idx, self.item_name, what),
			title=_("Covoro e-invoice"),
		)


def _gtin(row):
	"""The row's barcode, else the first barcode of the Item."""
	if row.get("barcode"):
		return row.barcode
	return frappe.db.get_value("Item Barcode", {"parent": row.item_code}, "barcode", order_by="idx") if row.get("item_code") else None


def _rcm_nature(doc, row):
	"""RCM nature code (Master A8): the Item Tax Template's, else the invoice's,
	as KGRN reads it. Only written on reverse charge (AE) lines."""
	if row.get("item_tax_template"):
		label = frappe.get_cached_value("Item Tax Template", row.item_tax_template, "custom_rcm_nature_code")
	else:
		label = doc.get("custom_rcm_nature_code")
	return split_code(label)[0] if label else None


def _as_invoice(credit_note):
	"""The same document under an <Invoice> root with Invoice tag names."""
	nsmap = {None: INVOICE_NS, "cac": NS["cac"], "cbc": NS["cbc"]}
	root = etree.Element(etree.QName(INVOICE_NS, "Invoice"), nsmap=nsmap)
	for child in list(credit_note):
		root.append(child)
	for node in root.iter():
		if not isinstance(node.tag, str):
			continue
		qname = etree.QName(node)
		if qname.localname in RENAMED:
			node.tag = etree.QName(qname.namespace, RENAMED[qname.localname])
	return pint_ae.parse_xml(etree.tostring(root))  # re-parse: drops namespace declarations left on the children


def _apply_tax_rules(root):
	"""Covoro rules 8-10 on every line, allowance and subtotal tax category."""
	for node in root.iter(f"{{{NS['cac']}}}ClassifiedTaxCategory", f"{{{NS['cac']}}}TaxCategory"):
		category = node.find("cbc:ID", NS)
		code = category.text if category is not None else None
		percent = node.find("cbc:Percent", NS)
		if code == "AE" and percent is not None:
			percent.text = REVERSE_CHARGE_RATE
		elif code in UNTAXED and percent is not None:
			node.remove(percent)
		if code != "E":
			for tag in ("TaxExemptionReasonCode", "TaxExemptionReason"):
				extra = node.find(f"cbc:{tag}", NS)
				if extra is not None:
					node.remove(extra)
	_copy_exemption_reason_to_lines(root)


def _copy_exemption_reason_to_lines(root):
	"""Exempt lines carry the reason too, and no VAT amount."""
	source = next(
		(
			node
			for node in root.findall("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory", NS)
			if node.findtext("cbc:ID", namespaces=NS) == "E"
		),
		None,
	)
	if source is None:
		return
	reasons = [node for tag in ("TaxExemptionReasonCode", "TaxExemptionReason") if (node := source.find(f"cbc:{tag}", NS)) is not None]
	for line in root.findall("cac:InvoiceLine", NS):
		target = line.find("cac:Item/cac:ClassifiedTaxCategory", NS)
		if target.findtext("cbc:ID", namespaces=NS) == "E":
			extension = line.find("cac:ItemPriceExtension", NS)
			extension.remove(extension.find("cac:TaxTotal", NS))  # no VAT amount on an exempt line
			for reason in reasons:
				_insert_before_first(target, el("cbc", etree.QName(reason).localname, reason.text), ("TaxScheme",))


def _apply_type_code(root):
	"""480 / 81 when every line is exempt or out of scope; Covoro's own code for
	a self-billed credit note."""
	categories = {node.text for node in root.findall("cac:InvoiceLine/cac:Item/cac:ClassifiedTaxCategory/cbc:ID", NS)}
	type_code = root.find("cbc:InvoiceTypeCode", NS)
	if type_code is not None and type_code.text in SELF_BILLED_CREDIT_NOTE:
		type_code.text = SELF_BILLED_CREDIT_NOTE[type_code.text]
	elif categories and categories <= UNTAXED and type_code is not None and type_code.text in OUT_OF_SCOPE_TYPES:
		type_code.text = OUT_OF_SCOPE_TYPES[type_code.text]


def _mark_iban(root):
	for account in root.findall("cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID", NS):
		if IBAN.fullmatch(account.text or ""):
			account.set("schemeID", "IBAN")


def _discrepancy(code):
	node = el("cac", "DiscrepancyResponse")
	node.append(el("cbc", "ResponseCode", code))
	return node


def _insert_before_first(parent, new, tags):
	"""Insert new before the first child named in tags, else at the end."""
	for tag in tags:
		for prefix in ("cac", "cbc"):
			ref = parent.find(f"{prefix}:{tag}", NS)
			if ref is not None:
				parent.insert(parent.index(ref), new)
				return
	parent.append(new)


def _clean(value):
	return (value or "").strip() or None
