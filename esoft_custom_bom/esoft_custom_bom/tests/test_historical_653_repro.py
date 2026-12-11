# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from erpnext.manufacturing.doctype.work_order.work_order import (
	make_job_card,
	make_stock_entry as wo_make_stock_entry,
)
from frappe.tests import IntegrationTestCase
from frappe.utils import flt

from esoft_custom_bom.esoft_custom_bom.tests.test_operation_warehouses import (
	_create_bom,
	_ensure_test_item,
	_receive_stock,
)
from esoft_custom_bom.manufacturing.setup import NCI_COMPANY


class TestHistorical653Repro(IntegrationTestCase):
	def test_historical_wo_transfer_8_then_2(self):
		raw = _ensure_test_item("T-653-BU0", default_wh="Work In Progress - NCI").name
		fg = _ensure_test_item("T-653-AN0", default_wh="Work In Progress - NCI").name
		bom = _create_bom(fg, [{"item_code": raw}], operation="OP-006-Anodising")

		_receive_stock(raw, "Work In Progress - NCI", 10.0)

		wo = frappe.get_doc({
			"doctype": "Work Order",
			"company": NCI_COMPANY,
			"production_item": fg,
			"bom_no": bom.name,
			"qty": 10.0,
			"use_multi_level_bom": 0,
			"transfer_material_against": "Work Order",
			"source_warehouse": "Work In Progress - NCI",
			"wip_warehouse": "Work In Progress - NCI",
			"fg_warehouse": "Work In Progress - NCI",
		})
		wo.get_items_and_operations_from_bom()
		wo.insert(ignore_permissions=True)
		wo.submit()

		# Transfer 8 against Work Order
		se_tr1 = frappe.get_doc(wo_make_stock_entry(wo.name, "Material Transfer for Manufacture", qty=8.0))
		se_tr1.insert(ignore_permissions=True)
		se_tr1.submit()

		# Record 8 completed on Job Card (leaving 2 pending)
		jc_name = frappe.db.get_value("Job Card", {"work_order": wo.name}, "name")
		jc = frappe.get_doc("Job Card", jc_name)
		jc.append(
			"time_logs",
			{
				"from_time": "2025-06-01 08:00:00",
				"completed_qty": 0.0,
			},
		)
		jc.complete_job_card(qty=8.0, process_loss_qty=0.0, end_time="2025-06-01 08:20:00", auto_submit=0)
		jc.reload()
		self.assertEqual(jc.docstatus, 0)
		self.assertEqual(flt(jc.for_quantity), 10.0)
		self.assertEqual(flt(jc.total_completed_qty), 8.0)

		# Manufacture 8
		se_mfg1 = frappe.get_doc(wo_make_stock_entry(wo.name, "Manufacture", qty=8.0))
		se_mfg1.insert(ignore_permissions=True)
		se_mfg1.submit()
		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 8.0)

		# Process remaining 2: transfer 2, create 2nd Job Card for 2, complete & submit, manufacture 2
		se_tr2 = frappe.get_doc(wo_make_stock_entry(wo.name, "Material Transfer for Manufacture", qty=2.0))
		se_tr2.insert(ignore_permissions=True)
		se_tr2.submit()

		op_row = wo.operations[0]
		make_job_card(
			wo.name,
			[{"name": op_row.name, "operation": op_row.operation, "qty": 2.0, "pending_qty": 2.0}],
		)
		jc2_name = frappe.db.get_value("Job Card", {"work_order": wo.name, "docstatus": 0}, "name")
		jc2 = frappe.get_doc("Job Card", jc2_name)
		jc2.append(
			"time_logs",
			{
				"from_time": "2099-06-01 09:00:00",
				"to_time": "2099-06-01 09:10:00",
				"time_in_mins": 10,
				"completed_qty": 2.0,
			},
		)
		jc2.save(ignore_permissions=True)
		jc2.submit()

		se_mfg2 = frappe.get_doc(wo_make_stock_entry(wo.name, "Manufacture", qty=2.0))
		se_mfg2.insert(ignore_permissions=True)
		se_mfg2.submit()

		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 10.0)
		self.assertEqual(
			flt(frappe.db.get_value("Bin", {"item_code": fg, "warehouse": "Work In Progress - NCI"}, "actual_qty")),
			10.0,
		)
