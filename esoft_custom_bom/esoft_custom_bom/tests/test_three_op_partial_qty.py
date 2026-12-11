# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from erpnext.manufacturing.doctype.work_order.work_order import (
	make_job_card,
	make_stock_entry as wo_make_stock_entry,
)
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, flt

from esoft_custom_bom.esoft_custom_bom.tests.test_operation_warehouses import (
	_create_bom,
	_ensure_test_item,
	_receive_stock,
)
from esoft_custom_bom.manufacturing.setup import (
	NCI_COMPANY,
	ensure_nci_activation_config,
	ensure_nci_operation_mappings,
	ensure_nci_warehouses,
)
from esoft_custom_bom.overrides.job_card import make_stock_entry as custom_jc_make_stock_entry


class TestThreeOpPartialQty(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		ensure_nci_warehouses()
		ensure_nci_operation_mappings()
		ensure_nci_activation_config()
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_operation_warehouses", 1)
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_manual_wo_op_warehouses", 1)

	def _get_or_make_jc(self, wo, qty: float) -> str:
		jc_name = frappe.db.get_value("Job Card", {"work_order": wo.name, "docstatus": 0}, "name")
		if jc_name:
			return jc_name
		op_row = wo.operations[0]
		return make_job_card(wo.name, [{"name": op_row.name, "operation": op_row.operation, "qty": qty}]).name

	def _complete_jc(self, jc_name: str, qty: float, seq: int):
		jc = frappe.get_doc("Job Card", jc_name)
		start_dt = add_to_date("2025-05-01 08:00:00", hours=seq, as_string=True)
		end_dt = add_to_date("2025-05-01 08:20:00", hours=seq, as_string=True)
		jc.append(
			"time_logs",
			{
				"from_time": start_dt,
				"completed_qty": 0.0,
			},
		)
		jc.complete_job_card(
			qty=qty,
			process_loss_qty=0.0,
			end_time=end_dt,
			auto_submit=1 if flt(jc.total_completed_qty) + flt(qty) >= flt(jc.for_quantity) else 0,
		)
		jc.reload()
		return jc

	def test_three_op_partial_qty_100_units(self):
		"""
		Work Order: 100 units across 3 operations:
		Op 1 (Pressing): 40 + 30 + 30
		Op 2 (Anodising): 40 + 30 + 30 (proceeds immediately when Op 1 partial qty is available)
		Op 3 (Glossing): 40 + 60
		"""
		raw = _ensure_test_item("T-3OP-RAW", default_wh="Stores - NCI").name
		op1_item = _ensure_test_item("T-3OP-PR0", default_wh="W - Pressing - NCI").name
		op2_item = _ensure_test_item("T-3OP-AN0", default_wh="W - Anodising - NCI").name
		op3_item = _ensure_test_item("T-3OP-GL0", default_wh="W - Glossing - NCI").name

		b1 = _create_bom(op1_item, [{"item_code": raw}], operation="OP-001-Pressing")
		b2 = _create_bom(op2_item, [{"item_code": op1_item, "bom_no": b1.name}], operation="OP-006-Anodising")
		b3 = _create_bom(op3_item, [{"item_code": op2_item, "bom_no": b2.name}], operation="OP-008-Glossing")

		_receive_stock(raw, "Stores - NCI", 100.0)

		pp = frappe.get_doc({
			"doctype": "Production Plan",
			"company": NCI_COMPANY,
			"posting_date": frappe.utils.nowdate(),
			"get_items_from": "Material Request",
			"po_items": [
				{
					"item_code": op3_item,
					"bom_no": b3.name,
					"planned_qty": 100.0,
					"warehouse": "W - Glossing - NCI",
					"planned_start_date": "2099-05-01 08:00:00",
				}
			],
		})
		pp.get_sub_assembly_items()
		pp.insert(ignore_permissions=True)
		pp.submit()
		pp.make_work_order()

		wo_names = frappe.get_all("Work Order", filters={"production_plan": pp.name}, pluck="name")
		wos = {frappe.db.get_value("Work Order", n, "production_item"): frappe.get_doc("Work Order", n) for n in wo_names}
		wo1 = wos[op1_item]
		wo2 = wos[op2_item]
		wo3 = wos[op3_item]
		for wo in (wo1, wo2, wo3):
			wo.transfer_material_against = "Job Card"
			wo.save(ignore_permissions=True)
			wo.submit()

		# --- Batch 1: Op 1 completes 40 ---
		jc1_1 = self._get_or_make_jc(wo1, 100.0)
		se1_1 = custom_jc_make_stock_entry(jc1_1, qty=40.0)
		se1_1.insert(ignore_permissions=True)
		se1_1.submit()
		self._complete_jc(jc1_1, 40.0, seq=1)

		se_mfg1_1 = frappe.get_doc(wo_make_stock_entry(wo1.name, "Manufacture", qty=40.0))
		se_mfg1_1.insert(ignore_permissions=True)
		se_mfg1_1.submit()
		wo1.reload()
		self.assertEqual(flt(wo1.produced_qty), 40.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": raw, "warehouse": "Stores - NCI"}, "actual_qty")), 60.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": op1_item, "warehouse": "W - Pressing - NCI"}, "actual_qty")), 40.0)

		# --- Op 2 immediately processes 40 (without waiting for remaining 60 of Op 1) ---
		jc2_1 = self._get_or_make_jc(wo2, 100.0)
		se2_1 = custom_jc_make_stock_entry(jc2_1, qty=40.0)
		se2_1.insert(ignore_permissions=True)
		se2_1.submit()
		self._complete_jc(jc2_1, 40.0, seq=2)

		se_mfg2_1 = frappe.get_doc(wo_make_stock_entry(wo2.name, "Manufacture", qty=40.0))
		se_mfg2_1.insert(ignore_permissions=True)
		se_mfg2_1.submit()
		wo2.reload()
		self.assertEqual(flt(wo2.produced_qty), 40.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": op1_item, "warehouse": "W - Pressing - NCI"}, "actual_qty")), 0.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": op2_item, "warehouse": "W - Anodising - NCI"}, "actual_qty")), 40.0)

		# --- Op 3 immediately processes 40 ---
		jc3_1 = self._get_or_make_jc(wo3, 100.0)
		se3_1 = custom_jc_make_stock_entry(jc3_1, qty=40.0)
		se3_1.insert(ignore_permissions=True)
		se3_1.submit()
		self._complete_jc(jc3_1, 40.0, seq=3)

		se_mfg3_1 = frappe.get_doc(wo_make_stock_entry(wo3.name, "Manufacture", qty=40.0))
		se_mfg3_1.insert(ignore_permissions=True)
		se_mfg3_1.submit()
		wo3.reload()
		self.assertEqual(flt(wo3.produced_qty), 40.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": op2_item, "warehouse": "W - Anodising - NCI"}, "actual_qty")), 0.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": op3_item, "warehouse": "W - Glossing - NCI"}, "actual_qty")), 40.0)

		# --- Batch 2 & 3: Op 1 completes 30 + 30 on same Job Card ---
		for idx, batch_qty in enumerate((30.0, 30.0), start=4):
			se1_n = custom_jc_make_stock_entry(jc1_1, qty=batch_qty)
			se1_n.insert(ignore_permissions=True)
			se1_n.submit()
			self._complete_jc(jc1_1, batch_qty, seq=idx)
			se_mfg1_n = frappe.get_doc(wo_make_stock_entry(wo1.name, "Manufacture", qty=batch_qty))
			se_mfg1_n.insert(ignore_permissions=True)
			se_mfg1_n.submit()

		wo1.reload()
		self.assertEqual(flt(wo1.produced_qty), 100.0)

		# --- Op 2 completes 30 + 30 on same Job Card ---
		for idx, batch_qty in enumerate((30.0, 30.0), start=6):
			se2_n = custom_jc_make_stock_entry(jc2_1, qty=batch_qty)
			se2_n.insert(ignore_permissions=True)
			se2_n.submit()
			self._complete_jc(jc2_1, batch_qty, seq=idx)
			se_mfg2_n = frappe.get_doc(wo_make_stock_entry(wo2.name, "Manufacture", qty=batch_qty))
			se_mfg2_n.insert(ignore_permissions=True)
			se_mfg2_n.submit()

		wo2.reload()
		self.assertEqual(flt(wo2.produced_qty), 100.0)

		# --- Op 3 completes remaining 60 on same Job Card ---
		se3_2 = custom_jc_make_stock_entry(jc3_1, qty=60.0)
		se3_2.insert(ignore_permissions=True)
		se3_2.submit()
		self._complete_jc(jc3_1, 60.0, seq=8)

		se_mfg3_2 = frappe.get_doc(wo_make_stock_entry(wo3.name, "Manufacture", qty=60.0))
		se_mfg3_2.insert(ignore_permissions=True)
		se_mfg3_2.submit()

		wo3.reload()
		self.assertEqual(flt(wo3.produced_qty), 100.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": op3_item, "warehouse": "W - Glossing - NCI"}, "actual_qty")), 100.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": raw, "warehouse": "Stores - NCI"}, "actual_qty")), 0.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": op1_item, "warehouse": "W - Pressing - NCI"}, "actual_qty")), 0.0)
		self.assertEqual(flt(frappe.db.get_value("Bin", {"item_code": op2_item, "warehouse": "W - Anodising - NCI"}, "actual_qty")), 0.0)

		# Verify Stock Ledger Entries reconcile net movements
		sle_raw = frappe.db.sql(
			"SELECT SUM(actual_qty) FROM `tabStock Ledger Entry` WHERE item_code=%s AND warehouse=%s AND is_cancelled=0",
			(raw, "Stores - NCI"),
		)[0][0]
		self.assertEqual(flt(sle_raw), 0.0)
		sle_fg = frappe.db.sql(
			"SELECT SUM(actual_qty) FROM `tabStock Ledger Entry` WHERE item_code=%s AND warehouse=%s AND is_cancelled=0",
			(op3_item, "W - Glossing - NCI"),
		)[0][0]
		self.assertEqual(flt(sle_fg), 100.0)
