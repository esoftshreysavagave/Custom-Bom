# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from erpnext.manufacturing.doctype.work_order import work_order as wo_module
from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry
from frappe.model.mapper import get_mapped_doc
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, nowdate, nowtime

from esoft_custom_bom.manufacturing.operation_warehouses import (
	AmbiguousZeroOpSubAssemblyError,
	ConsecutiveOperationWarehouseError,
	CyclicBOMError,
	InvalidOperationWarehouseError,
	MissingOperationWarehouseError,
	OperationWarehouseError,
	UnknownProductFamilyError,
	resolve_bom_node,
	resolve_work_order_warehouses,
)
from esoft_custom_bom.manufacturing.setup import (
	APPROVED_NCI_OPERATION_FAMILY_WAREHOUSES,
	APPROVED_NCI_OPERATION_WAREHOUSES,
	NCI_COMPANY,
	NCI_PARENT_WAREHOUSE,
)
from esoft_custom_bom.overrides.work_order import should_default_single_level_bom

NCIL_COMPANY = "Nidhi Cookware Industries LLP"


def _ensure_test_item(item_code: str, item_group: str = "Products", default_wh: str | None = None):
	if not frappe.db.exists("Item Group", item_group):
		item_group = frappe.db.get_value("Item Group", {"is_group": 0}, "name") or "All Item Groups"

	if frappe.db.exists("Item", item_code):
		return frappe.get_doc("Item", item_code)

	hsn_code = (
		frappe.db.get_value("GST HSN Code", {"hsn_code": ("like", "______%")}, "name")
		or frappe.db.get_value("Item", {"gst_hsn_code": ("like", "______%")}, "gst_hsn_code")
		or "29153300"
	)

	doc = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": item_code,
			"item_name": item_code,
			"item_group": item_group,
			"stock_uom": "Nos",
			"is_stock_item": 1,
			"include_item_in_manufacturing": 1,
			"gst_hsn_code": hsn_code,
		}
	)
	if default_wh:
		doc.append("item_defaults", {"company": NCI_COMPANY, "default_warehouse": default_wh})
	doc.insert(ignore_permissions=True)
	return doc


def _create_bom(
	item_code: str,
	items: list[dict],
	*,
	company: str = NCI_COMPANY,
	operation: str | None = None,
	workstation: str | None = None,
	submit: bool = True,
):
	doc = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": item_code,
			"company": company,
			"quantity": 1,
			"with_operations": 1 if operation else 0,
			"is_active": 1,
			"is_default": 1,
			"rm_cost_as_per": "Valuation Rate",
		}
	)
	if operation:
		ws = workstation or frappe.db.get_value("Operation", operation, "workstation") or "WS-001-Pressing Station"
		doc.append(
			"operations",
			{
				"operation": operation,
				"workstation": ws,
				"time_in_mins": 10,
				"hour_rate": 0,
			},
		)
	for row in items:
		doc.append(
			"items",
			{
				"item_code": row["item_code"],
				"qty": row.get("qty", 1),
				"bom_no": row.get("bom_no") or "",
				"source_warehouse": row.get("source_warehouse") or "",
				"include_item_in_manufacturing": 1,
			},
		)
	doc.insert(ignore_permissions=True)
	if submit:
		doc.submit()
	return doc


def _receive_stock(item_code: str, warehouse: str, qty: float, rate: float = 100.0, company: str = NCI_COMPANY):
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
					"allow_zero_valuation_rate": 1 if rate == 0 else 0,
				}
			],
		}
	)
	se.insert(ignore_permissions=True)
	se.submit()
	return se


def _make_material_request_from_wo(work_order_name: str):
	if hasattr(wo_module, "make_material_request"):
		return wo_module.make_material_request(work_order_name)

	# Replicate exact ERPNext v16.32.3 work_order.make_material_request mapping when testing on local v16.19.1
	def _set_mr_item(source, target, source_parent):
		target.warehouse = source_parent.wip_warehouse
		target.qty = flt(source.required_qty) - flt(source.transferred_qty)
		target.schedule_date = nowdate()

	doc = get_mapped_doc(
		"Work Order",
		work_order_name,
		{
			"Work Order": {"doctype": "Material Request", "validation": {"docstatus": ["=", 1]}, "field_map": {"name": "work_order"}},
			"Work Order Item": {
				"doctype": "Material Request Item",
				"field_map": [("stock_uom", "uom"), ("source_warehouse", "from_warehouse")],
				"postprocess": _set_mr_item,
				"condition": lambda d: abs(d.transferred_qty) < abs(d.required_qty),
			},
		},
	)
	doc.material_request_type = "Material Transfer"
	return doc


_JC_TIME_SEQ = 0


def _complete_job_cards(work_order_name: str, qty: float):
	global _JC_TIME_SEQ
	from frappe.utils import add_to_date

	emp = frappe.db.get_value("Employee", {"status": "Active"}, "name")
	jc_names = frappe.get_all("Job Card", filters={"work_order": work_order_name, "docstatus": 0}, pluck="name")
	for jc_name in jc_names:
		_JC_TIME_SEQ += 1
		start_dt = add_to_date("2026-12-10 08:00:00", hours=_JC_TIME_SEQ, as_string=True)
		end_dt = add_to_date("2026-12-10 08:15:00", hours=_JC_TIME_SEQ, as_string=True)
		jc = frappe.get_doc("Job Card", jc_name)
		if flt(qty) < flt(jc.for_quantity):
			jc.append(
				"time_logs",
				{
					"from_time": start_dt,
					"completed_qty": 0.0,
					"employee": emp,
				},
			)
			jc.complete_job_card(qty=qty, process_loss_qty=0.0, end_time=end_dt, auto_submit=0)
		else:
			jc.append(
				"time_logs",
				{
					"from_time": start_dt,
					"to_time": end_dt,
					"time_in_mins": 15,
					"completed_qty": qty,
					"employee": emp,
				},
			)
			jc.save(ignore_permissions=True)
			jc.submit()
	return jc_names


class TestOperationWarehouses(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		from esoft_custom_bom.manufacturing.setup import (
			ensure_nci_activation_config,
			ensure_nci_operation_mappings,
			ensure_nci_warehouses,
		)

		ensure_nci_warehouses()
		ensure_nci_operation_mappings()
		ensure_nci_activation_config()
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_operation_warehouses", 1)
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_manual_wo_op_warehouses", 1)

	def _build_chain(self, prefix: str = "T-OPWH-C1"):
		raw_sheet = _ensure_test_item(f"{prefix}-RAW-AL", default_wh="Stores - NCI").name
		raw_stic = _ensure_test_item(f"{prefix}-CON-STIC", default_wh="Stores - NCI").name
		raw_pkg = _ensure_test_item(f"{prefix}-PMT-BOX", default_wh="Stores - NCI").name

		it_pr = _ensure_test_item(f"{prefix}-PR0", default_wh="Work In Progress - NCI").name
		it_ch = _ensure_test_item(f"{prefix}-CH0", item_group="SFA-CH", default_wh="Work In Progress - NCI").name
		it_bu = _ensure_test_item(f"{prefix}-BU0", default_wh="Work In Progress - NCI").name
		it_an = _ensure_test_item(f"{prefix}-AN0", default_wh="Work In Progress - NCI").name
		it_gl = _ensure_test_item(f"{prefix}-GL0", default_wh="Work In Progress - NCI").name
		it_sfg = _ensure_test_item(f"{prefix}-SFG", default_wh="Work In Progress - NCI").name
		it_fgd = _ensure_test_item(f"{prefix}-FGD", default_wh="Finished Goods - NCI").name

		b_pr = _create_bom(it_pr, [{"item_code": raw_sheet}], operation="OP-001-Pressing")
		b_ch = _create_bom(it_ch, [{"item_code": it_pr, "bom_no": b_pr.name}], operation="OP-004-Charak")
		b_bu = _create_bom(it_bu, [{"item_code": it_ch, "bom_no": b_ch.name}], operation="OP-005-Buffing")
		b_an = _create_bom(
			it_an,
			[
				{"item_code": it_bu, "bom_no": b_bu.name},
				{"item_code": raw_stic},
			],
			operation="OP-006-Anodising",
		)
		b_gl = _create_bom(it_gl, [{"item_code": it_an, "bom_no": b_an.name}], operation="OP-008-Glossing")
		b_sfg = _create_bom(it_sfg, [{"item_code": it_gl, "bom_no": b_gl.name}], operation=None)
		b_fgd = _create_bom(
			it_fgd,
			[
				{"item_code": it_sfg, "bom_no": b_sfg.name},
				{"item_code": raw_pkg},
			],
			operation=None,
		)

		return frappe._dict(
			parts=frappe._dict(
				raw_sheet=raw_sheet,
				raw_stic=raw_stic,
				raw_pkg=raw_pkg,
				pr=it_pr,
				ch=it_ch,
				bu=it_bu,
				an=it_an,
				gl=it_gl,
				sfg=it_sfg,
				fgd=it_fgd,
			),
			boms=frappe._dict(pr=b_pr, ch=b_ch, bu=b_bu, an=b_an, gl=b_gl, sfg=b_sfg, fgd=b_fgd),
		)

	def test_01_approved_master_data_and_property_setter_intact(self):
		for op_name, wh_label, wh_name in APPROVED_NCI_OPERATION_WAREHOUSES:
			wh = frappe.db.get_value(
				"Warehouse",
				wh_name,
				["name", "warehouse_name", "company", "parent_warehouse", "is_group", "disabled"],
				as_dict=True,
			)
			self.assertIsNotNone(wh, f"Missing approved warehouse {wh_name}")
			self.assertEqual(wh.warehouse_name, wh_label)
			self.assertEqual(wh.company, NCI_COMPANY)
			self.assertEqual(wh.parent_warehouse, NCI_PARENT_WAREHOUSE)
			self.assertEqual(wh.is_group, 0)
			self.assertEqual(wh.disabled, 0)

			mapped = frappe.db.get_value("Operation", op_name, "custom_operation_warehouse")
			self.assertEqual(mapped, wh_name)
			self.assertFalse(
				frappe.get_all(
					"Operation Family Warehouse",
					filters={"parent": op_name, "parenttype": "Operation"},
				)
			)

		# Verify OP-004-Charak HA/NS Product-Family Warehouses mapping
		self.assertFalse(frappe.db.get_value("Operation", "OP-004-Charak", "custom_operation_warehouse"))
		charak_rows = frappe.get_all(
			"Operation Family Warehouse",
			filters={"parent": "OP-004-Charak", "parenttype": "Operation"},
			fields=["product_family", "warehouse"],
		)
		self.assertEqual(
			{r.product_family: r.warehouse for r in charak_rows},
			{"HA": "W - Charak HA - NCI", "NS": "W - Charak NS - NCI"},
		)
		for _, wh_label, wh_name in APPROVED_NCI_OPERATION_FAMILY_WAREHOUSES["OP-004-Charak"]:
			wh = frappe.db.get_value(
				"Warehouse",
				wh_name,
				["name", "warehouse_name", "company", "parent_warehouse", "is_group", "disabled"],
				as_dict=True,
			)
			self.assertIsNotNone(wh, f"Missing approved Charak warehouse {wh_name}")
			self.assertEqual(wh.warehouse_name, wh_label)
			self.assertEqual(wh.company, NCI_COMPANY)
			self.assertEqual(wh.parent_warehouse, NCI_PARENT_WAREHOUSE)
			self.assertEqual(wh.is_group, 0)
			self.assertEqual(wh.disabled, 0)

		for unused_op in ("OP-010-Packing", "Rebuffing"):
			if frappe.db.exists("Operation", unused_op):
				self.assertFalse(frappe.db.get_value("Operation", unused_op, "custom_operation_warehouse"))

		self.assertFalse(frappe.db.exists("DocType", "Operation Warehouse Mapping"))
		self.assertFalse(frappe.db.exists("Custom Field", "Operation-custom_operation_warehouses"))
		self.assertFalse(frappe.db.exists("Custom Field", "Item-custom_product_family"))
		self.assertTrue(frappe.db.exists("Custom Field", "Production Plan-custom_use_operation_warehouses"))

		# Verify pre-cutover historical baseline WOs & PPs retain legacy flag 0
		self.assertEqual(frappe.db.count("Work Order", {"name": ("<=", "MFG-WO-2026-00656")}), 165)
		self.assertEqual(
			frappe.db.count(
				"Work Order", {"name": ("<=", "MFG-WO-2026-00656"), "custom_use_operation_warehouses": 1}
			),
			0,
		)
		self.assertEqual(frappe.db.count("Production Plan", {"name": ("<=", "MFG-PP-2026-00046")}), 29)
		self.assertEqual(
			frappe.db.count(
				"Production Plan", {"name": ("<=", "MFG-PP-2026-00046"), "custom_use_operation_warehouses": 1}
			),
			0,
		)

		# Verify global Job Card Property Setter remained unmodified
		jc_ps = frappe.db.get_value(
			"Property Setter",
			{"doc_type": "Job Card", "field_name": "wip_warehouse", "property": "default"},
			"value",
		)
		self.assertEqual(jc_ps, "Work In Progress - NCI\n")

	def test_02_audit_all_1632_live_nci_boms(self):
		boms = frappe.db.sql(
			"""
			SELECT b.name, b.item, b.with_operations, it.item_group
			FROM `tabBOM` b
			JOIN `tabItem` it ON it.name = b.item
			WHERE b.company = %s AND b.docstatus = 1 AND b.is_active = 1
			  AND b.name NOT LIKE 'BOM-TEST-%%'
			ORDER BY b.name
			""",
			(NCI_COMPANY,),
			as_dict=True,
		)
		self.assertGreaterEqual(len(boms), 1600)

		used_child_boms = set(
			frappe.db.sql_list(
				"""
				SELECT DISTINCT bi.bom_no
				FROM `tabBOM Item` bi
				JOIN `tabBOM` p ON p.name = bi.parent
				WHERE p.company = %s AND p.docstatus = 1 AND p.is_active = 1
				  AND IFNULL(bi.bom_no, '') != ''
				""",
				(NCI_COMPANY,),
			)
		)

		pass_count = 0
		review_count = 0
		consecutive_errors = []
		family_errors = []
		other_errors = []

		for b in boms:
			try:
				wo_stub = frappe._dict(
					{"company": NCI_COMPANY, "bom_no": b.name, "production_item": b.item, "use_multi_level_bom": 0}
				)
				resolve_work_order_warehouses(wo_stub)
				if not b.with_operations and b.item_group == "SFA-FG" and b.name not in used_child_boms:
					review_count += 1
				else:
					pass_count += 1
			except ConsecutiveOperationWarehouseError as exc:
				consecutive_errors.append((b.name, str(exc)))
			except UnknownProductFamilyError as exc:
				family_errors.append((b.name, str(exc)))
			except Exception as exc:
				other_errors.append((b.name, type(exc).__name__, str(exc)))

		print(
			f"\nLIVE_BOM_AUDIT total={len(boms)} pass={pass_count} review={review_count} "
			f"blocked_consecutive={len(consecutive_errors)} blocked_family={len(family_errors)}"
		)
		self.assertEqual(other_errors, [], f"Unexpected BOM resolution failures: {other_errors}")
		# Consecutive OP-007-Painting (e.g. RMT-ALCS-0008-NS1 & RMT-ALCS-0001-HT10) and FGD-DAMT-0005 must PASS
		self.assertEqual({e[0] for e in consecutive_errors} & {
			"BOM-RMT-ALCS-0008-NS1-001",
			"BOM-RMT-ALCS-0001-HT10-001",
			"BOM-FGD-DAMT-0005-001",
		}, set())
		# Malformed EM0-001 chain (7 BOMs) blocked cleanly by UnknownProductFamilyError
		self.assertIn("BOM-RMT-ALNS-0025-IC0-TO0-EM0-001", {e[0] for e in family_errors})
		self.assertEqual(len(family_errors), 7)
		# Remaining non-Painting self-loops (OP-003, OP-009 -> 7 BOMs) remain blocked
		self.assertEqual(len(consecutive_errors), 7)

	def test_03_t1_t3_t5_t11_full_pp_chain_stock_job_cards_mr_and_valuation(self):
		chain = self._build_chain("T-OPWH-F1")
		qty = 5.0
		_receive_stock(chain.parts.raw_sheet, "Stores - NCI", 10.0, rate=100.0)
		_receive_stock(chain.parts.raw_stic, "Stores - NCI", 10.0, rate=10.0)
		_receive_stock(chain.parts.raw_pkg, "Stores - NCI", 10.0, rate=20.0)

		pp = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"for_warehouse": "Stores - NCI",
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		pp.append(
			"po_items",
			{
				"item_code": chain.parts.fgd,
				"bom_no": chain.boms.fgd.name,
				"planned_qty": qty,
				"warehouse": "Finished Goods - NCI",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp.get_sub_assembly_items()

		sa_by_item = {row.production_item: row for row in pp.sub_assembly_items}
		self.assertEqual(sa_by_item[chain.parts.pr].fg_warehouse, "W - Pressing - NCI")
		self.assertEqual(sa_by_item[chain.parts.ch].fg_warehouse, "W - Charak HA - NCI")
		self.assertEqual(sa_by_item[chain.parts.bu].fg_warehouse, "W - Buffing - NCI")
		self.assertEqual(sa_by_item[chain.parts.an].fg_warehouse, "W - Anodising - NCI")
		self.assertEqual(sa_by_item[chain.parts.gl].fg_warehouse, "W - Glossing - NCI")
		self.assertEqual(sa_by_item[chain.parts.sfg].fg_warehouse, "W - Glossing - NCI")

		pp.insert(ignore_permissions=True)
		pp.submit()
		pp.make_work_order()

		wos = {
			wo.production_item: frappe.get_doc("Work Order", wo.name)
			for wo in frappe.get_all(
				"Work Order",
				filters={"production_plan": pp.name},
				fields=["name", "production_item"],
			)
		}

		# T1 assertions across all stages
		wo_pr = wos[chain.parts.pr]
		self.assertEqual(wo_pr.custom_use_operation_warehouses, 1)
		self.assertEqual(wo_pr.source_warehouse, "Stores - NCI")
		self.assertEqual(wo_pr.wip_warehouse, "W - Pressing - NCI")
		self.assertEqual(wo_pr.fg_warehouse, "W - Pressing - NCI")
		self.assertEqual(wo_pr.required_items[0].source_warehouse, "Stores - NCI")

		wo_ch = wos[chain.parts.ch]
		self.assertEqual(wo_ch.source_warehouse, "W - Pressing - NCI")
		self.assertEqual(wo_ch.wip_warehouse, "W - Charak HA - NCI")
		self.assertEqual(wo_ch.fg_warehouse, "W - Charak HA - NCI")

		wo_bu = wos[chain.parts.bu]
		self.assertEqual(wo_bu.source_warehouse, "W - Charak HA - NCI")
		self.assertEqual(wo_bu.wip_warehouse, "W - Buffing - NCI")
		self.assertEqual(wo_bu.fg_warehouse, "W - Buffing - NCI")

		wo_an = wos[chain.parts.an]
		self.assertFalse(wo_an.source_warehouse)
		self.assertEqual(wo_an.wip_warehouse, "W - Anodising - NCI")
		self.assertEqual(wo_an.fg_warehouse, "W - Anodising - NCI")
		an_req = {r.item_code: r.source_warehouse for r in wo_an.required_items}
		self.assertEqual(an_req, {chain.parts.bu: "W - Buffing - NCI", chain.parts.raw_stic: "Stores - NCI"})

		wo_gl = wos[chain.parts.gl]
		self.assertEqual(wo_gl.source_warehouse, "W - Anodising - NCI")
		self.assertEqual(wo_gl.wip_warehouse, "W - Glossing - NCI")
		self.assertEqual(wo_gl.fg_warehouse, "W - Glossing - NCI")

		wo_sfg = wos[chain.parts.sfg]
		self.assertEqual(wo_sfg.skip_transfer, 1)
		self.assertEqual(wo_sfg.from_wip_warehouse, 0)
		self.assertFalse(wo_sfg.wip_warehouse)
		self.assertEqual(wo_sfg.source_warehouse, "W - Glossing - NCI")
		self.assertEqual(wo_sfg.fg_warehouse, "W - Glossing - NCI")
		self.assertEqual(wo_sfg.required_items[0].source_warehouse, "W - Glossing - NCI")

		wo_fgd = wos[chain.parts.fgd]
		self.assertEqual(wo_fgd.skip_transfer, 0)
		self.assertFalse(wo_fgd.source_warehouse)
		self.assertEqual(wo_fgd.wip_warehouse, "Work In Progress - NCI")
		self.assertEqual(wo_fgd.fg_warehouse, "Finished Goods - NCI")
		fgd_req = {r.item_code: r.source_warehouse for r in wo_fgd.required_items}
		self.assertEqual(fgd_req, {chain.parts.sfg: "W - Glossing - NCI", chain.parts.raw_pkg: "Stores - NCI"})

		# Execute T11 + T5 + T3 through every stage
		for wo_stage, expected_wip in [
			(wo_pr, "W - Pressing - NCI"),
			(wo_ch, "W - Charak HA - NCI"),
			(wo_bu, "W - Buffing - NCI"),
			(wo_an, "W - Anodising - NCI"),
			(wo_gl, "W - Glossing - NCI"),
		]:
			wo_stage.submit()
			# Verify T11 Job Card receives clean operation WIP warehouse
			jcs = frappe.get_all("Job Card", filters={"work_order": wo_stage.name}, fields=["name", "wip_warehouse"])
			self.assertEqual(len(jcs), 1)
			self.assertEqual(jcs[0].wip_warehouse, expected_wip)

			# Verify T5 Material Request on mixed OP-006 Anodising has distinct from_warehouses & valid target
			if wo_stage == wo_an:
				mr = _make_material_request_from_wo(wo_stage.name)
				mr_sources = {r.item_code: (r.from_warehouse, r.warehouse) for r in mr.items}
				self.assertEqual(
					mr_sources,
					{
						chain.parts.bu: ("W - Buffing - NCI", "W - Anodising - NCI"),
						chain.parts.raw_stic: ("Stores - NCI", "W - Anodising - NCI"),
					},
				)
				mr.insert(ignore_permissions=True)

			se_tr = frappe.get_doc(make_stock_entry(wo_stage.name, "Material Transfer for Manufacture", qty))
			if wo_stage == wo_an:
				se_sources = {r.item_code: (r.s_warehouse, r.t_warehouse) for r in se_tr.items}
				self.assertEqual(
					se_sources,
					{
						chain.parts.bu: ("W - Buffing - NCI", "W - Anodising - NCI"),
						chain.parts.raw_stic: ("Stores - NCI", "W - Anodising - NCI"),
					},
				)
				se_tr.insert(ignore_permissions=True)
				self.assertFalse(se_tr.from_warehouse)
			else:
				se_tr.insert(ignore_permissions=True)
			se_tr.submit()

			_complete_job_cards(wo_stage.name, qty)
			se_mfg = frappe.get_doc(make_stock_entry(wo_stage.name, "Manufacture", qty))
			se_mfg.insert(ignore_permissions=True)
			se_mfg.submit()

		# Execute T3 Zero-Operation SFG Manufacture directly in W - Glossing - NCI (no transfer)
		wo_sfg.submit()
		self.assertIn(wo_sfg.status, ("Not Started", "In Process"))
		self.assertEqual(
			frappe.db.count("Job Card", {"work_order": wo_sfg.name, "docstatus": ("<", 2)}), 0
		)
		se_sfg_mfg = frappe.get_doc(make_stock_entry(wo_sfg.name, "Manufacture", qty))
		self.assertEqual(se_sfg_mfg.from_warehouse, "W - Glossing - NCI")
		self.assertEqual(se_sfg_mfg.to_warehouse, "W - Glossing - NCI")
		rm_rows = [r for r in se_sfg_mfg.items if not r.is_finished_item]
		fg_rows = [r for r in se_sfg_mfg.items if r.is_finished_item]
		self.assertEqual(len(rm_rows), 1)
		self.assertEqual(rm_rows[0].s_warehouse, "W - Glossing - NCI")
		self.assertFalse(rm_rows[0].t_warehouse)
		self.assertEqual(len(fg_rows), 1)
		self.assertFalse(fg_rows[0].s_warehouse)
		self.assertEqual(fg_rows[0].t_warehouse, "W - Glossing - NCI")
		se_sfg_mfg.insert(ignore_permissions=True)
		se_sfg_mfg.submit()

		wo_sfg.reload()
		self.assertEqual(wo_sfg.status, "Completed")
		self.assertEqual(flt(wo_sfg.produced_qty), qty)
		self.assertEqual(
			flt(frappe.db.get_value("Bin", {"item_code": chain.parts.gl, "warehouse": "W - Glossing - NCI"}, "actual_qty")),
			0.0,
		)
		self.assertEqual(
			flt(frappe.db.get_value("Bin", {"item_code": chain.parts.sfg, "warehouse": "W - Glossing - NCI"}, "actual_qty")),
			qty,
		)
		self.assertEqual(flt(fg_rows[0].valuation_rate, 2), 110.0)

		# Execute T5 Final FGD Assembly (W - Glossing - NCI + Stores - NCI -> Work In Progress - NCI -> Finished Goods - NCI)
		wo_fgd.submit()
		mr_fgd = _make_material_request_from_wo(wo_fgd.name)
		self.assertEqual(
			{r.item_code: (r.from_warehouse, r.warehouse) for r in mr_fgd.items},
			{
				chain.parts.sfg: ("W - Glossing - NCI", "Work In Progress - NCI"),
				chain.parts.raw_pkg: ("Stores - NCI", "Work In Progress - NCI"),
			},
		)
		mr_fgd.insert(ignore_permissions=True)

		se_fgd_tr = frappe.get_doc(make_stock_entry(wo_fgd.name, "Material Transfer for Manufacture", qty))
		self.assertEqual(
			{r.item_code: (r.s_warehouse, r.t_warehouse) for r in se_fgd_tr.items},
			{
				chain.parts.sfg: ("W - Glossing - NCI", "Work In Progress - NCI"),
				chain.parts.raw_pkg: ("Stores - NCI", "Work In Progress - NCI"),
			},
		)
		se_fgd_tr.insert(ignore_permissions=True)
		self.assertFalse(se_fgd_tr.from_warehouse)
		se_fgd_tr.submit()

		se_fgd_mfg = frappe.get_doc(make_stock_entry(wo_fgd.name, "Manufacture", qty))
		se_fgd_mfg.insert(ignore_permissions=True)
		se_fgd_mfg.submit()

		wo_fgd.reload()
		self.assertEqual(wo_fgd.status, "Completed")
		fgd_row = next(r for r in se_fgd_mfg.items if r.is_finished_item)
		self.assertEqual(flt(fgd_row.valuation_rate, 2), 130.0)
		self.assertEqual(
			flt(frappe.db.get_value("Bin", {"item_code": chain.parts.fgd, "warehouse": "Finished Goods - NCI"}, "actual_qty")),
			qty,
		)

	def test_04_t2_sfg_dynamically_uses_buffing_painting_grooving(self):
		raw = _ensure_test_item("T-OPWH-T2-RAW", default_wh="Stores - NCI").name
		for suffix, op, expected_wh in [
			("BU", "OP-005-Buffing", "W - Buffing - NCI"),
			("PT", "OP-007-Painting", "W - Painting - NCI"),
			("GR", "OP-009-Grooving", "W - Grooving - NCI"),
		]:
			op_item = _ensure_test_item(f"T-OPWH-T2-{suffix}", default_wh="Work In Progress - NCI").name
			sfg_item = _ensure_test_item(f"T-OPWH-T2-{suffix}-SFG", default_wh="Work In Progress - NCI").name
			b_op = _create_bom(op_item, [{"item_code": raw}], operation=op)
			b_sfg = _create_bom(sfg_item, [{"item_code": op_item, "bom_no": b_op.name}], operation=None)

			wo = frappe.get_doc(
				{
					"doctype": "Work Order",
					"production_item": sfg_item,
					"bom_no": b_sfg.name,
					"company": NCI_COMPANY,
					"qty": 2,
					"use_multi_level_bom": 0,
				}
			)
			wo.insert(ignore_permissions=True)
			self.assertEqual(wo.custom_use_operation_warehouses, 1)
			self.assertEqual(wo.skip_transfer, 1)
			self.assertFalse(wo.wip_warehouse)
			self.assertEqual(wo.source_warehouse, expected_wh)
			self.assertEqual(wo.fg_warehouse, expected_wh)
			self.assertEqual(wo.required_items[0].source_warehouse, expected_wh)

	def test_05_t4_draft_bom_and_qty_change_preserves_mixed_sources(self):
		chain = self._build_chain("T-OPWH-T4")
		wo = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.fgd,
				"bom_no": chain.boms.fgd.name,
				"company": NCI_COMPANY,
				"qty": 3,
				"use_multi_level_bom": 0,
			}
		)
		wo.insert(ignore_permissions=True)

		# Simulate UI qty edit calling get_items_and_operations_from_bom (which resets required_items)
		wo.qty = 7
		wo.get_items_and_operations_from_bom()
		self.assertFalse(wo.source_warehouse)
		self.assertEqual(wo.wip_warehouse, "Work In Progress - NCI")
		self.assertEqual(wo.fg_warehouse, "Finished Goods - NCI")
		self.assertEqual(
			{r.item_code: r.source_warehouse for r in wo.required_items},
			{chain.parts.sfg: "W - Glossing - NCI", chain.parts.raw_pkg: "Stores - NCI"},
		)
		wo.save(ignore_permissions=True)
		wo.reload()
		self.assertEqual(
			{r.item_code: r.source_warehouse for r in wo.required_items},
			{chain.parts.sfg: "W - Glossing - NCI", chain.parts.raw_pkg: "Stores - NCI"},
		)

		# Also verify mixed Anodising Draft BOM/qty change
		wo_an = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.an,
				"bom_no": chain.boms.an.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		)
		wo_an.insert(ignore_permissions=True)
		wo_an.qty = 6
		wo_an.get_items_and_operations_from_bom()
		wo_an.save(ignore_permissions=True)
		self.assertFalse(wo_an.source_warehouse)
		self.assertEqual(wo_an.wip_warehouse, "W - Anodising - NCI")
		self.assertEqual(
			{r.item_code: r.source_warehouse for r in wo_an.required_items},
			{chain.parts.bu: "W - Buffing - NCI", chain.parts.raw_stic: "Stores - NCI"},
		)

	def test_06_t6_consecutive_same_warehouse_rejected(self):
		# Non-Painting documented live DB self-loop chains must remain blocked
		for bom_name in (
			"BOM-RMT-ALNS-0008-DT0-NS0-001",
			"BOM-RMT-ALHA-0008-IC0-DK0-GR0-001",
		):
			item_code = frappe.db.get_value("BOM", bom_name, "item")
			wo = frappe.get_doc(
				{
					"doctype": "Work Order",
					"production_item": item_code,
					"bom_no": bom_name,
					"company": NCI_COMPANY,
					"qty": 1,
					"use_multi_level_bom": 0,
				}
			)
			with self.assertRaises(ConsecutiveOperationWarehouseError):
				wo.insert(ignore_permissions=True)

		# Two different synthetic operations mapped to the same warehouse must also fail cleanly
		op_a = frappe.get_doc(
			{
				"doctype": "Operation",
				"name": "T-OPWH-DUP-A",
				"operation": "T-OPWH-DUP-A",
				"custom_operation_warehouse": "W - Emery - NCI",
			}
		).insert(ignore_permissions=True)

		op_b = frappe.get_doc(
			{
				"doctype": "Operation",
				"name": "T-OPWH-DUP-B",
				"operation": "T-OPWH-DUP-B",
				"custom_operation_warehouse": "W - Emery - NCI",
			}
		).insert(ignore_permissions=True)

		r0 = _ensure_test_item("T-OPWH-T6-R0", default_wh="Stores - NCI").name
		s1 = _ensure_test_item("T-OPWH-T6-S1", default_wh="Work In Progress - NCI").name
		s2 = _ensure_test_item("T-OPWH-T6-S2", default_wh="Work In Progress - NCI").name
		b1 = _create_bom(s1, [{"item_code": r0}], operation=op_a.name)
		b2 = _create_bom(s2, [{"item_code": s1, "bom_no": b1.name}], operation=op_b.name)

		wo_bad = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": s2,
				"bom_no": b2.name,
				"company": NCI_COMPANY,
				"qty": 1,
				"use_multi_level_bom": 0,
			}
		)
		with self.assertRaises(ConsecutiveOperationWarehouseError):
			wo_bad.insert(ignore_permissions=True)

	def test_07_t7_invalid_mappings_cycles_and_ambiguous_sfg_rejected(self):
		# Unmapped Operation
		op_unmapped = frappe.get_doc({"doctype": "Operation", "name": "T-OPWH-NOMAP", "operation": "T-OPWH-NOMAP"}).insert(
			ignore_permissions=True
		)
		raw = _ensure_test_item("T-OPWH-T7-RAW", default_wh="Stores - NCI").name
		it_u = _ensure_test_item("T-OPWH-T7-U", default_wh="Work In Progress - NCI").name
		b_u = _create_bom(it_u, [{"item_code": raw}], operation=op_unmapped.name)
		with self.assertRaises(MissingOperationWarehouseError):
			resolve_work_order_warehouses(
				frappe._dict({"company": NCI_COMPANY, "bom_no": b_u.name, "production_item": it_u, "use_multi_level_bom": 0})
			)

		# Group warehouse rejected on Operation doc validation; wrong-company warehouse rejected on resolution
		op_bad_wh = frappe.get_doc(
			{
				"doctype": "Operation",
				"name": "T-OPWH-BADWH",
				"operation": "T-OPWH-BADWH",
				"custom_operation_warehouse": "All Warehouses - NCI",
			}
		)
		with self.assertRaises(InvalidOperationWarehouseError):
			op_bad_wh.insert(ignore_permissions=True)

		op_wrong_co = frappe.get_doc(
			{
				"doctype": "Operation",
				"name": "T-OPWH-WRCO",
				"operation": "T-OPWH-WRCO",
				"custom_operation_warehouse": "Stores - NCIL",
			}
		).insert(ignore_permissions=True)
		it_wc = _ensure_test_item("T-OPWH-T7-WC", default_wh="Work In Progress - NCI").name
		b_wc = _create_bom(it_wc, [{"item_code": raw}], operation=op_wrong_co.name)
		with self.assertRaises(InvalidOperationWarehouseError):
			resolve_work_order_warehouses(
				frappe._dict({"company": NCI_COMPANY, "bom_no": b_wc.name, "production_item": it_wc, "use_multi_level_bom": 0})
			)

		# Ambiguous 0-op SFG mixing two upstream operation warehouses
		it_a = _ensure_test_item("T-OPWH-T7-A", default_wh="Work In Progress - NCI").name
		it_b = _ensure_test_item("T-OPWH-T7-B", default_wh="Work In Progress - NCI").name
		it_mix = _ensure_test_item("T-OPWH-T7-MIXSFG", default_wh="Work In Progress - NCI").name
		b_a = _create_bom(it_a, [{"item_code": raw}], operation="OP-001-Pressing")
		b_b = _create_bom(it_b, [{"item_code": raw}], operation="OP-005-Buffing")
		b_mix = _create_bom(
			it_mix,
			[{"item_code": it_a, "bom_no": b_a.name}, {"item_code": it_b, "bom_no": b_b.name}],
			operation=None,
		)
		with self.assertRaises(AmbiguousZeroOpSubAssemblyError):
			resolve_bom_node(b_mix.name, NCI_COMPANY)

		# Cycle detection
		frappe.flags.allow_draft_subassembly_bom = True
		try:
			it_c1 = _ensure_test_item("T-OPWH-T7-C1", default_wh="Work In Progress - NCI").name
			it_c2 = _ensure_test_item("T-OPWH-T7-C2", default_wh="Work In Progress - NCI").name
			b_c1 = _create_bom(it_c1, [{"item_code": raw}], operation="OP-001-Pressing", submit=False)
			b_c2 = _create_bom(it_c2, [{"item_code": it_c1, "bom_no": b_c1.name}], operation="OP-004-Charak", submit=False)
			frappe.db.set_value("BOM Item", {"parent": b_c1.name}, "bom_no", b_c2.name)
			with self.assertRaises(CyclicBOMError):
				resolve_bom_node(b_c2.name, NCI_COMPANY)
		finally:
			frappe.flags.allow_draft_subassembly_bom = False

	def test_08_t8_t9_skip_transfer_partial_batches_returns_and_concurrent_wos(self):
		# T8a: skip_transfer=1 SFG partial batches respect upstream PP output even when extra physical stock exists
		raw = _ensure_test_item("T-OPWH-T8-RAW", default_wh="Stores - NCI").name
		it_gl = _ensure_test_item("T-OPWH-T8-GL0", default_wh="Work In Progress - NCI").name
		it_sfg = _ensure_test_item("T-OPWH-T8-SFG", default_wh="Work In Progress - NCI").name
		it_fgd1 = _ensure_test_item("T-OPWH-T8-FGD1", default_wh="Finished Goods - NCI").name
		it_fgd2 = _ensure_test_item("T-OPWH-T8-FGD2", default_wh="Finished Goods - NCI").name

		b_gl = _create_bom(it_gl, [{"item_code": raw}], operation="OP-008-Glossing")
		b_sfg = _create_bom(it_sfg, [{"item_code": it_gl, "bom_no": b_gl.name}], operation=None)
		b_fgd1 = _create_bom(it_fgd1, [{"item_code": it_sfg, "bom_no": b_sfg.name}], operation=None)
		b_fgd2 = _create_bom(it_fgd2, [{"item_code": it_sfg, "bom_no": b_sfg.name}], operation=None)

		_receive_stock(raw, "Stores - NCI", 20.0)
		# Seed unrelated physical stock in W - Glossing - NCI to prove PP guard (not just negative bin) blocks over-draw
		_receive_stock(it_gl, "W - Glossing - NCI", 50.0)
		_receive_stock(it_sfg, "W - Glossing - NCI", 50.0)

		pp = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"combine_sub_items": 1,
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		for fgd_item, fgd_bom in ((it_fgd1, b_fgd1.name), (it_fgd2, b_fgd2.name)):
			pp.append(
				"po_items",
				{
					"item_code": fgd_item,
					"bom_no": fgd_bom,
					"planned_qty": 5,
					"warehouse": "Finished Goods - NCI",
					"planned_start_date": "2026-12-01 08:00:00",
				},
			)
		pp.get_sub_assembly_items()
		pp.insert(ignore_permissions=True)
		pp.submit()
		pp.make_work_order()

		wos = {
			wo.production_item: frappe.get_doc("Work Order", wo.name)
			for wo in frappe.get_all("Work Order", filters={"production_plan": pp.name}, fields=["name", "production_item"])
		}
		wo_gl = wos[it_gl]
		wo_sfg = wos[it_sfg]
		wo_fgd1 = wos[it_fgd1]
		wo_fgd2 = wos[it_fgd2]

		for wo in (wo_gl, wo_sfg, wo_fgd1, wo_fgd2):
			wo.submit()

		# Produce 6 / 10 on upstream GL0
		se_gl_tr = frappe.get_doc(make_stock_entry(wo_gl.name, "Material Transfer for Manufacture", 10))
		se_gl_tr.insert(ignore_permissions=True)
		se_gl_tr.submit()
		_complete_job_cards(wo_gl.name, 6)
		se_gl_mfg1 = frappe.get_doc(make_stock_entry(wo_gl.name, "Manufacture", 6))
		se_gl_mfg1.insert(ignore_permissions=True)
		se_gl_mfg1.submit()

		# Downstream skip_transfer=1 SFG partial batch 1 (4 <= 6) succeeds
		se_sfg_b1 = frappe.get_doc(make_stock_entry(wo_sfg.name, "Manufacture", 4))
		se_sfg_b1.insert(ignore_permissions=True)
		# Concurrent Draft SE on same SFG WO saving while SE1 still draft sees 6, both save as drafts
		se_sfg_b2 = frappe.get_doc(make_stock_entry(wo_sfg.name, "Manufacture", 3))
		se_sfg_b2.insert(ignore_permissions=True)
		se_sfg_b1.submit()

		# Submitting SE2 (3 > remaining 2 from PP!) must be blocked even though Bin has 50 unrelated units
		with self.assertRaises(frappe.ValidationError):
			se_sfg_b2.submit()

		# Valid batch 2 of 2 passes (total 6)
		se_sfg_ok = frappe.get_doc(make_stock_entry(wo_sfg.name, "Manufacture", 2))
		se_sfg_ok.insert(ignore_permissions=True)
		se_sfg_ok.submit()

		# T9 + T8b: Concurrent WOs sharing combined upstream SFG (produced=6)
		# WO-FGD1 transfers 4 and runs partial Manufacture(2) + returns 1
		se_f1_tr = frappe.get_doc(make_stock_entry(wo_fgd1.name, "Material Transfer for Manufacture", 4))
		se_f1_tr.insert(ignore_permissions=True)
		se_f1_tr.submit()

		# Partial Manufacture (2) of already-transferred 4 succeeds cleanly (no false WIP block)
		se_f1_mfg = frappe.get_doc(make_stock_entry(wo_fgd1.name, "Manufacture", 2))
		se_f1_mfg.insert(ignore_permissions=True)
		se_f1_mfg.submit()

		# Concurrent WO-FGD2 shares combined SFG pool (6 - 4 = 2 remaining): trying 3 fails!
		se_f2_fail = frappe.get_doc(make_stock_entry(wo_fgd2.name, "Material Transfer for Manufacture", 3))
		with self.assertRaises(frappe.ValidationError):
			se_f2_fail.insert(ignore_permissions=True)

		# Return 1 from WO-FGD1 WIP back to W - Glossing - NCI -> pool increases from 2 to 3!
		# ERPNext v16.62.0 requires Work Order to be Completed or Closed before returning components.
		from erpnext.manufacturing.doctype.work_order.work_order import close_work_order

		close_work_order(wo_fgd1.name, "Closed")
		se_ret = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Transfer for Manufacture",
				"purpose": "Material Transfer for Manufacture",
				"is_return": 1,
				"work_order": wo_fgd1.name,
				"bom_no": wo_fgd1.bom_no,
				"company": NCI_COMPANY,
				"from_bom": 1,
				"fg_completed_qty": 0,
				"items": [
					{
						"item_code": it_sfg,
						"s_warehouse": "Work In Progress - NCI",
						"t_warehouse": "W - Glossing - NCI",
						"qty": 1,
					}
				],
			}
		)
		se_ret.insert(ignore_permissions=True)
		se_ret.submit()

		# Now WO-FGD2 can transfer 3 (upstream=6, net claimed on WO-FGD1 = 4 - 1 = 3 -> avail=3)!
		se_f2_ok = frappe.get_doc(make_stock_entry(wo_fgd2.name, "Material Transfer for Manufacture", 3))
		se_f2_ok.insert(ignore_permissions=True)
		se_f2_ok.submit()

	def test_09_t10_legacy_wo_ncil_and_kill_switches(self):
		chain = self._build_chain("T-OPWH-T10")

		# Kill-switch 1: manual WO disabled -> manual WO stays legacy, PP WO stays operation-wise
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_manual_wo_op_warehouses", 0)
		wo_manual_off = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.ch,
				"bom_no": chain.boms.ch.name,
				"company": NCI_COMPANY,
				"wip_warehouse": "Work In Progress - NCI",
				"fg_warehouse": "Work In Progress - NCI",
				"qty": 1,
				"use_multi_level_bom": 0,
			}
		)
		wo_manual_off.insert(ignore_permissions=True)
		self.assertEqual(wo_manual_off.custom_use_operation_warehouses, 0)
		self.assertEqual(wo_manual_off.wip_warehouse, "Work In Progress - NCI")

		# NCIL company remains completely unaffected even with master switches ON
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_manual_wo_op_warehouses", 1)
		ncil_raw = _ensure_test_item("T-OPWH-NCIL-RAW").name
		ncil_fg = _ensure_test_item("T-OPWH-NCIL-FG").name
		ncil_bom = _create_bom(ncil_fg, [{"item_code": ncil_raw}], company=NCIL_COMPANY, operation="OP-001-Pressing")
		wo_ncil = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": ncil_fg,
				"bom_no": ncil_bom.name,
				"company": NCIL_COMPANY,
				"wip_warehouse": "Work In Progress - NCIL",
				"fg_warehouse": "Finished Goods - NCIL",
				"source_warehouse": "Stores - NCIL",
				"qty": 1,
				"use_multi_level_bom": 0,
			}
		)
		wo_ncil.insert(ignore_permissions=True)
		self.assertEqual(wo_ncil.custom_use_operation_warehouses, 0)
		self.assertEqual(wo_ncil.wip_warehouse, "Work In Progress - NCIL")
		self.assertEqual(wo_ncil.fg_warehouse, "Finished Goods - NCIL")

		# Master kill-switch OFF: existing legacy Draft WO stays untouched AND new PP WO skips operation warehouses
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_operation_warehouses", 0)
		pp = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		pp.append(
			"po_items",
			{
				"item_code": chain.parts.pr,
				"bom_no": chain.boms.pr.name,
				"planned_qty": 2,
				"warehouse": "Finished Goods - NCI",
			},
		)
		pp.insert(ignore_permissions=True)
		pp.submit()
		pp.make_work_order()
		wo_off = frappe.get_doc("Work Order", frappe.db.get_value("Work Order", {"production_plan": pp.name}, "name"))
		self.assertEqual(wo_off.custom_use_operation_warehouses, 0)
		self.assertNotEqual(wo_off.wip_warehouse, "W - Pressing - NCI")

		# Verify existing real DB Draft Work Order (e.g. MFG-WO-2026-00651) stays untouched on validate
		existing_draft = frappe.db.get_value(
			"Work Order", {"docstatus": 0, "custom_use_operation_warehouses": 0, "company": NCI_COMPANY}, "name"
		)
		if existing_draft:
			doc_legacy = frappe.get_doc("Work Order", existing_draft)
			old_wip = doc_legacy.wip_warehouse
			old_fg = doc_legacy.fg_warehouse
			doc_legacy.save(ignore_permissions=True)
			doc_legacy.reload()
			self.assertEqual(doc_legacy.custom_use_operation_warehouses, 0)
			self.assertEqual(doc_legacy.wip_warehouse, old_wip)
			self.assertEqual(doc_legacy.fg_warehouse, old_fg)

	def test_10_pp_subassembly_availability_uses_resolved_op_warehouse(self):
		chain = self._build_chain("T-OPWH-PPAV")
		# Legacy Work In Progress - NCI & unused W - Semi Finished goods - NCI stock must be ignored
		_receive_stock(chain.parts.gl, "Work In Progress - NCI", 100.0)
		_receive_stock(chain.parts.sfg, "W - Semi Finished goods - NCI", 50.0)
		# W - Glossing - NCI has 4 units of GL0 available where OP8 actually outputs
		_receive_stock(chain.parts.gl, "W - Glossing - NCI", 4.0)

		pp = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"skip_available_sub_assembly_item": 1,
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		pp.append(
			"po_items",
			{
				"item_code": chain.parts.fgd,
				"bom_no": chain.boms.fgd.name,
				"planned_qty": 10,
				"warehouse": "Finished Goods - NCI",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp.get_sub_assembly_items()

		sa_by_item = {row.production_item: row for row in pp.sub_assembly_items}
		# SFG needs 10 (0 in W - Glossing - NCI); GL0 has 4 in W - Glossing - NCI -> produces only 6 (not 0 from legacy WIP)
		self.assertEqual(flt(sa_by_item[chain.parts.sfg].qty), 10.0)
		self.assertEqual(flt(sa_by_item[chain.parts.gl].actual_qty), 4.0)
		self.assertEqual(flt(sa_by_item[chain.parts.gl].qty), 6.0)
		self.assertEqual(sa_by_item[chain.parts.gl].fg_warehouse, "W - Glossing - NCI")
		# Downstream propagated net 6 through Anodising/Buffing/Charak/Pressing!
		self.assertEqual(flt(sa_by_item[chain.parts.an].qty), 6.0)
		self.assertEqual(flt(sa_by_item[chain.parts.pr].qty), 6.0)

	def test_11_dirty_submit_and_skip_transfer_validation(self):
		chain = self._build_chain("T-OPWH-T11")

		# Dirty edit setting row source_warehouse == wip_warehouse before direct wo.submit()
		wo_an = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.an,
				"bom_no": chain.boms.an.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		wo_an.required_items[0].source_warehouse = "W - Anodising - NCI"
		with self.assertRaises(ConsecutiveOperationWarehouseError):
			wo_an.submit()

		# Dirty edit setting invalid group fg_warehouse before direct wo.submit()
		wo_an2 = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.an,
				"bom_no": chain.boms.an.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		wo_an2.fg_warehouse = "All Warehouses - NCI"
		with self.assertRaises(InvalidOperationWarehouseError):
			wo_an2.submit()

		# Manual skip_transfer=1 on Final Assembly with row source == fg_warehouse blocked on submit
		wo_fgd = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.fgd,
				"bom_no": chain.boms.fgd.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		wo_fgd.skip_transfer = 1
		wo_fgd.required_items[1].source_warehouse = "Finished Goods - NCI"
		with self.assertRaises(ConsecutiveOperationWarehouseError):
			wo_fgd.submit()

		# Unchecking skip_transfer=0 manually on zero-op SFG Work Order blocked on submit
		wo_sfg = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.sfg,
				"bom_no": chain.boms.sfg.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		wo_sfg.skip_transfer = 0
		with self.assertRaises(OperationWarehouseError):
			wo_sfg.submit()

	def test_12_closed_stopped_wos_and_material_consumption_upstream_guard(self):
		raw = _ensure_test_item("T-OPWH-T12-RAW", default_wh="Stores - NCI").name
		it_gl = _ensure_test_item("T-OPWH-T12-GL0", default_wh="Work In Progress - NCI").name
		it_sfg = _ensure_test_item("T-OPWH-T12-SFG", default_wh="Work In Progress - NCI").name
		it_fgd1 = _ensure_test_item("T-OPWH-T12-FGD1", default_wh="Finished Goods - NCI").name
		it_fgd2 = _ensure_test_item("T-OPWH-T12-FGD2", default_wh="Finished Goods - NCI").name

		b_gl = _create_bom(it_gl, [{"item_code": raw}], operation="OP-008-Glossing")
		b_sfg = _create_bom(it_sfg, [{"item_code": it_gl, "bom_no": b_gl.name}], operation=None)
		b_fgd1 = _create_bom(it_fgd1, [{"item_code": it_sfg, "bom_no": b_sfg.name}], operation=None)
		b_fgd2 = _create_bom(it_fgd2, [{"item_code": it_sfg, "bom_no": b_sfg.name}], operation=None)

		_receive_stock(raw, "Stores - NCI", 20.0)
		_receive_stock(it_gl, "W - Glossing - NCI", 50.0)
		_receive_stock(it_sfg, "W - Glossing - NCI", 50.0)

		pp = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"combine_sub_items": 1,
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		for fgd_item, fgd_bom in ((it_fgd1, b_fgd1.name), (it_fgd2, b_fgd2.name)):
			pp.append(
				"po_items",
				{
					"item_code": fgd_item,
					"bom_no": fgd_bom,
					"planned_qty": 5,
					"warehouse": "Finished Goods - NCI",
					"planned_start_date": "2026-12-01 08:00:00",
				},
			)
		pp.get_sub_assembly_items()
		pp.insert(ignore_permissions=True)
		pp.submit()
		pp.make_work_order()

		wos = {
			wo.production_item: frappe.get_doc("Work Order", wo.name)
			for wo in frappe.get_all("Work Order", filters={"production_plan": pp.name}, fields=["name", "production_item"])
		}
		wo_gl = wos[it_gl]
		wo_sfg = wos[it_sfg]
		wo_fgd1 = wos[it_fgd1]
		wo_fgd2 = wos[it_fgd2]
		for wo in (wo_gl, wo_sfg, wo_fgd1, wo_fgd2):
			wo.submit()

		# Upstream GL0 produces 6 and is then Stopped: Stopped WO MUST remain in pool
		se_gl_tr = frappe.get_doc(make_stock_entry(wo_gl.name, "Material Transfer for Manufacture", 10))
		se_gl_tr.insert(ignore_permissions=True)
		se_gl_tr.submit()
		_complete_job_cards(wo_gl.name, 6)
		se_gl_mfg = frappe.get_doc(make_stock_entry(wo_gl.name, "Manufacture", 6))
		se_gl_mfg.insert(ignore_permissions=True)
		se_gl_mfg.submit()
		wo_gl.update_status("Stopped")

		se_sfg_fail = frappe.get_doc(make_stock_entry(wo_sfg.name, "Manufacture", 7))
		with self.assertRaises(frappe.ValidationError):
			se_sfg_fail.insert(ignore_permissions=True)

		se_sfg_ok = frappe.get_doc(make_stock_entry(wo_sfg.name, "Manufacture", 6))
		se_sfg_ok.insert(ignore_permissions=True)
		se_sfg_ok.submit()

		# Sibling WO-FGD1 transfers 4 and runs Material Consumption check before being Stopped
		se_f1_tr = frappe.get_doc(make_stock_entry(wo_fgd1.name, "Material Transfer for Manufacture", 4))
		se_f1_tr.insert(ignore_permissions=True)
		se_f1_tr.submit()

		# Material Consumption for Manufacture exceeding WIP + remaining pool (excess 3 > remaining 2) is blocked
		se_mc_fail = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Consumption for Manufacture",
				"purpose": "Material Consumption for Manufacture",
				"work_order": wo_fgd1.name,
				"bom_no": wo_fgd1.bom_no,
				"company": NCI_COMPANY,
				"from_bom": 1,
				"fg_completed_qty": 7,
				"items": [
					{
						"item_code": it_sfg,
						"s_warehouse": "W - Glossing - NCI",
						"qty": 7,
					}
				],
			}
		)
		with self.assertRaises(frappe.ValidationError):
			se_mc_fail.insert(ignore_permissions=True)

		# Stop WO-FGD1: its 4 claimed units MUST still constrain sibling WO-FGD2 (6 - 4 = 2 available)
		wo_fgd1.update_status("Stopped")
		se_f2_fail = frappe.get_doc(make_stock_entry(wo_fgd2.name, "Material Transfer for Manufacture", 3))
		with self.assertRaises(frappe.ValidationError):
			se_f2_fail.insert(ignore_permissions=True)

		se_f2_ok = frappe.get_doc(make_stock_entry(wo_fgd2.name, "Material Transfer for Manufacture", 2))
		se_f2_ok.insert(ignore_permissions=True)
		se_f2_ok.submit()

	def test_13_pp_multi_po_rows_skip_available_sub_assembly(self):
		chain = self._build_chain("T-OPWH-T13")
		_receive_stock(chain.parts.gl, "W - Glossing - NCI", 10.0)

		pp = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"skip_available_sub_assembly_item": 1,
				"combine_sub_items": 0,
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		for planned_qty in (4, 4, 5):
			pp.append(
				"po_items",
				{
					"item_code": chain.parts.fgd,
					"bom_no": chain.boms.fgd.name,
					"planned_qty": planned_qty,
					"warehouse": "Finished Goods - NCI",
					"planned_start_date": "2026-12-01 08:00:00",
				},
			)
		pp.get_sub_assembly_items()

		gl_rows = [r for r in pp.sub_assembly_items if r.production_item == chain.parts.gl]
		pr_rows = [r for r in pp.sub_assembly_items if r.production_item == chain.parts.pr]
		# Projected GL0=10 in Glossing - NCI covers row 1 (4->0) and row 2 (4->0), leaving 2 for row 3 (5->3)
		self.assertEqual([flt(r.qty) for r in gl_rows], [0.0, 0.0, 3.0])
		self.assertEqual([flt(r.qty) for r in pr_rows], [0.0, 0.0, 3.0])

	def test_14_existing_opted_in_draft_wo_and_ncil_flag_reset(self):
		chain = self._build_chain("T-OPWH-T14")

		# Even if API payload passes custom_use_operation_warehouses=1 for NCIL, before_insert resets to 0
		ncil_raw = _ensure_test_item("T-OPWH-T14-NCIL-RAW").name
		ncil_fg = _ensure_test_item("T-OPWH-T14-NCIL-FG").name
		ncil_bom = _create_bom(ncil_fg, [{"item_code": ncil_raw}], company=NCIL_COMPANY, operation="OP-001-Pressing")
		wo_ncil = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": ncil_fg,
				"bom_no": ncil_bom.name,
				"company": NCIL_COMPANY,
				"custom_use_operation_warehouses": 1,
				"wip_warehouse": "Work In Progress - NCIL",
				"fg_warehouse": "Finished Goods - NCIL",
				"source_warehouse": "Stores - NCIL",
				"qty": 1,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_ncil.custom_use_operation_warehouses, 0)
		self.assertEqual(wo_ncil.wip_warehouse, "Work In Progress - NCIL")

		# Existing opted-in Draft WO keeps operation warehouses even if manual kill-switch is turned off
		wo_an = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.an,
				"bom_no": chain.boms.an.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_an.custom_use_operation_warehouses, 1)

		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_manual_wo_op_warehouses", 0)
		wo_an.qty = 4
		wo_an.get_items_and_operations_from_bom()
		wo_an.save(ignore_permissions=True)
		self.assertEqual(wo_an.custom_use_operation_warehouses, 1)
		self.assertEqual(wo_an.wip_warehouse, "W - Anodising - NCI")
		self.assertEqual(
			{r.item_code: r.source_warehouse for r in wo_an.required_items},
			{chain.parts.bu: "W - Buffing - NCI", chain.parts.raw_stic: "Stores - NCI"},
		)

	def test_15_op000_charak_ha_ns_and_unknown_family_validation(self):
		raw_sheet = _ensure_test_item("T-OPWH-T15-RAW", default_wh="Stores - NCI").name
		acc_disc = _ensure_test_item("T-OPWH-T15-DISC", default_wh="Stores - NCI").name
		it_ic = _ensure_test_item("T-OPWH-T15-IC0", item_group="SFA-IC").name
		it_pr = _ensure_test_item("T-OPWH-T15-PR0", item_group="SFA-PR").name
		it_ch = _ensure_test_item("T-OPWH-T15-CH0", item_group="SFA-CH").name
		it_cn = _ensure_test_item("T-OPWH-T15-CN0", item_group="SFA-CN").name
		it_paint = _ensure_test_item("T-OPWH-T15-NS0", item_group="SFA-NS").name
		it_bad = _ensure_test_item("T-OPWH-T15-BADEM", item_group="SFA-EM").name

		b_ic = _create_bom(
			it_ic,
			[{"item_code": raw_sheet}, {"item_code": acc_disc}],
			operation="OP-000-Induction Disc Attachment",
		)
		b_pr = _create_bom(it_pr, [{"item_code": it_ic, "bom_no": b_ic.name}], operation="OP-001-Pressing")
		b_ch = _create_bom(it_ch, [{"item_code": it_pr, "bom_no": b_pr.name}], operation="OP-004-Charak")
		b_cn = _create_bom(it_cn, [{"item_code": it_pr, "bom_no": b_pr.name}], operation="OP-004-Charak")
		b_paint = _create_bom(it_paint, [{"item_code": it_cn, "bom_no": b_cn.name}], operation="OP-007-Painting")
		b_bad = _create_bom(it_bad, [{"item_code": raw_sheet}], operation="OP-004-Charak")

		# OP-000 dedicated warehouse + handoff to OP-001
		wo_ic = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": it_ic,
				"bom_no": b_ic.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_ic.wip_warehouse, "W - Induction Disc Attachment - NCI")
		self.assertEqual(wo_ic.fg_warehouse, "W - Induction Disc Attachment - NCI")
		self.assertEqual(
			{r.item_code: r.source_warehouse for r in wo_ic.required_items},
			{raw_sheet: "Stores - NCI", acc_disc: "Stores - NCI"},
		)
		wo_pr = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": it_pr,
				"bom_no": b_pr.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_pr.required_items[0].source_warehouse, "W - Induction Disc Attachment - NCI")
		self.assertEqual(wo_pr.wip_warehouse, "W - Pressing - NCI")

		# OP-004 HA vs NS via Item.item_group
		wo_ch = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": it_ch,
				"bom_no": b_ch.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_ch.wip_warehouse, "W - Charak HA - NCI")
		self.assertEqual(wo_ch.fg_warehouse, "W - Charak HA - NCI")

		wo_cn = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": it_cn,
				"bom_no": b_cn.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_cn.wip_warehouse, "W - Charak NS - NCI")
		self.assertEqual(wo_cn.fg_warehouse, "W - Charak NS - NCI")

		wo_paint = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": it_paint,
				"bom_no": b_paint.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_paint.required_items[0].source_warehouse, "W - Charak NS - NCI")
		self.assertEqual(wo_paint.wip_warehouse, "W - Painting - NCI")

		# Unknown family rejected loudly (synthetic + live BOM-RMT-ALNS-0025-IC0-TO0-EM0-001)
		for bad_item, bad_bom in (
			(it_bad, b_bad.name),
			(
				frappe.db.get_value("BOM", "BOM-RMT-ALNS-0025-IC0-TO0-EM0-001", "item"),
				"BOM-RMT-ALNS-0025-IC0-TO0-EM0-001",
			),
		):
			with self.assertRaises(UnknownProductFamilyError):
				resolve_work_order_warehouses(
					frappe._dict(
						{"company": NCI_COMPANY, "bom_no": bad_bom, "production_item": bad_item, "use_multi_level_bom": 0}
					)
				)

		# Operation validation forbids setting both single custom_operation_warehouse & family table
		op_charak = frappe.get_doc("Operation", "OP-004-Charak")
		op_charak.custom_operation_warehouse = "W - Pressing - NCI"
		with self.assertRaises(InvalidOperationWarehouseError):
			op_charak.save(ignore_permissions=True)

	def test_16_consecutive_painting_allowed_and_manual_same_wh_blocked(self):
		# Real live consecutive OP-007-Painting BOM must resolve cleanly
		live_ns1_item = frappe.db.get_value("BOM", "BOM-RMT-ALCS-0008-NS1-001", "item")
		live_plan = resolve_work_order_warehouses(
			frappe._dict(
				{
					"company": NCI_COMPANY,
					"bom_no": "BOM-RMT-ALCS-0008-NS1-001",
					"production_item": live_ns1_item,
					"use_multi_level_bom": 0,
				}
			)
		)
		self.assertEqual(live_plan.wip_warehouse, "W - Painting - NCI")
		self.assertEqual(live_plan.fg_warehouse, "W - Painting - NCI")
		self.assertEqual(live_plan.item_source_warehouses["RMT-ALCS-0008-NS0"], "W - Painting - NCI")

		# Full E2E consecutive Painting chain (including mixed raw paint from Stores - NCI + 0-op SFG)
		raw_al = _ensure_test_item("T-OPWH-T16-AL", default_wh="Stores - NCI").name
		raw_paint = _ensure_test_item("T-OPWH-T16-PAINT", default_wh="Stores - NCI").name
		it_bl = _ensure_test_item("T-OPWH-T16-BL0", item_group="SFA-BL").name
		it_ns0 = _ensure_test_item("T-OPWH-T16-NS0", item_group="SFA-NS").name
		it_ns1 = _ensure_test_item("T-OPWH-T16-NS1", item_group="SFA-HT").name
		it_sfg = _ensure_test_item("T-OPWH-T16-SFG", item_group="SFA-FG").name
		it_fgd = _ensure_test_item("T-OPWH-T16-FGD", default_wh="Finished Goods - NCI").name

		b_bl = _create_bom(it_bl, [{"item_code": raw_al}], operation="OP-003-Sand Blasting")
		b_ns0 = _create_bom(it_ns0, [{"item_code": it_bl, "bom_no": b_bl.name}], operation="OP-007-Painting")
		b_ns1 = _create_bom(
			it_ns1,
			[{"item_code": it_ns0, "bom_no": b_ns0.name}, {"item_code": raw_paint}],
			operation="OP-007-Painting",
		)
		b_sfg = _create_bom(it_sfg, [{"item_code": it_ns1, "bom_no": b_ns1.name}], operation=None)
		b_fgd = _create_bom(it_fgd, [{"item_code": it_sfg, "bom_no": b_sfg.name}], operation=None)

		qty = 3.0
		_receive_stock(raw_al, "Stores - NCI", 5.0, rate=50.0)
		_receive_stock(raw_paint, "Stores - NCI", 5.0, rate=10.0)

		pp = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		pp.append(
			"po_items",
			{
				"item_code": it_fgd,
				"bom_no": b_fgd.name,
				"planned_qty": qty,
				"warehouse": "Finished Goods - NCI",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp.get_sub_assembly_items()
		pp.insert(ignore_permissions=True)
		pp.submit()
		pp.make_work_order()

		wos = {
			wo.production_item: frappe.get_doc("Work Order", wo.name)
			for wo in frappe.get_all("Work Order", filters={"production_plan": pp.name}, fields=["name", "production_item"])
		}
		wo_bl = wos[it_bl]
		wo_ns0 = wos[it_ns0]
		wo_ns1 = wos[it_ns1]
		wo_sfg = wos[it_sfg]
		wo_fgd = wos[it_fgd]

		self.assertFalse(wo_ns1.source_warehouse)
		self.assertEqual(wo_ns1.wip_warehouse, "W - Painting - NCI")
		self.assertEqual(wo_ns1.fg_warehouse, "W - Painting - NCI")
		self.assertEqual(
			{r.item_code: r.source_warehouse for r in wo_ns1.required_items},
			{it_ns0: "W - Painting - NCI", raw_paint: "Stores - NCI"},
		)

		# Dirty manual edit trying to route raw_paint through W - Painting - NCI must STILL be rejected
		wo_ns1_dirty = frappe.copy_doc(wo_ns1)
		wo_ns1_dirty.insert(ignore_permissions=True)
		wo_ns1_dirty.required_items[1].source_warehouse = "W - Painting - NCI"
		with self.assertRaises(ConsecutiveOperationWarehouseError):
			wo_ns1_dirty.submit()

		for wo_stage in (wo_bl, wo_ns0, wo_ns1):
			wo_stage.submit()
			se_tr = frappe.get_doc(make_stock_entry(wo_stage.name, "Material Transfer for Manufacture", qty))
			se_tr.insert(ignore_permissions=True)
			se_tr.submit()
			_complete_job_cards(wo_stage.name, qty)
			se_mfg = frappe.get_doc(make_stock_entry(wo_stage.name, "Manufacture", qty))
			se_mfg.insert(ignore_permissions=True)
			se_mfg.submit()

		wo_sfg.submit()
		self.assertEqual(wo_sfg.fg_warehouse, "W - Painting - NCI")
		se_sfg = frappe.get_doc(make_stock_entry(wo_sfg.name, "Manufacture", qty))
		se_sfg.insert(ignore_permissions=True)
		se_sfg.submit()

		wo_fgd.submit()
		se_f_tr = frappe.get_doc(make_stock_entry(wo_fgd.name, "Material Transfer for Manufacture", qty))
		se_f_tr.insert(ignore_permissions=True)
		se_f_tr.submit()
		se_f_mfg = frappe.get_doc(make_stock_entry(wo_fgd.name, "Manufacture", qty))
		se_f_mfg.insert(ignore_permissions=True)
		se_f_mfg.submit()
		self.assertEqual(
			flt(frappe.db.get_value("Bin", {"item_code": it_fgd, "warehouse": "Finished Goods - NCI"}, "actual_qty")),
			qty,
		)

	def test_17_manual_multi_level_wo_and_ui_helper(self):
		chain = self._build_chain("T-OPWH-T17")
		wo_ml = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.fgd,
				"bom_no": chain.boms.fgd.name,
				"company": NCI_COMPANY,
				"qty": 2,
				"use_multi_level_bom": 1,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_ml.custom_use_operation_warehouses, 1)
		self.assertEqual(wo_ml.wip_warehouse, "Work In Progress - NCI")
		self.assertEqual(wo_ml.fg_warehouse, "Finished Goods - NCI")
		self.assertTrue(
			all(r.source_warehouse == "Stores - NCI" for r in wo_ml.required_items),
			[(r.item_code, r.source_warehouse) for r in wo_ml.required_items],
		)
		self.assertTrue(should_default_single_level_bom(chain.boms.fgd.name, NCI_COMPANY))
		self.assertFalse(should_default_single_level_bom(chain.boms.fgd.name, NCIL_COMPANY))

	def test_18_job_card_transfers_and_partial_batch_process_loss(self):
		raw = _ensure_test_item("T-OPWH-T18-RAW", default_wh="Stores - NCI").name
		it_pr = _ensure_test_item("T-OPWH-T18-PR0", item_group="SFA-PR").name
		it_em = _ensure_test_item("T-OPWH-T18-EM0", item_group="SFA-EM").name
		b_pr = _create_bom(it_pr, [{"item_code": raw}], operation="OP-001-Pressing")
		b_em = _create_bom(it_em, [{"item_code": it_pr, "bom_no": b_pr.name}], operation="OP-002-Emery")

		_receive_stock(raw, "Stores - NCI", 20.0)
		pp = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		pp.append(
			"po_items",
			{
				"item_code": it_em,
				"bom_no": b_em.name,
				"planned_qty": 10,
				"warehouse": "Work In Progress - NCI",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp.get_sub_assembly_items()
		pp.insert(ignore_permissions=True)
		pp.submit()
		pp.make_work_order()

		wos = {
			wo.production_item: frappe.get_doc("Work Order", wo.name)
			for wo in frappe.get_all("Work Order", filters={"production_plan": pp.name}, fields=["name", "production_item"])
		}
		wo_pr = wos[it_pr]
		wo_em = wos[it_em]

		# Use Job Card material transfer mode like historical PP-00044
		wo_pr.transfer_material_against = "Job Card"
		wo_pr.save(ignore_permissions=True)
		wo_pr.submit()

		jc_name = frappe.db.get_value("Job Card", {"work_order": wo_pr.name}, "name")
		from erpnext.manufacturing.doctype.job_card.job_card import make_stock_entry as jc_make_stock_entry

		se_jc_tr = frappe.get_doc(jc_make_stock_entry(jc_name))
		self.assertEqual(se_jc_tr.items[0].s_warehouse, "Stores - NCI")
		self.assertEqual(se_jc_tr.items[0].t_warehouse, "W - Pressing - NCI")
		se_jc_tr.insert(ignore_permissions=True)
		se_jc_tr.submit()

		# Complete partial batch 9 out of 10 with process_loss_qty = 1 (leaves WO Completed at produced_qty=9)
		jc_doc = frappe.get_doc("Job Card", jc_name)
		jc_doc.append(
			"time_logs",
			{"from_time": "2026-12-01 09:00:00", "to_time": "2026-12-01 09:30:00", "completed_qty": 9.0},
		)
		jc_doc.process_loss_qty = 1.0
		jc_doc.save(ignore_permissions=True)
		jc_doc.submit()

		se_pr_mfg = frappe.get_doc(make_stock_entry(wo_pr.name, "Manufacture", 10.0))
		se_pr_mfg.process_loss_qty = 1.0
		for row in se_pr_mfg.items:
			if row.is_finished_item:
				row.qty = 9.0
		se_pr_mfg.insert(ignore_permissions=True)
		se_pr_mfg.submit()

		wo_pr.reload()
		self.assertEqual(flt(wo_pr.produced_qty), 9.0)

		# Downstream Emery WO can transfer 9, but transferring all 10 is blocked by upstream pool!
		wo_em.submit()
		with self.assertRaises(frappe.ValidationError):
			se_em_fail = frappe.get_doc(make_stock_entry(wo_em.name, "Material Transfer for Manufacture", 10.0))
			se_em_fail.insert(ignore_permissions=True)

		se_em_ok = frappe.get_doc(make_stock_entry(wo_em.name, "Material Transfer for Manufacture", 9.0))
		self.assertEqual(se_em_ok.items[0].s_warehouse, "W - Pressing - NCI")
		self.assertEqual(se_em_ok.items[0].t_warehouse, "W - Emery - NCI")
		se_em_ok.insert(ignore_permissions=True)
		se_em_ok.submit()

	def test_19_legacy_pp_and_amended_wo_cutover_preservation(self):
		chain = self._build_chain("T-OPWH-T19")

		# Create a legacy Production Plan & Cancelled legacy Work Order with kill-switch OFF
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_operation_warehouses", 0)
		pp_legacy = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		pp_legacy.append(
			"po_items",
			{
				"item_code": chain.parts.fgd,
				"bom_no": chain.boms.fgd.name,
				"planned_qty": 2,
				"warehouse": "Finished Goods - NCI",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp_legacy.get_sub_assembly_items()
		pp_legacy.insert(ignore_permissions=True)
		self.assertEqual(pp_legacy.custom_use_operation_warehouses, 0)
		pp_legacy.submit()
		pp_legacy.make_work_order()

		legacy_wo_pr_name = frappe.db.get_value(
			"Work Order", {"production_plan": pp_legacy.name, "production_item": chain.parts.pr}, "name"
		)
		legacy_wo_pr = frappe.get_doc("Work Order", legacy_wo_pr_name)
		legacy_wo_pr.submit()
		legacy_wo_pr.cancel()

		# Now turn Operation-Wise Warehouses ON!
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_operation_warehouses", 1)

		# 1. Amending a cancelled legacy Work Order MUST stay legacy (0)
		wo_amended = frappe.copy_doc(legacy_wo_pr)
		wo_amended.amended_from = legacy_wo_pr.name
		wo_amended.docstatus = 0
		wo_amended.insert(ignore_permissions=True)
		self.assertEqual(wo_amended.custom_use_operation_warehouses, 0)
		self.assertEqual(wo_amended.wip_warehouse, "Work In Progress - NCI")

		# 2. Manual Work Order linked to the pre-cutover Production Plan MUST stay legacy (0)
		wo_manual_on_legacy_pp = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": chain.parts.ch,
				"bom_no": chain.boms.ch.name,
				"company": NCI_COMPANY,
				"production_plan": pp_legacy.name,
				"wip_warehouse": "Work In Progress - NCI",
				"fg_warehouse": "Work In Progress - NCI",
				"qty": 2,
				"use_multi_level_bom": 0,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_manual_on_legacy_pp.custom_use_operation_warehouses, 0)
		self.assertEqual(wo_manual_on_legacy_pp.wip_warehouse, "Work In Progress - NCI")
		self.assertFalse(
			should_default_single_level_bom(chain.boms.fgd.name, NCI_COMPANY, production_plan=pp_legacy.name)
		)
		self.assertFalse(
			should_default_single_level_bom(chain.boms.fgd.name, NCI_COMPANY, amended_from=legacy_wo_pr.name)
		)

		# 3. Verify existing real DB legacy Production Plan stays legacy even if get_sub_assembly_items runs
		real_pp_name = frappe.db.get_value(
			"Production Plan",
			{"company": NCI_COMPANY, "docstatus": 1, "custom_use_operation_warehouses": 0, "name": "MFG-PP-2026-00046"},
			"name",
		)
		if real_pp_name:
			real_pp = frappe.get_doc("Production Plan", real_pp_name)
			self.assertEqual(real_pp.custom_use_operation_warehouses, 0)
			# Amending a real legacy cancelled WO (that has not already been amended) stays legacy
			cancelled_candidates = frappe.get_all(
				"Work Order",
				filters={
					"company": NCI_COMPANY,
					"docstatus": 2,
					"custom_use_operation_warehouses": 0,
					"bom_no": ("is", "set"),
				},
				pluck="name",
				order_by="name asc",
			)
			real_cancelled = next(
				(
					name
					for name in cancelled_candidates
					if not frappe.db.exists("Work Order", {"amended_from": name})
					and not frappe.db.exists("Work Order", f"{name}-1")
				),
				None,
			)
			if real_cancelled:
				orig = frappe.get_doc("Work Order", real_cancelled)
				amend_real = frappe.copy_doc(orig)
				amend_real.amended_from = orig.name
				amend_real.docstatus = 0
				amend_real.insert(ignore_permissions=True)
				self.assertEqual(amend_real.custom_use_operation_warehouses, 0)

	def test_20_review_hardening_and_edge_cases(self):
		chain = self._build_chain("T-OPWH-T20")

		# 1. Zero-op SFG WO with DocType-default use_multi_level_bom=1 fails clearly instead of crashing late
		with self.assertRaises(InvalidOperationWarehouseError):
			frappe.get_doc(
				{
					"doctype": "Work Order",
					"production_item": chain.parts.sfg,
					"bom_no": chain.boms.sfg.name,
					"company": NCI_COMPANY,
					"qty": 1,
				}
			).insert(ignore_permissions=True)

		# 2. Operation-stage WO rejects manual wip_warehouse, fg_warehouse, or skip_transfer=1 overrides on submit
		for fieldname, bad_val, expected_exc in (
			("wip_warehouse", "Work In Progress - NCI", InvalidOperationWarehouseError),
			("fg_warehouse", "Work In Progress - NCI", InvalidOperationWarehouseError),
			("skip_transfer", 1, OperationWarehouseError),
		):
			wo_bad = frappe.get_doc(
				{
					"doctype": "Work Order",
					"production_item": chain.parts.ch,
					"bom_no": chain.boms.ch.name,
					"company": NCI_COMPANY,
					"qty": 1,
					"use_multi_level_bom": 0,
				}
			).insert(ignore_permissions=True)
			setattr(wo_bad, fieldname, bad_val)
			with self.assertRaises(expected_exc):
				wo_bad.submit()

		# 3. Already opted-in Draft PP stays consistent across get_sub_assembly_items & make_work_order
		#    even if global kill-switch is turned off afterward; amending a cancelled legacy PP stays legacy.
		pp_opted = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		pp_opted.append(
			"po_items",
			{
				"item_code": chain.parts.fgd,
				"bom_no": chain.boms.fgd.name,
				"planned_qty": 1,
				"warehouse": "Finished Goods - NCI",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp_opted.get_sub_assembly_items()
		pp_opted.insert(ignore_permissions=True)
		self.assertEqual(pp_opted.custom_use_operation_warehouses, 1)

		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_operation_warehouses", 0)
		pp_opted.get_sub_assembly_items()
		self.assertEqual(
			{r.production_item: r.fg_warehouse for r in pp_opted.sub_assembly_items}[chain.parts.gl],
			"W - Glossing - NCI",
		)
		pp_opted.save(ignore_permissions=True)
		pp_opted.submit()
		pp_opted.make_work_order()
		wo_gl_from_opted = frappe.get_doc(
			"Work Order",
			frappe.db.get_value(
				"Work Order", {"production_plan": pp_opted.name, "production_item": chain.parts.gl}, "name"
			),
		)
		self.assertEqual(wo_gl_from_opted.custom_use_operation_warehouses, 1)
		self.assertEqual(wo_gl_from_opted.wip_warehouse, "W - Glossing - NCI")

		# Cancelling and amending a legacy Production Plan stays legacy even after switch turns back ON
		pp_legacy_cancel = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		pp_legacy_cancel.append(
			"po_items",
			{
				"item_code": chain.parts.fgd,
				"bom_no": chain.boms.fgd.name,
				"planned_qty": 1,
				"warehouse": "Finished Goods - NCI",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp_legacy_cancel.insert(ignore_permissions=True)
		pp_legacy_cancel.submit()
		pp_legacy_cancel.cancel()

		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_operation_warehouses", 1)
		pp_amended = frappe.copy_doc(pp_legacy_cancel)
		pp_amended.amended_from = pp_legacy_cancel.name
		pp_amended.docstatus = 0
		pp_amended.get_sub_assembly_items()
		pp_amended.insert(ignore_permissions=True)
		self.assertEqual(pp_amended.custom_use_operation_warehouses, 0)
		self.assertEqual(
			{r.production_item: r.fg_warehouse for r in pp_amended.sub_assembly_items}[chain.parts.gl],
			"Work In Progress - NCI",
		)

		# 4. Multi-branch HA + NS OP-004-Charak tree resolves cleanly with use_multi_level_bom=1
		raw = _ensure_test_item("T-OPWH-T20-RAW", default_wh="Stores - NCI").name
		it_ch = _ensure_test_item("T-OPWH-T20-CH", item_group="SFA-CH", default_wh="Work In Progress - NCI").name
		it_ch_bu = _ensure_test_item("T-OPWH-T20-CHBU", default_wh="Work In Progress - NCI").name
		it_cn = _ensure_test_item("T-OPWH-T20-CN", item_group="SFA-CN", default_wh="Work In Progress - NCI").name
		it_cn_bu = _ensure_test_item("T-OPWH-T20-CNBU", default_wh="Work In Progress - NCI").name
		it_fg_mix = _ensure_test_item("T-OPWH-T20-FGMIX", default_wh="Finished Goods - NCI").name
		b_ch = _create_bom(it_ch, [{"item_code": raw}], operation="OP-004-Charak")
		b_ch_bu = _create_bom(it_ch_bu, [{"item_code": it_ch, "bom_no": b_ch.name}], operation="OP-005-Buffing")
		b_cn = _create_bom(it_cn, [{"item_code": raw}], operation="OP-004-Charak")
		b_cn_bu = _create_bom(it_cn_bu, [{"item_code": it_cn, "bom_no": b_cn.name}], operation="OP-005-Buffing")
		b_fg_mix = _create_bom(
			it_fg_mix,
			[{"item_code": it_ch_bu, "bom_no": b_ch_bu.name}, {"item_code": it_cn_bu, "bom_no": b_cn_bu.name}],
			operation=None,
		)
		wo_mix_multi = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": it_fg_mix,
				"bom_no": b_fg_mix.name,
				"company": NCI_COMPANY,
				"qty": 1,
				"use_multi_level_bom": 1,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(wo_mix_multi.custom_use_operation_warehouses, 1)
		self.assertEqual(wo_mix_multi.wip_warehouse, "Work In Progress - NCI")
		self.assertEqual(wo_mix_multi.fg_warehouse, "Finished Goods - NCI")

		# 5. OP-004-Charak NS (SFA-CN) end-to-end inside Production Plan + multi-subassembly SE + SE cancel pool restore
		_receive_stock(raw, "Stores - NCI", 40.0)
		pp_mix = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCI_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"sub_assembly_warehouse": "Work In Progress - NCI",
			}
		)
		pp_mix.append(
			"po_items",
			{
				"item_code": it_fg_mix,
				"bom_no": b_fg_mix.name,
				"planned_qty": 4,
				"warehouse": "Finished Goods - NCI",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp_mix.get_sub_assembly_items()
		self.assertEqual(
			{r.production_item: r.fg_warehouse for r in pp_mix.sub_assembly_items},
			{
				it_ch_bu: "W - Buffing - NCI",
				it_ch: "W - Charak HA - NCI",
				it_cn_bu: "W - Buffing - NCI",
				it_cn: "W - Charak NS - NCI",
			},
		)
		pp_mix.insert(ignore_permissions=True)
		pp_mix.submit()
		pp_mix.make_work_order()
		mix_wos = {
			w.production_item: frappe.get_doc("Work Order", w.name)
			for w in frappe.get_all("Work Order", filters={"production_plan": pp_mix.name}, fields=["name", "production_item"])
		}
		self.assertEqual(mix_wos[it_cn].wip_warehouse, "W - Charak NS - NCI")
		self.assertEqual(mix_wos[it_cn_bu].required_items[0].source_warehouse, "W - Charak NS - NCI")

		for stage_item in (it_ch, it_ch_bu, it_cn, it_cn_bu):
			wo_s = mix_wos[stage_item]
			wo_s.submit()
			se_t = frappe.get_doc(make_stock_entry(wo_s.name, "Material Transfer for Manufacture", 4.0))
			se_t.insert(ignore_permissions=True)
			se_t.submit()
			_complete_job_cards(wo_s.name, 4.0)
			se_m = frappe.get_doc(make_stock_entry(wo_s.name, "Manufacture", 4.0))
			se_m.insert(ignore_permissions=True)
			se_m.submit()

		wo_fg_mix = mix_wos[it_fg_mix]
		wo_fg_mix.submit()
		# First multi-subassembly SE drawing 2 of BOTH it_ch_bu and it_cn_bu simultaneously succeeds (remaining=2)
		se_fg_2 = frappe.get_doc(make_stock_entry(wo_fg_mix.name, "Material Transfer for Manufacture", 2.0))
		se_fg_2.insert(ignore_permissions=True)
		se_fg_2.submit()
		# Drawing 3 exceeds remaining 2 -> blocked; cancelling se_fg_2 restores pool to 4 -> drawing 3 succeeds!
		with self.assertRaises(frappe.ValidationError):
			se_fg_3_fail = frappe.get_doc(make_stock_entry(wo_fg_mix.name, "Material Transfer for Manufacture", 3.0))
			se_fg_3_fail.insert(ignore_permissions=True)
		se_fg_2.cancel()
		se_fg_3_ok = frappe.get_doc(make_stock_entry(wo_fg_mix.name, "Material Transfer for Manufacture", 3.0))
		se_fg_3_ok.insert(ignore_permissions=True)
		se_fg_3_ok.submit()

		# Cancelling downstream MTM + upstream Manufacture removes upstream output from pool
		se_fg_3_ok.cancel()
		upstream_mfg_se = frappe.get_doc(
			"Stock Entry",
			frappe.db.get_value(
				"Stock Entry",
				{"work_order": mix_wos[it_cn_bu].name, "purpose": "Manufacture", "docstatus": 1},
				"name",
			),
		)
		upstream_mfg_se.cancel()
		se_fg_1_fail = frappe.get_doc(make_stock_entry(wo_fg_mix.name, "Material Transfer for Manufacture", 1.0))
		for row in se_fg_1_fail.items:
			row.allow_zero_valuation_rate = 1
		with self.assertRaisesRegex(frappe.ValidationError, "available from upstream Work Order"):
			se_fg_1_fail.insert(ignore_permissions=True)

		# 6. CustomProductionPlan NCIL isolation check
		ncil_raw = _ensure_test_item("T-OPWH-T20-NCIL-RAW").name
		ncil_sub = _ensure_test_item("T-OPWH-T20-NCIL-SUB").name
		ncil_fg = _ensure_test_item("T-OPWH-T20-NCIL-FG").name
		b_ncil_sub = _create_bom(ncil_sub, [{"item_code": ncil_raw}], company=NCIL_COMPANY, operation="OP-001-Pressing")
		b_ncil_fg = _create_bom(ncil_fg, [{"item_code": ncil_sub, "bom_no": b_ncil_sub.name}], company=NCIL_COMPANY)
		pp_ncil = frappe.get_doc(
			{
				"doctype": "Production Plan",
				"company": NCIL_COMPANY,
				"get_items_from": "",
				"posting_date": nowdate(),
				"sub_assembly_warehouse": "Work In Progress - NCIL",
			}
		)
		pp_ncil.append(
			"po_items",
			{
				"item_code": ncil_fg,
				"bom_no": b_ncil_fg.name,
				"planned_qty": 1,
				"warehouse": "Finished Goods - NCIL",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp_ncil.get_sub_assembly_items()
		pp_ncil.insert(ignore_permissions=True)
		self.assertEqual(pp_ncil.custom_use_operation_warehouses, 0)
		self.assertEqual(pp_ncil.sub_assembly_items[0].fg_warehouse, "Work In Progress - NCIL")
		pp_ncil.submit()
		pp_ncil.make_work_order()
		for w in frappe.get_all("Work Order", filters={"production_plan": pp_ncil.name}, fields=["custom_use_operation_warehouses"]):
			self.assertEqual(w.custom_use_operation_warehouses, 0)

		# 7. validate_operation_doc & validate_manufacturing_settings_doc validations
		op_copy = frappe.copy_doc(frappe.get_doc("Operation", "OP-004-Charak"))
		op_copy.name = "T-OPWH-T20-OP-DUP"
		op_copy.append("custom_family_warehouses", {"product_family": "HA", "warehouse": "W - Charak HA - NCI"})
		with self.assertRaises(InvalidOperationWarehouseError):
			op_copy.insert(ignore_permissions=True)

		op_mixed = frappe.get_doc(
			{
				"doctype": "Operation",
				"name": "T-OPWH-T20-OP-MIXED",
				"custom_family_warehouses": [
					{"product_family": "HA", "warehouse": "W - Charak HA - NCI"},
					{"product_family": "NS", "warehouse": "Stores - NCIL"},
				],
			}
		)
		with self.assertRaises(InvalidOperationWarehouseError):
			op_mixed.insert(ignore_permissions=True)

		op_group_fam = frappe.get_doc(
			{
				"doctype": "Operation",
				"name": "T-OPWH-T20-OP-GRP",
				"custom_family_warehouses": [
					{"product_family": "HA", "warehouse": "All Warehouses - NCI"},
				],
			}
		)
		with self.assertRaises(InvalidOperationWarehouseError):
			op_group_fam.insert(ignore_permissions=True)

		op_empty = frappe.get_doc({"doctype": "Operation", "name": "T-OPWH-T20-OP-EMPTY"}).insert(
			ignore_permissions=True
		)
		b_no_op_wh = _create_bom(it_ch, [{"item_code": raw}], operation=op_empty.name, submit=False)
		with self.assertRaises(MissingOperationWarehouseError):
			resolve_work_order_warehouses(
				frappe._dict(
					{"company": NCI_COMPANY, "bom_no": b_no_op_wh.name, "production_item": it_ch, "use_multi_level_bom": 0}
				)
			)

		ms = frappe.get_single("Manufacturing Settings")
		ms.append("custom_op_warehouse_companies", {"company": NCI_COMPANY, "enabled": 1})
		with self.assertRaises(InvalidOperationWarehouseError):
			ms.save(ignore_permissions=True)
