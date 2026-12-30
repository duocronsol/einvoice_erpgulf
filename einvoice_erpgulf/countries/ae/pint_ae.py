"""PINT-AE pieces every UAE provider that takes UBL XML needs.

The shared UBL builder (core/standards/ubl) writes the Peppol document;
build_pint_ae() adds what PINT-AE requires on top of it, and
parse_received_ubl() reads a received PINT-AE document into the common
incoming-invoice dict (BaseAdapter.parse_incoming_invoice). Used by the
A-Cube and Covoro adapters, so both send and read the same document.
"""

import uuid

import frappe
from frappe import _
from lxml import etree

NS = {
	"cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
	"cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
}


def build_pint_ae(adapter, doc):
	"""The shared UBL builder's document plus the PINT-AE pieces it doesn't
	add yet: BTAE-02 transaction type, BTAE-07 UUID, seller/buyer legal
	registration (IBT-030/047), payment means, export delivery, item
	description, price base quantity and gross price, and the line amounts
	in AED (BTAE-08 / BTAE-10). Returns UTF-8 XML bytes."""
	xml = adapter.build_ubl(doc)
	if isinstance(xml, str):
		xml = xml.encode("utf-8")
	root = parse_xml(xml)
	profile = adapter.profile

	_apply_header(root, doc, profile)
	_apply_legal_registrations(root, doc, profile)
	_apply_payment_means(root, doc)
	_apply_delivery(root, doc, profile)  # exports: deliver-to address (ibr-152-ae)
	_complete_lines(root, profile)

	return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def parse_received_ubl(xml):
	"""A received PINT-AE Invoice or CreditNote (XML text) -> the common
	incoming-invoice dict. document_id is the invoice number; the caller
	replaces it with its provider's document id."""
	root = parse_xml(xml.encode("utf-8"))
	seller = _received_party(root, "AccountingSupplierParty")
	buyer = _received_party(root, "AccountingCustomerParty")
	currency = _text(root, "cbc:DocumentCurrencyCode") or "AED"

	return {
		"supplier_name": seller.name,
		"vat_number": seller.trn,
		"buyer_name": buyer.name,
		"buyer_vat_number": buyer.trn,
		"type_code": _text(root, "cbc:InvoiceTypeCode") or _text(root, "cbc:CreditNoteTypeCode"),
		"original_invoice": _text(root, "cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID"),
		"posting_date": _text(root, "cbc:IssueDate"),
		"due_date": _text(root, "cbc:DueDate") or _text(root, "cac:PaymentMeans/cbc:PaymentDueDate"),
		"currency": currency,
		"tax_amount": _received_tax(root, currency),
		"grand_total": float(_text(root, "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount") or 0),
		"document_id": _text(root, "cbc:ID"),
		"conversion_rate": None,
		"payment_means_code": _text(root, "cac:PaymentMeans/cbc:PaymentMeansCode"),
		"lines": [_received_line(line) for line in _lines(root)],
	}


# ---------------------------------------------------------------- build steps
def _apply_header(root, doc, profile):
	"""ProfileExecutionID right after ProfileID, UUID right after ID."""
	if root.find("cbc:ProfileExecutionID", NS) is None:
		insert_after(
			root, root.find("cbc:ProfileID", NS), el("cbc", "ProfileExecutionID", profile.transaction_type_flags(doc))
		)
	if root.find("cbc:UUID", NS) is None:
		stable = uuid.uuid5(uuid.NAMESPACE_URL, f"{frappe.local.site}/{doc.doctype}/{doc.name}")
		insert_after(root, root.find("cbc:ID", NS), el("cbc", "UUID", str(stable)))


def _apply_legal_registrations(root, doc, profile):
	"""Legal registration on both parties (IBR-150 / IBR-136)."""
	company = frappe.get_doc("Company", doc.company)
	if doc.doctype == "Purchase Invoice":
		counterpart = frappe.get_doc("Supplier", doc.supplier)
		seller_doc, buyer_doc = counterpart, company
	else:
		counterpart = frappe.get_doc("Customer", doc.customer)
		seller_doc, buyer_doc = company, counterpart
	for path, party_doc in (
		("cac:AccountingSupplierParty/cac:Party", seller_doc),
		("cac:AccountingCustomerParty/cac:Party", buyer_doc),
	):
		party = root.find(path, NS)
		if party is None:
			continue
		endpoint = party.find("cbc:EndpointID", NS)
		value, code, authority = _legal_registration(profile, party_doc, endpoint.text if endpoint is not None else None)
		ple = party.find("cac:PartyLegalEntity", NS)
		if value and ple is not None and ple.find("cbc:CompanyID", NS) is None:
			insert_after(
				ple,
				ple.find("cbc:RegistrationName", NS),
				el("cbc", "CompanyID", value, schemeAgencyID=code, schemeAgencyName=authority),
			)


def _apply_payment_means(root, doc):
	"""PaymentMeansCode from the first payment row's Mode of Payment
	(custom_payment_means_codes, e.g. "10 - Cash"). For bank transfers the
	seller's IBAN goes in PayeeFinancialAccount (ibr-192-ae)."""
	code = None
	for row in doc.get("payments") or []:
		if row.mode_of_payment:
			value = frappe.db.get_value("Mode of Payment", row.mode_of_payment, "custom_payment_means_codes")
			if value:
				code = value.split(" - ")[0].strip()
				break
	pm = root.find("cac:PaymentMeans", NS)
	if pm is None:
		return
	code_el = pm.find("cbc:PaymentMeansCode", NS)
	if code:
		code_el.text = code
	code = code_el.text

	payee = pm.find("cac:PayeeFinancialAccount", NS)
	if code in ("30", "31", "42", "58"):
		if payee is None:
			bank = frappe.db.get_value(
				"Bank Account",
				_payee_account_filters(doc),
				["iban", "bank_account_no", "account_name"],
				order_by="is_default desc",
				as_dict=True,
			)
			account_id = bank and (bank.iban or bank.bank_account_no)
			if account_id:
				payee = el("cac", "PayeeFinancialAccount")
				payee.append(el("cbc", "ID", account_id.replace(" ", "")))
				if bank.account_name:
					payee.append(el("cbc", "Name", bank.account_name))
				pm.append(payee)
	elif payee is not None:
		pm.remove(payee)  # cash, card...: no bank account


def _payee_account_filters(doc):
	"""The seller is paid: the supplier on a self-billed invoice, else the company."""
	if doc.doctype == "Purchase Invoice":
		return {"party_type": "Supplier", "party": doc.supplier, "disabled": 0}
	return {"company": doc.company, "is_company_account": 1, "disabled": 0}


def _apply_delivery(root, doc, profile):
	"""cac:Delivery (IBG-13) for exports. ibr-152-ae: when the delivery
	country isn't AE, the deliver-to address needs line 1 (IBT-075),
	city (IBT-077) and country subdivision (IBT-079). Domestic invoices
	are left as they are."""
	if root.find("cac:Delivery", NS) is not None:
		return
	address = _delivery_address(doc)
	if not address:
		return
	country, subdivision = profile.resolve_address_codes(address)
	if country == "AE" and profile.transaction_type_flags(doc)[6] != "1":  # e-commerce needs it in the UAE too
		return

	missing = [
		label
		for label, value in (
			(_("Address Line 1"), address.get("address_line1")),
			(_("City"), address.get("city")),
			(_("State / Country Subdivision"), subdivision),
		)
		if not value
	]
	if missing:
		frappe.throw(
			_("Deliver-to Address {0} is missing {1} (PINT-AE ibr-152-ae).").format(
				address.name, ", ".join(missing)
			)
		)

	delivery = el("cac", "Delivery")
	if doc.get("update_stock"):  # goods leave stock with this invoice
		delivery.append(el("cbc", "ActualDeliveryDate", doc.posting_date))
	location = el("cac", "DeliveryLocation")
	addr = el("cac", "Address")
	addr.append(el("cbc", "StreetName", address.address_line1))
	if address.get("address_line2"):
		addr.append(el("cbc", "AdditionalStreetName", address.address_line2))
	addr.append(el("cbc", "CityName", address.city))
	if address.get("pincode"):
		addr.append(el("cbc", "PostalZone", address.pincode))
	addr.append(el("cbc", "CountrySubentity", subdivision))
	ctry = el("cac", "Country")
	ctry.append(el("cbc", "IdentificationCode", country))
	addr.append(ctry)
	location.append(addr)
	delivery.append(location)
	if address.get("address_title"):
		party = el("cac", "DeliveryParty")
		pn = el("cac", "PartyName")
		pn.append(el("cbc", "Name", address.address_title))
		party.append(pn)
		delivery.append(party)

	# UBL order: Delivery comes after the parties and before PaymentMeans
	anchor = None
	for tag in ("TaxRepresentativeParty", "PayeeParty", "AccountingCustomerParty"):
		anchor = root.find(f"cac:{tag}", NS)
		if anchor is not None:
			break
	insert_after(root, anchor, delivery)


def _complete_lines(root, profile):
	"""Item description, price base quantity and gross price, and the line
	amounts in AED on every line."""
	m = profile.money
	for ln in _lines(root):
		qty_el = ln.find("cbc:InvoicedQuantity", NS)
		if qty_el is None:
			qty_el = ln.find("cbc:CreditedQuantity", NS)
		item = ln.find("cac:Item", NS)
		price = ln.find("cac:Price", NS)
		price_amount = price.find("cbc:PriceAmount", NS)
		currency = price_amount.get("currencyID")

		if item.find("cbc:Description", NS) is None:  # IBR-125
			item.insert(0, el("cbc", "Description", item.find("cbc:Name", NS).text))

		if price.find("cbc:BaseQuantity", NS) is None:  # IBR-126
			insert_after(price, price_amount, el("cbc", "BaseQuantity", "1", unitCode=qty_el.get("unitCode")))
		if price.find("cac:AllowanceCharge", NS) is None:
			ac = el("cac", "AllowanceCharge")
			ac.append(el("cbc", "ChargeIndicator", "false"))
			ac.append(el("cbc", "Amount", m(0), currencyID=currency))
			ac.append(el("cbc", "BaseAmount", price_amount.text, currencyID=currency))
			price.append(ac)

		# IBR-147: price must reproduce the line net amount
		net = float(ln.find("cbc:LineExtensionAmount", NS).text)
		qty = float(qty_el.text or 0)
		if qty and abs(qty * float(price_amount.text) - net) > 0.005:
			price_amount.text = f"{net / qty:.6f}".rstrip("0").rstrip(".")
			ac = price.find("cac:AllowanceCharge", NS)
			ac.find("cbc:BaseAmount", NS).text = price_amount.text

		if ln.find("cac:ItemPriceExtension", NS) is None:  # BTAE-08 / BTAE-10
			pct_el = item.find("cac:ClassifiedTaxCategory/cbc:Percent", NS)
			tax = net * float(pct_el.text if pct_el is not None and pct_el.text else 0) / 100.0
			ext = el("cac", "ItemPriceExtension")
			ext.append(el("cbc", "Amount", m(net + tax), currencyID=currency))
			tt = el("cac", "TaxTotal")
			tt.append(el("cbc", "TaxAmount", m(tax), currencyID=currency))
			ext.append(tt)
			insert_after(ln, price, ext)


def _legal_registration(profile, party_doc, fallback):
	"""(identifier, scheme agency code, authority) for PartyLegalEntity/CompanyID.
	Trade licence fields when filled, else the TIN (fallback)."""
	value = (
		party_doc.get("custom_trade_license_number")
		or party_doc.get("custom_legal_registration_identifier")
		or fallback
	)
	label = party_doc.get("custom_legal_registration_identifier_type") or "Commercial/Trade license"
	code = (getattr(profile, "legal_registration_types", {}) or {}).get(label, "TL")
	return value, code, party_doc.get("custom_legal_registration_authority")


def _delivery_address(doc):
	"""Deliver-to Address doc: the shipping address, else the buyer's address."""
	if doc.doctype == "Sales Invoice":
		name = doc.get("shipping_address_name") or doc.get("customer_address")
	else:
		name = doc.get("shipping_address") or doc.get("billing_address")
	return frappe.get_doc("Address", name) if name else None


# ---------------------------------------------------------------- read steps
def _received_party(root, role):
	party = root.find(f"cac:{role}/cac:Party", NS)
	if party is None:
		return frappe._dict()
	return frappe._dict(
		name=_text(party, "cac:PartyLegalEntity/cbc:RegistrationName") or _text(party, "cac:PartyName/cbc:Name"),
		trn=_text(party, "cac:PartyTaxScheme/cbc:CompanyID"),
	)


def _received_tax(root, currency):
	"""Total VAT in the invoice currency. A foreign currency invoice also has the total in AED."""
	for amount in root.findall("cac:TaxTotal/cbc:TaxAmount", NS):
		if amount.get("currencyID") in (None, currency):
			return float(amount.text or 0)
	return 0.0


def _received_line(line):
	qty_node = line.find("cbc:InvoicedQuantity", NS)
	if qty_node is None:
		qty_node = line.find("cbc:CreditedQuantity", NS)
	unit = qty_node.get("unitCode") if qty_node is not None else None
	name = _text(line, "cac:Item/cbc:Name")
	vat = _text(line, "cac:Item/cac:ClassifiedTaxCategory/cbc:Percent")
	return {
		"name": name,
		"description": _text(line, "cac:Item/cbc:Description") or name,
		"qty": float(qty_node.text) if qty_node is not None and qty_node.text else 1.0,
		"uom": unit if unit and frappe.db.exists("UOM", unit) else "Nos",
		"rate": float(_text(line, "cac:Price/cbc:PriceAmount") or 0),
		"amount": float(_text(line, "cbc:LineExtensionAmount") or 0),
		"vat_rate": float(vat) if vat else 5.0,
	}


# ---------------------------------------------------------------- xml helpers
def parse_xml(xml_bytes):
	return etree.fromstring(xml_bytes, etree.XMLParser(resolve_entities=False, no_network=True))


def q(prefix, tag):
	return "{%s}%s" % (NS[prefix], tag)


def el(prefix, tag, text=None, **attrs):
	e = etree.Element(q(prefix, tag), {k: str(v) for k, v in attrs.items() if v is not None})
	if text is not None:
		e.text = str(text)
	return e


def insert_after(parent, ref, new):
	parent.insert(parent.index(ref) + 1, new)


def _lines(root):
	return root.findall("cac:InvoiceLine", NS) + root.findall("cac:CreditNoteLine", NS)


def _text(node, path):
	found = node.find(path, NS)
	return found.text.strip() if found is not None and found.text else None
