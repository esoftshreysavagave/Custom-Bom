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

	def before_update_after_submit(self):
		if hasattr(super(), "before_update_after_submit"):
			super().before_update_after_submit()
		self._validate_not_completed_while_pending()

	def update_status(self, status=None):
		if status == "Completed":
			self._validate_not_completed_while_pending(target_status=status)
		return super().update_status(status=status)

	def _validate_not_completed_while_pending(self, target_status=None):
		from frappe import _
		from frappe.utils import flt

		if self.docstatus == 1 and (target_status == "Completed" or self.status == "Completed"):
			precision = self.precision("qty") or 2
			effective_target, accounted = self._get_effective_target_and_accounted_qty(precision)
			if accounted < effective_target:
				frappe.throw(
					_(
						"Work Order cannot be completed. Production is still pending. "
						"Please complete the remaining quantity first."
					)
				)

	@frappe.whitelist()
	def get_items_and_operations_from_bom(self):
		res = super().get_items_and_operations_from_bom()
		if self.docstatus == 0:
			if is_unsaved_doc(self):
				self.custom_use_operation_warehouses = 1 if is_qualifying_work_order(self) else 0
			if cint(self.get("custom_use_operation_warehouses")) == 1:
				apply_operation_warehouses(self)
		return res

	def _get_effective_wo_target_qty(self, precision: int | None = None) -> float:
		"""Return `qty`, capped at upstream finished good qty when upstream Work Order(s) have finished with process loss."""
		from frappe.utils import flt
		from esoft_custom_bom.overrides.job_card import _get_job_card_batch_totals

		if precision is None:
			precision = self.precision("qty") or 2
		wo_qty = flt(self.qty, precision)
		if wo_qty <= 0 or not self.get("required_items"):
			return wo_qty

		effective_target = wo_qty
		for req in self.get("required_items") or []:
			up_filters = {
				"docstatus": 1,
				"status": ("not in", ["Stopped", "Closed"]),
				"production_item": req.item_code,
				"name": ("!=", self.name),
			}
			if self.production_plan:
				up_filters["production_plan"] = self.production_plan
			else:
				up_filters["company"] = self.company

			up_wos = frappe.get_all(
				"Work Order",
				filters=up_filters,
				fields=["name", "qty", "produced_qty", "process_loss_qty", "status"],
			)
			if not up_wos:
				continue

			total_up_good = 0.0
			all_up_done = True
			for up_wo in up_wos:
				ops = frappe.get_all(
					"Work Order Operation",
					filters={"parent": up_wo.name},
					fields=["name"],
					order_by="idx desc",
					limit=1,
				)
				if ops:
					up_good, up_exec = _get_job_card_batch_totals(up_wo.name, ops[0].name)
					up_pending = max(0.0, flt(flt(up_wo.qty, precision) - flt(up_exec, precision), precision))
					total_up_good += flt(up_good, precision)
				else:
					up_pending = max(
						0.0,
						flt(
							flt(up_wo.qty, precision)
							- flt(up_wo.produced_qty, precision)
							- flt(up_wo.process_loss_qty, precision),
							precision,
						),
					)
					total_up_good += flt(up_wo.produced_qty, precision)
				if up_pending > 0 and up_wo.status != "Completed":
					all_up_done = False

			if all_up_done and total_up_good > 0:
				per_wo_unit = flt(req.required_qty) / wo_qty
				if per_wo_unit > 0:
					up_equiv = flt(total_up_good / per_wo_unit, precision)
					effective_target = min(effective_target, up_equiv)

		return flt(effective_target, precision)

	def _get_effective_target_and_accounted_qty(self, precision: int | None = None) -> tuple[float, float]:
		from frappe.utils import flt

		if precision is None:
			precision = self.precision("qty") or 2
		effective_target = self._get_effective_wo_target_qty(precision)
		summary_loss = 0.0
		if self.get("operations"):
			from esoft_custom_bom.overrides.job_card import _get_job_card_batch_totals

			last_op = sorted(self.get("operations") or [], key=lambda r: r.idx or 0)[-1]
			completed_good, executed = _get_job_card_batch_totals(self.name, last_op.name)
			summary_loss = max(0.0, flt(executed - completed_good, precision))
		total_loss = max(flt(self.process_loss_qty, precision), summary_loss)
		accounted = flt(flt(self.produced_qty, precision) + total_loss, precision)
		return effective_target, accounted

	def get_status(self, status=None):
		from frappe.utils import flt

		status = super().get_status(status)
		if status == "In Process" and self.docstatus == 1 and flt(self.qty) > 0:
			precision = self.precision("qty") or 2
			effective_target, accounted = self._get_effective_target_and_accounted_qty(precision)
			if effective_target > 0 and effective_target < flt(self.qty, precision) and accounted >= effective_target:
				return "Completed"
		return status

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
def get_work_order_production_summary(work_order: str) -> dict:
	"""Return authoritative production, manufacture, and downstream availability summary for a Work Order."""
	if not work_order:
		return {}

	frappe.has_permission("Work Order", "read", doc=work_order, throw=True)
	wo = frappe.get_doc("Work Order", work_order)
	from frappe.utils import flt
	from esoft_custom_bom.overrides.job_card import _get_job_card_batch_totals
	from esoft_custom_bom.overrides.stock_entry import get_remaining_operation_process_loss

	precision = wo.precision("qty") or 2
	planned_qty = flt(wo.qty, precision)
	ops = sorted(wo.get("operations") or [], key=lambda r: r.idx or 0)

	if ops:
		last_op = ops[-1]
		completed_good_qty, executed_qty = _get_job_card_batch_totals(wo.name, last_op.name)
		completed_good_qty = flt(completed_good_qty, precision)
		process_loss_qty = max(0.0, flt(executed_qty - completed_good_qty, precision))
	else:
		completed_good_qty = flt(wo.produced_qty, precision)
		process_loss_qty = flt(wo.get("process_loss_qty"), precision)

	effective_target = wo._get_effective_wo_target_qty(precision)
	pending_qty = max(0.0, flt(effective_target - completed_good_qty - process_loss_qty, precision))

	mfg_res = frappe.db.sql(
		"""
		SELECT COALESCE(SUM(fg_completed_qty - IFNULL(process_loss_qty, 0)), 0)
		FROM `tabStock Entry`
		WHERE docstatus = 1
		  AND work_order = %s
		  AND purpose = 'Manufacture'
		  AND IFNULL(is_return, 0) = 0
		""",
		(wo.name,),
	)
	manufactured_qty = flt(mfg_res[0][0], precision) if mfg_res and mfg_res[0] else 0.0
	if ops:
		eligible_for_manufacture = max(0.0, flt(completed_good_qty - manufactured_qty, precision))
	elif cint(wo.skip_transfer):
		effective_target = wo._get_effective_wo_target_qty(precision)
		eligible_for_manufacture = max(
			0.0, flt(effective_target - manufactured_qty - process_loss_qty, precision)
		)
	else:
		eligible_for_manufacture = max(
			0.0,
			flt(
				flt(wo.material_transferred_for_manufacturing, precision)
				- manufactured_qty
				- process_loss_qty,
				precision,
			),
		)

	# Downstream availability: manufactured_qty minus net claimed by downstream WOs on same Production Plan
	claimed_qty = 0.0
	if wo.production_plan and wo.production_item:
		claimed_res = frappe.db.sql(
			"""
			SELECT COALESCE(SUM(
				CASE WHEN IFNULL(se.is_return, 0) = 0 THEN sed.transfer_qty ELSE -sed.transfer_qty END
			), 0)
			FROM `tabStock Entry` se
			INNER JOIN `tabStock Entry Detail` sed ON sed.parent = se.name
			INNER JOIN `tabWork Order` dwo ON dwo.name = se.work_order
			WHERE se.docstatus = 1
			  AND dwo.production_plan = %s
			  AND dwo.name != %s
			  AND se.purpose IN ('Material Transfer for Manufacture', 'Manufacture')
			  AND IFNULL(sed.s_warehouse, '') != ''
			  AND COALESCE(NULLIF(sed.original_item, ''), sed.item_code) = %s
			""",
			(wo.production_plan, wo.name, wo.production_item),
		)
		claimed_qty = max(0.0, flt(claimed_res[0][0], precision)) if claimed_res and claimed_res[0] else 0.0

	available_downstream_qty = max(0.0, flt(manufactured_qty - claimed_qty, precision))
	unbooked_process_loss = (
		get_remaining_operation_process_loss(wo.name, precision=precision) if ops else 0.0
	)

	return {
		"planned_qty": planned_qty,
		"completed_good_qty": completed_good_qty,
		"process_loss_qty": process_loss_qty,
		"pending_qty": pending_qty,
		"manufactured_qty": manufactured_qty,
		"eligible_for_manufacture": eligible_for_manufacture,
		"unbooked_process_loss": unbooked_process_loss,
		"available_downstream_qty": available_downstream_qty,
	}


def sync_work_order_production_fields(work_order: str | None) -> None:
	"""Persist Work Order summary fields (last completed, pending, total completed, actual) from authoritative backend data."""
	from frappe.utils import flt

	if not work_order or not frappe.db.exists("Work Order", work_order):
		return

	summary = get_work_order_production_summary(work_order)
	precision = frappe.get_precision("Work Order", "qty") or 2

	last_batch_row = frappe.db.sql(
		"""
		SELECT b.batch_completed_qty
		FROM `tabJob Card Partial Batch` b
		INNER JOIN `tabJob Card` jc ON jc.name = b.parent
		WHERE jc.work_order = %s
		  AND jc.docstatus != 2
		  AND b.parenttype = 'Job Card'
		  AND b.status = 'Active'
		ORDER BY COALESCE(b.completion_datetime, b.creation) DESC, b.idx DESC, b.creation DESC
		LIMIT 1
		""",
		(work_order,),
	)
	last_completed_qty = flt(last_batch_row[0][0], precision) if last_batch_row else 0.0
	total_completed_qty = flt(summary.get("completed_good_qty"), precision)
	pending_qty = flt(summary.get("pending_qty"), precision)

	updates = {
		"custom_last_completed_qty": last_completed_qty,
		"custom_pending_qty": pending_qty,
		"custom_total_completed_qty": total_completed_qty,
	}
	if frappe.db.has_column("Work Order", "custom_total_process_loss_qty"):
		updates["custom_total_process_loss_qty"] = flt(summary.get("process_loss_qty"), precision)
	completed_jcs_to_submit: list[str] = []
	wo_doc = frappe.get_doc("Work Order", work_order)
	if wo_doc.docstatus == 1:
		computed_status = wo_doc.get_status()
		if computed_status == "Completed":
			updates["custom_pending_qty"] = 0.0
			if wo_doc.status != "Completed":
				updates["status"] = "Completed"
			for op in wo_doc.get("operations") or []:
				if op.status != "Completed":
					frappe.db.set_value("Work Order Operation", op.name, "status", "Completed", update_modified=False)
			completed_jcs_to_submit = frappe.get_all(
				"Job Card",
				filters={"work_order": work_order, "docstatus": 0},
				pluck="name",
			)

	frappe.db.set_value(
		"Work Order",
		work_order,
		updates,
		update_modified=False,
	)

	if wo_doc.docstatus == 1 and wo_doc.production_plan and not frappe.flags.get("_syncing_wo_jcs"):
		pp_status = frappe.db.get_value("Production Plan", wo_doc.production_plan, "status")
		if pp_status not in ("Closed", "Completed", "Cancelled"):
			pp_doc = frappe.get_doc("Production Plan", wo_doc.production_plan)
			if pp_doc.docstatus == 1:
				pp_doc.set_status()
				if pp_doc.status != pp_status:
					pp_doc.db_set("status", pp_doc.status, update_modified=False)

	if completed_jcs_to_submit and not frappe.flags.get("_syncing_wo_jcs"):
		from frappe.utils import now_datetime, time_diff_in_seconds

		frappe.flags._syncing_wo_jcs = True
		try:
			for jc_name in completed_jcs_to_submit:
				jc_doc = frappe.get_doc("Job Card", jc_name)
				if jc_doc.docstatus != 0 or jc_doc.is_corrective_job_card:
					continue
				jc_prec = jc_doc.precision("total_completed_qty") or 2
				jc_target = jc_doc._get_effective_target_qty(jc_prec)
				if jc_target > 0 and jc_doc._get_accounted_qty(include_pending_flag=False) >= jc_target:
					now_dt = now_datetime()
					for tl in jc_doc.get("time_logs") or []:
						if tl.from_time and not tl.to_time:
							tl.to_time = now_dt
							tl.time_in_mins = max(0.0, time_diff_in_seconds(tl.to_time, tl.from_time) / 60.0)
					active_logs = [r for r in (jc_doc.get("custom_partial_completion_logs") or []) if r.status == "Active"]
					if active_logs and jc_doc.get("time_logs"):
						logs_good = sum(flt(r.batch_completed_qty, jc_prec) for r in active_logs)
						tl_good = sum(flt(t.completed_qty, jc_prec) for t in jc_doc.get("time_logs") or [])
						if flt(logs_good - tl_good, jc_prec) > 0:
							jc_doc.time_logs[-1].completed_qty = flt(
								flt(jc_doc.time_logs[-1].completed_qty, jc_prec) + (logs_good - tl_good),
								jc_prec,
							)
					jc_doc.is_paused = 0
					jc_doc.job_started = 0
					jc_doc.flags.ignore_permissions = True
					jc_doc.submit()
		finally:
			frappe.flags._syncing_wo_jcs = False


@frappe.whitelist()
def backfill_work_order_production_fields() -> dict:
	"""Recalculate and persist production quantity fields for all non-cancelled Work Orders."""
	wo_names = frappe.get_all("Work Order", filters={"docstatus": ("!=", 2)}, pluck="name")
	for wo_name in wo_names:
		sync_work_order_production_fields(wo_name)
	return {"updated": len(wo_names)}


@frappe.whitelist()
def get_downstream_requestable_qty(work_order: str) -> dict:
	"""Compute downstream Work Order requestable qty capped by upstream Work Order completed good qty."""
	from frappe.utils import flt
	from esoft_custom_bom.overrides.job_card import get_operation_released_good_qty

	wo = frappe.get_cached_doc("Work Order", work_order)
	precision = wo.precision("qty")
	if flt(wo.qty) <= 0:
		return {"has_upstream": False, "eligible_wo_qty": 0.0}

	eligible_wo_qty = None
	for req in wo.get("required_items") or []:
		up_filters = {
			"docstatus": 1,
			"status": ("not in", ["Stopped", "Closed"]),
			"production_item": req.item_code,
			"name": ("!=", wo.name),
		}
		if wo.production_plan:
			up_filters["production_plan"] = wo.production_plan
		else:
			up_filters["company"] = wo.company

		up_wos = frappe.get_all("Work Order", filters=up_filters, fields=["name", "produced_qty"])
		if not up_wos:
			continue

		total_upstream_good = 0.0
		for up_wo in up_wos:
			ops = frappe.get_all(
				"Work Order Operation",
				filters={"parent": up_wo.name},
				fields=["name"],
				order_by="idx desc",
				limit=1,
			)
			if ops:
				total_upstream_good += flt(get_operation_released_good_qty(up_wo.name, ops[0].name), precision)
			else:
				total_upstream_good += flt(up_wo.produced_qty, precision)

		# Deduct quantities already requested (submitted MR) or transferred for this item
		mr_res = frappe.db.sql(
			"""
			SELECT IFNULL(SUM(mri.stock_qty), 0)
			FROM `tabMaterial Request Item` mri
			INNER JOIN `tabMaterial Request` mr ON mr.name = mri.parent
			WHERE mr.docstatus = 1
			  AND mr.material_request_type = 'Material Transfer'
			  AND mri.item_code = %s
			  AND (
			      mr.work_order = %s
			      OR (%s != '' AND mr.work_order IN (
			          SELECT name FROM `tabWork Order`
			          WHERE production_plan = %s AND docstatus = 1
			      ))
			  )
			""",
			(req.item_code, wo.name, wo.production_plan or "", wo.production_plan or ""),
		)
		already_requested = flt(mr_res[0][0], precision) if mr_res and mr_res[0] else 0.0
		already_allocated = max(flt(req.transferred_qty, precision), already_requested)
		available_item_qty = max(0.0, flt(total_upstream_good - already_allocated, precision))

		per_wo_unit = flt(req.required_qty) / flt(wo.qty)
		if per_wo_unit > 0:
			wo_equiv = flt(available_item_qty / per_wo_unit, precision)
		else:
			wo_equiv = 0.0

		eligible_wo_qty = wo_equiv if eligible_wo_qty is None else min(eligible_wo_qty, wo_equiv)

	if eligible_wo_qty is None:
		return {"has_upstream": False, "eligible_wo_qty": None}

	return {"has_upstream": True, "eligible_wo_qty": max(0.0, flt(eligible_wo_qty, precision))}


@frappe.whitelist()
def make_material_request(
	source_name: str, target_doc: str | dict | None = None, for_qty: float | None = None
):
	from frappe import _
	from frappe.utils import flt
	from erpnext.manufacturing.doctype.work_order.work_order import (
		make_material_request as _erpnext_make_material_request,
	)

	if for_qty is None and frappe.flags.args:
		for_qty = frappe.flags.args.for_qty

	info = get_downstream_requestable_qty(source_name)
	if info.get("has_upstream"):
		eligible = flt(info.get("eligible_wo_qty"))
		if for_qty is not None and flt(for_qty) > eligible:
			frappe.throw(
				_(
					"Cannot request {0} units for Work Order {1}. Only {2} units are eligible based on upstream completed good quantity."
				).format(frappe.bold(flt(for_qty)), frappe.bold(source_name), frappe.bold(eligible)),
				title=_("Upstream Output Limit Exceeded"),
			)
		if for_qty is None:
			for_qty = eligible

	doc = _erpnext_make_material_request(source_name, target_doc=target_doc, for_qty=for_qty)

	wo = frappe.get_cached_doc("Work Order", source_name)
	ops = sorted(wo.get("operations") or [], key=lambda r: r.idx or 0)
	target_wh = None
	if ops:
		wh_matches = frappe.get_all(
			"Warehouse",
			filters={
				"custom_operation": ops[0].operation,
				"company": wo.company,
				"disabled": 0,
				"is_group": 0,
			},
			pluck="name",
		)
		if len(wh_matches) == 1:
			target_wh = wh_matches[0]
		elif len(wh_matches) > 1:
			for candidate in (wo.fg_warehouse, wo.wip_warehouse):
				if candidate and candidate in wh_matches:
					target_wh = candidate
					break

	from_whs = set()
	for row in doc.get("items") or []:
		if target_wh:
			row.warehouse = target_wh
		up_filters = {
			"docstatus": 1,
			"status": ("not in", ["Stopped", "Closed"]),
			"production_item": row.item_code,
			"name": ("!=", wo.name),
		}
		if wo.production_plan:
			up_filters["production_plan"] = wo.production_plan
		else:
			up_filters["company"] = wo.company
		up_fg = frappe.db.get_value("Work Order", up_filters, "fg_warehouse")
		if up_fg:
			row.from_warehouse = up_fg
			from_whs.add(up_fg)

	if target_wh:
		doc.set_warehouse = target_wh
	if len(from_whs) == 1:
		doc.set_from_warehouse = next(iter(from_whs))

	return doc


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
