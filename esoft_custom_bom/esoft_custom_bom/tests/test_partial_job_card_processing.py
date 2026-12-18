# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
from erpnext.manufacturing.doctype.job_card.job_card import make_stock_entry as erpnext_jc_make_stock_entry
from erpnext.manufacturing.doctype.work_order.work_order import (
	make_job_card,
	make_stock_entry as wo_make_stock_entry,
)
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, flt, nowdate

from esoft_custom_bom.esoft_custom_bom.tests.test_operation_warehouses import (
	NCIL_COMPANY,
	_create_bom,
	_ensure_test_item,
	_receive_stock,
)
from esoft_custom_bom.overrides.job_card import (
	get_job_card_transfer_items,
	get_partial_transfer_context,
	make_stock_entry as custom_jc_make_stock_entry,
	make_stock_entry_for_partial_qty,
)
from esoft_custom_bom.manufacturing.setup import (
	NCI_COMPANY,
	ensure_nci_activation_config,
	ensure_nci_operation_mappings,
	ensure_nci_warehouses,
)

_PARTIAL_TIME_SEQ = 0


def _fill_and_submit_jc(
	jc_name: str,
	completed_qty: float,
	*,
	process_loss_qty: float = 0.0,
	use_complete_dialog_api: bool = False,
	submit: bool = True,
):
	global _PARTIAL_TIME_SEQ
	_PARTIAL_TIME_SEQ += 1
	start_dt = add_to_date("2099-01-01 08:00:00", hours=_PARTIAL_TIME_SEQ, as_string=True)
	end_dt = add_to_date("2099-01-01 08:20:00", hours=_PARTIAL_TIME_SEQ, as_string=True)
	emp = frappe.db.get_value("Employee", {"status": "Active", "company": NCI_COMPANY}, "name") or frappe.db.get_value(
		"Employee", {"status": "Active"}, "name"
	)

	jc = frappe.get_doc("Job Card", jc_name)
	if use_complete_dialog_api:
		jc.append(
			"time_logs",
			{"from_time": start_dt, "completed_qty": 0.0, "employee": emp},
		)
		jc.save(ignore_permissions=True)
		jc.complete_job_card(
			qty=completed_qty,
			process_loss_qty=process_loss_qty,
			for_quantity=jc.for_quantity,
			end_time=end_dt,
		)
		jc.reload()
	else:
		jc.append(
			"time_logs",
			{
				"from_time": start_dt,
				"to_time": end_dt,
				"time_in_mins": 20,
				"completed_qty": completed_qty,
				"employee": emp,
			},
		)
		jc.process_loss_qty = process_loss_qty
		jc.save(ignore_permissions=True)

	if submit and flt(jc.total_completed_qty) + flt(jc.process_loss_qty) >= flt(jc.for_quantity):
		jc.submit()
		jc.reload()
	return jc


class TestPartialJobCardProcessing(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		ensure_nci_warehouses()
		ensure_nci_operation_mappings()
		ensure_nci_activation_config()
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_operation_warehouses", 1)
		frappe.db.set_single_value("Manufacturing Settings", "custom_enable_manual_wo_op_warehouses", 1)

	def _build_buffing_anodising_glossing_chain(self, prefix: str, *, stic_ratio: float = 1.0):
		raw_ch = _ensure_test_item(f"{prefix}-CH0", item_group="SFA-CH", default_wh="W - Charak HA - NCI").name
		raw_stic = _ensure_test_item(f"{prefix}-CON-STIC", default_wh="Stores - NCI").name
		it_bu = _ensure_test_item(f"{prefix}-BU0", default_wh="Work In Progress - NCI").name
		it_an = _ensure_test_item(f"{prefix}-AN0", default_wh="Work In Progress - NCI").name
		it_gl = _ensure_test_item(f"{prefix}-GL0", default_wh="Work In Progress - NCI").name
		for it_code in (it_bu, it_an, it_gl):
			frappe.db.set_value("Item", it_code, "valuation_rate", 100.0)

		b_bu = _create_bom(it_bu, [{"item_code": raw_ch}], operation="OP-005-Buffing")
		b_an = _create_bom(
			it_an,
			[
				{"item_code": it_bu, "bom_no": b_bu.name, "qty": 1},
				{"item_code": raw_stic, "qty": stic_ratio},
			],
			operation="OP-006-Anodising",
		)
		b_gl = _create_bom(it_gl, [{"item_code": it_an, "bom_no": b_an.name}], operation="OP-008-Glossing")

		return frappe._dict(
			parts=frappe._dict(ch=raw_ch, stic=raw_stic, bu=it_bu, an=it_an, gl=it_gl),
			boms=frappe._dict(bu=b_bu, an=b_an, gl=b_gl),
		)

	def _create_pp_with_job_card_wos(self, chain, qty: float = 10.0) -> dict[str, "frappe.model.document.Document"]:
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
				"item_code": chain.parts.gl,
				"bom_no": chain.boms.gl.name,
				"planned_qty": qty,
				"warehouse": "W - Glossing - NCI",
				"planned_start_date": "2026-12-01 08:00:00",
			},
		)
		pp.get_sub_assembly_items()
		pp.insert(ignore_permissions=True)
		pp.submit()
		pp.make_work_order()

		wos = {}
		for r in frappe.get_all("Work Order", filters={"production_plan": pp.name}, fields=["name", "production_item"]):
			wo = frappe.get_doc("Work Order", r.name)
			wo.transfer_material_against = "Job Card"
			wo.save(ignore_permissions=True)
			wo.submit()
			wos[r.production_item] = wo
		return wos

	def _make_next_jc(self, wo, qty: float):
		existing = frappe.db.get_value("Job Card", {"work_order": wo.name, "docstatus": 0}, "name")
		if existing:
			return frappe.get_doc("Job Card", existing)
		wo.reload()
		op_row = wo.operations[0]
		make_job_card(
			wo.name,
			[
				{
					"name": op_row.name,
					"operation": op_row.operation,
					"qty": qty,
					"pending_qty": flt(wo.qty) - flt(op_row.completed_qty) - flt(op_row.process_loss_qty),
					"batch_size": op_row.batch_size,
					"sequence_id": op_row.sequence_id,
					"skip_material_transfer": op_row.skip_material_transfer,
					"backflush_from_wip_warehouse": op_row.backflush_from_wip_warehouse,
					"time_in_mins": op_row.time_in_mins,
				}
			],
			parent_bom=wo.bom_no,
		)
		jc_name = frappe.db.get_value("Job Card", {"work_order": wo.name, "docstatus": 0}, "name")
		return frappe.get_doc("Job Card", jc_name)

	def _run_jc_mtm(self, jc_name: str, qty: float | None = None):
		se = frappe.get_doc(custom_jc_make_stock_entry(jc_name, qty=qty))
		se.insert(ignore_permissions=True)
		se.submit()
		return se

	def _run_wo_finish(self, wo_name: str, qty: float):
		se = frappe.get_doc(wo_make_stock_entry(wo_name, "Manufacture", qty))
		se.insert(ignore_permissions=True)
		se.submit()
		return se

	def test_01_and_02_partial_batch_4_then_6_across_anodising_and_glossing(self):
		"""
		Mandatory tests 1, 2, 3, 6, 7:
		- WO qty = 10 across OP-005 Buffing -> OP-006 Anodising (mixed BU0 + Stores CON-STIC) -> OP-008 Glossing.
		- First batch 4: proportional mixed transfer, 4 completed, 6 pending (0 process loss), Glossing draws only 4.
		- Second batch 6: remaining 6 completes AN and GL to 10/10 without losing warehouse mappings.
		"""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-01", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 40.0)

		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu = wos[chain.parts.bu]
		wo_an = wos[chain.parts.an]
		wo_gl = wos[chain.parts.gl]

		# Confirm mixed-source OP-006 Anodising preserves NULL header source_warehouse and per-row sources
		self.assertIsNone(wo_an.source_warehouse)
		self.assertEqual(wo_an.wip_warehouse, "W - Anodising - NCI")
		self.assertEqual(wo_an.fg_warehouse, "W - Anodising - NCI")
		self.assertEqual(
			{r.item_code: r.source_warehouse for r in wo_an.required_items},
			{chain.parts.bu: "W - Buffing - NCI", chain.parts.stic: "Stores - NCI"},
		)
		self.assertEqual(wo_gl.source_warehouse, "W - Anodising - NCI")
		self.assertEqual(wo_gl.wip_warehouse, "W - Glossing - NCI")
		self.assertEqual(wo_gl.fg_warehouse, "W - Glossing - NCI")

		# Batch 1 at Buffing: produce 4 units into W - Buffing - NCI
		jc_bu_1 = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu_1, qty=4.0)
		_fill_and_submit_jc(jc_bu_1, 4.0)
		self._run_wo_finish(wo_bu.name, 4.0)

		# Attempting Anodising transfer > available upstream (5 > 4) fails upstream guard
		jc_an_1 = frappe.db.get_value("Job Card", {"work_order": wo_an.name, "docstatus": 0}, "name")
		se_an_over = frappe.get_doc(custom_jc_make_stock_entry(jc_an_1, qty=5.0))
		with self.assertRaisesRegex(frappe.ValidationError, "eligible based on upstream completed good quantity"):
			se_an_over.insert(ignore_permissions=True)

		# Anodising batch 1 MTM for 4: mixed sources preserved, CON-STIC scaled 4 * 2 = 8
		se_an_mtm_1 = self._run_jc_mtm(jc_an_1, qty=4.0)
		self.assertEqual(flt(se_an_mtm_1.fg_completed_qty), 4.0)
		by_code = {r.item_code: r for r in se_an_mtm_1.items}
		self.assertEqual(flt(by_code[chain.parts.bu].qty), 4.0)
		self.assertEqual(by_code[chain.parts.bu].s_warehouse, "W - Buffing - NCI")
		self.assertEqual(by_code[chain.parts.bu].t_warehouse, "W - Anodising - NCI")
		self.assertEqual(flt(by_code[chain.parts.stic].qty), 8.0)
		self.assertEqual(by_code[chain.parts.stic].s_warehouse, "Stores - NCI")
		self.assertEqual(by_code[chain.parts.stic].t_warehouse, "W - Anodising - NCI")

		# Before Anodising finishes Manufacture, Glossing cannot draw 4 (produced_qty == 0)
		jc_gl_1 = frappe.db.get_value("Job Card", {"work_order": wo_gl.name, "docstatus": 0}, "name")
		se_gl_early = frappe.get_doc(custom_jc_make_stock_entry(jc_gl_1, qty=4.0))
		with self.assertRaisesRegex(frappe.ValidationError, "eligible based on upstream completed good quantity"):
			se_gl_early.insert(ignore_permissions=True)

		# Complete partial 4 via complete_job_card API: remainder 6 stays pending, 0 process loss
		jc_an_1_doc = _fill_and_submit_jc(jc_an_1, 4.0, process_loss_qty=0.0, use_complete_dialog_api=True)
		self.assertEqual(flt(jc_an_1_doc.for_quantity), 10.0)
		self.assertEqual(flt(jc_an_1_doc.total_completed_qty), 4.0)
		self.assertEqual(flt(jc_an_1_doc.process_loss_qty), 0.0)
		self.assertEqual(jc_an_1_doc.status, "Work In Progress")
		self.assertEqual({r.item_code: flt(r.required_qty) for r in jc_an_1_doc.items}, {chain.parts.bu: 10.0, chain.parts.stic: 20.0})

		wo_an.reload()
		self.assertTrue(wo_an.show_create_job_card_button())
		self.assertEqual(flt(wo_an.custom_total_completed_qty), 4.0)
		self.assertEqual(flt(wo_an.operations[0].process_loss_qty), 0.0)
		self.assertEqual(wo_an.operations[0].status, "Pending")

		# Finish batch 1 (4) on OP-006 Anodising
		self._run_wo_finish(wo_an.name, 4.0)
		wo_an.reload()
		self.assertEqual(flt(wo_an.produced_qty), 4.0)
		self.assertEqual(flt(wo_an.process_loss_qty), 0.0)
		self.assertNotEqual(wo_an.status, "Completed")

		# Glossing can draw 4 (but not 5) from W - Anodising - NCI -> W - Glossing - NCI
		se_gl_over = frappe.get_doc(custom_jc_make_stock_entry(jc_gl_1, qty=5.0))
		with self.assertRaisesRegex(frappe.ValidationError, "eligible based on upstream completed good quantity"):
			se_gl_over.insert(ignore_permissions=True)

		se_gl_mtm_1 = self._run_jc_mtm(jc_gl_1, qty=4.0)
		self.assertEqual(se_gl_mtm_1.items[0].s_warehouse, "W - Anodising - NCI")
		expected_gl_wh = frappe.db.get_value(
			"Warehouse",
			{"custom_operation": "OP-008-Glossing", "company": wo_gl.company, "disabled": 0, "is_group": 0},
			"name",
		) or "W - Glossing - NCI"
		self.assertEqual(se_gl_mtm_1.items[0].t_warehouse, expected_gl_wh)
		_fill_and_submit_jc(jc_gl_1, 4.0)
		self._run_wo_finish(wo_gl.name, 4.0)

		# Batch 2 (remaining 6): Buffing -> Anodising -> Glossing
		jc_bu_2 = self._make_next_jc(wo_bu, 6.0)
		self.assertEqual(flt(jc_bu_2.for_quantity), 10.0)
		self._run_jc_mtm(jc_bu_2.name, qty=6.0)
		_fill_and_submit_jc(jc_bu_2.name, 6.0)
		self._run_wo_finish(wo_bu.name, 6.0)

		jc_an_2 = self._make_next_jc(wo_an, 6.0)
		self.assertEqual(flt(jc_an_2.for_quantity), 10.0)
		se_an_mtm_2 = self._run_jc_mtm(jc_an_2.name, qty=6.0)
		by_code_2 = {r.item_code: r for r in se_an_mtm_2.items}
		self.assertEqual(flt(by_code_2[chain.parts.bu].qty), 6.0)
		self.assertEqual(flt(by_code_2[chain.parts.stic].qty), 12.0)

		# Transferring 6 into Anodising WIP does NOT yet increase produced_qty; Glossing still blocked before Finish
		jc_gl_2 = self._make_next_jc(wo_gl, 6.0)
		se_gl_before_an_finish = frappe.get_doc(custom_jc_make_stock_entry(jc_gl_2.name, qty=6.0))
		with self.assertRaisesRegex(frappe.ValidationError, "eligible based on upstream completed good quantity"):
			se_gl_before_an_finish.insert(ignore_permissions=True)

		jc_an_2.reload()
		jc_an_2.append("time_logs", {"from_time": "2099-04-01 12:00:00", "completed_qty": 0.0})
		jc_an_2.complete_job_card(qty=6.0, process_loss_qty=0.0, end_time="2099-04-01 12:20:00", auto_submit=1)
		self._run_wo_finish(wo_an.name, 6.0)
		wo_an.reload()
		self.assertEqual(flt(wo_an.produced_qty), 10.0)
		self.assertEqual(flt(wo_an.process_loss_qty), 0.0)
		self.assertEqual(wo_an.status, "Completed")
		self.assertEqual(
			{r.item_code: flt(r.transferred_qty) for r in wo_an.required_items},
			{chain.parts.bu: 10.0, chain.parts.stic: 20.0},
		)

		self._run_jc_mtm(jc_gl_2.name, qty=6.0)
		_fill_and_submit_jc(jc_gl_2.name, 6.0)
		self._run_wo_finish(wo_gl.name, 6.0)
		wo_gl.reload()
		self.assertEqual(flt(wo_gl.produced_qty), 10.0)
		self.assertEqual(wo_gl.status, "Completed")

	def test_03_pretransferred_consumables_and_wip_no_duplicate_transfers(self):
		"""
		Mandatory tests 4 & 6:
		- Sub-case A: Pre-transfer full 20 Stores consumables + 4 Buffing SFG in batch 1;
		  batch 2 (`qty=6`) requests only 6 BU0 and 0 CON-STIC (no duplicate transfer), and rejects manual duplicate CON-STIC.
		- Sub-case B: Full 10 BU0 + 20 CON-STIC transferred upfront on JC-1, JC-1 submits 4;
		  JC-2 (`qty=6`) detects all WIP covered (`all_transferred_in_wip=True`), blocks duplicate MTM,
		  and submits cleanly using Work Order WIP coverage (while unbacked JC-2 submission is still blocked).
		"""
		# Sub-case A: Full Stores consumables issued in Batch 1, SFG split 4 + 6
		chain_a = self._build_buffing_anodising_glossing_chain("T-PJC-03A", stic_ratio=2.0)
		_receive_stock(chain_a.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain_a.parts.stic, "Stores - NCI", 40.0)
		wos_a = self._create_pp_with_job_card_wos(chain_a, qty=10.0)
		wo_bu_a, wo_an_a = wos_a[chain_a.parts.bu], wos_a[chain_a.parts.an]

		jc_bu_a = frappe.db.get_value("Job Card", {"work_order": wo_bu_a.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu_a, qty=10.0)
		_fill_and_submit_jc(jc_bu_a, 10.0)
		self._run_wo_finish(wo_bu_a.name, 10.0)

		jc_an_a1 = frappe.db.get_value("Job Card", {"work_order": wo_an_a.name, "docstatus": 0}, "name")
		se_mtm_a1 = frappe.get_doc(custom_jc_make_stock_entry(jc_an_a1, qty=4.0))
		for row in se_mtm_a1.items:
			if row.item_code == chain_a.parts.stic:
				row.qty = 20.0  # Issue full consumable lot from Stores upfront for Batch 1+2
		se_mtm_a1.insert(ignore_permissions=True)
		se_mtm_a1.submit()

		_fill_and_submit_jc(jc_an_a1, 4.0)
		self._run_wo_finish(wo_an_a.name, 4.0)

		# Also verify that if CON-STIC hadn't been transferred, insufficient WIP still blocks submit; here 20 is in WIP
		jc_an_a2 = self._make_next_jc(wo_an_a, 6.0)
		ctx_a2 = get_partial_transfer_context(jc_an_a2.name)
		self.assertFalse(ctx_a2["all_transferred_in_wip"])
		plan_by_item = {r["item_code"]: r["qty_to_transfer"] for r in ctx_a2["items"]}
		self.assertEqual(plan_by_item, {chain_a.parts.bu: 6.0, chain_a.parts.stic: 0.0})

		se_mtm_a2 = frappe.get_doc(custom_jc_make_stock_entry(jc_an_a2.name, qty=6.0))
		self.assertEqual(len(se_mtm_a2.items), 1)
		self.assertEqual(se_mtm_a2.items[0].item_code, chain_a.parts.bu)
		self.assertEqual(flt(se_mtm_a2.items[0].qty), 6.0)
		self.assertEqual(se_mtm_a2.items[0].s_warehouse, "W - Buffing - NCI")
		self.assertEqual(se_mtm_a2.items[0].t_warehouse, "W - Anodising - NCI")

		# Attempting to manually append duplicate CON-STIC row must fail over-transfer validation
		stic_jci = next(r.name for r in jc_an_a2.items if r.item_code == chain_a.parts.stic)
		se_dup = frappe.copy_doc(se_mtm_a2)
		se_dup.append(
			"items",
			{
				"item_code": chain_a.parts.stic,
				"qty": 12.0,
				"s_warehouse": "Stores - NCI",
				"t_warehouse": "W - Anodising - NCI",
				"job_card_item": stic_jci,
				"uom": "Nos",
				"stock_uom": "Nos",
				"conversion_factor": 1.0,
			},
		)
		with self.assertRaisesRegex(frappe.ValidationError, "already transferred to WIP"):
			se_dup.insert(ignore_permissions=True)

		se_mtm_a2.insert(ignore_permissions=True)
		se_mtm_a2.submit()
		_fill_and_submit_jc(jc_an_a2.name, 6.0)
		self._run_wo_finish(wo_an_a.name, 6.0)

		wo_an_a.reload()
		self.assertEqual(flt(wo_an_a.produced_qty), 10.0)
		self.assertEqual(
			{r.item_code: flt(r.transferred_qty) for r in wo_an_a.required_items},
			{chain_a.parts.bu: 10.0, chain_a.parts.stic: 20.0},
		)

		# Sub-case B: All materials transferred upfront on JC-1, then processed in 4 + 6 batches
		chain_b = self._build_buffing_anodising_glossing_chain("T-PJC-03B", stic_ratio=2.0)
		_receive_stock(chain_b.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain_b.parts.stic, "Stores - NCI", 40.0)
		wos_b = self._create_pp_with_job_card_wos(chain_b, qty=10.0)
		wo_bu_b, wo_an_b = wos_b[chain_b.parts.bu], wos_b[chain_b.parts.an]

		jc_bu_b = frappe.db.get_value("Job Card", {"work_order": wo_bu_b.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu_b, qty=10.0)
		_fill_and_submit_jc(jc_bu_b, 10.0)
		self._run_wo_finish(wo_bu_b.name, 10.0)

		jc_an_b1 = frappe.db.get_value("Job Card", {"work_order": wo_an_b.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_an_b1, qty=10.0)
		_fill_and_submit_jc(jc_an_b1, 4.0)

		jc_an_b2 = self._make_next_jc(wo_an_b, 6.0)
		ctx_b2 = get_partial_transfer_context(jc_an_b2.name)
		self.assertEqual(flt(ctx_b2["max_transferable_qty"]), 0.0)
		self.assertEqual(flt(ctx_b2["items"][0]["qty_to_transfer"]), 0.0)
		with self.assertRaisesRegex(frappe.ValidationError, "only .* units are pending"):
			custom_jc_make_stock_entry(jc_an_b2.name, qty=6.0)

		# Submitting JC-2 without duplicate MTM succeeds because WO WIP covers it
		_fill_and_submit_jc(jc_an_b2.name, 6.0, use_complete_dialog_api=True)
		self._run_wo_finish(wo_an_b.name, 6.0)
		wo_an_b.reload()
		self.assertEqual(flt(wo_an_b.produced_qty), 6.0)
		self.assertEqual(
			{r.item_code: flt(r.transferred_qty) for r in wo_an_b.required_items},
			{chain_b.parts.bu: 10.0, chain_b.parts.stic: 20.0},
		)

	def test_04_transfer_and_completion_guards_and_qty_consistency(self):
		"""
		Mandatory tests 4 & 5:
		- Mismatched `fg_completed_qty` vs Stock Entry row `qty` (historical PO-JOB00104 bug) is rejected.
		- Single-JC partial transfers (4 + 3 + 3) reconcile properly on same Draft JC.
		- Missing CON-STIC transfer blocks Anodising JC submission.
		- Transferring, completing, or manufacturing beyond WO qty (10) is blocked despite 5000% setting.
		"""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-04", stic_ratio=1.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 20.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu, wo_an = wos[chain.parts.bu], wos[chain.parts.an]

		jc_bu = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu, qty=10.0)
		_fill_and_submit_jc(jc_bu, 10.0)
		self._run_wo_finish(wo_bu.name, 10.0)

		jc_an_1 = frappe.db.get_value("Job Card", {"work_order": wo_an.name, "docstatus": 0}, "name")

		# 1. PO-JOB00104 regression: reducing item qty without lowering fg_completed_qty must fail
		se_mismatch = frappe.get_doc(custom_jc_make_stock_entry(jc_an_1, qty=10.0))
		for row in se_mismatch.items:
			if row.item_code == chain.parts.bu:
				row.qty = 4.0
		with self.assertRaisesRegex(frappe.ValidationError, "exceeds the batch quantity"):
			se_mismatch.insert(ignore_permissions=True)

		# 2. Missing consumable (CON-STIC) must fail MTM consistency / JC completion check
		se_only_bu = frappe.get_doc(custom_jc_make_stock_entry(jc_an_1, qty=4.0))
		se_only_bu.items = [r for r in se_only_bu.items if r.item_code == chain.parts.bu]
		with self.assertRaisesRegex(frappe.ValidationError, "exceeds the batch quantity"):
			se_only_bu.insert(ignore_permissions=True)

		# 3. Same Draft JC split MTM: 4 + 3 = 7 transferred, verify get_job_card_transfer_items helper scales to remaining 3
		self._run_jc_mtm(jc_an_1, qty=4.0)
		self._run_jc_mtm(jc_an_1, qty=3.0)
		jc_an_1_doc = frappe.get_doc("Job Card", jc_an_1)
		self.assertEqual(flt(jc_an_1_doc.transferred_qty), 7.0)
		recalc = {r["item_code"]: r["qty_to_transfer"] for r in get_job_card_transfer_items(jc_an_1, 3.0)}
		self.assertEqual(recalc, {chain.parts.bu: 3.0, chain.parts.stic: 3.0})

		# Cannot transfer 4 when only 3 pending on JC (7 + 4 = 11 > 10)
		with self.assertRaisesRegex(frappe.ValidationError, "only.*3"):
			custom_jc_make_stock_entry(jc_an_1, qty=4.0)

		# Complete only 4 on JC-1 (leaving 3 uncompleted in WIP) and Finish 4 first
		_fill_and_submit_jc(jc_an_1, 4.0, use_complete_dialog_api=True)
		self._run_wo_finish(wo_an.name, 4.0)

		# Cannot create a second Job Card for 7 via Work Order OR directly (> remaining 6 out of 10)
		wo_an.reload()
		op_row_an = wo_an.operations[0]
		with self.assertRaisesRegex(frappe.ValidationError, "cannot exceed Work Order quantity"):
			make_job_card(
				wo_an.name,
				[{"name": op_row_an.name, "operation": op_row_an.operation, "qty": 7.0, "pending_qty": 10.0}],
			)

		jc_an_2 = self._make_next_jc(wo_an, 6.0)
		jc_extra_direct = frappe.copy_doc(jc_an_2)
		jc_extra_direct.time_logs = []
		jc_extra_direct.custom_partial_completion_logs = []
		jc_extra_direct.total_completed_qty = 0.0
		jc_extra_direct.pending_qty = 1.0
		jc_extra_direct.for_quantity = 1.0
		with self.assertRaisesRegex(frappe.ValidationError, "cannot exceed Work Order quantity"):
			jc_extra_direct.insert(ignore_permissions=True)

		# Unbacked JC-2 (6) with only 7 in WIP (total 4+6=10 > 7) must still be blocked
		with self.assertRaisesRegex(frappe.ValidationError, "have been transferred for manufacturing"):
			jc_an_2.reload()
			jc_an_2.append("time_logs", {"from_time": "2099-04-01 12:00:00", "completed_qty": 0.0})
			jc_an_2.complete_job_card(qty=6.0, process_loss_qty=0.0, end_time="2099-04-01 12:20:00", auto_submit=1)

		# Over-transfer beyond remaining 6 on JC-2 must be blocked even with 5000% overproduction setting
		with self.assertRaisesRegex(frappe.ValidationError, "only.*3"):
			custom_jc_make_stock_entry(jc_an_2.name, qty=7.0)

		# For Batch 2 (qty=6), only the remaining 3 needed from upstream/Stores are transferred (3 already in WIP!)
		se_an_mtm_last = frappe.get_doc(custom_jc_make_stock_entry(jc_an_2.name, qty=3.0))
		self.assertEqual({r.item_code: flt(r.qty) for r in se_an_mtm_last.items}, {chain.parts.bu: 3.0, chain.parts.stic: 3.0})
		se_an_mtm_last.insert(ignore_permissions=True)
		se_an_mtm_last.submit()
		jc_an_2.reload()
		jc_an_2.append("time_logs", {"from_time": "2099-04-01 12:00:00", "completed_qty": 0.0})
		jc_an_2.complete_job_card(qty=6.0, process_loss_qty=0.0, end_time="2099-04-01 12:20:00", auto_submit=1)

		# Attempting to manufacture 7 when 4 already produced (4+7=11 > 10) must be blocked by WO cap
		with self.assertRaisesRegex(frappe.ValidationError, "cannot exceed Work Order quantity"):
			self._run_wo_finish(wo_an.name, 7.0)

		# Finishing remaining 6 succeeds; further manufacture past 10 is blocked
		self._run_wo_finish(wo_an.name, 6.0)
		with self.assertRaises(frappe.ValidationError):
			self._run_wo_finish(wo_an.name, 1.0)

	def test_05_genuine_process_loss_partial_and_subsequent_batch(self):
		"""
		Mandatory test 8:
		- Batch 1: 4 transferred, 3 completed + 1 genuine process_loss_qty -> JC-1 shrinks to 4, 6 remain pending.
		- Manufacture SE-1 accounts for 1 loss (produced=3, process_loss=1).
		- Batch 2: 6 transferred, 6 completed + 0 loss -> SE-2 keeps process_loss_qty=0 (no double loss!), produced=9 total.
		"""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-05", stic_ratio=1.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 20.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu, wo_an, wo_gl = wos[chain.parts.bu], wos[chain.parts.an], wos[chain.parts.gl]

		jc_bu = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu, qty=10.0)
		_fill_and_submit_jc(jc_bu, 10.0)
		self._run_wo_finish(wo_bu.name, 10.0)

		# Batch 1 at Anodising: transfer 4, record completed=3 + genuine loss=1
		jc_an_1 = frappe.db.get_value("Job Card", {"work_order": wo_an.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_an_1, qty=4.0)
		jc_an_1_doc = frappe.get_doc("Job Card", jc_an_1)
		jc_an_1_doc.append("time_logs", {"from_time": "2025-12-05 09:00:00", "completed_qty": 0.0})
		jc_an_1_doc.complete_job_card(qty=3.0, process_loss_qty=1.0, end_time="2025-12-05 09:20:00", auto_submit=0)
		jc_an_1_doc.reload()
		self.assertEqual(flt(jc_an_1_doc.for_quantity), 10.0)
		self.assertEqual(flt(jc_an_1_doc.total_completed_qty), 3.0)
		self.assertEqual(flt(jc_an_1_doc.process_loss_qty), 1.0)

		wo_an.reload()
		self.assertEqual(flt(wo_an.custom_total_completed_qty), 3.0)
		self.assertEqual(flt(jc_an_1_doc.process_loss_qty), 1.0)
		self.assertEqual(wo_an.operations[0].status, "Pending")

		# Manufacture SE-1 for 4 carries the 1 process loss -> produced = 3, loss = 1
		se_an_mfg_1 = self._run_wo_finish(wo_an.name, 3.0)
		self.assertEqual(flt(se_an_mfg_1.process_loss_qty), 0.0)
		wo_an.reload()
		self.assertEqual(flt(wo_an.produced_qty), 3.0)
		self.assertEqual(flt(wo_an.process_loss_qty), 0.0)
		self.assertNotEqual(wo_an.status, "Completed")

		# Glossing can only pull 3 (not 4) because 1 was scrapped
		jc_gl_1 = frappe.db.get_value("Job Card", {"work_order": wo_gl.name, "docstatus": 0}, "name")
		se_gl_4 = frappe.get_doc(custom_jc_make_stock_entry(jc_gl_1, qty=4.0))
		with self.assertRaisesRegex(frappe.ValidationError, "eligible based on upstream completed good quantity"):
			se_gl_4.insert(ignore_permissions=True)
		self._run_jc_mtm(jc_gl_1, qty=3.0)

		# Batch 2 at Anodising: 6 transferred, 6 completed + 0 loss
		jc_an_2 = self._make_next_jc(wo_an, 6.0)
		self.assertEqual(flt(jc_an_2.for_quantity), 10.0)
		self._run_jc_mtm(jc_an_2.name, qty=6.0)
		jc_an_2.reload()
		jc_an_2.append("time_logs", {"from_time": "2025-12-05 10:00:00", "completed_qty": 0.0})
		jc_an_2.complete_job_card(qty=6.0, process_loss_qty=0.0, end_time="2025-12-05 10:20:00", auto_submit=1)

		# Executing > remaining (e.g. 7 on a fresh check) cannot exceed WO qty (3+1+7=11 > 10)
		se_an_mfg_2 = frappe.get_doc(wo_make_stock_entry(wo_an.name, "Manufacture", 7.0))
		# Process loss (1.0) from Draft Batch 1 is synchronized to WO Operation on JC submission and booked on Batch 2!
		self.assertEqual(flt(se_an_mfg_2.process_loss_qty), 1.0)
		fg_row = next(r for r in se_an_mfg_2.items if r.is_finished_item)
		self.assertEqual(flt(fg_row.qty), 6.0)
		se_an_mfg_2.insert(ignore_permissions=True)
		se_an_mfg_2.submit()

		wo_an.reload()
		self.assertEqual(flt(wo_an.produced_qty), 9.0)
		self.assertEqual(flt(wo_an.process_loss_qty), 1.0)
		self.assertEqual(wo_an.status, "Completed")

	def test_06_full_qty_job_card_and_legacy_ncil_preservation(self):
		"""
		Mandatory tests 9 & 10:
		- Standard full-qty (10/10) Job Card transfer & completion remains unchanged (including direct erpnext.make_stock_entry call).
		- NCIL / legacy non-op-warehouse Work Orders preserve legacy routing and behavior.
		"""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-06", stic_ratio=1.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 20.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)

		for stage_item, exp_t_wh in (
			(chain.parts.bu, "W - Buffing - NCI"),
			(chain.parts.an, "W - Anodising - NCI"),
			(chain.parts.gl, "W - Glossing - NCI"),
		):
			wo = wos[stage_item]
			jc_name = frappe.db.get_value("Job Card", {"work_order": wo.name, "docstatus": 0}, "name")
			# Direct call to ERPNext whitelisted symbol signature make_stock_entry(jc_name) without qty
			se_tr = frappe.get_doc(erpnext_jc_make_stock_entry(jc_name))
			self.assertEqual(flt(se_tr.fg_completed_qty), 10.0)
			for r in se_tr.items:
				self.assertEqual(r.t_warehouse, exp_t_wh)
			se_tr.insert(ignore_permissions=True)
			se_tr.submit()
			_fill_and_submit_jc(jc_name, 10.0)
			self._run_wo_finish(wo.name, 10.0)
			wo.reload()
			self.assertEqual(flt(wo.produced_qty), 10.0)
			self.assertEqual(wo.status, "Completed")

		# NCIL legacy Work Order with Job Card remains isolated (`custom_use_operation_warehouses == 0`)
		ncil_raw = _ensure_test_item("T-PJC-06-NCIL-RAW").name
		ncil_fg = _ensure_test_item("T-PJC-06-NCIL-FG").name
		b_ncil = _create_bom(ncil_fg, [{"item_code": ncil_raw}], company=NCIL_COMPANY, operation="OP-001-Pressing")
		wo_ncil = frappe.get_doc(
			{
				"doctype": "Work Order",
				"company": NCIL_COMPANY,
				"production_item": ncil_fg,
				"bom_no": b_ncil.name,
				"qty": 5.0,
				"transfer_material_against": "Job Card",
				"source_warehouse": "Stores - NCIL",
				"wip_warehouse": "Work In Progress - NCIL",
				"fg_warehouse": "Finished Goods - NCIL",
			}
		)
		wo_ncil.set_work_order_operations()
		wo_ncil.set_required_items()
		wo_ncil.insert(ignore_permissions=True)
		self.assertEqual(wo_ncil.custom_use_operation_warehouses, 0)
		self.assertEqual(wo_ncil.wip_warehouse, "Work In Progress - NCIL")
		self.assertEqual(wo_ncil.fg_warehouse, "Finished Goods - NCIL")

	def test_07_permissions_and_v16_32_compat(self):
		"""
		Verify explicit permissions on whitelisted partial-transfer endpoints, `onload` WIP coverage
		flag, and compatibility with ERPNext v16.32.3's cycle-split & `pending_qty` completion contract.
		"""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-07", stic_ratio=1.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 20.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu = wos[chain.parts.bu]
		jc_name = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")

		try:
			frappe.set_user("Guest")
			self.assertRaises(frappe.PermissionError, get_partial_transfer_context, jc_name)
			self.assertRaises(frappe.PermissionError, get_job_card_transfer_items, jc_name, 4.0)
			self.assertRaises(frappe.PermissionError, custom_jc_make_stock_entry, jc_name)
			self.assertRaises(frappe.PermissionError, make_stock_entry_for_partial_qty, jc_name, 4.0)
		finally:
			frappe.set_user("Administrator")

		# Transfer 4/10 first -> onload should unlock v16.32.3 dashboard via esoft_wip_covered
		se_tr = frappe.get_doc(custom_jc_make_stock_entry(jc_name, qty=4.0))
		se_tr.insert(ignore_permissions=True)
		se_tr.submit()

		jc = frappe.get_doc("Job Card", jc_name)
		jc.onload()
		self.assertTrue(jc.get_onload().get("esoft_wip_covered"))

		# Exercise v16.32.3 cycle-split normalization & partial-batch validate_transfer_qty path
		global _PARTIAL_TIME_SEQ
		_PARTIAL_TIME_SEQ += 1
		start_dt = add_to_date("2099-01-01 08:00:00", hours=_PARTIAL_TIME_SEQ, as_string=True)
		end_dt = add_to_date("2099-01-01 08:20:00", hours=_PARTIAL_TIME_SEQ, as_string=True)
		emp = frappe.db.get_value("Employee", {"status": "Active", "company": NCI_COMPANY}, "name") or frappe.db.get_value(
			"Employee", {"status": "Active"}, "name"
		)
		jc.append("time_logs", {"from_time": start_dt, "completed_qty": 0.0, "employee": emp})
		jc.save(ignore_permissions=True)

		# Simulate v16.32.3 presence of `pending_qty` and `validate_completion_qty_split`
		jc.pending_qty = 0.0
		jc.validate_completion_qty_split = lambda kw: self.assertEqual(
			flt(kw.qty) + flt(kw.pending_qty) + flt(kw.process_loss_qty), flt(kw.for_quantity)
		)
		# Check _partial_batch_completion_qty guard directly: 4.0 passes (4 transferred), 6.0 throws
		jc.flags._partial_batch_completion_qty = 4.0
		jc.validate_transfer_qty()
		jc.flags._partial_batch_completion_qty = 6.0
		self.assertRaises(frappe.ValidationError, jc.validate_transfer_qty)
		jc.flags._partial_batch_completion_qty = None

		# Verify v16.32.3 cycle-split conversion with closed Cycle-1 row (2.0) + open Cycle-2 row in memory:
		# prior=2, target=10, current=3, loss=1 -> cycle=8, pending=4
		jc.time_logs[0].to_time = add_to_date(start_dt, minutes=10, as_string=True)
		jc.time_logs[0].time_in_mins = 10
		jc.time_logs[0].completed_qty = 2.0
		jc.append(
			"time_logs",
			{
				"from_time": add_to_date(start_dt, minutes=12, as_string=True),
				"completed_qty": 0.0,
				"employee": emp,
			},
		)
		captured = {}
		def _fake_super_complete(doc_self, **kw):
			captured.update(kw)
			captured["flag_val"] = doc_self.flags.get("_partial_batch_completion_qty")
			doc_self.validate_completion_qty_split(frappe._dict(kw))
			return "ok"

		with patch(
			"erpnext.manufacturing.doctype.job_card.job_card.JobCard.complete_job_card",
			autospec=True,
			side_effect=_fake_super_complete,
		):
			res = jc.complete_job_card(qty=3.0, process_loss_qty=1.0, for_quantity=10.0, end_time=end_dt)
		self.assertEqual(res, "ok")
		self.assertEqual(flt(captured["for_quantity"]), 8.0)
		self.assertEqual(flt(captured["pending_qty"]), 4.0)
		self.assertEqual(flt(captured["flag_val"]), 6.0)
		self.assertIsNone(jc.flags.get("_partial_batch_completion_qty"))

		# Restore real DB state and run real complete_job_card + adjust_for_quantity_for_partial_batch
		self._run_jc_mtm(jc.name, qty=2.0)
		jc.reload()
		jc.complete_job_card(qty=3.0, process_loss_qty=1.0, for_quantity=10.0, end_time=end_dt)
		jc.pending_qty = 6.0
		jc.docstatus = 1
		jc.custom_partial_completion_logs = []
		jc.adjust_for_quantity_for_partial_batch()
		self.assertEqual(flt(jc.for_quantity), 6.0)
		self.assertEqual(flt(jc.pending_qty), 0.0)
		jc.reload()
		self.assertEqual(flt(jc.total_completed_qty), 5.0)
		self.assertEqual(flt(jc.process_loss_qty), 1.0)

	def test_08_client_partial_8_then_2_with_start_timer_and_open_timelog(self):
		"""
		Exact regression for MFG-WO-2026-00653 / PO-JOB00118 (OP-006-Anodising, qty=10, transfer=8):
		- Before transfer (0/10): start_timer under v16.32.3 validate_transfer_qty must fail.
		- After transferring 8/10: start_timer succeeds even when transferred_qty (8) < for_quantity (10).
		- Even if an open time_logs row already holds completed_qty=8 (or 2 open rows exist without employee),
		  complete_job_card(qty=8, for_quantity=10, auto_submit=1) completes 8 (not 16), leaves 2 pending,
		  and sets process_loss_qty=0.
		- Batch 2 (2 pcs) completes to 10/10 and feeds OP-008-Glossing; full 10/10 workflow via start_timer
		  + auto_submit also passes cleanly.
		"""
		from erpnext.manufacturing.doctype.job_card.job_card import JobCard

		chain = self._build_buffing_anodising_glossing_chain("T-PJC-08", stic_ratio=1.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 25.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 25.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu, wo_an, wo_gl = wos[chain.parts.bu], wos[chain.parts.an], wos[chain.parts.gl]

		emp = frappe.db.get_value("Employee", {"status": "Active", "company": NCI_COMPANY}, "name") or frappe.db.get_value(
			"Employee", {"status": "Active"}, "name"
		)

		# Complete full Buffing (10/10) using start_timer + complete_job_card(auto_submit=1)
		jc_bu_name = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu_name, qty=10.0)
		jc_bu = frappe.get_doc("Job Card", jc_bu_name)
		jc_bu.start_timer(start_time="2099-03-01 08:00:00", employees=[{"employee": emp}])
		jc_bu.reload()
		self.assertEqual(len(jc_bu.time_logs), 1)
		jc_bu.complete_job_card(
			qty=10.0,
			process_loss_qty=0.0,
			for_quantity=10.0,
			end_time="2099-03-01 08:30:00",
			auto_submit=1,
		)
		jc_bu.reload()
		self.assertEqual(jc_bu.docstatus, 1)
		self.assertEqual(flt(jc_bu.total_completed_qty), 10.0)
		self.assertEqual(flt(jc_bu.process_loss_qty), 0.0)
		self._run_wo_finish(wo_bu.name, 10.0)

		# Anodising Job Card (qty=10): verify 0/10 blocks start_timer under v16.32.3 validate_transfer_qty
		jc_an_1_name = frappe.db.get_value("Job Card", {"work_order": wo_an.name, "docstatus": 0}, "name")
		jc_an_1 = frappe.get_doc("Job Card", jc_an_1_name)

		orig_start_timer = JobCard.start_timer

		def _v32_start_timer(doc_self, **kw):
			doc_self.validate_transfer_qty()
			return orig_start_timer(doc_self, **kw)

		with patch("erpnext.manufacturing.doctype.job_card.job_card.JobCard.start_timer", autospec=True, side_effect=_v32_start_timer):
			with self.assertRaises(frappe.ValidationError):
				jc_an_1.start_timer(start_time="2099-03-01 09:00:00", employees="")

		# Transfer 8 of 10 materials -> v16.32.3 start_timer MUST succeed (partial transfer 8 < 10)
		self._run_jc_mtm(jc_an_1_name, qty=8.0)
		jc_an_1.reload()
		with patch("erpnext.manufacturing.doctype.job_card.job_card.JobCard.start_timer", autospec=True, side_effect=_v32_start_timer):
			jc_an_1.start_timer(start_time="2099-03-01 09:00:00", employees=[{"employee": emp}])
		jc_an_1.reload()
		self.assertEqual(len(jc_an_1.time_logs), 1)

		# Reproduce client UI state with assigned employee:
		# 1) earlier duplicate open row (from_time set, completed_qty=0)
		# 2) active open row with BLANK from_time and completed_qty=8
		jc_an_1.append("time_logs", {"from_time": None, "completed_qty": 8.0, "employee": emp})
		jc_an_1.save(ignore_permissions=True)
		self.assertEqual(flt(jc_an_1.total_completed_qty), 8.0)

		# Verify v16.32.3+ split math passes qty=8, pending_qty=2, cycle for_quantity=10 (never 8+8=16!)
		jc_an_1.pending_qty = 0.0
		split_records = []
		orig_validate_split = jc_an_1.validate_completion_qty_split

		def _capture_split(kw):
			split_records.append(dict(kw))
			self.assertEqual(flt(kw.qty) + flt(kw.pending_qty) + flt(kw.process_loss_qty), flt(kw.for_quantity))
			return orig_validate_split(kw)

		jc_an_1.validate_completion_qty_split = _capture_split
		jc_an_1.complete_job_card(
			qty=8.0,
			process_loss_qty=0.0,
			for_quantity=10.0,
			end_time="2099-03-01 09:30:00",
			auto_submit=0,
		)

		self.assertEqual(len(split_records), 1)
		self.assertEqual(flt(split_records[0]["qty"]), 8.0)
		self.assertEqual(flt(split_records[0]["pending_qty"]), 2.0)
		self.assertEqual(flt(split_records[0]["for_quantity"]), 10.0)
		self.assertEqual(flt(getattr(jc_an_1, "pending_qty", 0.0)), 2.0)

		jc_an_1.reload()
		self.assertEqual(jc_an_1.docstatus, 0)
		self.assertEqual(flt(jc_an_1.for_quantity), 10.0)
		self.assertEqual(flt(jc_an_1.total_completed_qty), 8.0)
		self.assertEqual(flt(jc_an_1.process_loss_qty), 0.0)
		self.assertEqual(jc_an_1.status, "Work In Progress")

		wo_an.reload()
		self.assertEqual(flt(wo_an.custom_total_completed_qty), 8.0)
		self.assertEqual(flt(wo_an.operations[0].process_loss_qty), 0.0)
		self.assertEqual(wo_an.operations[0].status, "Pending")

		# Finish batch 1 (8 pcs) and transfer 8 to Glossing
		self._run_wo_finish(wo_an.name, 8.0)
		jc_gl_1_name = frappe.db.get_value("Job Card", {"work_order": wo_gl.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_gl_1_name, qty=8.0)
		_fill_and_submit_jc(jc_gl_1_name, 8.0)
		self._run_wo_finish(wo_gl.name, 8.0)

		# Batch 2 (remaining 2 pcs): also verify duplicate open time_logs without employee don't double-stamp 2+2=4
		jc_an_2 = self._make_next_jc(wo_an, 2.0)
		self.assertEqual(flt(jc_an_2.for_quantity), 10.0)
		self._run_jc_mtm(jc_an_2.name, qty=2.0)
		jc_an_2.reload()
		jc_an_2.start_timer(start_time="2099-03-01 10:00:00", employees="")
		jc_an_2.reload()
		jc_an_2.append("time_logs", {"from_time": "2099-03-01 10:05:00", "completed_qty": 0.0})
		jc_an_2.save(ignore_permissions=True)
		jc_an_2.complete_job_card(
			qty=2.0,
			process_loss_qty=0.0,
			end_time="2099-03-01 10:20:00",
			auto_submit=1,
		)
		jc_an_2.reload()
		self.assertEqual(jc_an_2.docstatus, 1)
		self.assertEqual(flt(jc_an_2.total_completed_qty), 10.0)
		self.assertEqual(flt(jc_an_2.process_loss_qty), 0.0)

		self._run_wo_finish(wo_an.name, 2.0)
		wo_an.reload()
		self.assertEqual(flt(wo_an.produced_qty), 10.0)
		self.assertEqual(flt(wo_an.process_loss_qty), 0.0)
		self.assertEqual(flt(wo_an.operations[0].completed_qty), 10.0)
		self.assertEqual(wo_an.status, "Completed")

		jc_gl_2 = self._make_next_jc(wo_gl, 2.0)
		self._run_jc_mtm(jc_gl_2.name, qty=2.0)
		_fill_and_submit_jc(jc_gl_2.name, 2.0)
		self._run_wo_finish(wo_gl.name, 2.0)
		wo_gl.reload()
		self.assertEqual(flt(wo_gl.produced_qty), 10.0)
		self.assertEqual(wo_gl.status, "Completed")

	def test_09_same_job_card_four_partial_batches_and_validations(self):
		"""Same Job Card records 30 + 30 + 20 + 20 against for_quantity=100 without overwriting for_quantity."""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-09", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 200.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 400.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=100.0)
		wo_bu = wos[chain.parts.bu]
		jc_name = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")
		self.assertTrue(jc_name)

		self._run_jc_mtm(jc_name, qty=100.0)
		jc = frappe.get_doc("Job Card", jc_name)

		# Negative and zero batches must be rejected
		with self.assertRaises(frappe.ValidationError):
			jc.complete_job_card(qty=-5, process_loss_qty=0, end_time="2026-12-10 10:00:00", auto_submit=0)
		with self.assertRaises(frappe.ValidationError):
			jc.complete_job_card(qty=0, process_loss_qty=0, end_time="2026-12-10 10:00:00", auto_submit=0)

		batches = [
			(30.0, 30.0, 70.0, "2098-05-01 10:00:00", "2098-05-01 10:30:00", 0),
			(30.0, 60.0, 40.0, "2098-05-01 11:00:00", "2098-05-01 11:30:00", 0),
			(20.0, 80.0, 20.0, "2098-05-01 12:00:00", "2098-05-01 12:30:00", 0),
			(20.0, 100.0, 0.0, "2098-05-01 13:00:00", "2098-05-01 13:30:00", 1),
		]
		for idx, (batch_qty, exp_cum, exp_pending, start_time, end_time, auto_sub) in enumerate(batches, start=1):
			jc.reload()
			if idx == 4:
				jc.append(
					"time_logs",
					{
						"from_time": "2098-05-01 09:00:00",
						"to_time": "2098-05-01 09:30:00",
						"completed_qty": 80.0,
					},
				)
				jc.append(
					"time_logs",
					{
						"from_time": start_time,
						"completed_qty": 0.0,
					},
				)
			if idx == 3:
				# Over-completion (> remaining 40) must be rejected
				with self.assertRaises(frappe.ValidationError):
					jc.complete_job_card(qty=45.0, process_loss_qty=0, end_time=end_time, auto_submit=0)
				jc.reload()

			jc.complete_job_card(
				qty=batch_qty,
				process_loss_qty=0,
				end_time=end_time,
				auto_submit=auto_sub,
			)
			jc.reload()
			if idx == 4:
				jc.append(
					"time_logs",
					{
						"from_time": "2098-05-01 09:00:00",
						"to_time": "2098-05-01 09:30:00",
						"completed_qty": 80.0,
					},
				)
				jc.append(
					"time_logs",
					{
						"from_time": start_time,
						"completed_qty": 0.0,
					},
				)
			self.assertEqual(flt(jc.for_quantity), 100.0)
			self.assertEqual(len(jc.custom_partial_completion_logs), idx)
			last_log = jc.custom_partial_completion_logs[-1]
			self.assertEqual(last_log.batch_no, idx)
			self.assertEqual(flt(last_log.original_planned_qty), 100.0)
			self.assertEqual(flt(last_log.batch_completed_qty), batch_qty)
			self.assertEqual(flt(last_log.new_cumulative_qty), exp_cum)
			self.assertEqual(flt(last_log.remaining_pending_qty), exp_pending)
			self.assertEqual(last_log.status, "Active")

		self.assertEqual(jc.docstatus, 1)

	def test_10_sequential_operation_release_and_process_loss_and_multi_jc(self):
		"""Verify sequential release, process loss exclusion, multi-JC sharing, and cancelled batch exclusion."""
		from esoft_custom_bom.overrides.job_card import (
			get_operation_executed_qty,
			get_operation_released_good_qty,
		)

		chain = self._build_buffing_anodising_glossing_chain("T-PJC-10", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 200.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 400.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=100.0)
		wo_bu = wos[chain.parts.bu]

		# Add 2nd and 3rd operations to wo_bu for multi-op sequential testing
		wo_bu.flags.ignore_validate_update_after_submit = True
		op1 = wo_bu.operations[0]
		op1.sequence_id = 0
		op2 = wo_bu.append(
			"operations",
			{
				"operation": "OP-006-Anodising",
				"workstation": op1.workstation,
				"sequence_id": 0,
				"time_in_mins": 10,
				"hour_rate": 0,
			},
		)
		op3 = wo_bu.append(
			"operations",
			{
				"operation": "OP-008-Glossing",
				"workstation": op1.workstation,
				"sequence_id": 0,
				"time_in_mins": 10,
				"hour_rate": 0,
			},
		)
		wo_bu.save(ignore_permissions=True)

		jc1_name = frappe.db.get_value(
			"Job Card", {"work_order": wo_bu.name, "operation_id": op1.name, "docstatus": 0}, "name"
		)
		self._run_jc_mtm(jc1_name, qty=100.0)
		jc1 = frappe.get_doc("Job Card", jc1_name)
		jc1.sequence_id = 0
		jc1.complete_job_card(qty=30.0, process_loss_qty=0.0, end_time="2098-06-01 10:00:00", auto_submit=0)
		self.assertEqual(flt(get_operation_released_good_qty(wo_bu.name, op1.name)), 30.0)

		# Op 2: 31 must be rejected, 28 good + 2 loss (=30) must succeed
		jc2 = frappe.copy_doc(jc1)
		jc2.operation = op2.operation
		jc2.operation_id = op2.name
		jc2.sequence_id = 0
		jc2.custom_partial_completion_logs = []
		jc2.time_logs = []
		jc2.total_completed_qty = 0
		jc2.process_loss_qty = 0
		jc2.for_quantity = 100.0
		jc2.pending_qty = 100.0
		jc2.insert(ignore_permissions=True)

		with self.assertRaises(frappe.ValidationError):
			jc2.complete_job_card(qty=31.0, process_loss_qty=0.0, end_time="2098-06-01 11:00:00", auto_submit=0)

		jc2.reload()
		jc2.complete_job_card(qty=28.0, process_loss_qty=2.0, end_time="2098-06-01 11:00:00", auto_submit=0)
		self.assertEqual(flt(get_operation_released_good_qty(wo_bu.name, op2.name)), 28.0)
		self.assertEqual(flt(get_operation_executed_qty(wo_bu.name, op2.name)), 30.0)

		# Op 3: 29 must be rejected, 28 must succeed
		jc3 = frappe.copy_doc(jc1)
		jc3.operation = op3.operation
		jc3.operation_id = op3.name
		jc3.sequence_id = 0
		jc3.custom_partial_completion_logs = []
		jc3.time_logs = []
		jc3.total_completed_qty = 0
		jc3.process_loss_qty = 0
		jc3.pending_qty = 100.0
		jc3.insert(ignore_permissions=True)

		with self.assertRaises(frappe.ValidationError):
			jc3.complete_job_card(qty=29.0, process_loss_qty=0.0, end_time="2098-06-01 12:00:00", auto_submit=0)

		jc3.reload()
		jc3.complete_job_card(qty=28.0, process_loss_qty=0.0, end_time="2098-06-01 12:00:00", auto_submit=0)
		self.assertEqual(flt(get_operation_released_good_qty(wo_bu.name, op3.name)), 28.0)

	def test_11_nonzero_sequence_id_partial_sequential_release(self):
		"""Verify non-zero sequence_id (1, 2, 3) allows partial downstream release while blocking 0-released."""
		from erpnext.manufacturing.doctype.job_card.job_card import OperationSequenceError
		from esoft_custom_bom.overrides.job_card import get_operation_released_good_qty

		chain = self._build_buffing_anodising_glossing_chain("T-PJC-11", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 200.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 400.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=100.0)
		wo_bu = wos[chain.parts.bu]

		wo_bu.flags.ignore_validate_update_after_submit = True
		op1 = wo_bu.operations[0]
		op1.sequence_id = 1
		op2 = wo_bu.append(
			"operations",
			{
				"operation": "OP-006-Anodising",
				"workstation": op1.workstation,
				"sequence_id": 2,
				"time_in_mins": 10,
				"hour_rate": 0,
			},
		)
		op3 = wo_bu.append(
			"operations",
			{
				"operation": "OP-008-Glossing",
				"workstation": op1.workstation,
				"sequence_id": 3,
				"time_in_mins": 10,
				"hour_rate": 0,
			},
		)
		wo_bu.save(ignore_permissions=True)

		jc1_name = frappe.db.get_value(
			"Job Card", {"work_order": wo_bu.name, "operation_id": op1.name, "docstatus": 0}, "name"
		)
		self._run_jc_mtm(jc1_name, qty=100.0)
		jc1 = frappe.get_doc("Job Card", jc1_name)

		jc2 = frappe.copy_doc(jc1)
		jc2.operation = op2.operation
		jc2.operation_id = op2.name
		jc2.sequence_id = 2
		jc2.custom_partial_completion_logs = []
		jc2.time_logs = []
		jc2.total_completed_qty = 0
		jc2.process_loss_qty = 0
		jc2.for_quantity = 100.0
		jc2.pending_qty = 100.0
		jc2.insert(ignore_permissions=True)

		# Op 1 released 0 -> Op 2 must be blocked
		with self.assertRaises(frappe.ValidationError):
			jc2.complete_job_card(qty=10.0, process_loss_qty=0.0, end_time="2098-07-01 10:00:00", auto_submit=0)

		# Op 1 releases 30/100 in Draft -> Op 2 accepts 28 good + 2 loss (=30) and rejects 31
		jc1.reload()
		jc1.complete_job_card(qty=30.0, process_loss_qty=0.0, end_time="2098-07-01 09:00:00", auto_submit=0)
		self.assertEqual(flt(get_operation_released_good_qty(wo_bu.name, op1.name)), 30.0)

		jc2.reload()
		with self.assertRaises(frappe.ValidationError):
			jc2.complete_job_card(qty=31.0, process_loss_qty=0.0, end_time="2098-07-01 11:00:00", auto_submit=0)

		jc2.reload()
		jc2.complete_job_card(qty=28.0, process_loss_qty=2.0, end_time="2098-07-01 11:00:00", auto_submit=0)
		self.assertEqual(flt(get_operation_released_good_qty(wo_bu.name, op2.name)), 28.0)

		# Op 3 accepts 28 and rejects 29
		jc3 = frappe.copy_doc(jc1)
		jc3.operation = op3.operation
		jc3.operation_id = op3.name
		jc3.sequence_id = 3
		jc3.custom_partial_completion_logs = []
		jc3.time_logs = []
		jc3.total_completed_qty = 0
		jc3.process_loss_qty = 0
		jc3.pending_qty = 100.0
		jc3.insert(ignore_permissions=True)

		with self.assertRaises(frappe.ValidationError):
			jc3.complete_job_card(qty=29.0, process_loss_qty=0.0, end_time="2098-07-01 12:00:00", auto_submit=0)

		jc3.reload()
		jc3.complete_job_card(qty=28.0, process_loss_qty=0.0, end_time="2098-07-01 12:00:00", auto_submit=0)
		self.assertEqual(flt(get_operation_released_good_qty(wo_bu.name, op3.name)), 28.0)

	def test_12_job_card_cancellation_excludes_released_qty(self):
		"""Cancelling a submitted Job Card excludes its released good qty and blocks downstream execution."""
		from esoft_custom_bom.overrides.job_card import (
			get_operation_executed_qty,
			get_operation_released_good_qty,
		)

		chain = self._build_buffing_anodising_glossing_chain("T-PJC-12", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 200.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 400.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=100.0)
		wo_bu = wos[chain.parts.bu]

		wo_bu.flags.ignore_validate_update_after_submit = True
		op1 = wo_bu.operations[0]
		op1.sequence_id = 1
		op2 = wo_bu.append(
			"operations",
			{
				"operation": "OP-006-Anodising",
				"workstation": op1.workstation,
				"sequence_id": 2,
				"time_in_mins": 10,
				"hour_rate": 0,
			},
		)
		wo_bu.save(ignore_permissions=True)

		jc1_name = frappe.db.get_value(
			"Job Card", {"work_order": wo_bu.name, "operation_id": op1.name, "docstatus": 0}, "name"
		)
		se_mtm = self._run_jc_mtm(jc1_name, qty=100.0)
		jc1 = frappe.get_doc("Job Card", jc1_name)
		jc1.append("time_logs", {"from_time": "2098-08-01 09:00:00", "completed_qty": 0.0})
		jc1.complete_job_card(qty=30.0, process_loss_qty=0.0, end_time="2098-08-01 09:30:00", auto_submit=0)
		jc1.reload()
		self.assertEqual(jc1.docstatus, 0)
		jc1.append("time_logs", {"from_time": "2098-08-01 09:35:00", "completed_qty": 0.0})
		jc1.complete_job_card(qty=70.0, process_loss_qty=0.0, end_time="2098-08-01 10:00:00", auto_submit=1)
		jc1.reload()
		self.assertEqual(jc1.docstatus, 1)
		self.assertEqual(flt(get_operation_released_good_qty(wo_bu.name, op1.name)), 100.0)

		# Cancel linked Stock Entry then Op 1 Job Card via normal ERPNext workflow
		se_mtm.reload()
		se_mtm.cancel()
		jc1.reload()
		jc1.cancel()
		jc1.reload()
		self.assertEqual(jc1.docstatus, 2)
		self.assertEqual(flt(get_operation_released_good_qty(wo_bu.name, op1.name)), 0.0)
		self.assertEqual(flt(get_operation_executed_qty(wo_bu.name, op1.name)), 0.0)

		# Op 2 must now be blocked from executing against the cancelled release
		jc2 = frappe.copy_doc(jc1)
		jc2.amended_from = None
		jc2.docstatus = 0
		jc2.operation = op2.operation
		jc2.operation_id = op2.name
		jc2.sequence_id = 2
		jc2.custom_partial_completion_logs = []
		jc2.time_logs = []
		jc2.total_completed_qty = 0
		jc2.process_loss_qty = 0
		jc2.for_quantity = 100.0
		jc2.pending_qty = 100.0
		jc2.insert(ignore_permissions=True)

		with self.assertRaises(frappe.ValidationError):
			jc2.complete_job_card(qty=10.0, process_loss_qty=0.0, end_time="2098-08-01 10:00:00", auto_submit=0)

	def test_13_partial_manufacture_cap_and_cross_wo_handover(self):
		"""Verify partial Manufacture capped at final-op released good qty, WO stays In Process, and WO2 handover."""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-13", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 40.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu = wos[chain.parts.bu]
		wo_an = wos[chain.parts.an]

		jc_bu_name = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu_name, qty=10.0)
		jc_bu = frappe.get_doc("Job Card", jc_bu_name)
		jc_bu.complete_job_card(qty=8.0, process_loss_qty=0.0, end_time="2098-09-01 09:00:00", auto_submit=0)
		jc_bu.reload()
		self.assertEqual(jc_bu.docstatus, 0)

		# Over-manufacture (9 > 8 released) must be rejected
		with self.assertRaises(frappe.ValidationError):
			self._run_wo_finish(wo_bu.name, 9.0)

		# Manufacture 8 allowed while JC is Draft; WO remains In Process
		se_mfg_8 = self._run_wo_finish(wo_bu.name, 8.0)
		wo_bu.reload()
		self.assertEqual(flt(wo_bu.produced_qty), 8.0)
		self.assertNotEqual(wo_bu.status, "Completed")

		# Downstream WO2 (wo_an) can draw 8, blocked from drawing 9
		jc_an_name = frappe.db.get_value("Job Card", {"work_order": wo_an.name, "docstatus": 0}, "name")
		with self.assertRaises(frappe.ValidationError):
			self._run_jc_mtm(jc_an_name, qty=9.0)
		self._run_jc_mtm(jc_an_name, qty=8.0)

		# Cancel se_mfg_8? First test completing remaining 2 units -> second Manufacture 2 completes WO1
		jc_bu.reload()
		jc_bu.append("time_logs", {"from_time": "2098-09-01 09:30:00", "completed_qty": 0.0})
		jc_bu.complete_job_card(qty=2.0, process_loss_qty=0.0, end_time="2098-09-01 10:00:00", auto_submit=1)
		self._run_wo_finish(wo_bu.name, 2.0)
		wo_bu.reload()
		self.assertEqual(flt(wo_bu.produced_qty), 10.0)
		self.assertEqual(wo_bu.status, "Completed")

	def test_14_warehouse_custom_operation_finish_and_mtm_routing(self):
		"""Verify Warehouse.custom_operation drives MTM and Finish Manufacture warehouse routing."""
		from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

		chain = self._build_buffing_anodising_glossing_chain("T-PJC-14", stic_ratio=2.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu = wos[chain.parts.bu]
		wo_an = wos[chain.parts.an]
		wo_bu.db_set("custom_use_operation_warehouses", 1)
		wo_an.db_set("custom_use_operation_warehouses", 1)
		wo_bu.reload()
		wo_an.reload()

		def _make_wh(label):
			wh_name = f"{label} - {frappe.get_cached_value('Company', wo_bu.company, 'abbr')}"
			if not frappe.db.exists("Warehouse", wh_name):
				frappe.get_doc(
					{
						"doctype": "Warehouse",
						"warehouse_name": label,
						"company": wo_bu.company,
						"is_group": 0,
					}
				).insert(ignore_permissions=True)
			return wh_name

		op1_wh = _make_wh("OP1 Custom Op WH")
		op2_wh = _make_wh("OP2 Custom Op WH")
		op1_name = wo_bu.operations[0].operation
		op2_name = wo_an.operations[0].operation
		prev_mappings = frappe.get_all(
			"Warehouse",
			filters={"custom_operation": ("in", [op1_name, op2_name])},
			fields=["name", "custom_operation"],
		)
		try:
			for existing_wh in prev_mappings:
				frappe.db.set_value("Warehouse", existing_wh.name, "custom_operation", None)
			frappe.db.set_value("Warehouse", op1_wh, "custom_operation", op1_name)
			frappe.db.set_value("Warehouse", op2_wh, "custom_operation", op2_name)

			jc1_name = frappe.db.get_value("Job Card", {"work_order": wo_bu.name}, "name")
			jc2_name = frappe.db.get_value("Job Card", {"work_order": wo_an.name}, "name")

			mtm_dict = make_stock_entry(wo_bu.name, "Material Transfer for Manufacture", qty=10.0)
			mtm = frappe.get_doc(mtm_dict)
			mtm.job_card = jc1_name
			mtm.to_warehouse = None
			for row in mtm.items:
				row.t_warehouse = None
			mtm.apply_operation_wise_stock_entry_warehouses()
			self.assertEqual(mtm.to_warehouse, op1_wh)
			self.assertTrue(all(row.t_warehouse == op1_wh for row in mtm.items))

			mfg = frappe.get_doc(
				{
					"doctype": "Stock Entry",
					"purpose": "Manufacture",
					"stock_entry_type": "Manufacture",
					"work_order": wo_an.name,
					"company": wo_an.company,
					"job_card": jc2_name,
					"fg_completed_qty": 10.0,
					"items": [
						{"item_code": wo_an.production_item, "qty": 10.0, "is_finished_item": 1},
						{"item_code": chain.parts.bu, "qty": 10.0, "is_finished_item": 0},
					],
				}
			)
			mfg.apply_operation_wise_stock_entry_warehouses()
			self.assertEqual(mfg.from_warehouse, op2_wh)
			self.assertEqual(mfg.to_warehouse, wo_an.fg_warehouse)
			for row in mfg.items:
				if row.is_finished_item:
					self.assertEqual(row.t_warehouse, wo_an.fg_warehouse)
				else:
					self.assertEqual(row.s_warehouse, op2_wh)

			dup_wh = _make_wh("OP1 Dup Custom Op WH")
			frappe.db.set_value("Warehouse", dup_wh, "custom_operation", op1_name)
			with self.assertRaises(frappe.ValidationError):
				mtm.apply_operation_wise_stock_entry_warehouses()
		finally:
			for wh_name in (op1_wh, op2_wh, f"OP1 Dup Custom Op WH - {frappe.get_cached_value('Company', wo_bu.company, 'abbr')}"):
				if frappe.db.exists("Warehouse", wh_name):
					frappe.db.set_value("Warehouse", wh_name, "custom_operation", None)
			for row in prev_mappings:
				frappe.db.set_value("Warehouse", row.name, "custom_operation", row.custom_operation)

	def test_15_partial_manufacture_without_completing_job_card(self):
		"""Verify partial Manufacture for 8 good units succeeds while Job Card (10 planned, 2 pending) stays Draft."""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-15", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 40.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo = wos[chain.parts.bu]

		jc_name = frappe.db.get_value("Job Card", {"work_order": wo.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_name, qty=10.0)
		jc = frappe.get_doc("Job Card", jc_name)
		jc.append("time_logs", {"from_time": "2098-10-01 08:30:00", "completed_qty": 0.0})
		jc.complete_job_card(qty=8.0, process_loss_qty=0.0, end_time="2098-10-01 09:00:00", auto_submit=0)
		jc.reload()
		self.assertEqual(jc.docstatus, 0)
		self.assertEqual(flt(jc.total_completed_qty), 8.0)

		self._run_wo_finish(wo.name, 8.0)
		wo.reload()
		jc.reload()
		self.assertEqual(flt(wo.produced_qty), 8.0)
		self.assertNotEqual(wo.status, "Completed")
		self.assertEqual(jc.docstatus, 0)

		with self.assertRaises(frappe.ValidationError):
			self._run_wo_finish(wo.name, 1.0)

		jc.append("time_logs", {"from_time": "2098-10-01 09:30:00", "completed_qty": 0.0})
		jc.complete_job_card(qty=2.0, process_loss_qty=0.0, end_time="2098-10-01 10:00:00", auto_submit=1)
		self._run_wo_finish(wo.name, 2.0)
		wo.reload()
		self.assertEqual(flt(wo.produced_qty), 10.0)
		self.assertEqual(wo.status, "Completed")

	def test_16_downstream_material_request_capped_by_upstream_good_qty(self):
		"""Verify downstream Work Order Material Request is capped by upstream completed good qty."""
		from esoft_custom_bom.overrides.work_order import (
			get_downstream_requestable_qty,
			make_material_request,
		)

		chain = self._build_buffing_anodising_glossing_chain("T-PJC-16", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 40.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu = wos[chain.parts.bu]
		wo_an = wos[chain.parts.an]

		jc_bu_name = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu_name, qty=10.0)
		jc_bu = frappe.get_doc("Job Card", jc_bu_name)
		jc_bu.append("time_logs", {"from_time": "2098-11-01 08:30:00", "completed_qty": 0.0})
		jc_bu.complete_job_card(qty=8.0, process_loss_qty=0.0, end_time="2098-11-01 09:00:00", auto_submit=0)

		info = get_downstream_requestable_qty(wo_an.name)
		self.assertTrue(info["has_upstream"])
		self.assertEqual(flt(info["eligible_wo_qty"]), 8.0)

		with self.assertRaises(frappe.ValidationError):
			make_material_request(wo_an.name, for_qty=9.0)

		mr_doc = make_material_request(wo_an.name, for_qty=8.0)
		self.assertEqual(flt(mr_doc.items[0].qty), 8.0)

		jc_bu.reload()
		jc_bu.append("time_logs", {"from_time": "2098-11-01 09:30:00", "completed_qty": 0.0})
		jc_bu.complete_job_card(qty=2.0, process_loss_qty=0.0, end_time="2098-11-01 10:00:00", auto_submit=1)

		info2 = get_downstream_requestable_qty(wo_an.name)
		self.assertEqual(flt(info2["eligible_wo_qty"]), 10.0)

	def test_17_downstream_job_card_capped_by_upstream_wo_good_qty(self):
		"""Verify downstream Work Order Job Card cannot execute more than upstream WO released good qty."""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-17", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 40.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu = wos[chain.parts.bu]
		wo_an = wos[chain.parts.an]

		jc_bu_name = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")
		jc_an_name = frappe.db.get_value("Job Card", {"work_order": wo_an.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu_name, qty=10.0)

		jc_an = frappe.get_doc("Job Card", jc_an_name)
		jc_an.append("time_logs", {"from_time": "2025-12-01 08:00:00", "completed_qty": 0.0})
		with self.assertRaises(frappe.ValidationError):
			jc_an.complete_job_card(qty=1.0, process_loss_qty=0.0, end_time="2025-12-01 08:15:00", auto_submit=0)

		jc_bu = frappe.get_doc("Job Card", jc_bu_name)
		jc_bu.append("time_logs", {"from_time": "2025-12-01 08:30:00", "completed_qty": 0.0})
		jc_bu.complete_job_card(qty=8.0, process_loss_qty=0.0, end_time="2025-12-01 09:00:00", auto_submit=0)
		self._run_wo_finish(wo_bu.name, 8.0)
		self._run_jc_mtm(jc_an_name, qty=8.0)

		jc_an.reload()
		jc_an.append("time_logs", {"from_time": "2025-12-01 09:05:00", "completed_qty": 0.0})
		with self.assertRaises(frappe.ValidationError):
			jc_an.complete_job_card(qty=9.0, process_loss_qty=0.0, end_time="2025-12-01 09:20:00", auto_submit=0)

		jc_an.complete_job_card(qty=8.0, process_loss_qty=0.0, end_time="2025-12-01 09:20:00", auto_submit=0)
		jc_an.reload()
		self.assertEqual(flt(jc_an.total_completed_qty), 8.0)
		self.assertEqual(jc_an.docstatus, 0)

		jc_bu.reload()
		jc_bu.append("time_logs", {"from_time": "2025-12-01 09:30:00", "completed_qty": 0.0})
		jc_bu.complete_job_card(qty=2.0, process_loss_qty=0.0, end_time="2025-12-01 10:00:00", auto_submit=1)
		self._run_wo_finish(wo_bu.name, 2.0)
		self._run_jc_mtm(jc_an_name, qty=2.0)

		jc_an.reload()
		jc_an.append("time_logs", {"from_time": "2025-12-01 10:05:00", "completed_qty": 0.0})
		jc_an.complete_job_card(qty=2.0, process_loss_qty=0.0, end_time="2025-12-01 10:20:00", auto_submit=1)
		jc_an.reload()
		self.assertEqual(flt(jc_an.total_completed_qty), 10.0)
		self.assertEqual(jc_an.docstatus, 1)

	def test_18_strict_completion_validation_for_job_card_and_work_order(self):
		"""Verify Job Card and Work Order cannot be completed/submitted while planned qty is pending."""
		chain = self._build_buffing_anodising_glossing_chain("T-PJC-18", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 40.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo = wos[chain.parts.bu]

		jc_name = frappe.db.get_value("Job Card", {"work_order": wo.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_name, qty=10.0)
		jc = frappe.get_doc("Job Card", jc_name)
		jc.append("time_logs", {"from_time": "2025-12-02 08:30:00", "completed_qty": 0.0})
		jc.complete_job_card(qty=8.0, process_loss_qty=0.0, end_time="2025-12-02 09:00:00", auto_submit=0)
		jc.reload()
		self.assertEqual(flt(jc.for_quantity), 10.0)
		self.assertEqual(flt(jc.total_completed_qty), 8.0)

		with self.assertRaisesRegex(frappe.ValidationError, "Job Card cannot be submitted"):
			jc.submit()

		with self.assertRaisesRegex(frappe.ValidationError, "Work Order cannot be completed"):
			wo.update_status("Completed")

		jc.reload()
		jc.append("time_logs", {"from_time": "2025-12-02 09:30:00", "completed_qty": 0.0})
		jc.complete_job_card(qty=1.0, process_loss_qty=1.0, end_time="2025-12-02 10:00:00", auto_submit=1)
		jc.reload()
		self.assertEqual(jc.docstatus, 1)
		self.assertEqual(flt(jc.for_quantity), 10.0)

	def test_19_work_order_persisted_production_fields_and_list_view(self):
		"""Verify Work Order persisted production fields sync on JC batches and Manufacture SE."""
		meta = frappe.get_meta("Work Order")
		for fn in (
			"custom_last_completed_qty",
			"custom_pending_qty",
			"custom_total_completed_qty",
		):
			df = meta.get_field(fn)
			self.assertIsNotNone(df)
			self.assertEqual(df.in_list_view, 1)
			self.assertEqual(df.read_only, 1)

		chain = self._build_buffing_anodising_glossing_chain("T-PJC-19", stic_ratio=2.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 40.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo = wos[chain.parts.bu]

		jc_name = frappe.db.get_value("Job Card", {"work_order": wo.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_name, qty=10.0)
		jc = frappe.get_doc("Job Card", jc_name)
		jc.append("time_logs", {"from_time": "2025-12-03 08:30:00", "completed_qty": 0.0})
		jc.complete_job_card(qty=4.0, process_loss_qty=0.0, end_time="2025-12-03 09:00:00", auto_submit=0)

		vals = frappe.db.get_value(
			"Work Order",
			wo.name,
			[
				"custom_last_completed_qty",
				"custom_pending_qty",
				"custom_total_completed_qty",
			],
			as_dict=True,
		)
		self.assertEqual(flt(vals.custom_last_completed_qty), 4.0)
		self.assertEqual(flt(vals.custom_total_completed_qty), 4.0)
		self.assertEqual(flt(vals.custom_pending_qty), 6.0)

		jc.reload()
		jc.append("time_logs", {"from_time": "2025-12-03 09:30:00", "completed_qty": 0.0})
		jc.complete_job_card(qty=4.0, process_loss_qty=0.0, end_time="2025-12-03 10:00:00", auto_submit=0)
		self._run_wo_finish(wo.name, 4.0)

		vals2 = frappe.db.get_value(
			"Work Order",
			wo.name,
			[
				"custom_last_completed_qty",
				"custom_pending_qty",
				"custom_total_completed_qty",
			],
			as_dict=True,
		)
		self.assertEqual(flt(vals2.custom_last_completed_qty), 4.0)
		self.assertEqual(flt(vals2.custom_total_completed_qty), 8.0)
		self.assertEqual(flt(vals2.custom_pending_qty), 2.0)

	def test_20_record_production_with_unbooked_loss_and_downstream_jc(self):
		"""Verify Record Production handles good+loss, 100%-loss consumption, and downstream JC sync."""
		from esoft_custom_bom.overrides.job_card import get_job_card_max_completable_qty
		from esoft_custom_bom.overrides.work_order import get_work_order_production_summary

		chain = self._build_buffing_anodising_glossing_chain("T-PJC-20", stic_ratio=1.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 20.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_bu = wos[chain.parts.bu]
		wo_an = wos[chain.parts.an]

		# Case 1: Upstream WO batch 1 (8 good, 0 loss) -> Manufacture SE for 8
		jc_bu_name = frappe.db.get_value("Job Card", {"work_order": wo_bu.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_bu_name, qty=10.0)
		jc_bu = frappe.get_doc("Job Card", jc_bu_name)
		jc_bu.append("time_logs", {"from_time": "2025-12-04 08:00:00", "completed_qty": 0.0})
		jc_bu.complete_job_card(qty=8.0, process_loss_qty=0.0, end_time="2025-12-04 08:30:00", auto_submit=0)
		self._run_wo_finish(wo_bu.name, 8.0)

		# Transfer 8 to downstream Anodising and complete 7 good + 1 loss (8 executed) on downstream JC
		jc_an_name = frappe.db.get_value("Job Card", {"work_order": wo_an.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_an_name, qty=8.0)
		jc_an = frappe.get_doc("Job Card", jc_an_name)
		jc_an.append("time_logs", {"from_time": "2025-12-04 09:00:00", "completed_qty": 0.0})
		jc_an.complete_job_card(qty=7.0, process_loss_qty=1.0, end_time="2025-12-04 09:30:00", auto_submit=0)

		# Upstream WO batch 2 (1 good + 1 process loss)
		jc_bu.reload()
		jc_bu.append("time_logs", {"from_time": "2025-12-04 10:00:00", "completed_qty": 0.0})
		jc_bu.complete_job_card(qty=1.0, process_loss_qty=1.0, end_time="2025-12-04 10:30:00", auto_submit=1)

		summary = get_work_order_production_summary(wo_bu.name)
		self.assertEqual(flt(summary["completed_good_qty"]), 9.0)
		self.assertEqual(flt(summary["process_loss_qty"]), 1.0)
		self.assertEqual(flt(summary["manufactured_qty"]), 8.0)
		self.assertEqual(flt(summary["eligible_for_manufacture"]), 1.0)
		self.assertEqual(flt(summary["unbooked_process_loss"]), 1.0)

		# Downstream JC executed 8 vs upstream JC good 9 -> 1 available
		jc_an_info_before = get_job_card_max_completable_qty(jc_an_name)
		self.assertTrue(jc_an_info_before["has_upstream"])
		self.assertEqual(flt(jc_an_info_before["max_qty"]), 1.0)

		# Record Production passes eligible (1) + unbooked_process_loss (1) = 2 to make_stock_entry
		se_mfg = frappe.get_doc(
			wo_make_stock_entry(
				wo_bu.name,
				"Manufacture",
				qty=summary["eligible_for_manufacture"] + summary["unbooked_process_loss"],
			)
		)
		self.assertEqual(flt(se_mfg.fg_completed_qty), 2.0)
		self.assertEqual(flt(se_mfg.process_loss_qty), 1.0)
		fg_rows = [r for r in se_mfg.items if r.is_finished_item]
		self.assertEqual(len(fg_rows), 1)
		self.assertEqual(flt(fg_rows[0].qty), 1.0)
		se_mfg.insert()
		se_mfg.submit()

		summary_after = get_work_order_production_summary(wo_bu.name)
		self.assertEqual(flt(summary_after["manufactured_qty"]), 9.0)
		self.assertEqual(flt(summary_after["eligible_for_manufacture"]), 0.0)
		self.assertEqual(flt(summary_after["unbooked_process_loss"]), 0.0)
		self.assertEqual(flt(summary_after["available_downstream_qty"]), 1.0)

		# Downstream JC now receives 1 more unit and completes 1 good (total 8 good, 1 loss - NOT double-counted!)
		self._run_jc_mtm(jc_an_name, qty=1.0)
		jc_an.reload()
		jc_an.append("time_logs", {"from_time": "2025-12-04 11:00:00", "completed_qty": 0.0})
		jc_an.complete_job_card(qty=1.0, process_loss_qty=0.0, end_time="2025-12-04 11:30:00", auto_submit=0)
		jc_an.reload()
		self.assertEqual(flt(jc_an.for_quantity), 10.0)
		self.assertEqual(flt(jc_an.pending_qty), 1.0)
		self.assertEqual(flt(jc_an.total_completed_qty), 8.0)
		self.assertEqual(flt(jc_an.process_loss_qty), 1.0)

		# Case 2: 100% process loss batch on standalone WO (4 good manufactured, then 0 good + 1 loss)
		chain2 = self._build_buffing_anodising_glossing_chain("T-PJC-20L", stic_ratio=1.0)
		_receive_stock(chain2.parts.ch, "W - Charak HA - NCI", 10.0)
		wos2 = self._create_pp_with_job_card_wos(chain2, qty=5.0)
		wo2 = wos2[chain2.parts.bu]
		jc2_name = frappe.db.get_value("Job Card", {"work_order": wo2.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc2_name, qty=5.0)
		jc2 = frappe.get_doc("Job Card", jc2_name)
		jc2.append("time_logs", {"from_time": "2025-12-04 12:00:00", "completed_qty": 0.0})
		jc2.complete_job_card(qty=4.0, process_loss_qty=0.0, end_time="2025-12-04 12:30:00", auto_submit=0)
		self._run_wo_finish(wo2.name, 4.0)

		jc2.reload()
		jc2.append("time_logs", {"from_time": "2025-12-04 13:00:00", "completed_qty": 0.0})
		jc2.complete_job_card(qty=0.0, process_loss_qty=1.0, end_time="2025-12-04 13:30:00", auto_submit=1)

		sum2 = get_work_order_production_summary(wo2.name)
		self.assertEqual(flt(sum2["eligible_for_manufacture"]), 0.0)
		self.assertEqual(flt(sum2["unbooked_process_loss"]), 1.0)

		se_cons = frappe.get_doc(
			wo_make_stock_entry(
				wo2.name,
				"Material Consumption for Manufacture",
				qty=sum2["unbooked_process_loss"],
			)
		)
		self.assertEqual(se_cons.purpose, "Material Consumption for Manufacture")
		self.assertEqual(flt(se_cons.fg_completed_qty), 1.0)
		se_cons.insert()
		se_cons.submit()
		self.assertEqual(se_cons.docstatus, 1)

	def test_21_zero_op_work_order_record_production_and_completion(self):
		"""Verify 0-operation WOs report eligible_for_manufacture and allow completion at upstream effective target."""
		from esoft_custom_bom.overrides.work_order import get_work_order_production_summary

		chain = self._build_buffing_anodising_glossing_chain("T-PJC-21", stic_ratio=1.0)
		_receive_stock(chain.parts.ch, "W - Charak HA - NCI", 20.0)
		_receive_stock(chain.parts.stic, "Stores - NCI", 20.0)
		wos = self._create_pp_with_job_card_wos(chain, qty=10.0)
		wo_up = wos[chain.parts.bu]

		jc_up_name = frappe.db.get_value("Job Card", {"work_order": wo_up.name, "docstatus": 0}, "name")
		self._run_jc_mtm(jc_up_name, qty=10.0)
		jc_up = frappe.get_doc("Job Card", jc_up_name)
		jc_up.append("time_logs", {"from_time": "2025-12-05 08:00:00", "completed_qty": 0.0})
		jc_up.complete_job_card(qty=8.0, process_loss_qty=2.0, end_time="2025-12-05 09:00:00", auto_submit=1)

		se_up_mfg = frappe.get_doc(wo_make_stock_entry(wo_up.name, "Manufacture", qty=10.0))
		se_up_mfg.insert(ignore_permissions=True)
		se_up_mfg.submit()
		wo_up.reload()
		self.assertEqual(wo_up.status, "Completed")

		fg_code = _ensure_test_item("T-PJC-21-SFG").name
		bom_fg = frappe.get_doc(
			{
				"doctype": "BOM",
				"item": fg_code,
				"company": NCI_COMPANY,
				"quantity": 1.0,
				"with_operations": 0,
				"transfer_material_against": "Work Order",
				"is_active": 1,
				"is_default": 1,
				"items": [
					{
						"item_code": chain.parts.bu,
						"qty": 1.0,
						"uom": "Nos",
						"source_warehouse": wo_up.fg_warehouse,
					}
				],
			}
		)
		bom_fg.insert(ignore_permissions=True)
		bom_fg.submit()

		wo_fg = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": fg_code,
				"bom_no": bom_fg.name,
				"qty": 10.0,
				"company": NCI_COMPANY,
				"skip_transfer": 0,
				"use_multi_level_bom": 0,
				"wip_warehouse": "Work In Progress - NCI",
				"fg_warehouse": "Finished Goods - NCI",
				"source_warehouse": wo_up.fg_warehouse,
			}
		)
		wo_fg.insert(ignore_permissions=True)
		wo_fg.submit()

		# Before transfer: eligible_for_manufacture is 0
		sum_before = get_work_order_production_summary(wo_fg.name)
		self.assertEqual(flt(sum_before["eligible_for_manufacture"]), 0.0)

		# Transfer 8 units
		se_mtm = frappe.get_doc(wo_make_stock_entry(wo_fg.name, "Material Transfer for Manufacture", qty=8.0))
		se_mtm.insert(ignore_permissions=True)
		se_mtm.submit()

		sum_after_mtm = get_work_order_production_summary(wo_fg.name)
		self.assertEqual(flt(sum_after_mtm["eligible_for_manufacture"]), 8.0)

		# Cannot complete while produced_qty (0) < effective_target (8)
		wo_fg.reload()
		with self.assertRaisesRegex(frappe.ValidationError, "Work Order cannot be completed"):
			wo_fg.update_status("Completed")

		# Manufacture the 8 transferred units -> auto-completes at upstream effective target (8)
		se_fg_mfg = frappe.get_doc(
			wo_make_stock_entry(wo_fg.name, "Manufacture", qty=sum_after_mtm["eligible_for_manufacture"])
		)
		se_fg_mfg.insert(ignore_permissions=True)
		se_fg_mfg.submit()

		wo_fg.reload()
		self.assertEqual(flt(wo_fg.produced_qty), 8.0)
		self.assertEqual(wo_fg.status, "Completed")
		wo_fg.update_status("Completed")
		self.assertEqual(flt(get_work_order_production_summary(wo_fg.name)["eligible_for_manufacture"]), 0.0)

		# 2. Zero-op WO with skip_transfer=1 reports full remaining qty as eligible_for_manufacture
		skip_code = _ensure_test_item("T-PJC-21-SKIP").name
		bom_skip = frappe.get_doc(
			{
				"doctype": "BOM",
				"item": skip_code,
				"company": NCI_COMPANY,
				"quantity": 1.0,
				"with_operations": 0,
				"is_active": 1,
				"is_default": 1,
				"items": [
					{
						"item_code": chain.parts.ch,
						"qty": 1.0,
						"uom": "Nos",
						"source_warehouse": "W - Charak HA - NCI",
					}
				],
			}
		)
		bom_skip.insert(ignore_permissions=True)
		bom_skip.submit()

		wo_skip = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": skip_code,
				"bom_no": bom_skip.name,
				"qty": 5.0,
				"company": NCI_COMPANY,
				"skip_transfer": 1,
				"use_multi_level_bom": 0,
				"fg_warehouse": "Finished Goods - NCI",
				"source_warehouse": "W - Charak HA - NCI",
			}
		)
		wo_skip.insert(ignore_permissions=True)
		wo_skip.submit()
		wo_skip.db_set("skip_transfer", 1, update_modified=False)
		sum_skip = get_work_order_production_summary(wo_skip.name)
		self.assertEqual(flt(sum_skip["eligible_for_manufacture"]), 5.0)
