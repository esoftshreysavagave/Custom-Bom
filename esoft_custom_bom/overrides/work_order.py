# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from erpnext.manufacturing.doctype.work_order.work_order import WorkOrder
from frappe.utils import cint

from esoft_custom_bom.manufacturing.operation_warehouses import (
	_lookup_plan_row_warehouse,
	apply_operation_warehouses,
	is_draft_or_submitting,
	is_qualifying_work_order,
	is_unsaved_doc,
	validate_work_order_operation_warehouses,
)


class CustomWorkOrder(WorkOrder):
	def before_insert(self):
		if hasattr(super(), "before_insert"):
			super().before_insert()

		if is_qualifying_work_order(self):
			self.custom_use_operation_warehouses = 1
			apply_operation_warehouses(self)
		else:
			self.custom_use_operation_warehouses = 0

	def before_validate(self):
		if hasattr(super(), "before_validate"):
			super().before_validate()

		# Production Plan inserts Work Orders with flags.ignore_validate = True, so
		# validate() is skipped on insert. Enforce resolution & validations here in that case.
		if is_draft_or_submitting(self) and cint(self.get("custom_use_operation_warehouses")) == 1:
			if self.flags.ignore_validate and self.get("required_items"):
				apply_operation_warehouses(self)
				validate_work_order_operation_warehouses(self)

	def validate(self):
		had_required_items = bool(self.get("required_items"))
		before_doc = self.get_doc_before_save() if not is_unsaved_doc(self) else None
		bom_or_mode_changed = bool(
			before_doc
			and (
				before_doc.bom_no != self.bom_no
				or cint(before_doc.use_multi_level_bom) != cint(self.use_multi_level_bom)
			)
		)

		super().validate()

		if not is_draft_or_submitting(self) or not cint(self.get("custom_use_operation_warehouses")):
			return

		if not had_required_items or bom_or_mode_changed:
			apply_operation_warehouses(self)
		else:
			self._fill_missing_row_warehouses_only()

		validate_work_order_operation_warehouses(self)

	def before_submit(self):
		if hasattr(super(), "before_submit"):
			super().before_submit()

		if cint(self.get("custom_use_operation_warehouses")) == 1:
			validate_work_order_operation_warehouses(self)

	@frappe.whitelist()
	def get_items_and_operations_from_bom(self):
		res = super().get_items_and_operations_from_bom()
		if self.docstatus == 0:
			if is_unsaved_doc(self):
				self.custom_use_operation_warehouses = 1 if is_qualifying_work_order(self) else 0
			if cint(self.get("custom_use_operation_warehouses")) == 1:
				apply_operation_warehouses(self)
		return res

	def _fill_missing_row_warehouses_only(self):
		"""Backfill any blank source_warehouse rows on a saved Draft without clobbering manual row edits."""
		from esoft_custom_bom.manufacturing.operation_warehouses import resolve_work_order_warehouses

		if not is_qualifying_work_order(self, ignore_feature_flags=True):
			return

		plan = resolve_work_order_warehouses(self)
		if plan.stage_kind == "zero_op_sfg":
			if not self.fg_warehouse:
				self.fg_warehouse = plan.fg_warehouse
			if not self.source_warehouse:
				self.source_warehouse = plan.source_warehouse
		else:
			if not self.wip_warehouse:
				self.wip_warehouse = plan.wip_warehouse
			if not self.fg_warehouse:
				self.fg_warehouse = plan.fg_warehouse

		for row in self.get("required_items") or []:
			if not row.source_warehouse:
				resolved = _lookup_plan_row_warehouse(plan, row)
				if resolved:
					row.source_warehouse = resolved


@frappe.whitelist()
def should_default_single_level_bom(
	bom_no: str,
	company: str | None = None,
	production_plan: str | None = None,
	amended_from: str | None = None,
) -> bool:
	"""Desk UI helper: stage-based operation routing uses single-level BOMs when sub-assemblies exist."""
	if not bom_no or not company:
		return False
	wo_stub = frappe._dict(
		{
			"bom_no": bom_no,
			"company": company,
			"production_plan": production_plan,
			"amended_from": amended_from,
		}
	)
	if not is_qualifying_work_order(wo_stub):
		return False
	return bool(frappe.db.exists("BOM Item", {"parent": bom_no, "bom_no": ("is", "set")}))
