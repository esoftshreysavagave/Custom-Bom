# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from erpnext.stock.doctype.stock_entry.stock_entry import (
	OperationsNotCompleteError,
	StockEntry,
)
from frappe import _
from frappe.utils import cint, flt

from esoft_custom_bom.manufacturing.stock_entry import validate_global_work_order_manufacture_cap


def get_remaining_operation_process_loss(
	work_order: str,
	exclude_stock_entry: str | None = None,
	precision: int | None = None,
) -> float:
	"""Return unbooked operation process loss (`MAX(Work Order Operation.process_loss_qty) - booked SE loss`)."""
	if not work_order:
		return 0.0

	if precision is None:
		precision = frappe.get_precision("Stock Entry", "process_loss_qty") or 2

	op_data = frappe.get_all(
		"Work Order Operation",
		filters={"parent": work_order},
		fields=[{"MAX": "process_loss_qty", "as": "process_loss_qty"}],
	)
	op_process_loss = flt(op_data[0].process_loss_qty) if op_data and op_data[0].process_loss_qty else 0.0
	if op_process_loss <= 0:
		return 0.0

	se_filters = {
		"work_order": work_order,
		"purpose": "Manufacture",
		"docstatus": 1,
	}
	if exclude_stock_entry:
		se_filters["name"] = ("!=", exclude_stock_entry)

	booked_data = frappe.get_all(
		"Stock Entry",
		filters=se_filters,
		fields=[{"SUM": "process_loss_qty", "as": "booked_loss"}],
	)
	already_booked = flt(booked_data[0].booked_loss) if booked_data and booked_data[0].booked_loss else 0.0
	return max(0.0, flt(op_process_loss - already_booked, precision))


class CustomStockEntry(StockEntry):
	def before_validate(self):
		if hasattr(super(), "before_validate"):
			super().before_validate()
		self.apply_operation_wise_stock_entry_warehouses()

	def get_items(self):
		res = super().get_items()
		self.apply_operation_wise_stock_entry_warehouses()
		return res

	def apply_operation_wise_stock_entry_warehouses(self):
		if (
			self.docstatus >= 2
			or not self.work_order
			or self.purpose not in ("Material Transfer for Manufacture", "Manufacture")
			or cint(self.get("is_return"))
		):
			return

		wo = frappe.get_cached_doc("Work Order", self.work_order)
		ops = sorted(wo.get("operations") or [], key=lambda r: r.idx or 0)
		if not ops:
			return

		op_idx = len(ops) - 1 if self.purpose == "Manufacture" else 0
		if self.job_card:
			jc = frappe.get_cached_doc("Job Card", self.job_card)
			matched = next(
				(i for i, r in enumerate(ops) if r.name == jc.operation_id or r.operation == jc.operation),
				None,
			)
			if matched is not None:
				op_idx = matched

		cur_op = ops[op_idx]
		wh_matches = frappe.get_all(
			"Warehouse",
			filters={
				"custom_operation": cur_op.operation,
				"company": wo.company,
				"disabled": 0,
				"is_group": 0,
			},
			pluck="name",
		)
		op_wh = None
		if len(wh_matches) == 1:
			op_wh = wh_matches[0]
		elif len(wh_matches) > 1:
			# Allow the same Operation across multiple warehouses (e.g. Charak HA vs Charak NS).
			# Prefer explicit Operation default, then Work Order / Stock Entry warehouses.
			default_op_wh = frappe.get_cached_value(
				"Operation", cur_op.operation, "custom_operation_warehouse"
			)
			for candidate in (
				default_op_wh if cint(wo.get("custom_use_operation_warehouses")) else None,
				wo.fg_warehouse,
				wo.wip_warehouse,
				self.to_warehouse if self.purpose == "Material Transfer for Manufacture" else self.from_warehouse,
				default_op_wh,
			):
				if candidate and candidate in wh_matches:
					op_wh = candidate
					break
			if not op_wh:
				warned_ops = self.flags.setdefault("_warned_multi_op_wh", set())
				if cur_op.operation not in warned_ops:
					warned_ops.add(cur_op.operation)
					frappe.msgprint(
						_(
							"Multiple active Warehouses are mapped to Operation {0} for company {1}: {2}. "
							"Please select the appropriate warehouse manually. Continuing with default Work Order warehouses."
						).format(
							frappe.bold(cur_op.operation),
							frappe.bold(wo.company),
							", ".join(wh_matches),
						),
						title=_("Multiple Operation Warehouses Found"),
						indicator="orange",
					)
				return
		elif cint(wo.get("custom_use_operation_warehouses")):
			op_wh = frappe.get_cached_value("Operation", cur_op.operation, "custom_operation_warehouse")
		if not op_wh:
			warned_ops = self.flags.setdefault("_warned_missing_op_wh", set())
			if cur_op.operation not in warned_ops:
				warned_ops.add(cur_op.operation)
				frappe.msgprint(
					_(
						"No warehouse is configured for Operation {0} (Company {1}). "
						"Please configure a Warehouse with Custom Operation or set the Operation Warehouse on the Operation master. "
						"Continuing with default Work Order warehouses."
					).format(frappe.bold(cur_op.operation), frappe.bold(wo.company)),
					title=_("Operation Warehouse Not Configured"),
					indicator="orange",
				)
			return

		wh_info = frappe.db.get_value("Warehouse", op_wh, ["company", "disabled"], as_dict=True)
		if not wh_info or cint(wh_info.disabled) or wh_info.company != wo.company:
			frappe.throw(
				_("Operation {0} warehouse {1} is missing, disabled, or does not belong to company {2}.").format(
					frappe.bold(cur_op.operation), frappe.bold(op_wh), frappe.bold(wo.company)
				)
			)

		if self.purpose == "Material Transfer for Manufacture":
			if op_idx == 0:
				abbr = frappe.get_cached_value("Company", wo.company, "abbr")
				stores_wh = wo.get("source_warehouse") or (f"Stores - {abbr}" if abbr and frappe.db.exists("Warehouse", f"Stores - {abbr}") else None)
				source_wh = stores_wh
			else:
				source_wh = wo.wip_warehouse

			if source_wh:
				self.from_warehouse = source_wh
			self.to_warehouse = op_wh
			for row in self.get("items") or []:
				if source_wh and not row.s_warehouse:
					row.s_warehouse = source_wh
				elif source_wh and op_idx > 0:
					row.s_warehouse = source_wh
				row.t_warehouse = op_wh
		elif self.purpose == "Manufacture":
			self.from_warehouse = op_wh
			target_wh = wo.fg_warehouse if op_idx == len(ops) - 1 else (wo.wip_warehouse or wo.fg_warehouse)
			if target_wh:
				self.to_warehouse = target_wh
			for row in self.get("items") or []:
				if row.is_finished_item and target_wh:
					row.t_warehouse = target_wh
				elif not row.is_finished_item:
					row.s_warehouse = op_wh

	def validate_work_order(self):
		if (
			self.purpose == "Material Transfer for Manufacture"
			and self.work_order
			and not cint(self.get("is_return"))
		):
			from esoft_custom_bom.overrides.work_order import get_downstream_requestable_qty

			info = get_downstream_requestable_qty(self.work_order)
			if info.get("has_upstream"):
				eligible = flt(info.get("eligible_wo_qty"))
				if flt(self.fg_completed_qty) > eligible:
					frappe.throw(
						_(
							"Cannot transfer {0} units for Work Order {1}. Only {2} units are eligible based on upstream completed good quantity."
						).format(
							frappe.bold(flt(self.fg_completed_qty)),
							frappe.bold(self.work_order),
							frappe.bold(eligible),
						),
						title=_("Upstream Output Limit Exceeded"),
					)
		prev_msg_count = len(getattr(frappe.local, "message_log", []))
		try:
			super().validate_work_order()
		except OperationsNotCompleteError:
			if self.purpose == "Manufacture" and self.work_order and not cint(self.get("is_return")):
				# frappe.throw() appends to message_log before raising; clear the swallowed popup
				if hasattr(frappe.local, "message_log"):
					del frappe.local.message_log[prev_msg_count:]
				validate_global_work_order_manufacture_cap(self)
			else:
				raise

	def before_submit(self):
		if hasattr(super(), "before_submit"):
			super().before_submit()
		validate_global_work_order_manufacture_cap(self, for_update=True)

	def on_submit(self):
		validate_global_work_order_manufacture_cap(self, for_update=True)
		if hasattr(super(), "on_submit"):
			super().on_submit()
		if self.purpose == "Manufacture" and self.work_order:
			from esoft_custom_bom.overrides.work_order import sync_work_order_production_fields

			sync_work_order_production_fields(self.work_order)

	def on_cancel(self):
		if hasattr(super(), "on_cancel"):
			super().on_cancel()
		if self.purpose == "Manufacture" and self.work_order:
			from esoft_custom_bom.overrides.work_order import sync_work_order_production_fields

			sync_work_order_production_fields(self.work_order)

	def set_process_loss_qty(self):
		"""
		Prevent ERPNext from re-applying already-booked `Work Order Operation.process_loss_qty`
		onto subsequent partial `Manufacture` Stock Entries. Only carry over the remaining
		unbooked portion of operation process loss (`op_max_process_loss - booked_se_loss`).
		"""
		if self.purpose not in ("Manufacture", "Repack"):
			return

		if not self.work_order or self.job_card:
			return super().set_process_loss_qty()

		precision = self.precision("process_loss_qty")
		remaining_op_loss = get_remaining_operation_process_loss(
			self.work_order, exclude_stock_entry=self.name, precision=precision
		)

		if remaining_op_loss > 0:
			target_loss = (
				min(remaining_op_loss, flt(self.fg_completed_qty, precision))
				if flt(self.fg_completed_qty) > 0
				else remaining_op_loss
			)
			target_loss = flt(target_loss, precision)
			if flt(self.process_loss_qty, precision) != target_loss:
				self.process_loss_qty = target_loss
				frappe.msgprint(
					_("The Process Loss Qty has reset as per job cards Process Loss Qty"),
					alert=True,
				)

		if not self.process_loss_percentage and not self.process_loss_qty and self.bom_no:
			self.process_loss_percentage = frappe.get_cached_value(
				"BOM", self.bom_no, "process_loss_percentage"
			)

		if self.process_loss_percentage and not self.process_loss_qty:
			self.process_loss_qty = flt(
				(flt(self.fg_completed_qty) * flt(self.process_loss_percentage)) / 100
			)
		elif self.process_loss_qty and flt(self.fg_completed_qty):
			self.process_loss_percentage = flt(
				(flt(self.process_loss_qty) / flt(self.fg_completed_qty)) * 100
			)
