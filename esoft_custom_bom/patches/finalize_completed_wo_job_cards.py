# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe

from esoft_custom_bom.overrides.work_order import sync_work_order_production_fields


def execute():
	"""Sync production fields and submit completed draft Job Cards on already-Completed Work Orders."""
	wo_names = frappe.db.sql_list(
		"""
		SELECT DISTINCT wo.name
		FROM `tabWork Order` wo
		LEFT JOIN `tabJob Card` jc ON jc.work_order = wo.name
		LEFT JOIN `tabWork Order Operation` wop ON wop.parent = wo.name
		WHERE wo.docstatus = 1
		  AND wo.status = 'Completed'
		  AND (jc.docstatus = 0 OR wop.status != 'Completed')
		"""
	)
	for wo_name in wo_names:
		try:
			sync_work_order_production_fields(wo_name)
		except Exception:
			frappe.log_error(
				title=f"Failed to finalize Job Cards for Work Order {wo_name}",
				message=frappe.get_traceback(),
			)
