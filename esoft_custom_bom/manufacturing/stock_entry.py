# Copyright (c) 2026, esoft_custom_bom and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cint, flt

from esoft_custom_bom.manufacturing.utils import (
	get_available_upstream_qty,
	lock_work_orders_for_items,
)

GUARDED_PURPOSES = (
	"Material Transfer for Manufacture",
	"Manufacture",
	"Material Consumption for Manufacture",
)


def validate_stock_entry_upstream_qty(doc, method=None):
	"""
	Hook on Stock Entry validate.
	1. Validate Job Card Material Transfer consistency (`fg_completed_qty` vs item quantities)
	   and prevent over-transfer / duplicate transfers across split Job Cards.
	2. Enforce Operation-Wise Work Order qty ceiling when `transfer_material_against == "Job Card"`.
	3. When transferring or directly consuming upstream Production Plan sub-assemblies
	   (including `skip_transfer = 1` Work Orders like 0-op `*-SFG`), ensure the requested
	   additional upstream draw does not exceed the quantity actually produced and still
	   unclaimed from the upstream Work Order(s).
	"""
	if doc.docstatus >= 2:
		return

	if doc.purpose not in GUARDED_PURPOSES:
		return

	validate_job_card_material_transfer_stock_entry(doc)
	validate_global_work_order_manufacture_cap(doc)
	validate_operation_warehouse_wo_qty_cap(doc)

	if doc.purpose == "Material Transfer for Manufacture" and cint(doc.is_return):
		return

	if not doc.work_order:
		return

	wo = frappe.get_doc("Work Order", doc.work_order)
	if not wo.production_plan:
		return

	# Aggregate outgoing Stock UOM quantities per planned item across Stock Entry rows
	requested_by_item = {}
	for row in doc.items:
		if not row.item_code:
			continue
		# For Manufacture / Material Consumption, only outgoing source rows draw raw/subassembly stock
		if doc.purpose != "Material Transfer for Manufacture" and not row.s_warehouse:
			continue
		qty_in_stock_uom = flt(row.transfer_qty) or flt(row.qty)
		if qty_in_stock_uom <= 0:
			continue
		key_item = getattr(row, "original_item", None) or row.item_code
		requested_by_item[key_item] = requested_by_item.get(key_item, 0.0) + qty_in_stock_uom

	is_direct_from_upstream = cint(wo.skip_transfer) and not cint(wo.from_wip_warehouse)
	precision = doc.precision("qty", "items") or 2

	lock_work_orders_for_items(wo, requested_by_item.keys())

	for item_code, requested_qty in sorted(requested_by_item.items()):
		avail = get_available_upstream_qty(wo, item_code, for_update=True)
		if not avail:
			# Leaf raw material / non-PP item
			continue

		if doc.purpose == "Material Transfer for Manufacture" or is_direct_from_upstream:
			needed_from_upstream = requested_qty
		else:
			# For skip_transfer == 0, material already sitting in WO WIP was already validated & counted
			# at Material Transfer for Manufacture time. Only validate any excess over net WIP balance.
			needed_from_upstream = max(0.0, flt(requested_qty) - flt(avail["current_wo_net_wip"]))

		if flt(needed_from_upstream, precision) <= 0:
			continue

		available_to_transfer = flt(avail["available_to_transfer"])
		if flt(needed_from_upstream, precision) > flt(available_to_transfer, precision):
			frappe.throw(
				_(
					"Cannot draw {0} units of {1} for Work Order {2}. "
					"Only {3} units are available from upstream Work Order {4} "
					"(Total produced: {5}, Already claimed/transferred: {6})."
				).format(
					frappe.bold(needed_from_upstream),
					frappe.bold(item_code),
					frappe.bold(doc.work_order),
					frappe.bold(available_to_transfer),
					frappe.bold(avail["upstream_wo_name"]),
					frappe.bold(avail["upstream_output"]),
					frappe.bold(avail["already_transferred"]),
				),
				title=_("Upstream Production Unavailable"),
			)


def _get_other_submitted_jc_mtm_fg(job_card_name: str, exclude_se_name: str | None = None) -> float:
	cond_exclude = "AND se.name != %(exclude_se)s" if exclude_se_name else ""
	res = frappe.db.sql(
		f"""
		SELECT SUM(CASE WHEN IFNULL(se.is_return, 0) = 0 THEN se.fg_completed_qty ELSE -se.fg_completed_qty END)
		FROM `tabStock Entry` se
		WHERE se.docstatus = 1
		  AND se.job_card = %(jc)s
		  AND se.purpose = 'Material Transfer for Manufacture'
		  {cond_exclude}
		""",
		{"jc": job_card_name, "exclude_se": exclude_se_name},
	)
	return max(0.0, flt(res[0][0])) if res and res[0] else 0.0


def validate_job_card_material_transfer_stock_entry(doc) -> None:
	"""
	Ensure Job-Card-linked Material Transfer Stock Entries maintain exact alignment
	between `fg_completed_qty`, item quantities, remaining Work Order / Job Card pending
	quantities, and net WIP balances already transferred to the Work Order.
	"""
	if doc.purpose != "Material Transfer for Manufacture" or cint(doc.is_return):
		return
	if not doc.job_card or not doc.work_order:
		return

	from esoft_custom_bom.overrides.job_card import (
		get_net_work_order_item_transfers,
		get_open_job_card_transferred_qty,
		get_operation_execution_totals,
		get_operation_required_items_map,
	)

	jc = frappe.get_doc("Job Card", doc.job_card)
	if jc.track_semi_finished_goods or jc.is_corrective_job_card:
		return

	wo = frappe.get_doc("Work Order", doc.work_order)
	qty_prec = doc.precision("fg_completed_qty") or 2
	item_prec = doc.precision("qty", "items") or 3
	fg_completed_qty = flt(doc.fg_completed_qty)

	if fg_completed_qty <= 0:
		frappe.throw(
			_("Manufacturing Quantity (For Quantity) must be greater than 0 for Job Card {0}.").format(
				frappe.bold(jc.name)
			),
			title=_("Invalid Transfer Quantity"),
		)

	allow_excess = cint(frappe.db.get_single_value("Manufacturing Settings", "job_card_excess_transfer"))
	_c, _l, already_executed_op = get_operation_execution_totals(wo.name, jc.operation_id)
	other_jc_mtm_fg = _get_other_submitted_jc_mtm_fg(jc.name, exclude_se_name=doc.name)
	other_draft_tr = get_open_job_card_transferred_qty(
		wo.name, jc.operation_id, exclude_job_card=jc.name
	)
	if jc.docstatus == 0:
		open_draft_transferred = other_draft_tr + other_jc_mtm_fg
		pending_jc_qty = max(0.0, flt(jc.for_quantity) - other_jc_mtm_fg)
	else:
		open_draft_transferred = other_draft_tr
		pending_jc_qty = 0.0

	if not allow_excess:
		if flt(fg_completed_qty, qty_prec) > flt(pending_jc_qty, qty_prec):
			frappe.throw(
				_("Cannot transfer {0} units for Job Card {1}; only {2} units are pending.").format(
					frappe.bold(fg_completed_qty), frappe.bold(jc.name), frappe.bold(pending_jc_qty)
				),
				title=_("Excess Transfer"),
			)

		if cint(wo.get("custom_use_operation_warehouses")):
			covered_op_qty = already_executed_op + open_draft_transferred + fg_completed_qty
			if flt(covered_op_qty, qty_prec) > flt(wo.qty, qty_prec):
				frappe.throw(
					_(
						"Cannot transfer {0} units for Work Order {1}; total operation quantity ({2}) "
						"would exceed Work Order quantity ({3})."
					).format(
						frappe.bold(fg_completed_qty),
						frappe.bold(wo.name),
						frappe.bold(flt(covered_op_qty, qty_prec)),
						frappe.bold(wo.qty),
					),
					title=_("Work Order Quantity Exceeded"),
				)

	# Aggregate outgoing Stock UOM quantities on this Stock Entry
	se_qty_by_item: dict[str, float] = {}
	for row in doc.get("items") or []:
		if not row.item_code or not row.s_warehouse:
			continue
		qty_in_stock_uom = flt(row.transfer_qty) or (flt(row.qty) * flt(row.conversion_factor or 1))
		if qty_in_stock_uom <= 0:
			continue
		key_item = getattr(row, "original_item", None) or row.item_code
		se_qty_by_item[key_item] = se_qty_by_item.get(key_item, 0.0) + qty_in_stock_uom

	net_wo_transfers = get_net_work_order_item_transfers(wo.name, exclude_stock_entry=doc.name)
	op_req_map = get_operation_required_items_map(wo, jc.operation)
	wo_qty = flt(wo.qty)
	covered_target_fg = already_executed_op + open_draft_transferred + fg_completed_qty

	for item_code, info in op_req_map.items():
		se_item_qty = flt(se_qty_by_item.get(item_code, 0.0))
		prior_transferred = flt(net_wo_transfers.get(item_code, 0.0))
		new_total_transferred = prior_transferred + se_item_qty
		total_wo_item_req = flt(info["total_wo_required_qty"])
		op_item_req = flt(info["op_required_qty"])

		if not allow_excess and se_item_qty > 0 and flt(new_total_transferred, item_prec) > flt(total_wo_item_req, item_prec):
			remaining_wo_item = max(0.0, flt(total_wo_item_req - prior_transferred, item_prec))
			frappe.throw(
				_(
					"Cannot transfer {0} units of item {1} for Work Order {2}. Only {3} units remain "
					"untransferred out of required {4} units (already transferred to WIP: {5})."
				).format(
					frappe.bold(se_item_qty),
					frappe.bold(item_code),
					frappe.bold(wo.name),
					frappe.bold(remaining_wo_item),
					frappe.bold(total_wo_item_req),
					frappe.bold(prior_transferred),
				),
				title=_("Duplicate / Excess Material Transfer"),
			)

		if wo_qty > 0 and op_item_req > 0:
			required_for_covered = (op_item_req * covered_target_fg) / wo_qty
			if flt(new_total_transferred, item_prec) < flt(required_for_covered, item_prec):
				supported_total_fg = (new_total_transferred * wo_qty) / op_item_req
				supported_batch_fg = max(
					0.0,
					flt(supported_total_fg - already_executed_op - open_draft_transferred, qty_prec),
				)
				frappe.throw(
					_(
						"Manufacturing Quantity ({0}) exceeds the batch quantity ({1}) supported by item {2} "
						"for Job Card {3} (Total transferred/WIP after entry: {4}, Required for {5} total units: {6}). "
						"Please align For Quantity and item quantities."
					).format(
						frappe.bold(fg_completed_qty),
						frappe.bold(supported_batch_fg),
						frappe.bold(item_code),
						frappe.bold(jc.name),
						frappe.bold(flt(new_total_transferred, item_prec)),
						frappe.bold(flt(covered_target_fg, qty_prec)),
						frappe.bold(flt(required_for_covered, item_prec)),
					),
					title=_("Inconsistent Transfer Quantity"),
				)


def validate_global_work_order_manufacture_cap(doc, *, for_update: bool = False) -> None:
	"""
	Globally prevent `Manufacture` Stock Entries from causing cumulative submitted
	manufactured quantity (`SUM(fg_completed_qty)` across `docstatus = 1` entries)
	to exceed `Work Order.qty`, regardless of `overproduction_percentage_for_work_order`,
	`custom_use_operation_warehouses`, or `transfer_material_against`.
	"""
	if doc.docstatus >= 2 or doc.purpose != "Manufacture" or not doc.work_order:
		return
	if cint(doc.get("is_return")) or flt(doc.fg_completed_qty) <= 0:
		return

	if for_update:
		row = frappe.db.sql(
			"SELECT qty FROM `tabWork Order` WHERE name = %s FOR UPDATE",
			(doc.work_order,),
			as_dict=True,
		)
		wo_qty = flt(row[0].qty) if row else 0.0
	else:
		wo_qty = flt(frappe.db.get_value("Work Order", doc.work_order, "qty"))

	if wo_qty <= 0:
		return

	precision = doc.precision("fg_completed_qty") or 2
	if for_update:
		# Locking read (FOR UPDATE) forces a current read under REPEATABLE READ,
		# ensuring we see Stock Entries committed while waiting for the Work Order lock.
		rows = frappe.db.sql(
			"""
			SELECT fg_completed_qty
			FROM `tabStock Entry`
			WHERE docstatus = 1
			  AND work_order = %s
			  AND purpose = 'Manufacture'
			  AND IFNULL(is_return, 0) = 0
			  AND name != %s
			ORDER BY name
			FOR UPDATE
			""",
			(doc.work_order, doc.name or ""),
		)
		other_mfg_fg = sum(flt(r[0]) for r in rows)
	else:
		res = frappe.db.sql(
			"""
			SELECT COALESCE(SUM(fg_completed_qty), 0)
			FROM `tabStock Entry`
			WHERE docstatus = 1
			  AND work_order = %s
			  AND purpose = 'Manufacture'
			  AND IFNULL(is_return, 0) = 0
			  AND name != %s
			""",
			(doc.work_order, doc.name or ""),
		)
		other_mfg_fg = flt(res[0][0]) if res and res[0] else 0.0
	remaining_qty = max(0.0, flt(wo_qty - other_mfg_fg, precision))

	if flt(other_mfg_fg + flt(doc.fg_completed_qty), precision) > flt(wo_qty, precision):
		frappe.throw(
			_(
				"Cannot manufacture {0} units for Work Order {1}. Total manufactured quantity ({2}) "
				"cannot exceed Work Order quantity ({3}) (only {4} units remain; already manufactured: {5})."
			).format(
				frappe.bold(flt(doc.fg_completed_qty, precision)),
				frappe.bold(doc.work_order),
				frappe.bold(flt(other_mfg_fg + flt(doc.fg_completed_qty), precision)),
				frappe.bold(flt(wo_qty, precision)),
				frappe.bold(remaining_qty),
				frappe.bold(flt(other_mfg_fg, precision)),
			),
			title=_("Work Order Quantity Exceeded"),
		)

	wo_ops = frappe.get_all(
		"Work Order Operation",
		filters={"parent": doc.work_order},
		fields=["name", "operation", "idx"],
		order_by="idx asc",
	)
	if wo_ops:
		from esoft_custom_bom.overrides.job_card import get_operation_released_good_qty

		last_op = wo_ops[-1]
		released_good = flt(get_operation_released_good_qty(doc.work_order, last_op.name), precision)
		other_mfg_good_res = frappe.db.sql(
			"""
			SELECT COALESCE(SUM(fg_completed_qty - IFNULL(process_loss_qty, 0)), 0)
			FROM `tabStock Entry`
			WHERE docstatus = 1
			  AND work_order = %s
			  AND purpose = 'Manufacture'
			  AND IFNULL(is_return, 0) = 0
			  AND name != %s
			""",
			(doc.work_order, doc.name or ""),
		)
		other_mfg_good = flt(other_mfg_good_res[0][0]) if other_mfg_good_res and other_mfg_good_res[0] else 0.0
		net_good = max(0.0, flt(flt(doc.fg_completed_qty) - flt(doc.get("process_loss_qty")), precision))
		if flt(other_mfg_good + net_good, precision) > released_good:
			remaining_eligible = max(0.0, flt(released_good - other_mfg_good, precision))
			frappe.throw(
				_(
					"Cannot manufacture {0} units for Work Order {1}. Total manufactured quantity ({2}) "
					"cannot exceed final operation {3} released good quantity ({4}) "
					"(only {5} eligible units remain; already manufactured: {6})."
				).format(
					frappe.bold(net_good),
					frappe.bold(doc.work_order),
					frappe.bold(flt(other_mfg_good + net_good, precision)),
					frappe.bold(last_op.operation),
					frappe.bold(released_good),
					frappe.bold(remaining_eligible),
					frappe.bold(flt(other_mfg_good, precision)),
				),
				title=_("Eligible Operation Output Exceeded"),
			)


def validate_operation_warehouse_wo_qty_cap(doc) -> None:
	"""
	Prevent Material Consumption Stock Entries from exceeding Work Order `required_qty`
	on Operation-Wise Warehouse Job-Card Work Orders even if global overproduction allowance is non-zero.
	"""
	if doc.purpose != "Material Consumption for Manufacture":
		return
	if not doc.work_order:
		return

	wo = frappe.get_cached_doc("Work Order", doc.work_order)
	if not cint(wo.get("custom_use_operation_warehouses")) or wo.transfer_material_against != "Job Card":
		return
	if cint(wo.track_semi_finished_goods):
		return

	item_prec = doc.precision("qty", "items") or 3
	if doc.purpose == "Material Consumption for Manufacture":
		req_by_item = {}
		consumed_by_item = {}
		for r in wo.get("required_items") or []:
			if not r.item_code:
				continue
			req_by_item[r.item_code] = req_by_item.get(r.item_code, 0.0) + flt(r.required_qty)
			consumed_by_item[r.item_code] = max(
				0.0, flt(r.consumed_qty) - flt(r.get("returned_qty"))
			)

		se_consumed = {}
		for row in doc.get("items") or []:
			if not row.item_code or not row.s_warehouse:
				continue
			qty_stock = flt(row.transfer_qty) or (flt(row.qty) * flt(row.conversion_factor or 1))
			key_item = getattr(row, "original_item", None) or row.item_code
			se_consumed[key_item] = se_consumed.get(key_item, 0.0) + qty_stock

		for item_code, qty_stock in se_consumed.items():
			if item_code in req_by_item and flt(
				consumed_by_item.get(item_code, 0.0) + qty_stock, item_prec
			) > flt(req_by_item[item_code], item_prec):
				frappe.throw(
					_(
						"Cannot consume {0} units of item {1} for Work Order {2}. "
						"Total consumed quantity would exceed Work Order requirement ({3})."
					).format(
						frappe.bold(qty_stock),
						frappe.bold(item_code),
						frappe.bold(wo.name),
						frappe.bold(req_by_item[item_code]),
					),
					title=_("Work Order Consumption Exceeded"),
				)
