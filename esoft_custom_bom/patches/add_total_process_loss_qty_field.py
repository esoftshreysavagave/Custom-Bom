import frappe

from esoft_custom_bom.manufacturing.setup import ensure_custom_fields
from esoft_custom_bom.overrides.work_order import backfill_work_order_production_fields


def execute():
	ensure_custom_fields()
	if frappe.db.has_column("Work Order", "custom_total_process_loss_qty"):
		backfill_work_order_production_fields()
	if frappe.db.has_column("Job Card", "custom_total_process_loss_qty"):
		frappe.db.sql(
			"""
			UPDATE `tabJob Card`
			SET custom_total_process_loss_qty = IFNULL(process_loss_qty, 0)
			WHERE docstatus != 2
			"""
		)
