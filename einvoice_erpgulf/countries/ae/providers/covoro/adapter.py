"""Covoro AI – FZCO: UAE Accredited Service Provider (Technical Document v1.1).

Base URL: https://dev.covoro.ai (sandbox). Covoro gives the production URL.

Auth (E-Invoice Provider Settings > Auth Type "oauth2_password"):
  Client ID / Client Secret (HTTP Basic) and Username / Password (form) give
  an 8 h token bound to the company TIN. The token is reused until it
  expires, or until Covoro answers 401; then it is fetched again once.

AR (outbound): POST /uae/einvoice/v2/document/submit with the PINT-AE XML
  (covoro_xml.py). The answer only has a uuid; the 5-minute status poll
  (core/status_sync.py) reads the result from /uae/einvoice/v1/document/<uuid>.

AP (incoming): GET /uae/einvoice/v1/document/received (list) and
  /received/<uuid> (UBL XML). Hourly, and by pull_incoming_invoices.

No webhooks, no PDF and no signed XML download. "Get Document > XML" attaches
the XML we sent, from the payload file saved at submit.
"""

import base64
import json
from datetime import UTC, datetime, timedelta

import frappe
import requests
from frappe import _
from frappe.utils import now_datetime
from frappe.utils.file_manager import save_file
from lxml import etree

from einvoice_erpgulf.core.base import BaseAdapter
from einvoice_erpgulf.countries.ae import pint_ae
from einvoice_erpgulf.countries.ae.profile import tin_from_trn
from einvoice_erpgulf.countries.ae.providers.covoro.covoro_xml import build_covoro_xml

PROVIDER = "Covoro AI – FZCO"
TIMEOUT = 60
TOKEN_PATH = "/uae/auth-service/authenticate"
SUBMIT_PATH = "/uae/einvoice/v2/document/submit"
DOCUMENT_PATH = "/uae/einvoice/v1/document/"
RECEIVED_PATH = "/uae/einvoice/v1/document/received"
PAGE_SIZE = 50
NOT_SENT = "Not Submitted"  # default of the invoice's custom_document_id

# Covoro document status -> custom_reporting_status
STATUS_MAP = {
	"READY_TO_SUBMIT": "pending",
	"IN_PROGRESS": "pending",
	"SUBMITTED": "pending",
	"DELIVERED_TO_C3": "pending",
	"WITHDRAW_REQUESTED": "pending",
	"DELIVERED_TO_C5": "reported",  # the FTA has it
	"DELIVERED": "delivered",  # the FTA and the buyer have it
	"DUPLICATE": "rejected",
}
AUTH_ERRORS = {
	"invalid_client_id": _("Client ID is wrong."),
	"invalid_client_secret": _("Client Secret is wrong."),
	"invalid_username": _("Username is wrong."),
	"incorrect_password": _("Password is wrong."),
	"invalid_subscription": _("Covoro has no subscription for this user."),
	"subscription_expired": _("The Covoro subscription has expired."),
	"invalid_payment_status": _("The Covoro subscription is not paid."),
}


class CovoroAdapter(BaseAdapter):
	AUTO_FETCH_DOCUMENTS_ON_SUBMIT = False  # Covoro has no PDF or XML download
	DOCUMENT_DOWNLOADS = ("XML",)  # the XML we sent; no PDF
	ATTACH_DOCUMENTS_IN_SYNC = False
	AUTO_SEND_PURCHASE_ON_SUBMIT = False  # self-billed invoices go by the "Send Invoice" button
	# "reported" keeps polling until the buyer also has it
	FINAL_REPORTING_STATUSES = ("delivered", "failed", "rejected")

	# ---------------------------------------------------------- auth
	def tin(self):
		"""10-digit TIN (first 10 digits of the TRN) the token is bound to."""
		trn = self.settings.trn or frappe.db.get_value("Company", self.settings.company, "tax_id")
		tin = tin_from_trn(trn)
		if len(tin) != 10:
			frappe.throw(_("Set the 15-digit TRN on E-Invoice Provider Settings {0}.").format(self.settings.name))
		return tin

	def _fetch_token(self):
		r = requests.post(
			self.get_base_url() + TOKEN_PATH,
			headers={
				"Authorization": "Basic " + base64.b64encode(self._client_pair().encode()).decode(),
				"TIN": self.tin(),
				"Accept": "application/json",
			},
			data={
				"grant_type": "client_credentials",
				"username": self._required("username"),
				"password": self._required("password", secret=True),
				"scope": (self.settings.scope or "einv").strip(),
				"product": "E-INVOICE",
			},
			timeout=TIMEOUT,
		)
		body = _json(r)
		token = body.get("access_token")
		if not r.ok or not token:
			code = body.get("error_code")
			message = AUTH_ERRORS.get(code) or body.get("error_message") or r.text[:300]
			frappe.throw(_("Covoro login failed ({0}): {1}").format(r.status_code, message))
		self.set_cached_token(token, max(int(body.get("expires_in") or 28800) - 300, 60))
		return token

	def get_auth_headers(self, extra=None):
		headers = {
			"Authorization": f"Bearer {self.get_valid_token()}",
			"TIN": self.tin(),
			"Accept": "application/json",
		}
		headers.update(extra or {})
		return headers

	def _request(self, method, path, action, **kwargs):
		url = self.get_base_url() + path
		extra = {"Action": action, **(kwargs.pop("headers", None) or {})}
		r = requests.request(method, url, headers=self.get_auth_headers(extra), timeout=TIMEOUT, **kwargs)
		if r.status_code == 401 and _error(_json(r))[0] == "ECS-401":
			frappe.cache().delete_value(self._cache_key())  # token expired early: once more
			r = requests.request(method, url, headers=self.get_auth_headers(extra), timeout=TIMEOUT, **kwargs)
		return r

	def verify_auth(self):
		ok, message = False, ""
		try:
			frappe.cache().delete_value(self._cache_key())
			self._fetch_token()
			ok, message = True, _("Token received for TIN {0}.").format(self.tin())
		except Exception as e:
			frappe.clear_messages()  # the result dialog shows it once
			message = str(e)
		self.settings.db_set("last_test_status", "Passed" if ok else "Failed")
		self.settings.db_set("last_test_on", now_datetime())
		return {"status": "success" if ok else "error", "message": message, "response": message}

	# ---------------------------------------------------------- send
	def build_payload(self, doc):
		return build_covoro_xml(self, doc)

	def submit_invoice(self, doctype, doc, json_data=None):
		xml = self.build_payload(doc)
		self.save_outgoing_payload(doc, {"content_type": "application/xml", "ubl_xml": xml.decode("utf-8")})
		r = self._request(
			"POST", SUBMIT_PATH, "EINV_SUBMIT", data=xml, headers={"Content-Type": "application/xml"}
		)
		return r.status_code, _json(r) or r.text[:2000]

	def parse_submit_response(self, status_code, response_data):
		"""SUCCESS -> uuid, pending. ERROR keeps Covoro's code, message and field list in the body."""
		body = response_data if isinstance(response_data, dict) else {}
		data = body.get("data") if isinstance(body.get("data"), dict) else {}
		ok = status_code in (200, 201, 202) and body.get("status") == "SUCCESS" and bool(data.get("uuid"))
		return {
			"document_id": data.get("uuid"),
			"reporting_status": "pending" if ok else "failed",
			"exchange_status": data.get("message") if ok else _error(body)[0],
			"success": ok,
		}

	# ---------------------------------------------------------- status
	def get_document_status(self, doctype, doc):
		uuid = doc.get("custom_document_id")
		if not uuid or uuid == NOT_SENT:
			return {"http_status": None, "reporting_status": None, "response": {"message": _("Not sent to Covoro yet.")}}
		r = self._request("GET", DOCUMENT_PATH + uuid, "EINV_GET")
		body = _json(r) or {"raw": r.text[:2000]}
		return {
			"http_status": r.status_code,
			"reporting_status": self.get_status_from_document_status(body),
			"response": body,
		}

	def get_status_from_document_status(self, body):
		data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else {}
		status = data.get("status")
		if not status:
			return None
		return STATUS_MAP.get(status, "failed")  # *_ERROR, PARTIALLY_DELIVERED, WITHDRAW*: send again

	def get_document_xml(self, doctype, doc):
		"""The PINT-AE XML we sent, from the newest payload file saved at submit.
		Covoro returns only the status, never the document."""
		files = frappe.get_all(
			"File",
			filters={
				"attached_to_doctype": doctype,
				"attached_to_name": doc.name,
				"file_name": ["like", "%_covoro_payload%.json"],
			},
			pluck="name",
			order_by="creation desc",
			limit=1,
		)
		payload = json.loads(frappe.get_doc("File", files[0]).get_content()) if files else {}
		if not payload.get("ubl_xml"):
			frappe.throw(_("{0} has no XML sent to Covoro. Send the invoice first.").format(doc.name))
		return payload["ubl_xml"]

	# ---------------------------------------------------------- incoming
	def fetch_incoming(self, hours=24):
		"""(list row, UBL XML) for every invoice received in the last `hours`."""
		to_date = datetime.now(UTC)
		params = {
			"fromDate": _utc(to_date - timedelta(hours=int(hours))),
			"toDate": _utc(to_date),
			"pageSize": PAGE_SIZE,
		}
		page, out = 1, []
		while True:
			r = self._request("GET", RECEIVED_PATH, "EINV_GET", params={**params, "pageNum": page})
			if not r.ok:
				frappe.throw(_("Covoro received list failed ({0}): {1}").format(r.status_code, r.text[:300]))
			data = _json(r).get("data") or {}
			for row in data.get("invoices") or []:
				out.append((row, self.received_xml(row["uuid"])))
			if page >= int(data.get("totalPages") or 1):
				return out
			page += 1

	def received_xml(self, uuid):
		"""The received document's UBL, unwrapped from Covoro's <Response><Document>."""
		r = self._request("GET", f"{RECEIVED_PATH}/{uuid}", "EINV_GET", headers={"Accept": "application/xml"})
		if not r.ok:
			frappe.throw(_("Covoro received invoice {0} failed ({1}): {2}").format(uuid, r.status_code, r.text[:300]))
		root = pint_ae.parse_xml(r.content)
		found = root.xpath("//*[local-name()='Document' or local-name()='Invoice']")
		return etree.tostring(found[0] if found else root, encoding="unicode")

	def parse_incoming_invoice(self, invoice_json):
		xml = (invoice_json or {}).get("ubl_xml") if isinstance(invoice_json, dict) else None
		if not xml:
			return {}
		parsed = pint_ae.parse_received_ubl(xml)
		parsed["document_id"] = invoice_json.get("covoro_uuid") or parsed["document_id"]
		return parsed

	# ---------------------------------------------------------- helpers
	def _client_pair(self):
		return f"{self._required('client_id')}:{self._required('client_secret', secret=True)}"

	def _required(self, field, secret=False):
		value = self.settings.get_password(field, raise_exception=False) if secret else self.settings.get(field)
		value = (value or "").strip()
		if not value:
			label = self.settings.meta.get_label(field)
			frappe.throw(_("Enter {0} on E-Invoice Provider Settings {1}.").format(label, self.settings.name))
		return value


# ============================================================== incoming storage
def _store_incoming(row, xml, settings_name):
	"""One E-Invoice Incoming Invoice per Covoro uuid. Returns its name, or None if known."""
	uuid = row["uuid"]
	if frappe.db.exists("E-Invoice Incoming Invoice", {"document_id": uuid}):
		return None
	incoming = frappe.get_doc({
		"doctype": "E-Invoice Incoming Invoice",
		"document_id": uuid,
		"status": "Not Submitted",
		"submit_response": frappe.as_json({"source": "pull", "settings": settings_name, **row})[:1000],
	}).insert(ignore_permissions=True)
	file_doc = save_file(
		fname=f"covoro-incoming-{uuid}.json",
		content=frappe.as_json({"covoro_uuid": uuid, "ubl_xml": xml}, indent=2),
		dt="E-Invoice Incoming Invoice",
		dn=incoming.name,
		is_private=1,
	)
	incoming.db_set("incoming_invoice_file", file_doc.file_url)
	return incoming.name


def _covoro_rows():
	return frappe.get_all("E-Invoice Provider Settings", filters={"provider": PROVIDER, "enabled": 1}, pluck="name")


def _pull(settings_name, hours):
	adapter = CovoroAdapter(frappe.get_doc("E-Invoice Provider Settings", settings_name))
	return [new for row, xml in adapter.fetch_incoming(hours) if (new := _store_incoming(row, xml, settings_name))]


@frappe.whitelist(methods=["POST"])
def pull_incoming_invoices(provider_settings: str | None = None, hours: int = 24):
	"""Manual pull of received invoices for one Covoro row (or every row)."""
	frappe.has_permission("Purchase Invoice", "create", throw=True)
	created = []
	for name in [provider_settings] if provider_settings else _covoro_rows():
		created += _pull(name, int(hours))
	frappe.db.commit()  # nosemgrep: frappe-manual-commit
	return {"created": created, "count": len(created)}


def pull_incoming_scheduled():
	"""Hourly (hooks.py): the last 2 hours, so a missed run overlaps; known ones are skipped."""
	for name in _covoro_rows():
		try:
			_pull(name, 2)
			frappe.db.commit()  # nosemgrep: frappe-manual-commit
		except Exception:
			frappe.db.rollback()
			frappe.log_error(frappe.get_traceback(), f"Covoro incoming pull: {name}")


# ============================================================== utilities
def _json(r):
	try:
		body = r.json()
	except ValueError:
		return {}
	return body if isinstance(body, dict) else {}


def _error(body):
	"""(code, message) of a Covoro ERROR body."""
	err = body.get("error") if isinstance(body.get("error"), dict) else {}
	return err.get("code"), err.get("message")


def _utc(dt):
	return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
