# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from erpnext.manufacturing.doctype.work_order.work_order import (
	make_job_card,
	make_stock_entry as wo_make_stock_entry,
)
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, flt, nowdate, nowtime

from esoft_custom_bom.manufacturing.setup import NCI_COMPANY


def _make_item(item_code: str) -> str:
	if frappe.db.exists("Item", item_code):
		return item_code
	item_group = frappe.db.get_value("Item Group", {"is_group": 0}, "name") or "All Item Groups"
	fields = {
		"doctype": "Item",
		"item_code": item_code,
		"item_name": item_code,
		"item_group": item_group,
		"stock_uom": "Nos",
		"is_stock_item": 1,
		"item_defaults": [{"company": NCI_COMPANY, "default_warehouse": f"Stores - {frappe.get_cached_value('Company', NCI_COMPANY, 'abbr')}"}]
		if frappe.db.exists("Company", NCI_COMPANY)
		else [],
	}
	if frappe.db.exists("DocType", "GST HSN Code"):
		hsn = (
			frappe.db.get_value("GST HSN Code", {"hsn_code": ("like", "______%")}, "name")
			or frappe.db.get_value("Item", {"gst_hsn_code": ("like", "______%")}, "gst_hsn_code")
			or "48191010"
		)
		fields["gst_hsn_code"] = hsn
	doc = frappe.get_doc(fields)
	doc.insert(ignore_permissions=True)
	return doc.name


def _make_bom(
	item_code: str,
	rm_code: str,
	*,
	company: str,
	operation: str | None = None,
	workstation: str | None = None,
	source_warehouse: str | None = None,
):
	doc = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": item_code,
			"company": company,
			"quantity": 1,
			"with_operations": 1 if operation else 0,
			"items": [
				{
					"item_code": rm_code,
					"qty": 1.0,
					"rate": 10.0,
					"operation": operation,
					"source_warehouse": source_warehouse,
				}
			],
			"operations": (
				[{"operation": operation, "workstation": workstation, "time_in_mins": 1.0}]
				if operation
				else []
			),
		}
	)
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc


def _receive_stock(item_code: str, warehouse: str, qty: float, *, rate: float = 10.0, company: str):
	se = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"stock_entry_type": "Material Receipt",
			"purpose": "Material Receipt",
			"company": company,
			"posting_date": nowdate(),
			"posting_time": nowtime(),
			"items": [
				{
					"item_code": item_code,
					"t_warehouse": warehouse,
					"qty": qty,
					"basic_rate": rate,
				}
			],
		}
	)
	se.insert(ignore_permissions=True)
	se.submit()
	return se


class TestWorkOrderOverproductionRestriction(IntegrationTestCase):
	"""Verify global Work Order Manufacture quantity cap regardless of overproduction settings."""

	def setUp(self):
		super().setUp()
		self.company = (
			NCI_COMPANY
			if frappe.db.exists("Company", NCI_COMPANY)
			else frappe.db.get_value("Company", {}, "name")
		)
		self.abbr = frappe.get_cached_value("Company", self.company, "abbr")
		self.stores_wh = f"Stores - {self.abbr}"
		self.wip_wh = f"Work In Progress - {self.abbr}"
		self.fg_wh = f"Finished Goods - {self.abbr}"

		self._orig_overproduction = frappe.db.get_single_value(
			"Manufacturing Settings", "overproduction_percentage_for_work_order"
		)
		frappe.db.set_single_value("Manufacturing Settings", "overproduction_percentage_for_work_order", 5000)

		self.rm_item = _make_item("TEST-OVERPROD-RM")
		self.fg_item = _make_item("TEST-OVERPROD-FG")
		self.bom = _make_bom(
			self.fg_item,
			self.rm_item,
			company=self.company,
		)
		_receive_stock(self.rm_item, self.stores_wh, 50.0, rate=10.0, company=self.company)

	def tearDown(self):
		frappe.db.set_single_value(
			"Manufacturing Settings",
			"overproduction_percentage_for_work_order",
			self._orig_overproduction,
		)
		super().tearDown()

	def _create_wo(
		self,
		qty: float = 10.0,
		*,
		transfer_against: str = "Work Order",
		use_op_wh: int = 0,
		with_op: bool = False,
	):
		bom_name = self.bom.name
		if with_op:
			op_name = (
				"OP-006-Anodising"
				if frappe.db.exists("Operation", "OP-006-Anodising")
				else frappe.db.get_value("Operation", {}, "name")
			)
			ws_name = frappe.db.get_value("Workstation", {}, "name")
			fg_op_item = _make_item("TEST-OVERPROD-FG-OP")
			bom = _make_bom(
				fg_op_item,
				self.rm_item,
				company=self.company,
				operation=op_name,
				workstation=ws_name,
				source_warehouse=self.stores_wh,
			)
			bom_name = bom.name

		wo = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": frappe.db.get_value("BOM", bom_name, "item"),
				"bom_no": bom_name,
				"company": self.company,
				"qty": qty,
				"source_warehouse": self.stores_wh,
				"wip_warehouse": self.wip_wh,
				"fg_warehouse": self.fg_wh,
				"transfer_material_against": transfer_against,
				"custom_use_operation_warehouses": use_op_wh,
				"planned_start_date": nowdate(),
			}
		)
		wo.set_work_order_operations()
		wo.insert(ignore_permissions=True)
		if use_op_wh != wo.custom_use_operation_warehouses:
			frappe.db.set_value("Work Order", wo.name, "custom_use_operation_warehouses", use_op_wh)
			wo.reload()
		wo.submit()
		return wo

	def _transfer_for_wo(self, wo_name: str, qty: float):
		se = frappe.get_doc(wo_make_stock_entry(wo_name, "Material Transfer for Manufacture", qty=qty))
		se.insert(ignore_permissions=True)
		se.submit()
		return se

	def _make_manufacture_se(self, wo_name: str, qty: float, *, submit: bool = True, ignore_validate: bool = False):
		se = frappe.get_doc(wo_make_stock_entry(wo_name, "Manufacture", qty=qty))
		if ignore_validate:
			se.flags.ignore_validate = True
		se.insert(ignore_permissions=True)
		if submit:
			if ignore_validate:
				se.flags.ignore_validate = True
			se.submit()
		return se

	def test_01_02_03_04_05_partial_8_plus_2_and_block_excess(self):
		"""Scenarios 1-5: 8 of 10 allowed, remaining 2 allowed, another 8/10 or >10 blocked."""
		wo = self._create_wo(10.0)
		self._transfer_for_wo(wo.name, 10.0)

		# 1. First manufacture of 8
		se1 = self._make_manufacture_se(wo.name, 8.0)
		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 8.0)

		# 3. Attempt to manufacture another 8 -> blocked
		with self.assertRaises(frappe.ValidationError):
			self._make_manufacture_se(wo.name, 8.0)

		# 4. Attempt to manufacture another 10 -> blocked
		with self.assertRaises(frappe.ValidationError):
			self._make_manufacture_se(wo.name, 10.0)

		# 5. Attempt to manufacture 3 (total 11 > 10) -> blocked
		with self.assertRaises(frappe.ValidationError):
			self._make_manufacture_se(wo.name, 3.0)

		# 2. Second manufacture of remaining 2 -> allowed
		se2 = self._make_manufacture_se(wo.name, 2.0)
		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 10.0)
		self.assertEqual(wo.status, "Completed")

		# Further manufacture after 10/10 -> blocked
		with self.assertRaises(frappe.ValidationError):
			self._make_manufacture_se(wo.name, 1.0)
		self.assertEqual(se1.docstatus, 1)
		self.assertEqual(se2.docstatus, 1)

	def test_06_multiple_partial_manufactures(self):
		"""Scenario 6: Multiple partial Manufacture Stock Entries (3 + 4 + 3 = 10)."""
		wo = self._create_wo(10.0)
		self._transfer_for_wo(wo.name, 10.0)

		self._make_manufacture_se(wo.name, 3.0)
		self._make_manufacture_se(wo.name, 4.0)
		self._make_manufacture_se(wo.name, 3.0)
		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 10.0)

		with self.assertRaises(frappe.ValidationError):
			self._make_manufacture_se(wo.name, 1.0)

	def test_07_draft_update_validation(self):
		"""Scenario 7: Updating a draft Manufacture Stock Entry respects remaining cap."""
		wo = self._create_wo(10.0)
		self._transfer_for_wo(wo.name, 10.0)
		self._make_manufacture_se(wo.name, 6.0)

		draft = self._make_manufacture_se(wo.name, 2.0, submit=False)
		draft.fg_completed_qty = 5.0
		draft.get_items()
		with self.assertRaises(frappe.ValidationError):
			draft.save(ignore_permissions=True)

		draft.reload()
		draft.fg_completed_qty = 4.0
		draft.get_items()
		draft.save(ignore_permissions=True)
		draft.submit()
		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 10.0)

	def test_08_09_cancel_replace_and_amend(self):
		"""Scenarios 8 & 9: Cancelling frees qty for replacement and amendment; excess amendment blocked."""
		wo = self._create_wo(10.0)
		self._transfer_for_wo(wo.name, 10.0)

		se1 = self._make_manufacture_se(wo.name, 8.0)
		se1.cancel()
		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 0.0)

		# Amendment with 8 -> allowed
		amended = frappe.copy_doc(se1)
		amended.docstatus = 0
		amended.amended_from = se1.name
		amended.insert(ignore_permissions=True)
		amended.submit()
		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 8.0)

		# Replacement for remaining 2 -> allowed; >2 blocked
		with self.assertRaises(frappe.ValidationError):
			self._make_manufacture_se(wo.name, 3.0)
		self._make_manufacture_se(wo.name, 2.0)
		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 10.0)

	def test_10_api_ignore_validate_bypass_blocked(self):
		"""Scenario 10: API submission with ignore_validate=True is still blocked by before_submit."""
		wo = self._create_wo(10.0)
		self._transfer_for_wo(wo.name, 10.0)
		self._make_manufacture_se(wo.name, 8.0)

		with self.assertRaises(frappe.ValidationError):
			self._make_manufacture_se(wo.name, 5.0, submit=True, ignore_validate=True)

	def test_11_12_op_warehouse_enabled_and_disabled(self):
		"""Scenarios 11 & 12: Enforced whether custom_use_operation_warehouses is 1 or 0."""
		for use_op_wh, transfer_against in ((0, "Work Order"), (1, "Job Card")):
			wo = self._create_wo(10.0, transfer_against=transfer_against, use_op_wh=0, with_op=False)
			if use_op_wh:
				frappe.db.set_value("Work Order", wo.name, "custom_use_operation_warehouses", 1)
				wo.reload()
			self._transfer_for_wo(wo.name, 10.0)
			if use_op_wh:
				jc_name = frappe.db.get_value("Job Card", {"work_order": wo.name}, "name")
				if jc_name:
					emp = None
					jc = frappe.get_doc("Job Card", jc_name)
					jc.append(
						"time_logs",
						{
							"from_time": add_to_date("2026-12-15 08:00:00", hours=1, as_string=True),
							"to_time": add_to_date("2026-12-15 08:20:00", hours=1, as_string=True),
							"time_in_mins": 20,
							"completed_qty": 10.0,
							"employee": emp,
						},
					)
					jc.save(ignore_permissions=True)
					jc.submit()
			self._make_manufacture_se(wo.name, 8.0)
			with self.assertRaises(frappe.ValidationError):
				self._make_manufacture_se(wo.name, 3.0)
			self._make_manufacture_se(wo.name, 2.0)
			wo.reload()
			self.assertEqual(flt(wo.produced_qty), 10.0)

	def test_13_downstream_job_card_material_transfer_validation(self):
		"""Scenario 13: Downstream Job Card cannot complete 10 when only 8 transferred; allowed after 10."""
		wo = self._create_wo(10.0, transfer_against="Work Order", use_op_wh=0, with_op=True)
		self._transfer_for_wo(wo.name, 8.0)

		jc_name = frappe.db.get_value("Job Card", {"work_order": wo.name}, "name")
		if not jc_name:
			op = wo.operations[0]
			jc_doc = make_job_card(wo.name, [{"name": op.name, "operation": op.operation, "qty": 10.0}])
			jc_name = jc_doc.name

		emp = None
		jc = frappe.get_doc("Job Card", jc_name)
		jc.append(
			"time_logs",
			{
				"from_time": add_to_date("2097-08-15 09:00:00", hours=1, as_string=True),
				"to_time": add_to_date("2097-08-15 09:20:00", hours=1, as_string=True),
				"time_in_mins": 20,
				"completed_qty": 8.0,
				"employee": emp,
			},
		)
		jc.save(ignore_permissions=True)
		self.assertEqual(flt(jc.total_completed_qty), 8.0)

		# Completing 2 more (total 10) with only 8 transferred -> blocked
		jc.append(
			"time_logs",
			{
				"from_time": add_to_date("2097-08-15 10:00:00", hours=1, as_string=True),
				"to_time": add_to_date("2097-08-15 10:20:00", hours=1, as_string=True),
				"time_in_mins": 20,
				"completed_qty": 2.0,
				"employee": emp,
			},
		)
		with self.assertRaises(frappe.ValidationError):
			jc.save(ignore_permissions=True)

		# Transfer remaining 2 -> completing 10 now succeeds
		self._transfer_for_wo(wo.name, 2.0)
		jc.reload()
		jc.append(
			"time_logs",
			{
				"from_time": add_to_date("2097-08-15 10:00:00", hours=1, as_string=True),
				"to_time": add_to_date("2097-08-15 10:20:00", hours=1, as_string=True),
				"time_in_mins": 20,
				"completed_qty": 2.0,
				"employee": emp,
			},
		)
		jc.save(ignore_permissions=True)
		jc.submit()
		jc.reload()
		self.assertEqual(jc.docstatus, 1)
		self.assertEqual(flt(jc.total_completed_qty), 10.0)

	def test_14_concurrent_repeatable_read_submission(self):
		"""Scenario 14: Two concurrent REPEATABLE READ transactions cannot exceed WO qty."""
		import threading

		site = frappe.local.site
		wo = self._create_wo(10.0)
		self._transfer_for_wo(wo.name, 10.0)
		se_a = self._make_manufacture_se(wo.name, 6.0, submit=False)
		se_b = self._make_manufacture_se(wo.name, 6.0, submit=False)
		frappe.db.commit()

		barrier = threading.Barrier(2)
		results = []
		lock = threading.Lock()

		def worker(se_name: str):
			frappe.init(site=site)
			frappe.connect()
			try:
				# Establish a REPEATABLE READ snapshot before acquiring the Work Order lock
				frappe.db.sql("SELECT name FROM `tabWork Order` WHERE name = %s", (wo.name,))
				doc = frappe.get_doc("Stock Entry", se_name)
				barrier.wait(timeout=10)
				doc.submit()
				frappe.db.commit()
				with lock:
					results.append(("ok", se_name))
			except Exception as exc:
				frappe.db.rollback()
				with lock:
					results.append(("err", type(exc).__name__, str(exc)))
			finally:
				frappe.destroy()

		try:
			t1 = threading.Thread(target=worker, args=(se_a.name,))
			t2 = threading.Thread(target=worker, args=(se_b.name,))
			t1.start()
			t2.start()
			t1.join(timeout=30)
			t2.join(timeout=30)

			ok_count = sum(1 for r in results if r[0] == "ok")
			err_count = sum(1 for r in results if r[0] == "err")
			self.assertEqual(ok_count, 1, f"Expected exactly 1 submission to succeed, got: {results}")
			self.assertEqual(err_count, 1, f"Expected 1 submission to be blocked, got: {results}")

			frappe.db.commit()
			wo.reload()
			self.assertEqual(flt(wo.produced_qty), 6.0)
		finally:
			frappe.db.rollback()
			for se_name in frappe.get_all(
				"Stock Entry", filters={"work_order": wo.name}, pluck="name", order_by="creation desc"
			):
				d = frappe.get_doc("Stock Entry", se_name)
				if d.docstatus == 1:
					d.cancel()
				frappe.delete_doc("Stock Entry", se_name, force=1, ignore_permissions=True)
				frappe.db.commit()
			if frappe.db.exists("Work Order", wo.name):
				wo.reload()
				if wo.docstatus == 1:
					wo.cancel()
				frappe.delete_doc("Work Order", wo.name, force=1, ignore_permissions=True)
				frappe.db.commit()
