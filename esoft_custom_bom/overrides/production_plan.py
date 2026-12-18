# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from erpnext.manufacturing.doctype.bom.bom import get_children as get_bom_children
from erpnext.manufacturing.doctype.production_plan.production_plan import (
	ProductionPlan,
	get_bin_details,
)
from erpnext.manufacturing.doctype.work_order.work_order import OverProductionError
from frappe import _, msgprint
from frappe.utils import cint, flt

from esoft_custom_bom.manufacturing.operation_warehouses import (
	apply_operation_warehouses,
	get_bom_stage_output_warehouse_for_availability,
	is_qualifying_production_plan,
	is_qualifying_work_order,
	is_unsaved_doc,
	should_apply_operation_warehouses_to_production_plan,
	validate_work_order_operation_warehouses,
)


class CustomProductionPlan(ProductionPlan):
	def before_insert(self):
		if hasattr(super(), "before_insert"):
			super().before_insert()

		self.custom_use_operation_warehouses = 1 if is_qualifying_production_plan(self) else 0

	def validate(self):
		super().validate()
		if self.docstatus == 0:
			if is_unsaved_doc(self):
				self.custom_use_operation_warehouses = 1 if is_qualifying_production_plan(self) else 0
			elif not is_qualifying_production_plan(self, ignore_feature_flags=True):
				# Never allow NCIL or plans with legacy WOs / amended legacy plans to flip on
				self.custom_use_operation_warehouses = 0

	def all_items_completed(self):
		if super().all_items_completed():
			return True

		if not self.po_items:
			return False

		wo_rows = frappe.get_all(
			"Work Order",
			filters={
				"production_plan": self.name,
				"status": ("not in", ["Closed", "Stopped"]),
				"docstatus": 1,
			},
			fields=["name", "status", "production_plan_item"],
		)
		if not wo_rows or not all(w.status == "Completed" for w in wo_rows):
			return False

		# Ensure every po_item has at least one Completed Work Order (and no unstarted planned items)
		completed_pp_items = {w.production_plan_item for w in wo_rows if w.production_plan_item}
		return all(d.name in completed_pp_items for d in self.po_items)

	def create_work_order(self, item):
		"""
		Ensure Production Plan-generated Work Orders apply operation-wise warehouses
		after ERPNext's standard set_required_items(reset_source_warehouse=True) and
		enforce validation even though ProductionPlan sets ignore_validate = True.
		"""
		if not should_apply_operation_warehouses_to_production_plan(self):
			return super().create_work_order(item)

		if flt(item.get("qty")) <= 0:
			return None

		wo = frappe.new_doc("Work Order")
		wo.update(item)
		if not wo.source_warehouse:
			wo.source_warehouse = item.get("fg_warehouse")

		wo.reserve_stock = self.reserve_stock
		wo.planned_start_date = item.get("planned_start_date") or item.get("schedule_date")

		if item.get("warehouse"):
			wo.fg_warehouse = item.get("warehouse")

		wo.company = self.company
		wo.set_work_order_operations()
		wo.set_required_items(reset_source_warehouse=True)

		if is_qualifying_work_order(wo, ignore_feature_flags=True):
			wo.custom_use_operation_warehouses = 1
			apply_operation_warehouses(wo)
			validate_work_order_operation_warehouses(wo)

		try:
			wo.flags.ignore_mandatory = True
			wo.flags.ignore_validate = True
			wo.insert()
			return wo.name
		except OverProductionError:
			pass

	@frappe.whitelist()
	def get_sub_assembly_items(self, manufacturing_type=None):
		"""
		When operation-wise warehouses are enabled for `self.company` and manufacturing is
		In House, check sub-assembly bin availability against each sub-assembly BOM's resolved
		operation warehouse (and populate `fg_warehouse` accordingly) instead of conflating
		everything into a single `Work In Progress - NCI` warehouse.
		"""
		if not should_apply_operation_warehouses_to_production_plan(self) or manufacturing_type in (
			"Subcontract",
			"Material Request",
		):
			return super().get_sub_assembly_items(manufacturing_type=manufacturing_type)

		self.sub_assembly_items = []
		sub_assembly_items_store = []
		bin_details = frappe._dict()
		consumed_projected_qty = frappe._dict()

		track_semi_finished_goods = True
		for row in self.po_items:
			if not row.item_code:
				frappe.throw(_("Row #{0}: Please select Item Code in Assembly Items").format(row.idx))

			if not row.bom_no:
				frappe.throw(_("Row #{0}: Please select the BOM No in Assembly Items").format(row.idx))

			if frappe.db.get_value("BOM", row.bom_no, "track_semi_finished_goods"):
				frappe.msgprint(
					_(
						"Row #{0}: Since 'Track Semi Finished Goods' is enabled, the BOM {1} cannot be used for Sub Assembly Items"
					).format(row.idx, row.bom_no)
				)
				continue

			bom_data = []
			track_semi_finished_goods = False

			self._collect_operation_sub_assembly_items(
				bin_details,
				consumed_projected_qty,
				row.bom_no,
				bom_data,
				row.planned_qty,
				row.idx,
				manufacturing_type=manufacturing_type,
			)
			self._populate_sub_assembly_row_details(row, bom_data, manufacturing_type)
			sub_assembly_items_store.extend(bom_data)

		if (
			not track_semi_finished_goods
			and not sub_assembly_items_store
			and self.skip_available_sub_assembly_item
		):
			message = (
				_(
					"As there are sufficient Sub Assembly Items, Work Order is not required in the resolved operation warehouses."
				)
				+ "<br><br>"
			)
			message += _(
				"If you still want to proceed, please disable 'Skip Available Sub Assembly Items' checkbox."
			)
			msgprint(message, title=_("Note"))

		if self.combine_sub_items:
			sub_assembly_items_store = self.combine_subassembly_items(sub_assembly_items_store)

		for idx, row in enumerate(sub_assembly_items_store):
			row.idx = idx + 1
			self.append("sub_assembly_items", row)

		self.set_default_supplier_for_subcontracting_order()

	def _collect_operation_sub_assembly_items(
		self,
		bin_details,
		consumed_projected_qty,
		bom_no,
		bom_data,
		to_produce_qty,
		po_row_idx,
		indent=0,
		manufacturing_type=None,
	):
		data = get_bom_children(parent=bom_no)
		precision = frappe.get_precision("Production Plan Sub Assembly Item", "qty")

		for d in data:
			if not d.expandable:
				continue

			parent_item_code = frappe.get_cached_value("BOM", bom_no, "item")
			stock_qty = (d.stock_qty / d.parent_bom_qty) * flt(to_produce_qty)
			required_qty = stock_qty

			row_mfg_type = manufacturing_type or ("Subcontract" if d.is_sub_contracted_item else "In House")
			op_warehouse = None
			if row_mfg_type == "In House" and d.value:
				op_warehouse = get_bom_stage_output_warehouse_for_availability(
					d.value,
					self.company,
					ignore_feature_flags=bool(
						not is_unsaved_doc(self) and cint(self.get("custom_use_operation_warehouses"))
					),
				)

			target_warehouse = op_warehouse or self.sub_assembly_warehouse

			if self.skip_available_sub_assembly_item and not target_warehouse:
				frappe.throw(_("Row #{0}: Please select the Sub Assembly Warehouse").format(po_row_idx))

			bin_key = (d.item_code, target_warehouse)
			if target_warehouse and bin_key not in bin_details:
				bin_details[bin_key] = get_bin_details(d, self.company, for_warehouse=target_warehouse)

			rows_for_bin = bin_details.get(bin_key) or []
			if self.skip_available_sub_assembly_item:
				for bin_dict in rows_for_bin:
					wh_name = bin_dict.get("warehouse") or target_warehouse
					available_proj = flt(bin_dict.projected_qty) - flt(
						consumed_projected_qty.get((d.item_code, wh_name))
					)
					if available_proj <= 0:
						continue
					if available_proj >= stock_qty:
						consumed_projected_qty[(d.item_code, wh_name)] = (
							flt(consumed_projected_qty.get((d.item_code, wh_name))) + stock_qty
						)
						stock_qty = 0
						break
					else:
						consumed_projected_qty[(d.item_code, wh_name)] = (
							flt(consumed_projected_qty.get((d.item_code, wh_name))) + available_proj
						)
						stock_qty = stock_qty - available_proj

			if not d.is_phantom_item:
				bom_data.append(
					frappe._dict(
						{
							"actual_qty": rows_for_bin[0].get("actual_qty", 0) if rows_for_bin else 0,
							"parent_item_code": parent_item_code,
							"description": d.description,
							"production_item": d.item_code,
							"item_name": d.item_name,
							"stock_uom": d.stock_uom,
							"uom": d.stock_uom,
							"bom_no": d.value,
							"is_sub_contracted_item": d.is_sub_contracted_item,
							"bom_level": indent,
							"indent": indent,
							"stock_qty": flt(stock_qty, precision),
							"required_qty": flt(required_qty, precision),
							"projected_qty": rows_for_bin[0].get("projected_qty", 0) if rows_for_bin else 0,
							"main_bom": bom_no,
							"_resolved_op_warehouse": op_warehouse,
						}
					)
				)

			if d.value:
				self._collect_operation_sub_assembly_items(
					bin_details,
					consumed_projected_qty,
					d.value,
					bom_data,
					stock_qty,
					po_row_idx,
					indent=indent + 1,
					manufacturing_type=manufacturing_type,
				)

	def _populate_sub_assembly_row_details(self, row, bom_data, manufacturing_type=None):
		self.set_sub_assembly_items_based_on_level(row, bom_data, manufacturing_type)
		for data in bom_data:
			resolved_wh = data.pop("_resolved_op_warehouse", None)
			if data.get("type_of_manufacturing") == "In House" and resolved_wh:
				data.fg_warehouse = resolved_wh
