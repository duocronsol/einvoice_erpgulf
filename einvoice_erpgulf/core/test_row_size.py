"""Offline tests for core/row_size.py.

Run: bench --site <site> execute einvoice_erpgulf.core.test_row_size.run
"""

import unittest
from unittest.mock import patch

from einvoice_erpgulf.core import row_size

GB = 1024**3


class LeftoverColumnsTests(unittest.TestCase):
	def setUp(self):
		self.frappe = self.enterContext(patch.object(row_size, "frappe"))
		self.enterContext(patch("builtins.print"))
		self.frappe.db.get_table_columns.return_value = ["name", "parent", "account", "region"]
		self.frappe.get_meta.return_value.has_field.side_effect = lambda c: c == "region"
		self.rows = {"parent": 0, "account": 0}
		self.bytes = GB
		self.frappe.db.sql.side_effect = self.answer
		self.columns = row_size.LeftoverColumns("Purchase Invoice", ("parent", "account", "region", "gone"))

	def answer(self, query, *args, **kwargs):
		return [self.rows] if kwargs.get("as_dict") else [[self.bytes]]

	def altered(self):
		return [call.args[0] for call in self.frappe.db.sql_ddl.call_args_list]

	def test_drops_only_columns_without_a_field(self):
		self.columns.drop()
		self.assertEqual(
			self.altered(),
			["alter table `tabPurchase Invoice` drop column `parent`, drop column `account`, algorithm=instant"],
		)

	def test_keeps_a_column_that_holds_data(self):
		self.rows["account"] = 1
		self.columns.drop()
		self.assertNotIn("account", self.altered()[0])

	def test_nothing_left_to_drop(self):
		self.frappe.db.get_table_columns.return_value = ["name", "region"]
		self.columns.drop()
		self.assertEqual(self.altered(), [])

	def test_rebuilds_a_small_compressed_table(self):
		self.frappe.db.sql_ddl.side_effect = [Exception(1845, "not supported"), None]
		self.columns.drop()
		self.assertTrue(self.altered()[1].endswith("algorithm=inplace, lock=none"))

	def test_never_rebuilds_a_large_table(self):
		self.bytes = 30 * GB
		self.frappe.db.sql_ddl.side_effect = Exception(1845, "not supported")
		self.columns.drop()
		self.assertEqual(len(self.altered()), 1)

	def test_other_errors_stop_the_install(self):
		self.frappe.db.sql_ddl.side_effect = Exception(1205, "lock wait timeout")
		self.assertRaises(Exception, self.columns.drop)


def run():
	suite = unittest.defaultTestLoader.loadTestsFromTestCase(LeftoverColumnsTests)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return {"tests": result.testsRun, "failed": len(result.failures) + len(result.errors)}
