"""Offline tests for countries/ae/vat_group: unsaved invoices, faked Company
and Customer rows.

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.countries.ae.test_vat_group.run
"""

import unittest
from unittest.mock import patch

import frappe

from einvoice_erpgulf.core import einvoice_company as ec_module
from einvoice_erpgulf.countries.ae import vat_group
from einvoice_erpgulf.countries.ae.vat_group import OUT_OF_SCOPE, set_vat_category

GROUP_TRN = "100219338900003"
STANDARD = "S - Standard rated"


def _company(name, tax_id=GROUP_TRN, enabled=1, country="United Arab Emirates"):
	return frappe._dict(
		name=name,
		parent_company=None,
		is_group=0,
		country=country,
		tax_id=tax_id,
		custom_einvoice_enabled=enabled,
		custom_einvoice_provider="Covoro AI – FZCO",
		custom_einvoice_use_parent=0,
	)


COMPANIES = {
	r.name: r
	for r in (
		_company("Group Member"),
		_company("Not E-Invoicing", enabled=0),
		_company("Kuwait Co", country="Kuwait"),
		_company("No TRN", tax_id=""),
	)
}
CUSTOMERS = {
	"Sister": GROUP_TRN,
	"Sister Spaced": "100 2193 3890 0003",
	"Outside": "100472231800003",
	"No Tax ID": None,
}


def _invoice(company, customer, category=STANDARD, before=None):
	doc = frappe.new_doc("Sales Invoice")
	doc.update({"company": company, "customer": customer, "custom_vat_category": category})
	if before:
		doc._doc_before_save = frappe._dict(before)
	return doc


class TestVatGroup(unittest.TestCase):
	def setUp(self):
		for patcher in (
			patch.object(ec_module, "_company", side_effect=COMPANIES.__getitem__),
			patch.object(vat_group, "_buyer_trn", side_effect=lambda buyer, _type: CUSTOMERS[buyer]),
		):
			patcher.start()
			self.addCleanup(patcher.stop)

	def assertCategory(self, doc, expected):
		set_vat_category(doc)
		self.assertEqual(doc.custom_vat_category, expected)

	def test_sale_to_group_member_is_out_of_scope(self):
		self.assertCategory(_invoice("Group Member", "Sister"), OUT_OF_SCOPE)

	def test_group_member_overrides_another_category(self):
		self.assertCategory(_invoice("Group Member", "Sister", "Z - Zero rated"), OUT_OF_SCOPE)

	def test_tax_id_spaces_do_not_matter(self):
		self.assertCategory(_invoice("Group Member", "Sister Spaced"), OUT_OF_SCOPE)

	def test_outside_customer_keeps_its_category(self):
		self.assertCategory(_invoice("Group Member", "Outside"), STANDARD)
		self.assertCategory(_invoice("Group Member", "Outside", OUT_OF_SCOPE), OUT_OF_SCOPE)

	def test_companies_the_rule_does_not_apply_to(self):
		for company in ("Not E-Invoicing", "Kuwait Co"):
			self.assertCategory(_invoice(company, "Sister"), STANDARD)

	def test_empty_tax_ids_do_not_match(self):
		self.assertCategory(_invoice("No TRN", "No Tax ID"), STANDARD)

	def test_draft_moved_to_outside_customer_goes_back_to_standard(self):
		before = {"company": "Group Member", "customer": "Sister"}
		self.assertCategory(_invoice("Group Member", "Outside", OUT_OF_SCOPE, before), STANDARD)

	def test_missing_customer_is_skipped(self):
		self.assertCategory(_invoice("Group Member", None), STANDARD)


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
