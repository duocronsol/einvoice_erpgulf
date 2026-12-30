"""Offline tests for received invoices and attachments: no network, nothing saved.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.countries.ae.providers.covoro.test_covoro_received.run
"""

import unittest
from unittest.mock import MagicMock, patch

import frappe
from lxml import etree

from einvoice_erpgulf.countries.ae import pint_ae
from einvoice_erpgulf.countries.ae.providers.covoro import adapter as covoro
from einvoice_erpgulf.countries.ae.providers.covoro import attachments, received

# What the sandbox returned on 30 December 2026, shortened
SANDBOX = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Response xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"><Status>SUCCESS</Status>
<{tag}><cbc:ID>S-1</cbc:ID><cbc:IssueDate>2026-12-23</cbc:IssueDate><cbc:InvoiceTypeCode>381</cbc:InvoiceTypeCode>
<cbc:DocumentCurrencyCode>USD</cbc:DocumentCurrencyCode>
<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>S-0</cbc:ID></cac:InvoiceDocumentReference></cac:BillingReference>
<cac:AdditionalDocumentReference><cbc:ID>a.pdf</cbc:ID><cac:Attachment>
<cbc:EmbeddedDocumentBinaryObject mimeCode="application/pdf" filename="x/a.pdf"><cbc:content>JVBERg==</cbc:content>
</cbc:EmbeddedDocumentBinaryObject></cac:Attachment></cac:AdditionalDocumentReference>
<cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme><cbc:CompanyID>100611262500003</cbc:CompanyID></cac:PartyTaxScheme>
<cac:PartyLegalEntity><cbc:RegistrationName>SELLER</cbc:RegistrationName></cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
<cac:AccountingCustomerParty><cac:Party><cac:PartyTaxScheme><cbc:CompanyID>100472231800003</cbc:CompanyID></cac:PartyTaxScheme>
</cac:Party></cac:AccountingCustomerParty>
<cac:TaxTotal><cbc:TaxAmount currencyID="AED">18.36</cbc:TaxAmount></cac:TaxTotal>
<cac:TaxTotal><cbc:TaxAmount currencyID="USD">5.00</cbc:TaxAmount></cac:TaxTotal>
<cac:LegalMonetaryTotal><cbc:TaxInclusiveAmount currencyID="USD">105.00</cbc:TaxInclusiveAmount></cac:LegalMonetaryTotal>
</{tag}></Response>"""


def settings(**values):
	return MagicMock(get=lambda key, default=None: values.get(key, default), **{"name": "ROW", **values})


def response(status, body):
	r = MagicMock(status_code=status, ok=200 <= status < 300, text=str(body))
	r.json.return_value = body
	return r


def adapter(**values):
	return covoro.CovoroAdapter(settings(**values), MagicMock())


class TestReceived(unittest.TestCase):
	def test_invoice_is_read_from_data_and_from_document(self):
		for tag in ("Data", "Document"):
			r = MagicMock(ok=True, status_code=200, content=SANDBOX.format(tag=tag).encode())
			with patch.object(covoro.CovoroAdapter, "_request", return_value=r):
				invoice = pint_ae.parse_received_ubl(adapter().received_xml("u-1"))
			self.assertEqual(
				(invoice["document_id"], invoice["supplier_name"], invoice["vat_number"], invoice["buyer_vat_number"]),
				("S-1", "SELLER", "100611262500003", "100472231800003"),
			)
			self.assertEqual((invoice["type_code"], invoice["original_invoice"]), ("381", "S-0"))
			self.assertEqual((invoice["tax_amount"], invoice["grand_total"], invoice["currency"]), (5.0, 105.0, "USD"))

	def test_an_answer_without_an_invoice_is_an_error(self):
		r = MagicMock(ok=True, status_code=200, content=b"<Response><Status>SUCCESS</Status></Response>", text="x")
		with patch.object(covoro.CovoroAdapter, "_request", return_value=r), self.assertRaises(frappe.ValidationError):
			adapter().received_xml("u-1")
		frappe.clear_messages()

	def test_every_page_is_read(self):
		pages = [response(200, {"data": {"totalPages": 2, "invoices": [{"uuid": u}]}}) for u in ("a", "b")]
		with patch.object(covoro.CovoroAdapter, "_request", side_effect=pages) as request:
			self.assertEqual([row["uuid"] for row in adapter().received_rows(2)], ["a", "b"])
		self.assertEqual([c.kwargs["params"]["pageNum"] for c in request.call_args_list], [1, 2])

	def _pull(self, bad=(), known=(), hours=None):
		a = MagicMock(settings=settings())
		a.received_rows.return_value = [{"uuid": u, "invNum": u} for u in "abc"]

		def store(self, row, xml):
			if row["uuid"] in bad:
				raise frappe.ValidationError("damaged")
			return row["uuid"]

		with (
			patch.object(received.ReceivedInvoices, "store", store),
			patch.object(received.frappe.db, "exists", side_effect=lambda dt, f: f["document_id"] in known),
			patch.object(received.frappe.db, "commit"),
			patch.object(received.frappe.db, "rollback"),
			patch.object(received.frappe, "log_error") as log,
		):
			created = received.ReceivedInvoices(a).pull(hours)
		return created, a, log

	def test_known_invoices_are_not_downloaded(self):
		created, a, _log = self._pull(known="ab")
		self.assertEqual(created, ["c"])
		a.received_xml.assert_called_once_with("c")
		a.settings.db_set.assert_called_once()

	def test_one_bad_invoice_does_not_stop_the_others_and_is_tried_again(self):
		created, a, log = self._pull(bad="b")
		self.assertEqual(created, ["a", "c"])
		a.settings.db_set.assert_not_called()  # the next run starts from the same time
		log.assert_called_once()

	def test_a_manual_pull_does_not_move_the_start_time(self):
		_created, a, _log = self._pull(hours=5)
		a.settings.db_set.assert_not_called()

	def test_window(self):
		def hours(last):
			return received.ReceivedInvoices(MagicMock(settings=settings(last_incoming_pull=last)))._hours_since_last_pull()

		now = received.now_datetime()
		self.assertEqual(hours(None), 168)
		self.assertAlmostEqual(hours(frappe.utils.add_to_date(now, hours=-3)), 27, places=1)
		self.assertEqual(hours(frappe.utils.add_to_date(now, days=-90)), 720)

	def test_files_inside_the_invoice(self):
		r = MagicMock(ok=True, status_code=200, content=SANDBOX.format(tag="Data").encode())
		with patch.object(covoro.CovoroAdapter, "_request", return_value=r):
			xml = adapter().received_xml("u-1")
		self.assertEqual(list(received._embedded_files(xml)), [("x-a.pdf", b"%PDF")])


class TestAttachments(unittest.TestCase):
	def _files(self, *names, on=1):
		files = {n: MagicMock(file_name=n, get_content=lambda: b"x") for n in names}
		with (
			patch.object(attachments.frappe, "get_all", return_value=list(names)),
			patch.object(attachments.frappe, "get_doc", side_effect=lambda dt, n: files[n]),
		):
			return attachments.InvoiceAttachments(adapter(send_attachments=on), frappe._dict(doctype="Sales Invoice", name="T-1"))

	def test_off_sends_nothing(self):
		self.assertEqual(self._files("a.pdf", on=0).files, [])

	def test_own_files_and_other_types_are_left_out(self):
		found = self._files("A.PDF", "T-1_covoro_payload.json", "T-1_covoro_payload1a2b3c.json", "Submitted-XML-file T-1.xml", "a.docx")
		self.assertEqual([f.file_name for f in found.files], ["A.PDF"])
		self.assertEqual(found.skipped, ["a.docx"])

	def test_refused_file_stops_the_send(self):
		found = self._files("a.pdf", "b.pdf")
		body = {"status": "ERROR", "error": {"code": "DMS-002", "message": "Invalid file extension"}}
		with patch.object(covoro.CovoroAdapter, "_request", return_value=response(400, body)) as request:
			details, (status, answer) = found.upload()
		self.assertEqual((details, status, answer["attachment"]), ([], 400, "a.pdf"))
		request.assert_called_once()

	def test_refused_file_is_a_failed_invoice(self):
		a = adapter()
		with (
			patch.object(covoro.CovoroAdapter, "build_payload", return_value=b"<Invoice/>"),
			patch.object(covoro.InvoiceAttachments, "upload", return_value=([], (400, {"error": {"code": "DMS-002"}}))),
			patch.object(covoro.CovoroAdapter, "_request") as request,
			patch.object(covoro.CovoroAdapter, "save_outgoing_payload") as saved,
		):
			parsed = a.parse_submit_response(*a.submit_invoice("Sales Invoice", MagicMock()))
		self.assertEqual((parsed["success"], parsed["reporting_status"]), (False, "failed"))
		request.assert_not_called()
		saved.assert_not_called()

	def test_details_in_the_xml_covoro_accepts(self):
		uploaded = [{"documentId": "d-1", "fileName": "A & B.pdf"}, {"documentId": "d-2", "fileName": "c.pdf"}]
		xml = attachments.add_details(b'<Invoice xmlns="urn:x"><ID>1</ID></Invoice>', uploaded)
		outer = etree.fromstring(xml)[-1]
		self.assertEqual(etree.QName(outer).localname, "fileAttachmentDetails")
		self.assertEqual([[e.text for e in item] for item in outer], [["d-1", "A & B.pdf"], ["d-2", "c.pdf"]])
		self.assertNotIn(b'xmlns=""', xml)


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	return unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful()
