# Copyright (c) 2026, esoft_custom_bom and contributors
# For license information, please see license.txt

import frappe
from erpnext.manufacturing.doctype.job_card.job_card import (
	JobCard,
	make_stock_entry as erpnext_make_stock_entry,
)
from frappe import _
from frappe.model.mapper import get_mapped_doc
from frappe.utils import cint, flt, time_diff_in_hours


def get_operation_execution_totals(
	work_order: str,
	operation_id: str | None,
	*,
	exclude_job_card: str | None = None,
) -> tuple[float, float, float]:
	"""
	Return `(completed_qty, process_loss_qty, executed_qty)` across submitted,
	non-corrective Job Cards for `(work_order, operation_id)`.
	"""
	if not work_order or not operation_id:
		return 0.0, 0.0, 0.0

	filters = {
		"docstatus": 1,
		"work_order": work_order,
		"operation_id": operation_id,
		"is_corrective_job_card": 0,
	}
	if exclude_job_card:
		filters["name"] = ("!=", exclude_job_card)

	data = frappe.get_all(
		"Job Card",
		fields=[
			{"SUM": "total_completed_qty", "as": "completed_qty"},
			{"SUM": "process_loss_qty", "as": "process_loss_qty"},
		],
		filters=filters,
	)
	if not data:
		return 0.0, 0.0, 0.0

	completed = flt(data[0].completed_qty)
	loss = flt(data[0].process_loss_qty)
	return completed, loss, flt(completed + loss)


def get_open_job_card_transferred_qty(
	work_order: str,
	operation_id: str | None,
	*,
	exclude_job_card: str | None = None,
) -> float:
	"""Return total `transferred_qty` across Draft non-corrective Job Cards for `(work_order, operation_id)`."""
	if not work_order or not operation_id:
		return 0.0

	filters = {
		"docstatus": 0,
		"work_order": work_order,
		"operation_id": operation_id,
		"is_corrective_job_card": 0,
	}
	if exclude_job_card:
		filters["name"] = ("!=", exclude_job_card)

	data = frappe.get_all(
		"Job Card",
		fields=[{"SUM": "transferred_qty", "as": "transferred_qty"}],
		filters=filters,
	)
	return flt(data[0].transferred_qty) if data else 0.0


def get_allocated_job_card_qty(
	work_order: str,
	operation_id: str | None,
	*,
	exclude_job_card: str | None = None,
) -> float:
	"""Return sum of `for_quantity` across non-cancelled, non-corrective Job Cards for `(work_order, operation_id)`."""
	if not work_order or not operation_id:
		return 0.0

	filters = {
		"docstatus": ("<", 2),
		"work_order": work_order,
		"operation_id": operation_id,
		"is_corrective_job_card": 0,
	}
	if exclude_job_card:
		filters["name"] = ("!=", exclude_job_card)

	data = frappe.get_all(
		"Job Card",
		fields=[{"SUM": "for_quantity", "as": "for_quantity"}],
		filters=filters,
	)
	return flt(data[0].for_quantity) if data else 0.0


def get_net_work_order_item_transfers(
	work_order: str,
	*,
	exclude_stock_entry: str | None = None,
) -> dict[str, float]:
	"""
	Compute net Stock UOM quantities transferred to WIP (`transferred - returned`, clamped at 0)
	from submitted `Material Transfer for Manufacture` Stock Entries against `work_order`.
	"""
	if not work_order:
		return {}

	cond_exclude = "AND se.name != %(exclude_se)s" if exclude_stock_entry else ""
	rows = frappe.db.sql(
		f"""
		SELECT
			COALESCE(NULLIF(sed.original_item, ''), sed.item_code) AS item_code,
			SUM(CASE WHEN IFNULL(se.is_return, 0) = 0 THEN sed.transfer_qty ELSE -sed.transfer_qty END) AS net_qty
		FROM `tabStock Entry` se
		INNER JOIN `tabStock Entry Detail` sed ON sed.parent = se.name
		WHERE se.docstatus = 1
		  AND se.work_order = %(wo)s
		  AND se.purpose = 'Material Transfer for Manufacture'
		  AND IFNULL(sed.s_warehouse, '') != ''
		  {cond_exclude}
		GROUP BY COALESCE(NULLIF(sed.original_item, ''), sed.item_code)
		""",
		{"wo": work_order, "exclude_se": exclude_stock_entry},
		as_dict=True,
	)
	return {r.item_code: max(0.0, flt(r.net_qty)) for r in rows if r.item_code}


def get_operation_mtm_fg_transferred(
	work_order: str,
	operation_id: str | None,
	*,
	exclude_stock_entry: str | None = None,
) -> float:
	"""
	Return net `fg_completed_qty` across submitted `Material Transfer for Manufacture` entries
	covering `(work_order, operation_id)` (including Job-Card-linked MTM for this operation and
	any Work-Order-level MTM with empty `job_card`).
	"""
	if not work_order or not operation_id:
		return 0.0

	jc_names = frappe.get_all(
		"Job Card",
		filters={
			"work_order": work_order,
			"operation_id": operation_id,
			"docstatus": ("<", 2),
			"is_corrective_job_card": 0,
		},
		pluck="name",
	)

	cond_exclude = "AND se.name != %(exclude_se)s" if exclude_stock_entry else ""
	if jc_names:
		jc_filter = "AND (IFNULL(se.job_card, '') = '' OR se.job_card IN %(jc_names)s)"
	else:
		jc_filter = "AND IFNULL(se.job_card, '') = ''"

	res = frappe.db.sql(
		f"""
		SELECT SUM(CASE WHEN IFNULL(se.is_return, 0) = 0 THEN se.fg_completed_qty ELSE -se.fg_completed_qty END)
		FROM `tabStock Entry` se
		WHERE se.docstatus = 1
		  AND se.work_order = %(wo)s
		  AND se.purpose = 'Material Transfer for Manufacture'
		  {jc_filter}
		  {cond_exclude}
		""",
		{"wo": work_order, "jc_names": tuple(jc_names), "exclude_se": exclude_stock_entry},
	)
	return max(0.0, flt(res[0][0])) if res and res[0] else 0.0


def get_operation_required_items_map(wo, operation: str | None) -> dict[str, dict]:
	"""
	Aggregate `Work Order Item` requirements per `item_code` for `operation`,
	also recording total Work Order `required_qty` across all operations.
	"""
	op_req_by_item: dict[str, dict] = {}
	total_req_by_item: dict[str, float] = {}

	for item in wo.get("required_items") or []:
		if not item.item_code:
			continue
		total_req_by_item[item.item_code] = total_req_by_item.get(item.item_code, 0.0) + flt(item.required_qty)
		if item.operation and operation and item.operation != operation:
			continue
		bucket = op_req_by_item.setdefault(
			item.item_code,
			{
				"item_code": item.item_code,
				"op_required_qty": 0.0,
				"source_warehouse": item.source_warehouse,
			},
		)
		bucket["op_required_qty"] += flt(item.required_qty)
		if not bucket["source_warehouse"] and item.source_warehouse:
			bucket["source_warehouse"] = item.source_warehouse

	for item_code, bucket in op_req_by_item.items():
		bucket["total_wo_required_qty"] = total_req_by_item.get(item_code, bucket["op_required_qty"])

	return op_req_by_item


def compute_job_card_transfer_plan(
	jc,
	wo,
	batch_qty: float,
	*,
	exclude_stock_entry: str | None = None,
	allow_excess: bool = False,
) -> dict:
	"""
	Compute per-item additional Material Transfer quantities for `jc` at `batch_qty`.

	Reconciles materials already transferred to Work Order WIP (e.g., pre-transferred
	consumables from `Stores` or prior surplus on the operation) against cumulative
	operation target (`executed + open draft transfers + batch_qty`) so subsequent partial
	batches transfer only the additional shortage and never require duplicate transfers.
	"""
	wo_qty = flt(wo.qty)
	_c, _l, already_executed_op = get_operation_execution_totals(wo.name, jc.operation_id)
	open_draft_transferred = get_open_job_card_transferred_qty(wo.name, jc.operation_id)
	net_wo_transfers = get_net_work_order_item_transfers(wo.name, exclude_stock_entry=exclude_stock_entry)
	op_req_map = get_operation_required_items_map(wo, jc.operation)

	cumulative_target_fg = flt(already_executed_op) + flt(open_draft_transferred) + flt(batch_qty)
	items_plan = []

	for jc_item in jc.get("items") or []:
		precision = jc_item.precision("required_qty") or 3
		op_info = op_req_map.get(jc_item.item_code)
		if op_info and wo_qty > 0:
			op_item_req = flt(op_info["op_required_qty"])
			total_wo_item_req = flt(op_info["total_wo_required_qty"])
			item_ratio = op_item_req / wo_qty
			net_transferred = flt(net_wo_transfers.get(jc_item.item_code, 0.0))

			cumulative_needed = (op_item_req * cumulative_target_fg) / wo_qty
			additional_needed = max(0.0, cumulative_needed - net_transferred)

			if not allow_excess:
				remaining_wo_item = max(0.0, total_wo_item_req - net_transferred)
				remaining_jc_item = max(0.0, flt(jc_item.required_qty) - flt(jc_item.transferred_qty))
				qty_to_transfer = min(additional_needed, remaining_wo_item, remaining_jc_item)
			else:
				qty_to_transfer = additional_needed
		else:
			if flt(jc.for_quantity) > 0:
				item_ratio = flt(jc_item.required_qty) / flt(jc.for_quantity)
				raw_batch = (flt(jc_item.required_qty) * flt(batch_qty)) / flt(jc.for_quantity)
			else:
				item_ratio = 0.0
				raw_batch = 0.0
			remaining_jc_item = max(0.0, flt(jc_item.required_qty) - flt(jc_item.transferred_qty))
			qty_to_transfer = min(raw_batch, remaining_jc_item) if not allow_excess else raw_batch
			net_transferred = flt(jc_item.transferred_qty)
			total_wo_item_req = flt(jc_item.required_qty)

		qty_to_transfer = flt(qty_to_transfer, precision)
		if qty_to_transfer < 0:
			qty_to_transfer = 0.0

		items_plan.append(
			{
				"job_card_item": jc_item.name,
				"item_code": jc_item.item_code,
				"item_name": jc_item.item_name,
				"uom": jc_item.uom,
				"source_warehouse": jc_item.source_warehouse or (op_info["source_warehouse"] if op_info else None),
				"item_ratio": item_ratio,
				"jc_required_qty": flt(jc_item.required_qty),
				"jc_transferred_qty": flt(jc_item.transferred_qty),
				"wo_transferred_qty": net_transferred,
				"wo_required_qty": total_wo_item_req,
				"qty_to_transfer": qty_to_transfer,
			}
		)

	return {
		"already_executed_op": already_executed_op,
		"open_draft_transferred": open_draft_transferred,
		"cumulative_target_fg": cumulative_target_fg,
		"items": items_plan,
	}


class CustomJobCard(JobCard):
	def onload(self):
		if hasattr(super(), "onload"):
			super().onload()
		wip_covered = False
		if not self.is_new() and self.docstatus == 0 and not self.finished_good:
			if flt(self.transferred_qty) > 0:
				wip_covered = True
			elif self.work_order and self.items and not self.skip_material_transfer:
				wo = frappe.get_cached_doc("Work Order", self.work_order)
				if cint(wo.get("custom_use_operation_warehouses")):
					pending_jc = max(0.0, flt(self.for_quantity) - flt(self.transferred_qty))
					if pending_jc > 0:
						plan = compute_job_card_transfer_plan(self, wo, pending_jc)
						wip_covered = bool(plan.get("items")) and not any(
							flt(r["qty_to_transfer"]) > 0 for r in plan["items"]
						)
		self.set_onload("esoft_wip_covered", wip_covered)

	def set_process_loss(self):
		"""
		In standard ERPNext, set_process_loss auto-calculates:
		process_loss_qty = for_quantity - total_completed_qty
		which treats any incomplete remainder as destroyed/scrapped.
		In our workflow, we preserve explicit process_loss_qty if entered by user,
		but do NOT auto-assign the uncompleted pending balance as process loss.
		"""
		if not self.process_loss_qty:
			self.process_loss_qty = 0.0

	@frappe.whitelist()
	def start_timer(self, **kwargs):
		"""Allow starting job timer when partial materials or WIP coverage exist."""
		self.flags._starting_partial_timer = True
		try:
			return super().start_timer(**kwargs)
		finally:
			self.flags._starting_partial_timer = None

	def _prepare_open_time_logs_for_completion(self, kwargs) -> float:
		"""
		Return completed qty already committed on closed or non-target `time_logs` rows
		(excluding open row(s) that `super().add_time_logs()` will overwrite with `kwargs.qty`),
		and ensure at most one open row receives `kwargs.qty` when `employees` is empty.
		"""
		if self.sub_operations or not kwargs.get("end_time") or not self.get("time_logs"):
			return flt(self.total_completed_qty)

		employees = self.get("employee") or []
		emp_names = {e.get("employee") for e in employees if e.get("employee")}

		if not emp_names:
			open_rows = [r for r in self.time_logs if not r.to_time and r.from_time]
		else:
			target_emp = employees[-1].get("employee")
			open_rows = [r for r in self.time_logs if not r.to_time and r.get("employee") == target_emp]

		# Close any earlier duplicate open rows so core add_time_logs() only writes `kwargs.qty`
		# onto the single latest active open row (`open_rows[-1]`).
		for stale_row in open_rows[:-1]:
			stale_row.to_time = kwargs.end_time
			stale_row.time_in_mins = (
				flt(time_diff_in_hours(stale_row.to_time, stale_row.from_time)) * 60
				if stale_row.from_time
				else 0.0
			)

		target_row_ids = {id(open_rows[-1])} if open_rows else set()
		return flt(sum(flt(r.completed_qty) for r in self.time_logs if id(r) not in target_row_ids))

	@frappe.whitelist()
	def complete_job_card(self, **kwargs):
		"""Accept explicit `process_loss_qty` and keep v16.19 / v16.32 completion flows aligned."""
		kwargs = frappe._dict(kwargs)
		frappe.has_permission("Job Card", "write", doc=self, throw=True)

		batch_completed = flt(kwargs.get("qty"))

		if "process_loss_qty" in kwargs and kwargs.get("process_loss_qty") is not None:
			loss_qty = flt(kwargs.get("process_loss_qty"))
			if loss_qty < 0:
				frappe.throw(_("Process Loss Qty cannot be negative."))
			self.process_loss_qty = loss_qty
		else:
			loss_qty = flt(self.process_loss_qty)

		precision = self.precision("total_completed_qty") or 2
		original_total_completed = flt(self.total_completed_qty)
		already_completed = flt(self._prepare_open_time_logs_for_completion(kwargs), precision)
		planned_executed = flt(already_completed + batch_completed + loss_qty, precision)
		self.total_completed_qty = already_completed
		self.flags._partial_batch_completion_qty = planned_executed
		try:
			if hasattr(self, "validate_completion_qty_split"):
				# ERPNext v16.32.3+ expects cycle-scoped `for_quantity` and explicit `pending_qty`.
				total_target = flt(kwargs.get("for_quantity") or self.for_quantity)
				already_split = (
					kwargs.get("pending_qty") is not None
					and flt(
						batch_completed + flt(kwargs.get("pending_qty")) + loss_qty,
						precision,
					)
					== flt(kwargs.get("for_quantity"), precision)
				)
				if not already_split:
					cycle_for_qty = max(0.0, flt(total_target - already_completed, precision))
					kwargs.for_quantity = cycle_for_qty
					kwargs.pending_qty = flt(cycle_for_qty - batch_completed - loss_qty, precision)

			return super().complete_job_card(**kwargs)
		except Exception:
			self.total_completed_qty = original_total_completed
			raise
		finally:
			self.flags._partial_batch_completion_qty = None

	def before_validate(self):
		if self.docstatus == 1:
			self.adjust_for_quantity_for_partial_batch()
		if hasattr(super(), "before_validate"):
			super().before_validate()

	def validate(self):
		if flt(self.process_loss_qty) < 0:
			frappe.throw(_("Process Loss Qty cannot be negative."))
		super().validate()
		self.validate_operation_qty_within_work_order()
		self.validate_transferred_materials_for_work_order()

	def before_submit(self):
		self.adjust_for_quantity_for_partial_batch()
		self.validate_operation_qty_within_work_order()
		self.validate_transferred_materials_for_work_order()
		if hasattr(super(), "before_submit"):
			super().before_submit()

	def validate_transfer_qty(self):
		"""
		Allow starting timers, partial batch completion, and subsequent partial Job Cards without
		duplicate physical transfers when either the current Job Card or the Work Order WIP already
		holds sufficient transferred materials for the executed operation quantity.
		"""
		if (
			self.docstatus == 0
			and self.flags.get("_starting_partial_timer")
			and not self.finished_good
			and not self.is_corrective_job_card
			and self.items
		):
			precision = self.precision("total_completed_qty") or 2
			executed_so_far = flt(flt(self.total_completed_qty) + flt(self.process_loss_qty), precision)
			if flt(self.transferred_qty, precision) > executed_so_far:
				return
			remaining_jc = max(0.0, flt(flt(self.for_quantity) - executed_so_far, precision))
			if remaining_jc > 0:
				try:
					if self._is_operation_transfer_covered_by_work_order(
						target_executed=flt(executed_so_far + min(1.0, remaining_jc), precision)
					):
						return
				except frappe.ValidationError:
					pass

		partial_target = self.flags.get("_partial_batch_completion_qty")
		if (
			self.docstatus == 0
			and partial_target is not None
			and not self.finished_good
			and not self.is_corrective_job_card
			and self.items
		):
			precision = self.precision("total_completed_qty") or 2
			if flt(self.transferred_qty, precision) >= flt(partial_target, precision):
				return
			if self._is_operation_transfer_covered_by_work_order(target_executed=flt(partial_target)):
				return

		if (
			self.work_order
			and not self.finished_good
			and not self.is_corrective_job_card
			and self.items
			and flt(self.transferred_qty) < flt(self.for_quantity)
			and self._is_operation_transfer_covered_by_work_order()
		):
			return
		super().validate_transfer_qty()

	def adjust_for_quantity_for_partial_batch(self):
		"""
		When submitting a Job Card with a partial batch (completed + process loss < for_quantity),
		adjust for_quantity to match the actual executed batch (completed_qty + process_loss_qty),
		and scale Job Card Item `required_qty` so settled partial batches leave the balance pending
		on the Work Order instead of triggering stale pending-transfer prompts.
		"""
		precision = self.precision("total_completed_qty") or 2
		completed = flt(self.total_completed_qty, precision)
		loss = flt(self.process_loss_qty, precision)
		if loss < 0:
			frappe.throw(_("Process Loss Qty cannot be negative."))
		effective_batch = flt(completed + loss, precision)

		if effective_batch > 0 and flt(self.for_quantity, precision) > effective_batch:
			self.for_quantity = effective_batch

		if (
			(hasattr(self, "pending_qty") or "pending_qty" in self.as_dict())
			and effective_batch > 0
			and flt(self.for_quantity, precision) == effective_batch
		):
			# Keep ERPNext v16.32.3+ `validate_job_card()` and Work Order remaining balance aligned
			self.pending_qty = 0.0

		self._sync_job_card_items_for_adjusted_qty()

	def _sync_job_card_items_for_adjusted_qty(self):
		if self.docstatus != 1 or not self.work_order or not self.items or not flt(self.for_quantity):
			return

		wo = frappe.get_cached_doc("Work Order", self.work_order)
		wo_qty = flt(wo.qty)
		if wo_qty <= 0:
			return

		wo_req_by_item: dict[str, float] = {}
		for wo_item in wo.get("required_items") or []:
			if wo_item.operation and self.operation and wo_item.operation != self.operation:
				continue
			wo_req_by_item[wo_item.item_code] = wo_req_by_item.get(wo_item.item_code, 0.0) + flt(
				wo_item.required_qty
			)

		for row in self.items:
			if row.item_code not in wo_req_by_item:
				continue
			item_precision = row.precision("required_qty") or 3
			proportional_req = flt((wo_req_by_item[row.item_code] * flt(self.for_quantity)) / wo_qty, item_precision)
			row.required_qty = max(proportional_req, flt(row.transferred_qty, item_precision))

	def validate_operation_qty_within_work_order(self):
		"""
		For Operation-Wise Warehouse Work Orders, ensure cumulative Job Card allocations and
		executed (`completed + process_loss`) quantities cannot exceed Work Order `qty`,
		even when `Manufacturing Settings.overproduction_percentage_for_work_order` is raised.
		"""
		if not self.work_order or not self.operation_id or self.is_corrective_job_card:
			return

		wo = frappe.get_cached_doc("Work Order", self.work_order)
		if not cint(wo.get("custom_use_operation_warehouses")):
			return

		precision = self.precision("total_completed_qty") or 2
		wo_qty = flt(wo.qty)
		other_allocated = get_allocated_job_card_qty(wo.name, self.operation_id, exclude_job_card=self.name)
		_c, _l, other_executed = get_operation_execution_totals(wo.name, self.operation_id, exclude_job_card=self.name)

		current_executed = flt(self.total_completed_qty) + flt(self.process_loss_qty)
		if flt(other_executed + current_executed, precision) > flt(wo_qty, precision):
			frappe.throw(
				_(
					"Cannot complete/record {0} units for operation {1} of Work Order {2}. "
					"Total executed quantity ({3}) cannot exceed Work Order quantity ({4})."
				).format(
					frappe.bold(current_executed),
					frappe.bold(self.operation),
					frappe.bold(self.work_order),
					frappe.bold(flt(other_executed + current_executed, precision)),
					frappe.bold(wo_qty),
				),
				title=_("Work Order Quantity Exceeded"),
			)

		if flt(other_allocated + flt(self.for_quantity), precision) > flt(wo_qty, precision):
			frappe.throw(
				_(
					"Total Job Card Qty ({0}) for operation {1} of Work Order {2} "
					"cannot exceed Work Order quantity ({3})."
				).format(
					frappe.bold(flt(other_allocated + flt(self.for_quantity), precision)),
					frappe.bold(self.operation),
					frappe.bold(self.work_order),
					frappe.bold(wo_qty),
				),
				title=_("Extra Job Card Quantity"),
			)

	def validate_transferred_materials_for_work_order(self, effective_batch_override: float | None = None):
		"""
		Ensure that cumulative executed quantity (`completed + process_loss`) on the operation
		does not exceed the net quantity of materials transferred to the Work Order WIP warehouse.
		"""
		effective_batch = (
			flt(effective_batch_override)
			if effective_batch_override is not None
			else flt(self.total_completed_qty) + flt(self.process_loss_qty)
		)
		if not self.work_order or effective_batch <= 0:
			return

		wo = frappe.get_doc("Work Order", self.work_order)
		if wo.skip_transfer or not wo.required_items:
			return

		_c, _l, already_executed = get_operation_execution_totals(
			self.work_order, self.operation_id, exclude_job_card=self.name
		)
		total_operation_executed = already_executed + effective_batch

		precision = self.precision("total_completed_qty") or 2
		wo_qty = flt(wo.qty)
		if wo_qty <= 0:
			return

		net_wo_transfers = get_net_work_order_item_transfers(self.work_order)
		op_req_map = get_operation_required_items_map(wo, self.operation)

		for item_code, info in op_req_map.items():
			op_item_req = flt(info["op_required_qty"])
			if op_item_req <= 0:
				continue

			ratio = op_item_req / wo_qty
			transferred = net_wo_transfers.get(item_code)
			if transferred is None:
				# Fallback to Work Order Item fields if no SLE/SE lookup rows exist
				row_vals = [
					max(0.0, flt(r.transferred_qty) - flt(r.get("returned_qty")))
					for r in wo.required_items
					if r.item_code == item_code
				]
				transferred = max(row_vals) if row_vals else 0.0

			required_for_executed = (op_item_req * total_operation_executed) / wo_qty
			max_allowed_fg = (transferred * wo_qty) / op_item_req if op_item_req else 0.0

			if flt(required_for_executed, precision) > flt(transferred, precision):
				frappe.throw(
					_(
						"Cannot complete {0} units for operation {1} of Work Order {2}. "
						"Only {3} units of required item {4} have been transferred for manufacturing "
						"(Max allowed: {5} units, Already completed/lost: {6})."
					).format(
						frappe.bold(effective_batch),
						frappe.bold(self.operation),
						frappe.bold(self.work_order),
						frappe.bold(transferred),
						frappe.bold(item_code),
						frappe.bold(flt(max_allowed_fg, precision)),
						frappe.bold(already_executed),
					),
					title=_("Insufficient Transferred Materials"),
				)

	def _is_operation_transfer_covered_by_work_order(self, target_executed: float | None = None) -> bool:
		"""
		Return True only if Work Order WIP already holds all required materials for
		cumulative executed operation qty AND cumulative net operation MTM `fg_completed_qty`
		covers it.
		"""
		if not self.work_order or not self.operation_id:
			return False

		wo = frappe.get_doc("Work Order", self.work_order)
		if wo.skip_transfer or wo.transfer_material_against != "Job Card":
			return False

		self.validate_transferred_materials_for_work_order(effective_batch_override=target_executed)

		_c, _l, already_executed = get_operation_execution_totals(
			self.work_order, self.operation_id, exclude_job_card=self.name
		)
		current_qty = (
			flt(target_executed)
			if target_executed is not None
			else flt(self.total_completed_qty) + flt(self.process_loss_qty)
		)
		total_operation_executed = already_executed + current_qty
		if total_operation_executed <= 0:
			return False

		net_op_fg_transferred = get_operation_mtm_fg_transferred(self.work_order, self.operation_id)
		precision = self.precision("total_completed_qty") or 2
		return flt(net_op_fg_transferred, precision) >= flt(total_operation_executed, precision)


@frappe.whitelist()
def get_partial_transfer_context(job_card: str) -> dict:
	"""Return pending qty, WIP-covered items, and default batch qty for the Job Card transfer dialog."""
	jc = frappe.get_doc("Job Card", job_card)
	frappe.has_permission("Job Card", "read", doc=jc, throw=True)
	precision = jc.precision("for_quantity") or 2
	allow_excess = cint(frappe.db.get_single_value("Manufacturing Settings", "job_card_excess_transfer"))

	pending_jc_qty = max(0.0, flt(jc.for_quantity) - flt(jc.transferred_qty))
	max_transferable = pending_jc_qty

	if not jc.work_order or jc.track_semi_finished_goods or jc.is_corrective_job_card:
		return {
			"pending_qty": flt(pending_jc_qty, precision),
			"max_transferable_qty": flt(max_transferable, precision),
			"all_transferred_in_wip": False,
			"allow_excess": bool(allow_excess),
			"items": [],
		}

	wo = frappe.get_doc("Work Order", jc.work_order)
	if cint(wo.get("custom_use_operation_warehouses")) and not allow_excess:
		_c, _l, already_executed = get_operation_execution_totals(wo.name, jc.operation_id)
		open_draft_tr = get_open_job_card_transferred_qty(wo.name, jc.operation_id)
		remaining_wo = max(0.0, flt(wo.qty) - already_executed - open_draft_tr)
		max_transferable = min(pending_jc_qty, remaining_wo)

	plan = compute_job_card_transfer_plan(
		jc,
		wo,
		flt(max_transferable, precision),
		allow_excess=bool(allow_excess),
	)
	has_positive_transfer = any(flt(row["qty_to_transfer"]) > 0 for row in plan["items"])
	return {
		"pending_qty": flt(pending_jc_qty, precision),
		"max_transferable_qty": flt(max_transferable, precision),
		"already_executed_op": flt(plan["already_executed_op"], precision),
		"open_draft_transferred": flt(plan["open_draft_transferred"], precision),
		"all_transferred_in_wip": bool(jc.items and max_transferable > 0 and not has_positive_transfer),
		"allow_excess": bool(allow_excess),
		"items": plan["items"],
	}


@frappe.whitelist()
def get_job_card_transfer_items(job_card: str, qty: float) -> list[dict]:
	"""Recalculate proportional additional transfer rows for an updated `fg_completed_qty` in Stock Entry."""
	jc = frappe.get_doc("Job Card", job_card)
	frappe.has_permission("Job Card", "read", doc=jc, throw=True)
	if not jc.work_order:
		return []
	wo = frappe.get_doc("Work Order", jc.work_order)
	allow_excess = cint(frappe.db.get_single_value("Manufacturing Settings", "job_card_excess_transfer"))
	plan = compute_job_card_transfer_plan(jc, wo, flt(qty), allow_excess=bool(allow_excess))
	return plan["items"]


@frappe.whitelist()
def make_stock_entry(source_name: str, target_doc=None, qty: float | None = None):
	"""
	Create a Material Transfer Stock Entry from `Job Card`, supporting explicit partial `qty`
	and reconciling any unallocated WIP balances already transferred on the Work Order.
	"""
	jc = frappe.get_doc("Job Card", source_name)
	frappe.has_permission("Job Card", "read", doc=jc, throw=True)
	frappe.has_permission("Stock Entry", "create", throw=True)
	if not jc.work_order or jc.track_semi_finished_goods or jc.is_corrective_job_card:
		return erpnext_make_stock_entry(source_name, target_doc=target_doc)

	wo = frappe.get_doc("Work Order", jc.work_order)
	precision = jc.precision("for_quantity") or 2
	allow_excess = cint(frappe.db.get_single_value("Manufacturing Settings", "job_card_excess_transfer"))
	if allow_excess and qty is None:
		return erpnext_make_stock_entry(source_name, target_doc=target_doc)
	pending_jc_qty = max(0.0, flt(jc.for_quantity) - flt(jc.transferred_qty))

	if qty is None:
		batch_qty = pending_jc_qty
		if cint(wo.get("custom_use_operation_warehouses")) and not allow_excess:
			_c, _l, already_executed = get_operation_execution_totals(wo.name, jc.operation_id)
			open_draft_tr = get_open_job_card_transferred_qty(wo.name, jc.operation_id)
			remaining_wo = max(0.0, flt(wo.qty) - already_executed - open_draft_tr)
			batch_qty = min(batch_qty, remaining_wo)
	else:
		batch_qty = flt(qty)
		if batch_qty <= 0:
			frappe.throw(_("Transfer quantity must be greater than 0."))
		if not allow_excess and flt(batch_qty, precision) > flt(pending_jc_qty, precision):
			frappe.throw(
				_("Cannot transfer {0} units for Job Card {1}; only {2} units are pending.").format(
					frappe.bold(batch_qty), frappe.bold(jc.name), frappe.bold(pending_jc_qty)
				),
				title=_("Excess Transfer"),
			)
		if cint(wo.get("custom_use_operation_warehouses")) and not allow_excess:
			_c, _l, already_executed = get_operation_execution_totals(wo.name, jc.operation_id)
			open_draft_tr = get_open_job_card_transferred_qty(wo.name, jc.operation_id)
			remaining_wo = max(0.0, flt(wo.qty) - already_executed - open_draft_tr)
			if flt(batch_qty, precision) > flt(remaining_wo, precision):
				frappe.throw(
					_(
						"Cannot transfer {0} units for Work Order {1}; only {2} units remain to transfer."
					).format(frappe.bold(batch_qty), frappe.bold(wo.name), frappe.bold(remaining_wo)),
					title=_("Work Order Quantity Exceeded"),
				)

	plan = compute_job_card_transfer_plan(
		jc,
		wo,
		batch_qty,
		allow_excess=bool(allow_excess),
	)
	qty_by_jc_item = {row["job_card_item"]: row["qty_to_transfer"] for row in plan["items"]}

	if not any(flt(v) > 0 for v in qty_by_jc_item.values()):
		if jc.items:
			frappe.throw(
				_(
					"All required materials for Job Card {0} are already transferred to WIP Warehouse {1}."
				).format(frappe.bold(jc.name), frappe.bold(jc.wip_warehouse)),
				title=_("Already Transferred to WIP"),
			)

	def update_item(source, target, source_parent):
		target.t_warehouse = source_parent.wip_warehouse
		if not target.conversion_factor:
			target.conversion_factor = 1
		if source.name in qty_by_jc_item:
			target.qty = flt(qty_by_jc_item[source.name])
		else:
			pending_rm_qty = flt(source.required_qty) - flt(source.transferred_qty)
			if pending_rm_qty > 0:
				target.qty = pending_rm_qty

	def set_missing_values(source, target):
		if source.finished_good and not source.target_warehouse:
			frappe.throw(_("Please set the Target Warehouse in the Job Card"))

		if not source.skip_material_transfer or source.backflush_from_wip_warehouse:
			if not source.wip_warehouse:
				frappe.throw(_("Please set the WIP Warehouse in the Job Card"))

		target.purpose = "Material Transfer for Manufacture"
		target.from_bom = 1
		if source.semi_fg_bom:
			target.bom_no = source.semi_fg_bom

		target.fg_completed_qty = batch_qty if batch_qty > 0 else 0

		target.set_missing_values()
		target.set_stock_entry_type()

		wo_allows_alternate_item = frappe.db.get_value(
			"Work Order", target.work_order, "allow_alternative_item"
		)
		try:
			from erpnext.stock.doctype.stock_entry.stock_entry import set_previous_operation_serial_batch
		except ImportError:
			set_previous_operation_serial_batch = None

		for item in target.items:
			item.allow_alternative_item = int(
				wo_allows_alternate_item
				and frappe.get_cached_value("Item", item.item_code, "allow_alternative_item")
			)
			if set_previous_operation_serial_batch:
				set_previous_operation_serial_batch(target, item)

	return get_mapped_doc(
		"Job Card",
		source_name,
		{
			"Job Card": {
				"doctype": "Stock Entry",
				"field_map": {"name": "job_card", "for_quantity": "fg_completed_qty"},
			},
			"Job Card Item": {
				"doctype": "Stock Entry Detail",
				"field_map": {
					"source_warehouse": "s_warehouse",
					"required_qty": "qty",
					"name": "job_card_item",
				},
				"postprocess": update_item,
				"condition": lambda doc: flt(qty_by_jc_item.get(doc.name, 0.0)) > 0,
			},
		},
		target_doc,
		set_missing_values,
	)


@frappe.whitelist()
def make_stock_entry_for_partial_qty(source_name: str, qty: float):
	"""Explicit endpoint used by Desk Batch Transfer dialog."""
	return make_stock_entry(source_name=source_name, qty=qty)
