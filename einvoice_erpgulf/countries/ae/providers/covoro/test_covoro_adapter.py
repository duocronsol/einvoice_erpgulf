"""Offline tests for the Covoro adapter: no network, no saved records.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.countries.ae.providers.covoro.test_covoro_adapter.run
"""

import unittest
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import UnitTestCase
from lxml import etree

from einvoice_erpgulf.countries.ae.pint_ae import NS
from einvoice_erpgulf.countries.ae.providers.covoro import adapter as covoro
from einvoice_erpgulf.countries.ae.providers.covoro.covoro_xml import build_covoro_xml

HEAD = (
	'<{root} xmlns="urn:oasis:names:specification:ubl:schema:xsd:{root}-2"'
	' xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"'
	' xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
	"<cbc:CustomizationID>urn:peppol:pint:billing-1@ae-1</cbc:CustomizationID>"
	"<cbc:ProfileID>urn:peppol:bis:billing</cbc:ProfileID>"
	"<cbc:ProfileExecutionID>00000000</cbc:ProfileExecutionID><cbc:ID>T-1</cbc:ID>"
	"<cbc:IssueDate>2026-12-15</cbc:IssueDate><cbc:{type_tag}>{type_code}</cbc:{type_tag}>"
	"<cbc:DocumentCurrencyCode>AED</cbc:DocumentCurrencyCode>{billing}"
	"<cac:AccountingSupplierParty/><cac:AccountingCustomerParty/>"
	"<cac:TaxTotal><cac:TaxSubtotal><cac:TaxCategory><cbc:ID>AE</cbc:ID><cbc:Percent>0</cbc:Percent>"
	"<cbc:TaxExemptionReasonCode>X</cbc:TaxExemptionReasonCode><cbc:TaxExemptionReason>X</cbc:TaxExemptionReason>"
	"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal>"
)
LINE = (
	"<cac:{line}><cbc:ID>{idx}</cbc:ID><cbc:{qty} unitCode=\"EA\">1</cbc:{qty}>"
	"<cac:Item><cbc:Name>Item {idx}</cbc:Name><cac:SellersItemIdentification><cbc:ID>I{idx}</cbc:ID>"
	"</cac:SellersItemIdentification><cac:ClassifiedTaxCategory><cbc:ID>{cat}</cbc:ID><cbc:Percent>{pct}</cbc:Percent>"
	"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory></cac:Item></cac:{line}>"
)
BILLING = (
	"<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>T-0</cbc:ID>"
	"</cac:InvoiceDocumentReference></cac:BillingReference>"
)
RECEIVED = (
	'<Response xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"'
	' xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
	"<Status>SUCCESS</Status><Document><cbc:ID>PB-INV-100</cbc:ID><cbc:IssueDate>2025-09-30</cbc:IssueDate>"
	"<cbc:DocumentCurrencyCode>AED</cbc:DocumentCurrencyCode><cac:AccountingSupplierParty><cac:Party>"
	"<cac:PartyTaxScheme><cbc:CompanyID>112345678900003</cbc:CompanyID></cac:PartyTaxScheme>"
	"<cac:PartyLegalEntity><cbc:RegistrationName>TechNova LLC</cbc:RegistrationName></cac:PartyLegalEntity>"
	"</cac:Party></cac:AccountingSupplierParty><cac:InvoiceLine><cbc:ID>1</cbc:ID>"
	'<cbc:InvoicedQuantity unitCode="EA">5</cbc:InvoicedQuantity>'
	'<cbc:LineExtensionAmount currencyID="AED">5000</cbc:LineExtensionAmount><cac:Item><cbc:Name>Laptop</cbc:Name>'
	"<cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>5</cbc:Percent></cac:ClassifiedTaxCategory></cac:Item>"
	'<cac:Price><cbc:PriceAmount currencyID="AED">1000</cbc:PriceAmount></cac:Price></cac:InvoiceLine></Document></Response>'
)


def pint_xml(credit=False, lines=(("S", 5), ("AE", 0))):
	root, line, qty = ("CreditNote", "CreditNoteLine", "CreditedQuantity") if credit else ("Invoice", "InvoiceLine", "InvoicedQuantity")
	head = HEAD.format(
		root=root,
		type_tag="CreditNoteTypeCode" if credit else "InvoiceTypeCode",
		type_code="381" if credit else "380",
		billing=BILLING if credit else "",
	)
	body = "".join(LINE.format(line=line, qty=qty, idx=i, cat=c, pct=p) for i, (c, p) in enumerate(lines, 1))
	return (head + body + f"</{root}>").encode()


def row(idx, item_type="G - Goods", hs="8471", sac=None):
	return frappe._dict(
		idx=idx, item_code=None, item_name=f"Item {idx}", item_tax_template=None,
		custom_item_type_codes=item_type, custom_hs_code_=hs, custom_sac_code=sac, barcode="4012345123456",
	)


def invoice(rows, credit=False, reason="DL8.61.1.A-Cancellation", rcm="DL8.48.8.2 - Electronic Devices"):
	return frappe._dict(
		doctype="Sales Invoice", company="Test Co", customer="Test Customer",
		name="T-1", is_return=int(credit), items=rows,
		custom_credit_note_reason_code=reason, custom_rcm_nature_code=rcm,
	)


def build(doc, xml):
	"""Lines, codes and tax rules only; test_covoro_document.py covers the document level."""
	module = "einvoice_erpgulf.countries.ae.providers.covoro.covoro_xml"
	with (
		patch("einvoice_erpgulf.countries.ae.pint_ae.build_pint_ae", return_value=xml),
		patch(f"{module}.apply_transaction_details"),
		patch(f"{module}.check_against_invoice"),
	):
		return etree.fromstring(build_covoro_xml(MagicMock(tin=lambda: None), doc))


class TestCovoroXml(UnitTestCase):
	def test_invoice_shape(self):
		root = build(invoice([row(1, "S - Services", None, "998311"), row(2)]), pint_xml())
		self.assertIsNone(root.find("cbc:CustomizationID", NS))
		self.assertIsNone(root.find("cbc:ProfileID", NS))
		self.assertEqual(etree.QName(root[0]).localname, "ProfileExecutionID")

		first, second = root.findall("cac:InvoiceLine", NS)
		self.assertEqual(first.findtext("cac:Item/cac:AdditionalItemIdentification/cbc:ID", namespaces=NS), "998311")
		self.assertEqual(first.findtext("cac:Item/cac:CommodityClassification/cbc:CommodityCode", namespaces=NS), "S")
		self.assertIsNone(first.find("cac:Item/cac:CommodityClassification/cbc:NatureCode", NS))

		cls = second.find("cac:Item/cac:CommodityClassification", NS)
		self.assertEqual([etree.QName(c).localname for c in cls], ["CommodityCode", "NatureCode", "ItemClassificationCode"])
		self.assertEqual(cls.findtext("cbc:NatureCode", namespaces=NS), "DL8.48.8.2")
		self.assertEqual(cls.find("cbc:ItemClassificationCode", NS).get("listID"), "HS")
		# UBL order: identifications, classification, then the tax category
		names = [etree.QName(c).localname for c in second.find("cac:Item", NS)]
		self.assertLess(names.index("CommodityClassification"), names.index("ClassifiedTaxCategory"))

	def test_reverse_charge_needs_the_barcode(self):
		doc = invoice([row(1)])
		root = build(doc, pint_xml(lines=(("AE", 0),)))
		node = root.find("cac:InvoiceLine/cac:Item/cac:StandardItemIdentification/cbc:ID", NS)
		self.assertEqual((node.text, node.get("schemeID")), ("4012345123456", "0160"))
		doc["items"][0].barcode = None
		with self.assertRaisesRegex(frappe.ValidationError, "barcode"):
			build(doc, pint_xml(lines=(("AE", 0),)))
		frappe.clear_messages()

	def test_tax_rules(self):
		root = build(invoice([row(1), row(2), row(3)]), pint_xml(lines=(("S", 5), ("AE", 0), ("O", 0))))
		ae = root.find("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory", NS)
		self.assertEqual(ae.findtext("cbc:Percent", namespaces=NS), "5")  # rule 9
		self.assertIsNone(ae.find("cbc:TaxExemptionReasonCode", NS))  # rule 10
		lines = root.findall("cac:InvoiceLine", NS)
		self.assertEqual(lines[1].findtext("cac:Item/cac:ClassifiedTaxCategory/cbc:Percent", namespaces=NS), "5")
		self.assertIsNone(lines[2].find("cac:Item/cac:ClassifiedTaxCategory/cbc:Percent", NS))  # rule 8

	def test_credit_note_is_an_invoice(self):
		root = build(invoice([row(1), row(2)], credit=True), pint_xml(credit=True))
		self.assertEqual(root.tag, "{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}Invoice")
		self.assertEqual(root.findtext("cbc:InvoiceTypeCode", namespaces=NS), "381")
		self.assertEqual(len(root.findall("cac:InvoiceLine/cbc:InvoicedQuantity", NS)), 2)
		self.assertNotIn(b"CreditNote", etree.tostring(root))
		names = [etree.QName(c).localname for c in root]
		self.assertEqual(names.index("DiscrepancyResponse") + 1, names.index("BillingReference"))
		self.assertEqual(root.findtext("cac:DiscrepancyResponse/cbc:ResponseCode", namespaces=NS), "DL8.61.1.A")

	def test_out_of_scope_type_codes(self):
		out = (("O", 0), ("O", 0))
		root = build(invoice([row(1), row(2)]), pint_xml(lines=out))
		self.assertEqual(root.findtext("cbc:InvoiceTypeCode", namespaces=NS), "480")
		root = build(invoice([row(1), row(2)], credit=True), pint_xml(credit=True, lines=out))
		self.assertEqual(root.findtext("cbc:InvoiceTypeCode", namespaces=NS), "81")

	def test_mixed_lines_keep_the_standard_type_code(self):
		root = build(invoice([row(1), row(2)]), pint_xml(lines=(("O", 0), ("S", 5))))
		self.assertEqual(root.findtext("cbc:InvoiceTypeCode", namespaces=NS), "380")
		root = build(invoice([row(1), row(2)], credit=True), pint_xml(credit=True, lines=(("O", 0), ("S", 5))))
		self.assertEqual(root.findtext("cbc:InvoiceTypeCode", namespaces=NS), "381")

	def test_party_and_payment_checks(self):
		party = (
			'<cac:AccountingSupplierParty><cac:Party><cac:PartyLegalEntity><cbc:RegistrationName>S</cbc:RegistrationName>'
			'<cbc:CompanyID schemeAgencyID="TL">1004722318</cbc:CompanyID></cac:PartyLegalEntity></cac:Party>'
			"</cac:AccountingSupplierParty><cac:AccountingCustomerParty/>"
			"<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode></cac:PaymentMeans>"
		)
		xml = pint_xml(lines=(("S", 5),)).replace(b"<cac:AccountingSupplierParty/><cac:AccountingCustomerParty/>", party.encode())
		with self.assertRaises(frappe.ValidationError) as caught:
			build(invoice([row(1)]), xml)
		frappe.clear_messages()
		self.assertIn("Legal Registration Authority", str(caught.exception))
		self.assertIn("Company Test Co", str(caught.exception))
		self.assertIn("IBAN", str(caught.exception))

		fixed = xml.replace(b'schemeAgencyID="TL"', b'schemeAgencyID="TL" schemeAgencyName="DET"').replace(
			b"</cbc:PaymentMeansCode>", b"</cbc:PaymentMeansCode><cac:PayeeFinancialAccount><cbc:ID>AE07</cbc:ID></cac:PayeeFinancialAccount>"
		)
		self.assertIsNotNone(build(invoice([row(1)]), fixed).find("cac:PaymentMeans", NS))

	def test_payment_codes_covoro_refuses(self):
		for code, ok in (("10", True), ("21", True), ("68", True), ("48", False), ("58", False)):
			payment = f"<cac:PaymentMeans><cbc:PaymentMeansCode>{code}</cbc:PaymentMeansCode></cac:PaymentMeans>"
			xml = pint_xml(lines=(("S", 5),)).replace(b"<cac:TaxTotal>", payment.encode() + b"<cac:TaxTotal>", 1)
			if ok:
				self.assertIsNotNone(build(invoice([row(1)]), xml).find("cac:PaymentMeans", NS))
				continue
			with self.assertRaisesRegex(frappe.ValidationError, f"Payment Means Code {code}"):
				build(invoice([row(1)]), xml)
			frappe.clear_messages()

	def test_iban_scheme(self):
		for account, scheme in (("AE070331234567890123456", "IBAN"), ("0331234567", None)):
			payment = (
				"<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode><cac:PayeeFinancialAccount>"
				f"<cbc:ID>{account}</cbc:ID></cac:PayeeFinancialAccount></cac:PaymentMeans>"
			)
			xml = pint_xml(lines=(("S", 5),)).replace(b"<cac:TaxTotal>", payment.encode() + b"<cac:TaxTotal>", 1)
			node = build(invoice([row(1)]), xml).find("cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID", NS)
			self.assertEqual((node.text, node.get("schemeID")), (account, scheme))

	def test_checks_before_sending(self):
		cases = {
			"no item type": (invoice([row(1, None)]), pint_xml(lines=(("S", 5),))),
			"goods without HS": (invoice([row(1, "G - Goods", None)]), pint_xml(lines=(("S", 5),))),
			"services without SAC": (invoice([row(1, "S - Services", None, None)]), pint_xml(lines=(("S", 5),))),
			"both without SAC": (invoice([row(1, "B - Both", "8471", None)]), pint_xml(lines=(("S", 5),))),
			"credit note without reason": (invoice([row(1)], credit=True, reason=None), pint_xml(credit=True, lines=(("S", 5),))),
			"reverse charge without RCM": (invoice([row(1)], rcm=None), pint_xml(lines=(("AE", 0),))),
		}
		for label, (doc, xml) in cases.items():
			with self.subTest(label), self.assertRaises(frappe.ValidationError):
				build(doc, xml)
			frappe.clear_messages()


class FakeSettings(frappe._dict):
	def get_password(self, field, raise_exception=True):
		return self.get(f"_{field}")

	def db_set(self, field, value):
		self[field] = value


def adapter():
	settings = FakeSettings(
		name="covoro-test", company="Test Co", provider=covoro.PROVIDER, trn="100472231800003",
		base_url="https://dev.covoro.ai", base_url_override=None, scope=None,
		client_id="cid", _client_secret="csecret", username="user", _password="pw",
	)
	return covoro.CovoroAdapter(settings, profile=object())


def response(status, body):
	r = MagicMock(status_code=status, ok=200 <= status < 300, text=frappe.as_json(body))
	r.json.return_value = body
	return r


class TestCovoroAdapter(UnitTestCase):
	def setUp(self):
		self.enterContext(patch.object(covoro, "company_tin", return_value="1004722318"))

	def test_status_mapping(self):
		a = adapter()
		expected = {
			"IN_PROGRESS": "pending", "SUBMITTED": "pending", "DELIVERED_TO_C3": "pending",
			"DELIVERED_TO_C5": "reported", "DELIVERED": "delivered", "DUPLICATE": "rejected",
			"SUBMISSION_ERROR": "failed", "DELIVERY_ERROR_TO_C5": "failed", "WITHDRAW": "failed",
		}
		for status, mapped in expected.items():
			self.assertEqual(a.get_status_from_document_status({"status": "SUCCESS", "data": {"status": status}}), mapped)
		self.assertIsNone(a.get_status_from_document_status({"status": "ERROR", "data": None}))

	def test_not_sent_invoice_is_not_looked_up(self):
		with patch.object(covoro.CovoroAdapter, "_request") as request:
			result = adapter().get_document_status("Sales Invoice", frappe._dict(name="T-1", custom_document_id="Not Submitted"))
		request.assert_not_called()
		self.assertIsNone(result["reporting_status"])

	def test_submit_responses(self):
		a = adapter()
		ok = a.parse_submit_response(200, {"status": "SUCCESS", "data": {"message": "Document submission in progress", "uuid": "u-1"}})
		self.assertEqual((ok["document_id"], ok["reporting_status"], ok["success"]), ("u-1", "pending", True))
		error = {"status": "ERROR", "data": None, "error": {"code": "PTS-001", "message": "Validation failed", "info": [{"field": "ID"}]}}
		bad = a.parse_submit_response(400, error)
		self.assertEqual((bad["reporting_status"], bad["exchange_status"], bad["success"]), ("failed", "PTS-001", False))

	def test_an_invoice_covoro_already_has_counts_as_sent(self):
		"""The answer to the first send got lost: keep its uuid and let the status poll go on."""
		error = {"code": "ECS-015", "message": "Invoice with same number is already submitted", "info": {"uuid": "u-1"}}
		parsed = adapter().parse_submit_response(400, {"status": "ERROR", "data": None, "error": error})
		self.assertEqual((parsed["document_id"], parsed["reporting_status"], parsed["success"]), ("u-1", "pending", True))
		error["info"] = None
		parsed = adapter().parse_submit_response(400, {"status": "ERROR", "data": None, "error": error})
		self.assertEqual((parsed["reporting_status"], parsed["success"]), ("failed", False))

	def test_token_request(self):
		a = adapter()
		token = {"access_token": "t-1", "token_type": "Bearer", "expires_in": 28800}
		with patch.object(covoro.requests, "post", return_value=response(200, token)) as post, \
			patch.object(covoro.CovoroAdapter, "set_cached_token") as cache:
			self.assertEqual(a._fetch_token(), "t-1")
		headers, form = post.call_args.kwargs["headers"], post.call_args.kwargs["data"]
		self.assertEqual(headers["TIN"], "1004722318")
		self.assertEqual(headers["Authorization"], "Basic Y2lkOmNzZWNyZXQ=")  # cid:csecret
		self.assertEqual((form["scope"], form["product"], form["grant_type"]), ("einv", "E-INVOICE", "client_credentials"))
		cache.assert_called_once_with("t-1", 28500)

	def test_login_error_is_plain(self):
		body = {"error_code": "incorrect_password", "error_message": "Password did not match"}
		with patch.object(covoro.requests, "post", return_value=response(401, body)), \
			self.assertRaisesRegex(frappe.ValidationError, "Password is wrong"):
			adapter()._fetch_token()
		frappe.clear_messages()

	def test_expired_token_is_fetched_again_once(self):
		a = adapter()
		expired = response(401, {"status": "ERROR", "error": {"code": "ECS-401", "message": "Token expired"}})
		with patch.object(covoro.requests, "request", side_effect=[expired, response(200, {"status": "SUCCESS"})]) as req, \
			patch.object(covoro.CovoroAdapter, "get_valid_token", side_effect=["old", "new"]):
			r = a._request("GET", covoro.DOCUMENT_PATH + "u-1", "EINV_GET")
		self.assertEqual(r.status_code, 200)
		self.assertEqual(req.call_args.kwargs["headers"]["Authorization"], "Bearer new")
		self.assertEqual(req.call_args.kwargs["headers"]["Action"], "EINV_GET")

	def test_received_invoice(self):
		a = adapter()
		r = MagicMock(status_code=200, ok=True, content=RECEIVED.encode())
		with patch.object(covoro.CovoroAdapter, "_request", return_value=r):
			xml = a.received_xml("u-9")
		with patch.object(frappe.db, "exists", return_value=True):  # UOM "EA"
			parsed = a.parse_incoming_invoice({"covoro_uuid": "u-9", "ubl_xml": xml})
		self.assertEqual(parsed["document_id"], "u-9")
		self.assertEqual((parsed["supplier_name"], parsed["vat_number"]), ("TechNova LLC", "112345678900003"))
		self.assertEqual(parsed["posting_date"], "2025-09-30")
		self.assertEqual((parsed["lines"][0]["qty"], parsed["lines"][0]["amount"], parsed["lines"][0]["vat_rate"]), (5.0, 5000.0, 5.0))

	def test_document_xml_is_the_sent_xml(self):
		sent = MagicMock()
		sent.get_content.return_value = frappe.as_json({"content_type": "application/xml", "ubl_xml": "<Invoice/>"})
		with patch.object(covoro.frappe, "get_all", return_value=["f-1"]) as get_all, \
			patch.object(covoro.frappe, "get_doc", return_value=sent):
			xml = adapter().get_document_xml("Sales Invoice", frappe._dict(name="T-1"))
		self.assertEqual(xml, "<Invoice/>")
		self.assertEqual(get_all.call_args.kwargs["order_by"], "creation desc")

	def test_document_xml_needs_a_sent_payload(self):
		with patch.object(covoro.frappe, "get_all", return_value=[]), \
			self.assertRaisesRegex(frappe.ValidationError, "no XML sent to Covoro"):
			adapter().get_document_xml("Sales Invoice", frappe._dict(name="T-1"))
		frappe.clear_messages()

	def test_only_xml_download(self):
		self.assertEqual(covoro.CovoroAdapter.DOCUMENT_DOWNLOADS, ("XML",))


def run():
	"""bench execute entry point; returns True when every test passes."""
	loader = unittest.defaultTestLoader
	suite = unittest.TestSuite([loader.loadTestsFromTestCase(TestCovoroXml), loader.loadTestsFromTestCase(TestCovoroAdapter)])
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
