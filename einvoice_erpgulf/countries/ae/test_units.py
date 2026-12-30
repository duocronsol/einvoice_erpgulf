"""Offline tests for the UAE unit codes (countries/ae/profile.py).

Run on a site with tests off:
  bench --site <site> execute einvoice_erpgulf.countries.ae.test_units.run
"""

import unittest
from unittest.mock import patch

from einvoice_erpgulf.core import codes
from einvoice_erpgulf.countries.ae.profile import PROFILE


class TestUnits(unittest.TestCase):
	common_code = ""

	def setUp(self):
		p = patch.object(codes, "uom_common_code", return_value=self.common_code)
		p.start()
		self.addCleanup(p.stop)

	def assertUnits(self, expected):
		self.assertEqual({uom: PROFILE.uom_to_unece(uom) for uom in expected}, expected)

	def test_weight_and_carton_are_not_sent_by_name(self):
		"""KGS and CTN are valid codes with another meaning, so nobody would refuse them."""
		self.assertUnits({"Kgs": "KGM", "Kg": "KGM", "Ctn": "XCT", "CARTON": "XCT"})

	def test_packages(self):
		self.assertUnits({"Box": "XBX", "Pack": "XPK", "Outer": "XOU", "BAG": "XBG", "Tray": "XPU", "TIN": "XTN"})

	def test_shop_spellings(self):
		self.assertUnits({"PC": "EA", "Pkt": "XPA", "Ctns": "XCT", "Can": "XCX", "BTL": "XBO", "Bunch": "XBH", "Gms": "GRM", "ML": "MLT"})

	def test_pack_of_pieces(self):
		self.assertUnits({"12S": "XPK", "24s": "XPK", "6 Pack": "XPK"})

	def test_units_of_the_shared_table_stay(self):
		self.assertUnits({"Nos": "EA", "Ltr": "LTR", "Pair": "PR", "": "EA"})

	def test_a_code_is_sent_as_it_is(self):
		self.assertUnits({"XBO": "XBO", "KGM": "KGM"})


class TestCommonCode(TestUnits):
	"""The Common Code of the UOM wins over every table."""

	common_code = "XBO"

	def assertUnits(self, expected):
		self.assertEqual({PROFILE.uom_to_unece(uom) for uom in expected}, {"XBO"})


def run():
	"""bench execute entry point; returns True when every test passes."""
	suite = unittest.defaultTestLoader.loadTestsFromName(__name__)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return result.wasSuccessful()
