"""Offline tests for core/einvoice_company: no saved records, Company rows faked.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.core.test_einvoice_company.run
"""

import unittest
from unittest.mock import patch

import frappe

from einvoice_erpgulf.core import einvoice_company as ec_module
from einvoice_erpgulf.core.einvoice_company import EInvoiceCompany, validate_use_parent
from einvoice_erpgulf.core.provider_settings import get_active_provider_settings

GROUP_TRN = "100219338900003"
UAE = "United Arab Emirates"
COVORO = "Covoro AI – FZCO"


def _row(name, parent=None, is_group=0, tax_id=GROUP_TRN, enabled=0, provider=None, use_parent=0, country=UAE):
	return frappe._dict(
		name=name,
		parent_company=parent,
		is_group=is_group,
		country=country,
		tax_id=tax_id,
		custom_einvoice_enabled=enabled,
		custom_einvoice_provider=provider,
		custom_einvoice_use_parent=use_parent,
	)


COMPANIES = {
	r.name: r
	for r in (
		_row("Group", is_group=1, enabled=1, provider=COVORO),
		_row("Member", parent="Group", use_parent=1),
		_row("Own Setup", parent="Group", tax_id="100472231800003", enabled=1, provider=COVORO),
		_row("Other TRN", parent="Group", tax_id="100319209100003", use_parent=1),
		_row("No TRN", parent="Group", tax_id="", use_parent=1),
		_row("Ticked Group", parent="Group", is_group=1, use_parent=1),
		_row("No Parent", use_parent=1),
		_row("Kuwait Co", tax_id="KW1", country="Kuwait"),
	)
}


class CompanyRowsTestCase(unittest.TestCase):
	def setUp(self):
		patcher = patch.object(ec_module, "_company", side_effect=lambda name: COMPANIES[name])
		patcher.start()
		self.addCleanup(patcher.stop)


class TestSetupCompany(CompanyRowsTestCase):
	def test_own_setup(self):
		ec = EInvoiceCompany("Own Setup")
		self.assertEqual(ec.setup_company, "Own Setup")
		self.assertTrue(ec.enabled)
		self.assertEqual(ec.provider, COVORO)

	def test_ticked_member_uses_parent(self):
		ec = EInvoiceCompany("Member")
		self.assertTrue(ec.uses_parent)
		self.assertEqual(ec.setup_company, "Group")
		self.assertTrue(ec.enabled)
		self.assertEqual(ec.provider, COVORO)
		self.assertIn("Member", ec.setup_label)

	def test_ticked_group_and_no_parent_stay_on_own_setup(self):
		for name in ("Ticked Group", "No Parent"):
			ec = EInvoiceCompany(name)
			self.assertFalse(ec.uses_parent, name)
			self.assertEqual(ec.setup_company, name)
			self.assertFalse(ec.enabled, name)

	def test_not_enabled(self):
		self.assertFalse(EInvoiceCompany("Kuwait Co").enabled)

	def test_settings_row_of_parent(self):
		with patch.object(frappe.db, "get_value", return_value="ROW") as get_value:
			self.assertEqual(EInvoiceCompany("Member").settings_name(), "ROW")
		filters = get_value.call_args.args[1]
		self.assertEqual(filters, {"company": "Group", "provider": COVORO, "enabled": 1})

	def test_active_provider_settings_of_parent(self):
		with (
			patch.object(frappe.db, "get_value", return_value="ROW"),
			patch.object(frappe, "get_doc", return_value="DOC") as get_doc,
		):
			self.assertEqual(get_active_provider_settings("Member"), "DOC")
		get_doc.assert_called_once_with("E-Invoice Provider Settings", "ROW")

	def test_enabled_names(self):
		with patch.object(frappe, "get_all", return_value=list(COMPANIES.values())):
			names = EInvoiceCompany.enabled_names()
		self.assertEqual(sorted(names), ["Group", "Member", "No TRN", "Other TRN", "Own Setup"])


class TestTrn(CompanyRowsTestCase):
	def test_same_trn_passes(self):
		EInvoiceCompany("Member").check_trn()

	def test_own_setup_is_not_checked(self):
		EInvoiceCompany("Own Setup").check_trn()

	def test_other_trn_stops(self):
		with self.assertRaisesRegex(frappe.ValidationError, "VAT group"):
			EInvoiceCompany("Other TRN").check_trn()

	def test_empty_trn_stops(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Set the Tax ID"):
			EInvoiceCompany("No TRN").check_trn()


class TestCompanyValidate(CompanyRowsTestCase):
	def _doc(self, **kw):
		return frappe._dict(_row("New Co", parent="Group", use_parent=1), **kw)

	def test_member_passes(self):
		validate_use_parent(self._doc())
		validate_use_parent(self._doc(tax_id=""))

	def test_untick_is_not_checked(self):
		validate_use_parent(self._doc(custom_einvoice_use_parent=0, parent_company=None))

	def test_group_or_no_parent_stops(self):
		with self.assertRaises(frappe.ValidationError):
			validate_use_parent(self._doc(is_group=1))
		with self.assertRaises(frappe.ValidationError):
			validate_use_parent(self._doc(parent_company=None))

	def test_other_country_stops(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Kuwait"):
			validate_use_parent(self._doc(country="Kuwait"))

	def test_other_trn_stops(self):
		with self.assertRaisesRegex(frappe.ValidationError, "100319209100003"):
			validate_use_parent(self._doc(tax_id="100319209100003"))


def run():
	"""bench execute entry point; returns True when every test passes."""
	loader = unittest.defaultTestLoader
	cases = (TestSetupCompany, TestTrn, TestCompanyValidate)
	suite = unittest.TestSuite([loader.loadTestsFromTestCase(c) for c in cases])
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	frappe.clear_messages()
	return result.wasSuccessful()
