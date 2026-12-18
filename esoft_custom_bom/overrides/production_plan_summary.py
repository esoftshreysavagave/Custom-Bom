# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt

_PATCHED = False


def apply_patch():
	"""Wrap ERPNext Production Plan Summary `execute` to reflect effective target, Process Loss Qty, and Completed WO status."""
	global _PATCHED
	if _PATCHED:
		return

	import erpnext.manufacturing.report.production_plan_summary.production_plan_summary as pps

	if getattr(pps.execute, "_esoft_wrapped", False):
		_PATCHED = True
		return

	_orig_execute = pps.execute

	def _wrapped_execute(filters=None):
		columns, data = _orig_execute(filters)
		if columns and not any(c.get("fieldname") == "process_loss_qty" for c in columns):
			loss_col = {
				"label": _("Process Loss Qty"),
				"fieldtype": "Float",
				"fieldname": "process_loss_qty",
				"width": 130,
			}
			pending_idx = next(
				(i for i, c in enumerate(columns) if c.get("fieldname") == "pending_qty"),
				len(columns),
			)
			columns.insert(pending_idx, loss_col)

		if not data:
			return columns, data

		precision = frappe.get_precision("Work Order", "qty") or 2
		wo_rows_pending_by_item: dict[str, list[float]] = {}
		wo_rows_loss_by_item: dict[str, list[float]] = {}

		for row in data:
			doc_type = row.get("document_type")
			doc_name = row.get("document_name")
			if doc_type == "Work Order" and doc_name and frappe.db.exists("Work Order", doc_name):
				wo = frappe.get_cached_doc("Work Order", doc_name)
				loss_qty = flt(wo.process_loss_qty, precision)
				if hasattr(wo, "_get_effective_target_and_accounted_qty"):
					effective_target, accounted = wo._get_effective_target_and_accounted_qty(precision)
					loss_qty = max(
						loss_qty,
						flt(wo.get("custom_total_process_loss_qty"), precision),
						max(0.0, flt(accounted - flt(wo.produced_qty, precision), precision)),
					)
					if wo.status == "Completed":
						row["pending_qty"] = 0.0
					else:
						row["pending_qty"] = max(0.0, flt(effective_target - accounted, precision))
				elif wo.status == "Completed":
					row["pending_qty"] = 0.0

				row["process_loss_qty"] = flt(loss_qty, precision)

				if row.get("indent") == 0 and row.get("item_code"):
					wo_rows_pending_by_item.setdefault(row["item_code"], []).append(flt(row.get("pending_qty"), precision))
					wo_rows_loss_by_item.setdefault(row["item_code"], []).append(row["process_loss_qty"])
			elif row.get("indent") == 0 and not doc_name and row.get("item_code") in wo_rows_pending_by_item:
				row["pending_qty"] = flt(sum(wo_rows_pending_by_item.pop(row["item_code"])), precision)
				row["process_loss_qty"] = flt(sum(wo_rows_loss_by_item.pop(row["item_code"], [])), precision)
			else:
				row.setdefault("process_loss_qty", 0.0)

		return columns, data

	_wrapped_execute._esoft_wrapped = True
	pps.execute = _wrapped_execute
	_PATCHED = True
