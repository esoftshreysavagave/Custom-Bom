# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from erpnext.stock.doctype.stock_entry.stock_entry import StockEntry
from frappe import _
from frappe.utils import flt


class CustomStockEntry(StockEntry):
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
		op_data = frappe.get_all(
			"Work Order Operation",
			filters={"parent": self.work_order},
			fields=[{"MAX": "process_loss_qty", "as": "process_loss_qty"}],
		)
		op_process_loss = flt(op_data[0].process_loss_qty) if op_data and op_data[0].process_loss_qty else 0.0

		if op_process_loss > 0:
			se_filters = {
				"work_order": self.work_order,
				"purpose": "Manufacture",
				"docstatus": 1,
			}
			if self.name:
				se_filters["name"] = ("!=", self.name)
			booked_data = frappe.get_all(
				"Stock Entry",
				filters=se_filters,
				fields=[{"SUM": "process_loss_qty", "as": "booked_loss"}],
			)
			already_booked = flt(booked_data[0].booked_loss) if booked_data and booked_data[0].booked_loss else 0.0
			remaining_op_loss = max(0.0, flt(op_process_loss - already_booked, precision))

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
