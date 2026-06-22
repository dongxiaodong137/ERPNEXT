# Copyright (c) 2022, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt

import frappe

from erpnext.stock.doctype.inventory_dimension.inventory_dimension import (
	CanNotBeChildDoc,
	CanNotBeDefaultDimension,
	InventoryDimensionNotEnabled,
	delete_dimension,
)
from erpnext.stock.doctype.inventory_dimension_bundle.inventory_dimension_bundle import (
	InventoryDimensionNegativeStockError,
	get_dimension_sub_ledger_balance,
)
from erpnext.stock.doctype.item.test_item import create_item
from erpnext.stock.doctype.purchase_receipt.test_purchase_receipt import make_purchase_receipt
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.stock.doctype.warehouse.test_warehouse import create_warehouse
from erpnext.stock.services.inventory_dimension_bundle_service import InventoryDimensionBundleService
from erpnext.tests.utils import ERPNextTestSuite

ENTRY_DOCTYPE = "Inventory Dimension Entry"


class TestInventoryDimension(ERPNextTestSuite):
	def setUp(self):
		# Inventory Dimensions are gated behind a Stock Settings switch; enable it before each test.
		frappe.db.set_single_value("Stock Settings", "enable_inventory_dimension", 1)

	def test_inventory_dimension_requires_stock_setting(self):
		# With the Stock Settings switch off, creating a dimension must be blocked.
		frappe.db.set_single_value("Stock Settings", "enable_inventory_dimension", 0)

		inv_dim = create_inventory_dimension(
			reference_document="Shelf",
			dimension_name="From Shelf",
			apply_to_all_doctypes=1,
			do_not_save=True,
		)
		self.assertRaises(InventoryDimensionNotEnabled, inv_dim.insert)

	def test_validate_inventory_dimension(self):
		# The reference document can not be a child table.
		inv_dim1 = create_inventory_dimension(
			reference_document="Stock Entry Detail",
			type_of_transaction="Outward",
			dimension_name="Stock Entry",
			apply_to_all_doctypes=0,
			istable=0,
			document_type="Stock Entry",
			do_not_save=True,
		)
		self.assertRaises(CanNotBeChildDoc, inv_dim1.insert)

		# The reference document can not be one of the built-in dimensions.
		inv_dim1 = create_inventory_dimension(
			reference_document="Batch",
			type_of_transaction="Outward",
			dimension_name="Batch",
			apply_to_all_doctypes=0,
			document_type="Stock Entry Detail",
			do_not_save=True,
		)
		self.assertRaises(CanNotBeDefaultDimension, inv_dim1.insert)

	def test_dimension_creates_and_drops_subledger_column(self):
		"""A dimension adds a single column to the quantity sub-ledger - not to every stock doctype."""
		inv_dim = create_inventory_dimension(
			reference_document="Shelf",
			dimension_name="From Shelf",
			apply_to_all_doctypes=1,
		)

		# One Link column is added to Inventory Dimension Entry.
		self.assertTrue(frappe.db.get_value("Custom Field", {"dt": ENTRY_DOCTYPE, "fieldname": "from_shelf"}))

		# No per-doctype custom field is created on the stock transaction doctypes anymore.
		self.assertFalse(
			frappe.db.get_value("Custom Field", {"dt": "Stock Entry Detail", "fieldname": "from_shelf"})
		)

		delete_dimension(inv_dim.name)
		self.assertFalse(
			frappe.db.get_value("Custom Field", {"dt": ENTRY_DOCTYPE, "fieldname": "from_shelf"})
		)

	def test_inventory_dimension_subledger_posting(self):
		"""Submitting a voucher posts its bundle to the sub-ledger; cancelling reverses it."""
		create_inventory_dimension(
			reference_document="Shelf", dimension_name="Shelf", apply_to_all_doctypes=1
		)

		warehouse = create_warehouse("Shelf Warehouse")
		item_code = "_Test Item"

		se = make_stock_entry(item_code=item_code, target=warehouse, qty=5, basic_rate=10, do_not_save=True)
		bundle = make_inventory_dimension_bundle(item_code, warehouse, [{"qty": 5, "shelf": "Shelf 1"}])
		se.items[0].inventory_dimension_bundle = bundle
		se.submit()

		# The Stock Ledger Entry links the single bundle.
		self.assertEqual(
			frappe.db.get_value(
				"Stock Ledger Entry",
				{"voucher_no": se.name, "is_cancelled": 0},
				"inventory_dimension_bundle",
			),
			bundle,
		)

		# The dimension value lives on the sub-ledger entry, not on the SLE.
		entry = frappe.get_all(
			ENTRY_DOCTYPE, filters={"parent": bundle}, fields=["shelf", "qty", "is_outward"]
		)[0]
		self.assertEqual(entry.shelf, "Shelf 1")
		self.assertEqual(entry.is_outward, 0)

		self.assertEqual(
			get_dimension_sub_ledger_balance(item_code, warehouse, {"shelf": "Shelf 1"}, inclusive=True),
			5,
		)

		# Cancelling the voucher cancels the bundle and removes the qty from the sub-ledger.
		se.cancel()
		self.assertEqual(
			get_dimension_sub_ledger_balance(item_code, warehouse, {"shelf": "Shelf 1"}, inclusive=True),
			0,
		)

	def test_mandatory_dimension_for_stock_item(self):
		"""A mandatory dimension is enforced for stock rows at submit (gated on is_stock_item)."""
		item_code = "_Test Item"
		dimension = create_inventory_dimension(
			reference_document="Pallet", dimension_name="Pallet", apply_to_all_doctypes=1
		)
		dimension.db_set("reqd", 1)
		clear_dimension_cache()

		if not frappe.db.exists("Pallet", "Pallet 1"):
			frappe.get_doc({"doctype": "Pallet", "pallet_name": "Pallet 1"}).insert(ignore_permissions=True)

		warehouse = create_warehouse("Pallet Warehouse")

		try:
			# No bundle attached -> the SLE requires the bundle (req #1).
			se = make_stock_entry(
				item_code=item_code, target=warehouse, qty=5, basic_rate=10, do_not_save=True
			)
			se.save()
			self.assertRaises(frappe.ValidationError, se.submit)

			# Bundle attached but missing the mandatory dimension value -> the entry requires it (req #2).
			se = make_stock_entry(
				item_code=item_code, target=warehouse, qty=5, basic_rate=10, do_not_save=True
			)
			bundle = make_inventory_dimension_bundle(item_code, warehouse, [{"qty": 5}])
			se.items[0].inventory_dimension_bundle = bundle
			self.assertRaises(frappe.ValidationError, se.submit)

			# With the dimension captured in a bundle, the voucher submits fine.
			se = make_stock_entry(
				item_code=item_code, target=warehouse, qty=5, basic_rate=10, do_not_save=True
			)
			bundle = make_inventory_dimension_bundle(item_code, warehouse, [{"qty": 5, "pallet": "Pallet 1"}])
			se.items[0].inventory_dimension_bundle = bundle
			se.submit()
			self.assertEqual(se.docstatus, 1)
		finally:
			dimension.db_set("reqd", 0)
			clear_dimension_cache()

	def test_bundle_cannot_be_shared_across_vouchers(self):
		"""One Inventory Dimension Bundle may back only a single voucher's stock ledger."""
		create_inventory_dimension(
			reference_document="Shelf", dimension_name="Shelf", apply_to_all_doctypes=1
		)
		warehouse = create_warehouse("Shelf Share Warehouse")
		item_code = "_Test Item"

		se = make_stock_entry(item_code=item_code, target=warehouse, qty=5, basic_rate=10, do_not_save=True)
		bundle = make_inventory_dimension_bundle(item_code, warehouse, [{"qty": 5, "shelf": "Shelf 1"}])
		se.items[0].inventory_dimension_bundle = bundle
		se.submit()

		# Re-using the same bundle on a different voucher must be rejected.
		other = make_stock_entry(
			item_code=item_code, target=warehouse, qty=5, basic_rate=10, do_not_save=True
		)
		other.items[0].inventory_dimension_bundle = bundle
		self.assertRaises(frappe.ValidationError, other.submit)

	def test_rejected_inventory_dimension_bundle(self):
		"""The rejected-qty bundle posts to the rejected warehouse's dimension sub-ledger."""
		item_code = "_Test Item"
		create_inventory_dimension(
			reference_document="Shelf", dimension_name="Shelf", apply_to_all_doctypes=1
		)
		warehouse = create_warehouse("PR Accepted Warehouse")
		rejected_warehouse = create_warehouse("PR Rejected Warehouse")

		pr = make_purchase_receipt(
			item_code=item_code,
			warehouse=warehouse,
			qty=10,
			rejected_qty=4,
			rate=100,
			rejected_warehouse=rejected_warehouse,
			do_not_submit=True,
		)
		pr.items[0].inventory_dimension_bundle = make_inventory_dimension_bundle(
			item_code, warehouse, [{"qty": 10, "shelf": "Shelf 1"}]
		)
		pr.items[0].rejected_inventory_dimension_bundle = make_inventory_dimension_bundle(
			item_code, rejected_warehouse, [{"qty": 4, "shelf": "Shelf 2"}]
		)
		pr.submit()

		self.assertEqual(
			get_dimension_sub_ledger_balance(item_code, warehouse, {"shelf": "Shelf 1"}, inclusive=True),
			10,
		)
		self.assertEqual(
			get_dimension_sub_ledger_balance(
				item_code, rejected_warehouse, {"shelf": "Shelf 2"}, inclusive=True
			),
			4,
		)

	def test_service_item_skips_dimension(self):
		"""Non-stock (service) rows never require a dimension - they are skipped entirely."""
		service_item = "Test Service Dimension Item"
		if not frappe.db.exists("Item", service_item):
			create_item(service_item)
		frappe.db.set_value("Item", service_item, "is_stock_item", 0)

		service = InventoryDimensionBundleService(frappe.new_doc("Delivery Note"))

		# Service / non-stock row -> skipped (no dimension demanded).
		self.assertFalse(service.row_has_dimension_qty(frappe._dict(item_code=service_item, qty=5)))

		# A stock row with qty -> participates.
		self.assertTrue(service.row_has_dimension_qty(frappe._dict(item_code="_Test Item", qty=5)))

	@ERPNextTestSuite.change_settings("Stock Settings", {"allow_negative_stock": 1})
	def test_validate_negative_stock_for_inventory_dimension(self):
		item_code = "Test Negative Inventory Dimension Item"
		create_item(item_code)

		inv_dimension = create_inventory_dimension(
			apply_to_all_doctypes=1,
			dimension_name="Inv Site",
			reference_document="Inv Site",
			validate_negative_stock=1,
		)
		inv_dimension.db_set("validate_negative_stock", 1)
		clear_dimension_cache()

		warehouse = create_warehouse("Negative Stock Warehouse")

		# Issue 10 against Site 1 with no stock -> blocked on the dimension.
		se = make_stock_entry(item_code=item_code, source=warehouse, qty=10, do_not_save=True)
		bundle = make_inventory_dimension_bundle(item_code, warehouse, [{"qty": 10, "inv_site": "Site 1"}])
		se.items[0].inventory_dimension_bundle = bundle
		self.assertRaises(InventoryDimensionNegativeStockError, se.submit)

		# Receive 10 against Site 1.
		se = make_stock_entry(item_code=item_code, target=warehouse, qty=10, basic_rate=10, do_not_save=True)
		bundle = make_inventory_dimension_bundle(item_code, warehouse, [{"qty": 10, "inv_site": "Site 1"}])
		se.items[0].inventory_dimension_bundle = bundle
		se.submit()
		self.assertEqual(
			get_dimension_sub_ledger_balance(item_code, warehouse, {"inv_site": "Site 1"}, inclusive=True),
			10,
		)

		# Receive another 100 with no dimension (general warehouse stock).
		make_stock_entry(item_code=item_code, target=warehouse, qty=100, basic_rate=10)

		# Issue 100 against Site 1: warehouse has 110 but Site 1 only has 10 -> blocked.
		se = make_stock_entry(item_code=item_code, source=warehouse, qty=100, do_not_save=True)
		bundle = make_inventory_dimension_bundle(item_code, warehouse, [{"qty": 100, "inv_site": "Site 1"}])
		se.items[0].inventory_dimension_bundle = bundle
		self.assertRaises(InventoryDimensionNegativeStockError, se.submit)

		# Disable the check on the dimension -> the same issue now goes through.
		inv_dimension.reload()
		inv_dimension.db_set("validate_negative_stock", 0)
		clear_dimension_cache()

		se = make_stock_entry(item_code=item_code, source=warehouse, qty=100, do_not_save=True)
		bundle = make_inventory_dimension_bundle(item_code, warehouse, [{"qty": 100, "inv_site": "Site 1"}])
		se.items[0].inventory_dimension_bundle = bundle
		se.submit()
		self.assertEqual(se.docstatus, 1)

	@ERPNextTestSuite.change_settings("Stock Settings", {"allow_negative_stock": 1})
	def test_negative_stock_per_dimension_method(self):
		"""Per Dimension: each dimension is validated independently (combination may be short)."""
		item_code = "Test ND Per Dimension Item"
		create_item(item_code)
		self._setup_two_dimensions("Per Dimension")
		warehouse = create_warehouse("ND Per Dimension Warehouse")

		# Balances after receipts: Site 1 = 30, Site 2 = 55, Rack 1 = 60, Rack 2 = 25.
		self._receive(
			item_code,
			warehouse,
			[("Site 1", "Rack 1", 30), ("Site 2", "Rack 1", 30), ("Site 2", "Rack 2", 25)],
		)

		# Issue 35 from Site 2 + Rack 1. Per dimension both are sufficient (55, 60) even though the
		# exact combination Site 2 + Rack 1 only has 30 -> allowed.
		se = make_stock_entry(item_code=item_code, source=warehouse, qty=35, do_not_save=True)
		bundle = make_inventory_dimension_bundle(
			item_code, warehouse, [{"qty": 35, "inv_site": "Site 2", "rack": "Rack 1"}]
		)
		se.items[0].inventory_dimension_bundle = bundle
		se.submit()
		self.assertEqual(se.docstatus, 1)

		# Issue 30 from Rack 2 (only 25 available on that single dimension) -> blocked.
		se = make_stock_entry(item_code=item_code, source=warehouse, qty=30, do_not_save=True)
		bundle = make_inventory_dimension_bundle(
			item_code, warehouse, [{"qty": 30, "inv_site": "Site 2", "rack": "Rack 2"}]
		)
		se.items[0].inventory_dimension_bundle = bundle
		self.assertRaises(InventoryDimensionNegativeStockError, se.submit)

	@ERPNextTestSuite.change_settings("Stock Settings", {"allow_negative_stock": 1})
	def test_negative_stock_combined_method(self):
		"""Combined: the exact combination of all combined-method dimensions is validated together."""
		item_code = "Test ND Combined Item"
		create_item(item_code)
		self._setup_two_dimensions("Combined")
		warehouse = create_warehouse("ND Combined Warehouse")

		# Same balances: Site 2 = 55, Rack 1 = 60, but the combination Site 2 + Rack 1 = 30.
		self._receive(
			item_code,
			warehouse,
			[("Site 1", "Rack 1", 30), ("Site 2", "Rack 1", 30), ("Site 2", "Rack 2", 25)],
		)

		# Issue 35 from Site 2 + Rack 1: the combination only has 30 -> blocked.
		se = make_stock_entry(item_code=item_code, source=warehouse, qty=35, do_not_save=True)
		bundle = make_inventory_dimension_bundle(
			item_code, warehouse, [{"qty": 35, "inv_site": "Site 2", "rack": "Rack 1"}]
		)
		se.items[0].inventory_dimension_bundle = bundle
		self.assertRaises(InventoryDimensionNegativeStockError, se.submit)

		# Issue 30 from Site 2 + Rack 1 (exactly the combination balance) -> allowed.
		se = make_stock_entry(item_code=item_code, source=warehouse, qty=30, do_not_save=True)
		bundle = make_inventory_dimension_bundle(
			item_code, warehouse, [{"qty": 30, "inv_site": "Site 2", "rack": "Rack 1"}]
		)
		se.items[0].inventory_dimension_bundle = bundle
		se.submit()
		self.assertEqual(se.docstatus, 1)

	# ------------------------------------------------------------------ helpers

	def _setup_two_dimensions(self, method):
		for name, reference in [("Inv Site", "Inv Site"), ("Rack", "Rack")]:
			dimension = create_inventory_dimension(
				apply_to_all_doctypes=1,
				dimension_name=name,
				reference_document=reference,
				validate_negative_stock=1,
			)
			dimension.db_set("validate_negative_stock", 1)
			dimension.db_set("negative_stock_validation_method", method)
		clear_dimension_cache()

	def _receive(self, item_code, warehouse, allocations):
		for site, rack, qty in allocations:
			se = make_stock_entry(
				item_code=item_code, target=warehouse, qty=qty, basic_rate=10, do_not_save=True
			)
			bundle = make_inventory_dimension_bundle(
				item_code, warehouse, [{"qty": qty, "inv_site": site, "rack": rack}]
			)
			se.items[0].inventory_dimension_bundle = bundle
			se.submit()


def make_inventory_dimension_bundle(item_code, warehouse, entries):
	"""Build and save a draft Inventory Dimension Bundle (the dialog's job in the UI).

	``entries`` is a list of dicts: ``{"qty": <qty>, "<dimension_source_fieldname>": <value>, ...}``.
	"""
	company = frappe.db.get_value("Warehouse", warehouse, "company")

	doc = frappe.new_doc("Inventory Dimension Bundle")
	doc.company = company
	doc.item_code = item_code
	doc.warehouse = warehouse
	for entry in entries:
		row = {"qty": entry["qty"], "warehouse": entry.get("warehouse") or warehouse}
		for key, value in entry.items():
			if key not in ("qty", "warehouse"):
				row[key] = value
		doc.append("entries", row)

	doc.flags.ignore_permissions = True
	doc.save()
	return doc.name


def clear_dimension_cache():
	"""Reset the per-request caches so dimension config changes are picked up mid-test.

	``get_inventory_dimensions`` / ``get_document_wise_inventory_dimensions`` are ``@request_cache``d;
	clear the request cache in place (it is a ``defaultdict(dict)``, so it must not be replaced).
	"""
	frappe.clear_cache(doctype="Inventory Dimension")
	if getattr(frappe.local, "request_cache", None) is not None:
		frappe.local.request_cache.clear()


def create_inventory_dimension(**args):
	args = frappe._dict(args)

	if frappe.db.exists("Inventory Dimension", args.dimension_name):
		return frappe.get_doc("Inventory Dimension", args.dimension_name)

	doc = frappe.new_doc("Inventory Dimension")
	doc.update(args)

	if not args.do_not_save:
		doc.insert(ignore_permissions=True)

	return doc
