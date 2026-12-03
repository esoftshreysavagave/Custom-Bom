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
	When transferring or directly consuming upstream Production Plan sub-assemblies
	(including `skip_transfer = 1` Work Orders like 0-op `*-SFG`), ensure the requested
	additional upstream draw does not exceed the quantity actually produced and still
	unclaimed from the upstream Work Order(s).
	"""
	if doc.docstatus >= 2:
		return

	if doc.purpose not in GUARDED_PURPOSES:
		return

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
