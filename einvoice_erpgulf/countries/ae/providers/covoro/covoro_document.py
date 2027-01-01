"""The document-level parts of Covoro's XML that depend on the transaction:
invoicing period, free zone beneficiary, foreign buyers, foreign currency,
payment details, the preceding invoice of a credit note, and the last check
that the XML says the same amounts as the invoice.

Rule numbers are from the Technical Document v1.1, "Validations".
"""

from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe import _
from frappe.utils import flt

from einvoice_erpgulf.core.codes import split_code
from einvoice_erpgulf.core.invoice_roles import InvoiceRoles
from einvoice_erpgulf.countries.ae.pint_ae import NS, el, insert_after

AED = "AED"
STANDARD_RATE = 5
TOLERANCE = 0.02  # rounding per line against rounding on the total
# positions in ProfileExecutionID (Master A2)
FREE_ZONE, DEEMED, SUMMARY, AGENT, EXPORT = 0, 1, 3, 5, 7
EXPORT_ENDPOINT = "9900000099"  # a buyer abroad with no electronic address
VOLUME_DISCOUNT = "VD"  # the only credit note reason without a preceding invoice
HEADER_BEFORE_PERIOD = ("TaxCurrencyCode", "DocumentCurrencyCode")
HEADER_BEFORE_BENEFICIARY = "AccountingCustomerParty"
AFTER_ORDER = ("BillingReference", "AccountingSupplierParty")


def apply_transaction_details(root, doc):
	"""Period, beneficiary and currency. Throws when a flag misses its data."""
	flags = root.findtext("cbc:ProfileExecutionID", default="", namespaces=NS).ljust(8, "0")
	_apply_currency(root, doc)
	_apply_order_reference(root)
	_apply_period(root, doc, flags)
	_apply_beneficiary(root, doc, flags)
	_apply_buyer_endpoint(root, doc, flags)
	_check_preceding_invoice(root, doc)
	if InvoiceRoles(doc).is_credit_note or flags[DEEMED] == "1":
		_remove_payment_details(root)
	if flags[AGENT] == "1":
		_fail(_("Disclosed agent billing needs the Principal ID, which ERPNext does not hold yet."))
	if flags[EXPORT] == "1" and root.findtext(
		"cac:Delivery/cac:DeliveryLocation/cac:Address/cac:Country/cbc:IdentificationCode", namespaces=NS
	) in (None, "AE"):
		_fail(_("Export transaction: select a shipping address outside the UAE."))  # rules 17-18


def check_against_invoice(root, doc):
	"""Never send amounts or a VAT rate that differ from the invoice."""
	for line in root.findall("cac:InvoiceLine", NS):
		category = line.findtext("cac:Item/cac:ClassifiedTaxCategory/cbc:ID", namespaces=NS)
		percent = flt(line.findtext("cac:Item/cac:ClassifiedTaxCategory/cbc:Percent", namespaces=NS))
		if category == "S" and percent != STANDARD_RATE:  # rule 7
			_fail(
				_("Row {0} is standard rated but its VAT is {1}%. Set the VAT Category on its Item Tax Template or on the invoice: zero rated, exempt, reverse charge or not subject to VAT.").format(
					line.findtext("cbc:ID", namespaces=NS), percent
				)
			)
	for category in root.findall("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory", NS):
		if category.findtext("cbc:ID", namespaces=NS) == "E" and not category.findtext("cbc:TaxExemptionReasonCode", namespaces=NS):
			_fail(_("Exempt from tax: set the VAT Exemption Reason Code on the Item Tax Template or on the invoice."))
	totals = "cac:LegalMonetaryTotal/cbc:"
	gaps = [
		_("{0}: e-invoice {1}, invoice {2}").format(label, sent, abs(flt(booked, 2)))
		for label, sent, booked in (
			(_("Net Total"), flt(root.findtext(totals + "TaxExclusiveAmount", namespaces=NS)), doc.net_total),
			(_("VAT"), flt(root.findtext("cac:TaxTotal/cbc:TaxAmount", namespaces=NS)), doc.total_taxes_and_charges),
			(_("Grand Total"), flt(root.findtext(totals + "TaxInclusiveAmount", namespaces=NS)), doc.grand_total),
		)
		if abs(sent - abs(flt(booked, 2))) > TOLERANCE + 1e-9
	]
	if gaps:
		_fail(
			_("The e-invoice does not match the invoice, so it was not sent. {0}. Check the Item Tax Template on each row, and tax rows that are not VAT.").format(
				"; ".join(gaps)
			)
		)


def _apply_currency(root, doc):
	"""The builder writes the invoice's own amounts labelled AED. For another
	currency: relabel them, and add the rate, the VAT in AED and the line
	amounts in AED (rule 4)."""
	currency = doc.currency or AED
	if currency == AED:
		return
	rate = flt(doc.conversion_rate)
	if rate <= 0 or rate == 1:
		_fail(_("Set the exchange rate from {0} to AED.").format(currency))
	for node in root.iter():
		if node.get("currencyID"):
			node.set("currencyID", currency)
	code = root.find("cbc:DocumentCurrencyCode", NS)
	code.text = currency
	insert_after(root, code, el("cbc", "TaxCurrencyCode", AED))

	total = root.find("cac:TaxTotal", NS)
	for name in ("PricingExchangeRate", "TaxExchangeRate"):  # Covoro's sample has both; its check reads the second
		exchange = el("cac", name)
		for tag, value in (("SourceCurrencyCode", currency), ("TargetCurrencyCode", AED), ("CalculationRate", f"{rate:f}")):
			exchange.append(el("cbc", tag, value))
		root.insert(root.index(total), exchange)
	in_aed = el("cac", "TaxTotal")
	in_aed.append(el("cbc", "TaxAmount", _aed(total.findtext("cbc:TaxAmount", namespaces=NS), rate), currencyID=AED))
	insert_after(root, total, in_aed)
	for extension in root.findall("cac:InvoiceLine/cac:ItemPriceExtension", NS):
		for amount in (extension.find("cbc:Amount", NS), extension.find("cac:TaxTotal/cbc:TaxAmount", NS)):
			if amount is None:  # exempt lines have no VAT amount
				continue
			amount.text = _aed(amount.text, rate)
			amount.set("currencyID", AED)


def _apply_order_reference(root):
	"""The purchase order is IBT-013; the shared builder writes it as the buyer reference (IBT-010)."""
	buyer_reference = root.find("cbc:BuyerReference", NS)
	if buyer_reference is None:
		return
	order = el("cac", "OrderReference")
	order.append(el("cbc", "ID", buyer_reference.text))
	root.remove(buyer_reference)
	following = next(n for n in (root.find(f"cac:{tag}", NS) for tag in AFTER_ORDER) if n is not None)
	following.addprevious(order)


def _apply_period(root, doc, flags):
	"""From Date / To Date and the billing frequency (rules 2, 3 and 5)."""
	start, end = doc.get("from_date"), doc.get("to_date")
	if not (start and end):
		if flags[SUMMARY] == "1":
			_fail(_("Summary tax invoice: set From Date and To Date (the invoicing period)."))
		return
	if str(end) < str(start):
		_fail(_("Invoicing period: To Date is before From Date."))
	frequency = split_code(doc.get("custom_frequency_billing_code_list"))[0]
	if frequency == "OTH" and not doc.get("custom_invoice_note"):
		_fail(_("Billing frequency Others: set the Invoice Note."))
	period = el("cac", "InvoicePeriod")
	period.append(el("cbc", "StartDate", start))
	period.append(el("cbc", "EndDate", end))
	if frequency:
		period.append(el("cbc", "DescriptionCode", frequency))
	after = next(n for n in (root.find(f"cbc:{tag}", NS) for tag in HEADER_BEFORE_PERIOD) if n is not None)
	insert_after(root, after, period)


def _apply_beneficiary(root, doc, flags):
	"""The free zone beneficiary, from the buyer's FZ Beneficiary ID."""
	if flags[FREE_ZONE] != "1":
		return
	doctype, name = ("Supplier", doc.supplier) if doc.doctype == "Purchase Invoice" else ("Customer", doc.customer)
	beneficiary = (frappe.db.get_value(doctype, name, "custom_fz_beneficiary_id") or "").strip()
	if not beneficiary:
		_fail(_("Free trade zone transaction: set FZ Beneficiary ID on {0} {1}.").format(_(doctype), name))
	node = el("cac", "BuyerCustomerParty")
	party = el("cac", "Party")
	identification = el("cac", "PartyIdentification")
	identification.append(el("cbc", "ID", beneficiary))
	party.append(identification)
	node.append(party)
	insert_after(root, root.find(f"cac:{HEADER_BEFORE_BENEFICIARY}", NS), node)


def _apply_buyer_endpoint(root, doc, flags):
	"""A buyer abroad has no TIN. A UAE buyer must have a TRN or a Peppol ID."""
	party = root.find("cac:AccountingCustomerParty/cac:Party", NS)
	if party.findtext("cbc:EndpointID", namespaces=NS):
		return
	if flags[EXPORT] != "1":
		_fail(_("Set the Tax ID (TRN) or the Peppol ID of the buyer {0}: Covoro needs an electronic address.").format(
			InvoiceRoles(doc).buyer.name
		))
	party.insert(0, el("cbc", "EndpointID", EXPORT_ENDPOINT, schemeID="0235"))


def _check_preceding_invoice(root, doc):
	"""A credit note names the invoice it corrects, with its date."""
	if not InvoiceRoles(doc).is_credit_note:
		return
	if split_code(doc.get("custom_credit_note_reason_code"))[0] == VOLUME_DISCOUNT:
		return
	reference = "cac:BillingReference/cac:InvoiceDocumentReference/cbc:"
	if not root.findtext(reference + "ID", namespaces=NS):
		_fail(_("Credit note: set Return Against, or Return Against for E-Invoice. Covoro needs the original invoice, except for a volume discount."))
	if not root.findtext(reference + "IssueDate", namespaces=NS):
		_fail(_("Credit note: the original invoice {0} is not in ERPNext, so its date is unknown. Covoro needs the date.").format(
			root.findtext(reference + "ID", namespaces=NS)
		))


def _remove_payment_details(root):
	"""Covoro refuses payment details on credit notes and deemed supplies."""
	for node in root.findall("cac:PaymentMeans", NS):
		root.remove(node)


def limit_quantity_decimals(root):
	"""Covoro takes 2 decimals in a quantity. The price per unit is worked out
	again, so the line net amount stays the invoice's."""
	for line in root.findall("cac:InvoiceLine", NS):
		quantity = line.find("cbc:InvoicedQuantity", NS)
		exact = Decimal(quantity.text)
		rounded = exact.quantize(Decimal("0.01"), ROUND_HALF_UP)
		if rounded == exact:
			continue
		if not rounded:
			_fail(_("Row {0}: quantity {1} is below 0.01, the smallest Covoro takes. Use a smaller unit.").format(
				line.findtext("cbc:ID", namespaces=NS), quantity.text
			))
		quantity.text = f"{rounded:f}"
		price = line.find("cac:Price", NS)
		net = Decimal(line.findtext("cbc:LineExtensionAmount", namespaces=NS))
		unit = f"{(net / rounded).quantize(Decimal('0.000001'), ROUND_HALF_UP):f}"
		price.find("cbc:PriceAmount", NS).text = unit
		price.find("cac:AllowanceCharge/cbc:BaseAmount", NS).text = unit


def _aed(amount, rate):
	"""Rounded half up, as Covoro does; flt rounds half to even."""
	return str((Decimal(str(amount)) * Decimal(str(rate))).quantize(Decimal("0.01"), ROUND_HALF_UP))


def _fail(message):
	frappe.throw(message, title=_("Covoro e-invoice"))
