"""Make room for the e-invoice columns before the app is installed.

MariaDB allows 65,535 bytes per row, and every varchar(140) column reserves 562 of them, used or not.
Frappe never drops a column when its field goes away, so an old site can be full of empty leftovers. On
30 Dec 2026 the first install on a site with 530 bytes left on Purchase Invoice stopped with error 1118
("Row size too large"). Company, with 1,122 bytes left, would have been next.

Only the columns listed here are considered. Each one is dropped only when no field uses it and no row
holds a value in it. Otherwise it is kept, and the install says why.
"""

import frappe

COLUMNS = {
	"Purchase Invoice": (
		"parent",
		"parentfield",
		"parenttype",
		"tax_withholding_category",
		"account",
		"supplier_gstin",
		"company_gstin",
		"gst_category",
		"ecommerce_gstin",
		"region",
		"designation",
	),
	"Company": ("parent", "parentfield", "parenttype"),
}

INSTANT_NOT_SUPPORTED = (1845, 1846)
ONLINE_REBUILD_MAX_BYTES = 2 * 1024**3


def make_room():
	for doctype, columns in COLUMNS.items():
		LeftoverColumns(doctype, columns).drop()


class LeftoverColumns:
	def __init__(self, doctype, columns):
		self.doctype = doctype
		self.table = f"tab{doctype}"
		self.columns = columns

	def drop(self):
		unused = self.unused()
		empty = self.empty(unused)
		for column in unused:
			if column not in empty:
				print(f"Row size: kept {self.doctype}.{column}, it holds data")
		if empty and self.alter(empty):
			print(f"Row size: dropped {len(empty)} empty columns of {self.doctype}: {', '.join(empty)}")

	def unused(self):
		meta = frappe.get_meta(self.doctype)
		existing = set(frappe.db.get_table_columns(self.doctype))
		return [c for c in self.columns if c in existing and not meta.has_field(c)]

	def empty(self, columns):
		if not columns:
			return []
		# Some servers refuse a read of millions of rows (error 1104) without this.
		frappe.db.sql("set session sql_big_selects = 1")
		checks = ", ".join(f"max(ifnull(`{c}`, '') != '') as `{c}`" for c in columns)
		row = frappe.db.sql(f"select {checks} from `{self.table}`", as_dict=True)[0]
		return [c for c in columns if not row[c]]

	def alter(self, columns):
		drops = ", ".join(f"drop column `{c}`" for c in columns)
		try:
			frappe.db.sql_ddl(f"alter table `{self.table}` {drops}, algorithm=instant")
			return True
		except Exception as e:
			if not e.args or e.args[0] not in INSTANT_NOT_SUPPORTED:
				raise
		# Compressed tables have no instant drop. A small one is rebuilt while it stays writable.
		if self.size() > ONLINE_REBUILD_MAX_BYTES:
			print(f"Row size: kept the columns of {self.doctype}, the table is too large to rebuild here")
			return False
		frappe.db.sql_ddl(f"alter table `{self.table}` {drops}, algorithm=inplace, lock=none")
		return True

	def size(self):
		return frappe.db.sql(
			"""select data_length + index_length from information_schema.tables
			where table_schema = database() and table_name = %s""",
			self.table,
		)[0][0]
