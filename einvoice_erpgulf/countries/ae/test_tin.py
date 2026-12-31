"""Offline tests for countries/ae/tin.py and the places that use the TIN.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.countries.ae.test_tin.run
"""

import unittest
from unittest.mock import MagicMock, patch

import frappe
from lxml import etree

from einvoice_erpgulf.core.standards.ubl import builder
from einvoice_erpgulf.countries.ae import tin
from einvoice_erpgulf.countries.ae.pint_ae import NS
from einvoice_erpgulf.countries.ae.profile import AeProfile
from einvoice_erpgulf.countries.ae.providers.covoro import covoro_xml

GROUP_TRN, MEMBER_TIN = "100219338900003", "1041114784"
OWN_TRN = "100472231800003"


def company(name, tax_id=GROUP_TRN, own_tin="", parent=None):
	return frappe._dict(name=name, company_name=name, tax_id=tax_id, custom_tin=own_tin, setup=parent or name)


COMPANIES = {
	c.name: c
	for c in (
		company("Member", own_tin=MEMBER_TIN),
		company("Branch", parent="Member"),
		company("Other member", own_tin="1041114800", parent="Member"),
		company("Member without TIN"),
		company("Own TRN", tax_id=OWN_TRN),
	)
}


class TinTestCase(unittest.TestCase):
	def setUp(self):
		for target, name, value in (
			(tin.frappe, "get_cached_doc", lambda _doctype, name: COMPANIES[name]),
			(builder.frappe, "get_doc", lambda _doctype, name: COMPANIES[name]),
			(tin.frappe.db, "get_value", lambda _doctype, name, _field: COMPANIES[name].tax_id),
			(tin.frappe.db, "count", lambda _doctype, f: sum(c.tax_id == f["tax_id"] for c in COMPANIES.values())),
			(tin, "EInvoiceCompany", lambda name: frappe._dict(setup_company=COMPANIES[name].setup)),
		):
			self.enterContext(patch.object(target, name, side_effect=value))
		self.addCleanup(frappe.clear_messages)


class TestCompanyTin(TinTestCase):
	def test_group_member_uses_its_own_tin(self):
		self.assertEqual(tin.company_tin("Member"), MEMBER_TIN)
		self.assertEqual(tin.company_tin("Member", trn=GROUP_TRN), MEMBER_TIN)

	def test_branch_uses_the_tin_of_its_parent(self):
		self.assertEqual(tin.company_tin("Branch"), MEMBER_TIN)

	def test_own_trn_needs_no_tin(self):
		self.assertEqual(tin.company_tin("Own TRN"), "1004722318")

	def test_shared_trn_without_tin_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Enter the TIN Number on Company Member without TIN"):
			tin.company_tin("Member without TIN")

	def test_member_cannot_use_the_login_of_another_member(self):
		tin.check_branch_tin("Branch")
		tin.check_branch_tin("Member")
		with self.assertRaisesRegex(frappe.ValidationError, "needs its own setup"):
			tin.check_branch_tin("Other member")


class TestAddress(TinTestCase):
	def seller(self, name, participant_id=None):
		return builder.party_from_company(name, AeProfile(), endpoint_id=participant_id)

	def test_seller(self):
		party = self.seller("Member")
		self.assertEqual((party["endpoint_id"], party["endpoint_scheme"], party["tax_id"]), (MEMBER_TIN, "0235", GROUP_TRN))
		self.assertEqual(self.seller("Member", "0235:1002193389")["endpoint_id"], MEMBER_TIN)

	def test_seller_without_tin_as_before(self):
		self.assertEqual(self.seller("Own TRN")["endpoint_id"], "1004722318")
		self.assertEqual(self.seller("Own TRN", "0235:1111111111")["endpoint_id"], "1111111111")

	def buyer(self, **values):
		party = frappe._dict(customer_name="Buyer", tax_id=GROUP_TRN, **values)
		with patch.object(builder.frappe, "get_doc", return_value=party):
			return builder.party_from_customer("Buyer", AeProfile(), doctype="Customer")["endpoint_id"]

	def test_buyer(self):
		self.assertEqual(self.buyer(), "1002193389")
		self.assertEqual(self.buyer(custom_tin=MEMBER_TIN), MEMBER_TIN)
		self.assertEqual(self.buyer(custom_tin=MEMBER_TIN, custom_peppol_id="0235:9900000098"), "9900000098")

	def test_supplier_with_the_name_of_a_customer(self):
		with patch.object(builder.frappe, "get_doc", return_value=frappe._dict(tax_id=OWN_TRN)) as get_doc:
			builder.party_from_customer("Same name", AeProfile(), doctype="Supplier")
		get_doc.assert_called_once_with("Supplier", "Same name")


class TestLoginAndDocument(unittest.TestCase):
	def check(self, doctype, role, endpoint, login):
		xml = (
			f'<Invoice xmlns:cac="{NS["cac"]}" xmlns:cbc="{NS["cbc"]}"><cac:{role}><cac:Party>'
			f"<cbc:EndpointID>{endpoint}</cbc:EndpointID></cac:Party></cac:{role}></Invoice>"
		)
		covoro_xml.check_own_tin(etree.fromstring(xml), frappe._dict(doctype=doctype, company="Member"), login)

	def test_same_tin(self):
		self.check("Sales Invoice", "AccountingSupplierParty", MEMBER_TIN, MEMBER_TIN)
		self.check("Purchase Invoice", "AccountingCustomerParty", MEMBER_TIN, MEMBER_TIN)

	def test_different_tin_is_not_sent(self):
		self.addCleanup(frappe.clear_messages)
		with self.assertRaisesRegex(frappe.ValidationError, "has TIN 1002193389, but the Covoro login is for TIN 1041114784"):
			self.check("Sales Invoice", "AccountingSupplierParty", "1002193389", MEMBER_TIN)


class TestField(unittest.TestCase):
	def test_ten_digits(self):
		doc = MagicMock()
		for value in ("", None, MEMBER_TIN, f" {MEMBER_TIN} "):
			doc.get.return_value = value
			tin.validate_tin(doc)
		doc.set.assert_called_with("custom_tin", MEMBER_TIN)

	def test_trn_in_the_tin_field(self):
		self.addCleanup(frappe.clear_messages)
		for value in (GROUP_TRN, "104111478", "10411147VG"):
			with self.assertRaisesRegex(frappe.ValidationError, "TIN Number must have 10 digits"):
				tin.validate_tin(MagicMock(get=lambda _field, value=value: value))


def run():
	suite = unittest.TestSuite(
		unittest.defaultTestLoader.loadTestsFromTestCase(case)
		for case in (TestCompanyTin, TestAddress, TestLoginAndDocument, TestField)
	)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return {"tests": result.testsRun, "failed": len(result.failures) + len(result.errors)}
