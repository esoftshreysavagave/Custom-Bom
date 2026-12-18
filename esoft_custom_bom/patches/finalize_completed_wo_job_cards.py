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

	pp_names = frappe.get_all(
		"Production Plan",
		filters={"docstatus": 1, "status": "In Process"},
		pluck="name",
	)
	for pp_name in pp_names:
		try:
			pp_doc = frappe.get_doc("Production Plan", pp_name)
			prev_status = pp_doc.status
			pp_doc.set_status()
			if pp_doc.status != prev_status:
				pp_doc.db_set("status", pp_doc.status, update_modified=False)
		except Exception:
			frappe.log_error(
				title=f"Failed to sync status for Production Plan {pp_name}",
				message=frappe.get_traceback(),
			)
