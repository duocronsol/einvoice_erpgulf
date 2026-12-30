"""Files sent to the buyer with an invoice (Technical Document v1.1, p. 18 and 67).

Each file is uploaded first. The submit then names the uploaded files in
<fileAttachmentDetails> and sets the X-Has-Attachment header. Covoro shows
that list only for JSON; the XML form below is the one its sandbox accepts.
"""

import os

import frappe
from frappe import _
from lxml import etree

from einvoice_erpgulf.countries.ae.providers.covoro.responses import json_body

UPLOAD_PATH = "/uae/einvoice/v1/attachment"
# The types the sandbox accepts. It refuses others: DMS-002 "Invalid file extension".
MIME_TYPES = {
	".pdf": "application/pdf",
	".png": "image/png",
	".jpg": "image/jpeg",
	".jpeg": "image/jpeg",
	".csv": "text/csv",
	".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
	".xml": "application/xml",
}
# Files this app itself attaches to an invoice (core/base.py, core/attach.py)
OWN_FILES = ("Submitted-XML-file", "Submitted-PDF-file")


class InvoiceAttachments:
	def __init__(self, adapter, doc):
		self.adapter = adapter
		self.doc = doc
		self.files, self.skipped = [], []
		if adapter.settings.get("send_attachments"):
			self._find()

	def upload(self):
		"""Upload every file. Returns (details, refused): refused is Covoro's
		(HTTP status, body) for the first file it did not take."""
		details = []
		for file in self.files:
			r = self.adapter._request(
				"POST",
				UPLOAD_PATH,
				"EINV_UPLOAD",
				data={"invoiceNo": self.doc.name},
				files={"file": (file.file_name, file.get_content(), MIME_TYPES[_extension(file.file_name)])},
			)
			body = json_body(r)
			uploaded = body.get("data") or []
			if not r.ok or body.get("status") != "SUCCESS" or not uploaded:
				return [], (r.status_code, {**body, "attachment": file.file_name} if body else r.text[:2000])
			details += uploaded
		return details, None

	def tell_skipped(self):
		if self.skipped:
			frappe.msgprint(
				_("These files were not sent with the e-invoice, because Covoro takes only {0}: {1}").format(
					", ".join(ext.lstrip(".").upper() for ext in MIME_TYPES), ", ".join(self.skipped)
				),
				title=_("Attachments"),
				indicator="orange",
			)

	def _find(self):
		names = frappe.get_all(
			"File",
			filters={"attached_to_doctype": self.doc.doctype, "attached_to_name": self.doc.name, "is_folder": 0},
			pluck="name",
			order_by="creation",
		)
		for name in names:
			file = frappe.get_doc("File", name)
			if _is_own(file.file_name):
				continue
			if _extension(file.file_name) in MIME_TYPES:
				self.files.append(file)
			else:
				self.skipped.append(file.file_name)


def add_details(xml, details):
	"""The invoice XML with Covoro's list of uploaded files at its end."""
	root = etree.fromstring(xml)
	ns = etree.QName(root).namespace
	outer = etree.SubElement(root, f"{{{ns}}}fileAttachmentDetails")
	for uploaded in details:
		item = etree.SubElement(outer, f"{{{ns}}}fileAttachmentDetails")
		etree.SubElement(item, f"{{{ns}}}documentId").text = uploaded["documentId"]
		etree.SubElement(item, f"{{{ns}}}fileName").text = uploaded["fileName"]
	return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _extension(file_name):
	return os.path.splitext(file_name or "")[1].lower()


def _is_own(file_name):
	name = file_name or ""
	return name.startswith(OWN_FILES) or ("_payload" in name and name.endswith(".json"))
