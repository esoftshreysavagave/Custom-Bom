# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

from dataclasses import dataclass, field

import frappe
from frappe import _
from frappe.utils import cint


class OperationWarehouseError(frappe.ValidationError):
	"""Base validation error for operation-wise warehouse resolution."""


class MissingOperationWarehouseError(OperationWarehouseError):
	"""Raised when an active Operation lacks a valid Company warehouse mapping."""


class InvalidOperationWarehouseError(OperationWarehouseError):
	"""Raised when a configured or resolved warehouse is invalid (group, disabled, wrong company)."""


class ConsecutiveOperationWarehouseError(OperationWarehouseError):
	"""Raised when consecutive manufacturing stages resolve to the same warehouse."""


class CyclicBOMError(OperationWarehouseError):
	"""Raised when a circular BOM dependency is encountered."""


class AmbiguousZeroOpSubAssemblyError(OperationWarehouseError):
	"""Raised when a zero-operation sub-assembly BOM cannot resolve to a unique operation warehouse."""


class UnknownProductFamilyError(OperationWarehouseError):
	"""Raised when a product-family-split Operation cannot classify Item.item_group."""


ITEM_GROUP_PRODUCT_FAMILY = {
	"SFA-CH": "HA",
	"SFA-CN": "NS",
}

CONSECUTIVE_ALLOWED_OPERATION_PAIRS = frozenset(
	{
		("OP-007-Painting", "OP-007-Painting"),
	}
)


@dataclass
class WorkOrderWarehousePlan:
	use_operation_warehouses: bool
	stage_kind: str  # "operation" | "zero_op_sfg" | "final_assembly"
	skip_transfer: int
	from_wip_warehouse: int
	source_warehouse: str | None
	wip_warehouse: str | None
	fg_warehouse: str | None
	item_source_warehouses: dict[str, str]
	bom_node: dict
	row_source_warehouses: dict[tuple[str, str], str] = field(default_factory=dict)
	allowed_same_warehouse_rows: set[tuple[str, str]] = field(default_factory=set)


def is_operation_warehouse_enabled(company: str | None, *, for_manual_wo: bool = False) -> bool:
	"""Return True only when Master Settings and the explicit Company allowlist enable the feature."""
	if not company:
		return False

	enabled = cint(
		frappe.db.get_single_value("Manufacturing Settings", "custom_enable_operation_warehouses")
	)
	if not enabled:
		return False

	if for_manual_wo:
		manual_enabled = cint(
			frappe.db.get_single_value("Manufacturing Settings", "custom_enable_manual_wo_op_warehouses")
		)
		if not manual_enabled:
			return False

	row_exists = frappe.db.exists(
		"Operation Warehouse Company",
		{
			"parent": "Manufacturing Settings",
			"parenttype": "Manufacturing Settings",
			"company": company,
			"enabled": 1,
		},
	)
	return bool(row_exists)


def is_work_order_from_production_plan(wo_doc) -> bool:
	return bool(
		wo_doc.get("production_plan")
		or wo_doc.get("production_plan_item")
		or wo_doc.get("production_plan_sub_assembly_item")
	)


def is_unsaved_doc(doc) -> bool:
	"""Return True for both `frappe.new_doc(...)` and `frappe.get_doc({...})` unsaved dicts."""
	return bool(doc.is_new() or not doc.get("name"))


def is_draft_or_submitting(wo_doc) -> bool:
	"""Return True for Draft Work Orders or new/Draft->Submitted transitions (before post-submit updates)."""
	docstatus = cint(wo_doc.get("docstatus"))
	if docstatus == 0:
		return True
	if docstatus == 1:
		if is_unsaved_doc(wo_doc) or getattr(wo_doc, "_action", None) == "submit":
			return True
		before_doc = wo_doc.get_doc_before_save() if hasattr(wo_doc, "get_doc_before_save") else None
		if before_doc and cint(before_doc.get("docstatus")) == 0:
			return True
	return False


def is_qualifying_production_plan(pp_doc, *, ignore_feature_flags: bool = False) -> bool:
	"""
	Explicit cutover gate for Production Plans:
	- Historical / pre-cutover Production Plans (`custom_use_operation_warehouses == 0`) and their
	  amendments stay legacy (`Work In Progress - NCI`) forever.
	- Plans that already contain legacy Work Orders (`custom_use_operation_warehouses == 0`) stay legacy.
	"""
	company = pp_doc.get("company")
	if not company:
		return False

	amended_from = pp_doc.get("amended_from")
	if amended_from:
		orig_flag = frappe.db.get_value("Production Plan", amended_from, "custom_use_operation_warehouses")
		if orig_flag is not None and not cint(orig_flag):
			return False

	pp_name = pp_doc.get("name")
	if pp_name and not is_unsaved_doc(pp_doc):
		if frappe.db.exists(
			"Work Order",
			{
				"production_plan": pp_name,
				"docstatus": ("<", 2),
				"custom_use_operation_warehouses": 0,
			},
		):
			return False

	if ignore_feature_flags:
		return True

	return is_operation_warehouse_enabled(company)


def should_apply_operation_warehouses_to_production_plan(pp_doc) -> bool:
	"""Determine whether a Production Plan should use operation-wise subassembly/Work Order routing."""
	if is_unsaved_doc(pp_doc):
		return is_qualifying_production_plan(pp_doc)

	if not cint(pp_doc.get("custom_use_operation_warehouses")):
		return False

	return is_qualifying_production_plan(pp_doc, ignore_feature_flags=True)


def is_qualifying_work_order(wo_doc, *, ignore_feature_flags: bool = False) -> bool:
	"""Return True if a Work Order qualifies for operation-wise routing."""
	company = wo_doc.get("company")
	bom_no = wo_doc.get("bom_no")
	if not company or not bom_no:
		return False

	if wo_doc.get("subcontracting_inward_order"):
		return False

	if cint(wo_doc.get("track_semi_finished_goods")):
		return False

	amended_from = wo_doc.get("amended_from")
	if amended_from:
		orig_flag = frappe.db.get_value("Work Order", amended_from, "custom_use_operation_warehouses")
		if orig_flag is not None and not cint(orig_flag):
			return False

	pp_name = wo_doc.get("production_plan")
	pp_opted_in = False
	if pp_name:
		pp_flag = frappe.db.get_value("Production Plan", pp_name, "custom_use_operation_warehouses")
		if pp_flag is not None and not cint(pp_flag):
			return False
		pp_opted_in = bool(pp_flag is not None and cint(pp_flag) == 1)
		sibling_filters = {
			"production_plan": pp_name,
			"docstatus": ("<", 2),
			"custom_use_operation_warehouses": 0,
		}
		if wo_doc.get("name"):
			sibling_filters["name"] = ("!=", wo_doc.get("name"))
		if frappe.db.exists("Work Order", sibling_filters):
			return False

	bom_meta = frappe.db.get_value(
		"BOM",
		bom_no,
		["docstatus", "company", "track_semi_finished_goods"],
		as_dict=True,
	)
	if not bom_meta or bom_meta.docstatus >= 2 or bom_meta.company != company:
		return False

	if cint(bom_meta.track_semi_finished_goods):
		return False

	if ignore_feature_flags or pp_opted_in:
		return True

	for_manual_wo = not is_work_order_from_production_plan(wo_doc)
	return is_operation_warehouse_enabled(company, for_manual_wo=for_manual_wo)


def should_apply_operation_warehouses(wo_doc) -> bool:
	"""
	Determine whether operation-wise warehouse resolution should mutate `wo_doc`.

	Legacy Work Orders (`custom_use_operation_warehouses == 0`) and submitted/cancelled Work Orders
	never opt in retroactively. Already opted-in Draft/submitting Work Orders remain consistent even
	if global feature flags are subsequently turned off for new orders.
	"""
	if not is_draft_or_submitting(wo_doc):
		return False

	if is_unsaved_doc(wo_doc):
		return is_qualifying_work_order(wo_doc)

	if not cint(wo_doc.get("custom_use_operation_warehouses")):
		return False

	return is_qualifying_work_order(wo_doc, ignore_feature_flags=True)


def validate_leaf_company_warehouse(warehouse: str | None, company: str, context: str = "") -> str:
	"""Ensure warehouse exists, belongs to `company`, is enabled, and is not a group warehouse."""
	prefix = f"{context}: " if context else ""
	if not warehouse:
		frappe.throw(
			_("{0}Warehouse is required for company {1}.").format(prefix, frappe.bold(company)),
			exc=MissingOperationWarehouseError,
		)

	wh = frappe.db.get_value(
		"Warehouse",
		warehouse,
		["name", "company", "is_group", "disabled"],
		as_dict=True,
	)
	if not wh:
		frappe.throw(
			_("{0}Warehouse {1} does not exist.").format(prefix, frappe.bold(warehouse)),
			exc=InvalidOperationWarehouseError,
		)

	if wh.company != company:
		frappe.throw(
			_("{0}Warehouse {1} belongs to Company {2}, expected {3}.").format(
				prefix, frappe.bold(warehouse), frappe.bold(wh.company), frappe.bold(company)
			),
			exc=InvalidOperationWarehouseError,
		)

	if cint(wh.is_group):
		frappe.throw(
			_("{0}Warehouse {1} cannot be a group warehouse.").format(prefix, frappe.bold(warehouse)),
			exc=InvalidOperationWarehouseError,
		)

	if cint(wh.disabled):
		frappe.throw(
			_("{0}Warehouse {1} is disabled.").format(prefix, frappe.bold(warehouse)),
			exc=InvalidOperationWarehouseError,
		)

	return wh.name


def resolve_item_product_family(item_code: str | None) -> str | None:
	"""Resolve HA/NS manufacturing product family strictly from `Item.item_group`."""
	if not item_code:
		return None
	item_group = frappe.db.get_value("Item", item_code, "item_group")
	return ITEM_GROUP_PRODUCT_FAMILY.get(item_group)


def is_consecutive_warehouse_allowed(op_a: str | None, op_b: str | None) -> bool:
	"""Allow shared warehouse strictly for explicit business-approved transitions (`OP-007-Painting` -> `OP-007-Painting`)."""
	if not op_a or not op_b:
		return False
	return (op_a, op_b) in CONSECUTIVE_ALLOWED_OPERATION_PAIRS


def get_operation_warehouse(operation: str, company: str, *, item_code: str | None = None) -> str:
	"""
	Resolve and validate the output/WIP warehouse mapped on `Operation`:
	- If `Operation.custom_family_warehouses` has rows (e.g. `OP-004-Charak`), classify via `Item.item_group`.
	- Otherwise read single `Operation.custom_operation_warehouse`.
	"""
	if not operation:
		frappe.throw(_("Operation is required to resolve warehouse."), exc=MissingOperationWarehouseError)

	single_wh = frappe.db.get_value("Operation", operation, "custom_operation_warehouse")
	family_rows = frappe.get_all(
		"Operation Family Warehouse",
		filters={"parent": operation, "parenttype": "Operation"},
		fields=["product_family", "warehouse"],
		order_by="idx asc",
	)

	if family_rows:
		if single_wh:
			frappe.throw(
				_(
					"Operation {0} cannot specify both Operation Warehouse ({1}) and Product-Family Warehouses."
				).format(frappe.bold(operation), frappe.bold(single_wh)),
				exc=InvalidOperationWarehouseError,
			)

		family = resolve_item_product_family(item_code)
		if not family:
			item_group = frappe.db.get_value("Item", item_code, "item_group") if item_code else None
			frappe.throw(
				_(
					"Cannot determine HA/NS product family for Operation {0} on Item {1} "
					"(Item Group: {2}). Expected Item Group SFA-CH (HA) or SFA-CN (NS)."
				).format(
					frappe.bold(operation),
					frappe.bold(item_code or "N/A"),
					frappe.bold(item_group or "N/A"),
				),
				exc=UnknownProductFamilyError,
			)

		family_wh = next((row.warehouse for row in family_rows if row.product_family == family), None)
		if not family_wh:
			frappe.throw(
				_("Operation {0} does not have a Warehouse configured for product family {1}.").format(
					frappe.bold(operation), frappe.bold(family)
				),
				exc=MissingOperationWarehouseError,
			)

		return validate_leaf_company_warehouse(
			family_wh,
			company,
			context=_("Operation {0} ({1})").format(operation, family),
		)

	if not single_wh:
		frappe.throw(
			_("Operation {0} does not have an Operation Warehouse configured.").format(
				frappe.bold(operation)
			),
			exc=MissingOperationWarehouseError,
		)

	return validate_leaf_company_warehouse(
		single_wh, company, context=_("Operation {0}").format(operation)
	)


def get_company_standard_warehouses(company: str) -> dict[str, str | None]:
	"""Return validated WIP, Finished Goods, and Stores defaults for `company`."""
	abbr = frappe.get_cached_value("Company", company, "abbr")
	default_wip, default_fg = frappe.get_cached_value(
		"Company", company, ["default_wip_warehouse", "default_fg_warehouse"]
	) or (None, None)

	wip_wh = (
		default_wip
		or frappe.db.get_value("Warehouse", {"warehouse_name": "Work In Progress", "company": company}, "name")
		or (f"Work In Progress - {abbr}" if abbr else None)
	)
	fg_wh = (
		default_fg
		or frappe.db.get_value("Warehouse", {"warehouse_name": "Finished Goods", "company": company}, "name")
		or (f"Finished Goods - {abbr}" if abbr else None)
	)
	stores_wh = frappe.db.get_value("Warehouse", {"warehouse_name": "Stores", "company": company}, "name") or (
		f"Stores - {abbr}" if abbr else None
	)

	return {"wip": wip_wh, "fg": fg_wh, "stores": stores_wh}


def get_raw_item_warehouse(
	item_code: str,
	bom_item_source_warehouse: str | None,
	company: str,
) -> str:
	"""
	Resolve raw/accessory/consumable/packing item warehouse preserving existing fallback order:
	1. Explicit BOM Item `source_warehouse`
	2. Item Default `default_warehouse` for `company`
	3. Stock Settings `default_warehouse` (when belonging to `company`) or company Stores leaf
	"""
	if bom_item_source_warehouse:
		return validate_leaf_company_warehouse(
			bom_item_source_warehouse, company, context=_("Item {0}").format(item_code)
		)

	item_default_wh = frappe.db.get_value(
		"Item Default", {"parent": item_code, "company": company}, "default_warehouse"
	)
	if item_default_wh:
		return validate_leaf_company_warehouse(
			item_default_wh, company, context=_("Item {0} default warehouse").format(item_code)
		)

	stock_default_wh = frappe.db.get_single_value("Stock Settings", "default_warehouse")
	if stock_default_wh:
		wh_company = frappe.db.get_value("Warehouse", stock_default_wh, "company")
		if wh_company == company:
			return validate_leaf_company_warehouse(
				stock_default_wh, company, context=_("Stock Settings default for {0}").format(item_code)
			)

	stores_wh = get_company_standard_warehouses(company).get("stores")
	return validate_leaf_company_warehouse(
		stores_wh, company, context=_("Fallback Stores warehouse for {0}").format(item_code)
	)


def _validate_consecutive_operation_warehouses(op_warehouses: list[tuple[str, str]], label: str) -> None:
	for i in range(len(op_warehouses) - 1):
		op_a, wh_a = op_warehouses[i]
		op_b, wh_b = op_warehouses[i + 1]
		if wh_a == wh_b and not is_consecutive_warehouse_allowed(op_a, op_b):
			frappe.throw(
				_("{0}: consecutive operations {1} and {2} both resolve to warehouse {3}.").format(
					label, frappe.bold(op_a), frappe.bold(op_b), frappe.bold(wh_a)
				),
				exc=ConsecutiveOperationWarehouseError,
			)


def _fetch_bom_graph_data(bom_no: str) -> dict:
	bom = frappe.db.get_value(
		"BOM",
		bom_no,
		["name", "item", "company", "docstatus", "with_operations", "quantity"],
		as_dict=True,
	)
	if not bom:
		frappe.throw(_("BOM {0} does not exist.").format(frappe.bold(bom_no)), exc=OperationWarehouseError)

	operations = []
	if cint(bom.with_operations):
		operations = frappe.get_all(
			"BOM Operation",
			filters={"parent": bom_no},
			fields=["operation", "idx"],
			order_by="idx asc",
		)

	raw_items = frappe.get_all(
		"BOM Item",
		filters={"parent": bom_no},
		fields=[
			"name",
			"item_code",
			"bom_no",
			"source_warehouse",
			"operation",
			"is_phantom_item",
			"idx",
		],
		order_by="idx asc",
	)
	stock_map = {}
	item_codes = list({bi.item_code for bi in raw_items if bi.item_code})
	if item_codes:
		stock_map = dict(
			frappe.get_all(
				"Item",
				filters={"name": ("in", item_codes)},
				fields=["name", "is_stock_item"],
				as_list=1,
			)
		)
	items = [
		bi
		for bi in raw_items
		if cint(stock_map.get(bi.item_code, 1)) or cint(bi.get("is_phantom_item"))
	]
	return {"bom": bom, "operations": operations, "items": items}


def resolve_bom_node(
	bom_no: str,
	company: str,
	ancestors: tuple[str, ...] = (),
	memo: dict[str, dict] | None = None,
) -> dict:
	"""
	Recursively resolve a BOM node and enforce BOM-graph invariants:
	- No cycles (`CyclicBOMError`)
	- No missing/invalid Operation mappings (`MissingOperationWarehouseError`, `InvalidOperationWarehouseError`)
	- No consecutive stages resolving to the same warehouse (`ConsecutiveOperationWarehouseError`)
	- Unambiguous 0-op subassembly warehouse (`AmbiguousZeroOpSubAssemblyError`)
	"""
	if memo is None:
		memo = {}

	if bom_no in ancestors:
		chain = " -> ".join([*ancestors, bom_no])
		frappe.throw(
			_("Circular BOM dependency detected: {0}").format(chain),
			exc=CyclicBOMError,
		)

	if bom_no in memo:
		return memo[bom_no]

	data = _fetch_bom_graph_data(bom_no)
	bom = data["bom"]
	if bom.docstatus >= 2:
		frappe.throw(
			_("Cancelled BOM {0} cannot be used for warehouse resolution.").format(frappe.bold(bom_no)),
			exc=OperationWarehouseError,
		)
	if bom.company != company:
		frappe.throw(
			_("BOM {0} belongs to Company {1}, expected {2}.").format(
				frappe.bold(bom_no), frappe.bold(bom.company), frappe.bold(company)
			),
			exc=InvalidOperationWarehouseError,
		)

	next_ancestors = (*ancestors, bom_no)
	operations = data["operations"]
	bom_items = data["items"]

	resolved_children = []
	for bi in bom_items:
		if bi.bom_no:
			child_node = resolve_bom_node(bi.bom_no, company, next_ancestors, memo)
			if cint(bi.get("is_phantom_item")):
				for phantom_child in child_node["children"]:
					inherited_bi = frappe._dict(phantom_child["bom_item"])
					if bi.operation and not inherited_bi.get("operation"):
						inherited_bi["operation"] = bi.operation
					resolved_children.append(
						{
							**phantom_child,
							"bom_item": inherited_bi,
						}
					)
				continue

			if not child_node.get("output_warehouse"):
				frappe.throw(
					_(
						"Sub-assembly BOM {0} (referenced by BOM {1} item {2}) has no operation "
						"or single-source SFG output warehouse."
					).format(frappe.bold(bi.bom_no), frappe.bold(bom_no), frappe.bold(bi.item_code)),
					exc=AmbiguousZeroOpSubAssemblyError,
				)
			resolved_children.append(
				{
					"bom_item": bi,
					"has_bom": True,
					"source_warehouse": child_node["output_warehouse"],
					"child_node": child_node,
				}
			)
		else:
			raw_wh = get_raw_item_warehouse(bi.item_code, bi.source_warehouse, company)
			resolved_children.append(
				{
					"bom_item": bi,
					"has_bom": False,
					"source_warehouse": raw_wh,
					"child_node": None,
				}
			)

	if operations:
		op_warehouses = [
			(op.operation, get_operation_warehouse(op.operation, company, item_code=bom.item))
			for op in operations
		]
		_validate_consecutive_operation_warehouses(op_warehouses, _("BOM {0}").format(frappe.bold(bom_no)))

		first_op, first_wh = op_warehouses[0]
		last_op, last_wh = op_warehouses[-1]
		op_wh_map = dict(op_warehouses)

		for child in resolved_children:
			child["allow_same_warehouse"] = False
			if child["has_bom"]:
				bi_op = child["bom_item"].get("operation")
				consuming_op = bi_op if bi_op in op_wh_map else first_op
				consuming_wh = op_wh_map[consuming_op]
				if child["source_warehouse"] == consuming_wh:
					up = child["child_node"]
					if is_consecutive_warehouse_allowed(up.get("last_operation"), consuming_op):
						child["allow_same_warehouse"] = True
					else:
						frappe.throw(
							_(
								"BOM {0} (Operation {1} -> {2}) has the same warehouse {2} as upstream BOM {3} "
								"(Operation {4} -> {2}). Consecutive stages must have distinct warehouses."
							).format(
								frappe.bold(bom_no),
								frappe.bold(consuming_op),
								frappe.bold(consuming_wh),
								frappe.bold(up["bom"].name),
								frappe.bold(up["last_operation"] or "N/A"),
							),
							exc=ConsecutiveOperationWarehouseError,
						)

		node = {
			"bom": bom,
			"stage_kind": "operation",
			"operations": op_warehouses,
			"first_operation": first_op,
			"last_operation": last_op,
			"output_warehouse": last_wh,
			"children": resolved_children,
		}
	else:
		sub_children = [c for c in resolved_children if c["has_bom"]]
		raw_children = [c for c in resolved_children if not c["has_bom"]]
		sub_whs = {c["source_warehouse"] for c in sub_children}

		if sub_children and not raw_children:
			if len(sub_whs) != 1:
				frappe.throw(
					_(
						"Zero-operation sub-assembly BOM {0} pulls sub-assemblies from multiple "
						"warehouses ({1}); cannot determine a single SFG warehouse."
					).format(frappe.bold(bom_no), ", ".join(sorted(sub_whs))),
					exc=AmbiguousZeroOpSubAssemblyError,
				)
			sfg_wh = next(iter(sub_whs))
			last_ops = [c["child_node"]["last_operation"] for c in sub_children if c["child_node"].get("last_operation")]
			node = {
				"bom": bom,
				"stage_kind": "zero_op_sfg",
				"operations": [],
				"first_operation": None,
				"last_operation": last_ops[0] if last_ops else None,
				"output_warehouse": sfg_wh,
				"children": resolved_children,
			}
		else:
			if sub_children and len(sub_whs) > 1 and ancestors:
				frappe.throw(
					_(
						"Zero-operation sub-assembly BOM {0} mixes multiple upstream warehouses ({1})."
					).format(frappe.bold(bom_no), ", ".join(sorted(sub_whs))),
					exc=AmbiguousZeroOpSubAssemblyError,
				)
			node = {
				"bom": bom,
				"stage_kind": "zero_op_assembly",
				"operations": [],
				"first_operation": None,
				"last_operation": None,
				"output_warehouse": None,
				"children": resolved_children,
			}

	memo[bom_no] = node
	return node


def get_bom_stage_output_warehouse_for_availability(
	bom_no: str, company: str, *, ignore_feature_flags: bool = False
) -> str | None:
	"""
	Determine the resolved operation output warehouse for a sub-assembly BOM during Production Plan
	availability checks without rejecting unrelated downstream BOM graph errors prematurely.
	"""
	if not bom_no or (not ignore_feature_flags and not is_operation_warehouse_enabled(company)):
		return None

	ancestors: list[str] = []
	curr = bom_no
	while curr:
		if curr in ancestors:
			frappe.throw(_("Circular BOM dependency detected: {0}").format(" -> ".join([*ancestors, curr])), exc=CyclicBOMError)
		ancestors.append(curr)

		bom_meta = frappe.db.get_value(
			"BOM",
			curr,
			["docstatus", "company", "with_operations", "item"],
			as_dict=True,
		)
		if not bom_meta or bom_meta.docstatus >= 2 or bom_meta.company != company:
			return None

		ops = []
		if cint(bom_meta.with_operations):
			ops = frappe.get_all(
				"BOM Operation",
				filters={"parent": curr},
				fields=["operation"],
				order_by="idx asc",
			)
		if ops:
			return get_operation_warehouse(ops[-1].operation, company, item_code=bom_meta.item)

		sub_boms = frappe.db.sql(
			"""
			SELECT bi.bom_no, bi.item_code
			FROM `tabBOM Item` bi
			JOIN `tabItem` it ON it.name = bi.item_code
			WHERE bi.parent = %s
			  AND IFNULL(bi.bom_no, '') != ''
			  AND IFNULL(it.is_stock_item, 1) = 1
			""",
			(curr,),
			as_dict=True,
		)
		raw_items = frappe.db.sql(
			"""
			SELECT bi.item_code
			FROM `tabBOM Item` bi
			JOIN `tabItem` it ON it.name = bi.item_code
			WHERE bi.parent = %s
			  AND IFNULL(bi.bom_no, '') = ''
			  AND IFNULL(it.is_stock_item, 1) = 1
			LIMIT 1
			""",
			(curr,),
			as_dict=True,
		)
		if raw_items and sub_boms:
			# Final assembly style 0-op BOM should not be queried as a sub-assembly op warehouse
			return None
		if len(sub_boms) == 1:
			curr = sub_boms[0].bom_no
			continue
		if len(sub_boms) > 1:
			sub_whs = {get_bom_stage_output_warehouse_for_availability(sb.bom_no, company) for sb in sub_boms}
			if len(sub_whs) != 1 or None in sub_whs:
				frappe.throw(
					_("Zero-operation sub-assembly BOM {0} has ambiguous upstream warehouses.").format(frappe.bold(curr)),
					exc=AmbiguousZeroOpSubAssemblyError,
				)
			return next(iter(sub_whs))
		return None
	return None


def _is_zero_op_sfg_work_order(wo_doc, node: dict) -> bool:
	"""Distinguish zero-operation SFG sub-assembly WOs from Final FGD assembly WOs."""
	if wo_doc.get("production_plan_sub_assembly_item"):
		if node["stage_kind"] != "zero_op_sfg":
			frappe.throw(
				_(
					"Sub-assembly Work Order BOM {0} has no operations and cannot resolve to a single "
					"SFG warehouse."
				).format(frappe.bold(wo_doc.bom_no)),
				exc=AmbiguousZeroOpSubAssemblyError,
			)
		return True

	if wo_doc.get("production_plan_item") and not wo_doc.get("production_plan_sub_assembly_item"):
		return False

	if node["stage_kind"] != "zero_op_sfg":
		return False

	company = wo_doc.company
	std = get_company_standard_warehouses(company)
	item_default_wh = frappe.db.get_value(
		"Item Default", {"parent": wo_doc.production_item, "company": company}, "default_warehouse"
	)

	if std.get("fg") and item_default_wh == std["fg"]:
		return False
	if wo_doc.get("sales_order"):
		return False
	if std.get("wip") and item_default_wh == std["wip"]:
		return True

	# Fallback for manual newly created *-SFG items lacking Item Default yet referenced as BOM child
	is_child_bom = frappe.db.exists("BOM Item", {"bom_no": wo_doc.bom_no, "docstatus": ("<", 2)})
	return bool(is_child_bom)


def _collect_tree_operation_warehouses(node: dict) -> list[tuple[str, str]]:
	"""Collect resolved `(operation, warehouse)` pairs in reversed BFS order matching ERPNext Work Order."""
	from collections import deque

	bfs_nodes: list[dict] = []
	queue = deque([node])
	while queue:
		curr = queue.popleft()
		bfs_nodes.append(curr)
		for child in curr.get("children") or []:
			if child.get("has_bom") and child.get("child_node"):
				queue.append(child["child_node"])

	collected: list[tuple[str, str]] = []
	for tree_node in reversed(bfs_nodes):
		collected.extend(tree_node.get("operations") or [])
	return collected


def resolve_work_order_warehouses(wo_doc) -> WorkOrderWarehousePlan:
	"""Compute target, WIP, header source, skip_transfer, and per-item source warehouses for `wo_doc`."""
	from collections import deque

	company = wo_doc.company
	bom_no = wo_doc.bom_no
	node = resolve_bom_node(bom_no, company)

	if cint(wo_doc.get("use_multi_level_bom")) and _is_zero_op_sfg_work_order(wo_doc, node):
		frappe.throw(
			_(
				"Zero-operation SFG Work Order {0} cannot use Multi-Level BOM. Disable Use Multi-Level BOM to use {1}."
			).format(
				frappe.bold(wo_doc.get("name") or bom_no),
				frappe.bold(node["output_warehouse"]),
			),
			exc=InvalidOperationWarehouseError,
		)

	item_sources: dict[str, str] = {}
	row_sources: dict[tuple[str, str], str] = {}
	allowed_same_warehouse_rows: set[tuple[str, str]] = set()
	if cint(wo_doc.get("use_multi_level_bom")):
		# Check exploded stock BOM items + resolved tree operations if multi-level enabled manually
		exploded = frappe.get_all(
			"BOM Explosion Item",
			filters={"parent": bom_no},
			fields=["item_code", "source_warehouse", "operation"],
		)
		stock_items = set()
		exploded_codes = list({r.item_code for r in exploded if r.item_code})
		if exploded_codes:
			stock_items = set(
				frappe.get_all(
					"Item",
					filters={"name": ("in", exploded_codes), "is_stock_item": 1},
					pluck="name",
				)
			)
		for row in exploded:
			if row.item_code not in stock_items:
				continue
			wh = get_raw_item_warehouse(row.item_code, row.source_warehouse, company)
			item_sources[row.item_code] = wh
			row_sources[(row.item_code, row.get("operation") or "")] = wh

		if wo_doc.get("operations"):
			tree_ops = _collect_tree_operation_warehouses(node)
			wo_op_names = [op.operation for op in wo_doc.operations]
			if [op for op, _ in tree_ops] == wo_op_names:
				wo_op_whs = tree_ops
			else:
				op_wh_queues: dict[str, deque[str]] = {}
				for op, wh in tree_ops:
					op_wh_queues.setdefault(op, deque()).append(wh)
				wo_op_whs = []
				for op in wo_doc.operations:
					bucket = op_wh_queues.get(op.operation)
					if bucket:
						resolved_op_wh = bucket.popleft() if len(bucket) > 1 else bucket[0]
					else:
						resolved_op_wh = get_operation_warehouse(
							op.operation, company, item_code=wo_doc.get("production_item")
						)
					wo_op_whs.append((op.operation, resolved_op_wh))
			_validate_consecutive_operation_warehouses(
				wo_op_whs, _("Work Order {0}").format(frappe.bold(wo_doc.name or bom_no))
			)
	else:
		default_op = node["first_operation"] if len(node["operations"]) == 1 else ""
		for child in node["children"]:
			bi = child["bom_item"]
			item_sources[bi.item_code] = child["source_warehouse"]
			row_op = bi.get("operation") or default_op or ""
			row_sources[(bi.item_code, row_op)] = child["source_warehouse"]
			if child.get("allow_same_warehouse"):
				allowed_same_warehouse_rows.add((bi.item_code, row_op))
				allowed_same_warehouse_rows.add((bi.item_code, ""))

	if node["stage_kind"] == "operation":
		op_wh = node["output_warehouse"]
		for (item_code, row_op), src_wh in row_sources.items():
			if src_wh == op_wh and (item_code, row_op) not in allowed_same_warehouse_rows:
				frappe.throw(
					_(
						"Work Order BOM {0} input item {1} resolves to warehouse {2}, which is identical to "
						"its WIP warehouse {2}."
					).format(frappe.bold(bom_no), frappe.bold(item_code), frappe.bold(op_wh)),
					exc=ConsecutiveOperationWarehouseError,
				)

		unique_sources = {wh for wh in row_sources.values() if wh}
		header_source = next(iter(unique_sources)) if len(unique_sources) == 1 else None
		return WorkOrderWarehousePlan(
			use_operation_warehouses=True,
			stage_kind="operation",
			skip_transfer=0,
			from_wip_warehouse=0,
			source_warehouse=header_source,
			wip_warehouse=op_wh,
			fg_warehouse=op_wh,
			item_source_warehouses=item_sources,
			bom_node=node,
			row_source_warehouses=row_sources,
			allowed_same_warehouse_rows=allowed_same_warehouse_rows,
		)

	if _is_zero_op_sfg_work_order(wo_doc, node):
		sfg_wh = validate_leaf_company_warehouse(
			node["output_warehouse"], company, context=_("SFG BOM {0}").format(bom_no)
		)
		return WorkOrderWarehousePlan(
			use_operation_warehouses=True,
			stage_kind="zero_op_sfg",
			skip_transfer=1,
			from_wip_warehouse=0,
			source_warehouse=sfg_wh,
			wip_warehouse=None,
			fg_warehouse=sfg_wh,
			item_source_warehouses=item_sources,
			bom_node=node,
			row_source_warehouses=row_sources,
		)

	# Final FGD Assembly: preserve WIP="Work In Progress - NCI" and FG="Finished Goods - NCI"
	std = get_company_standard_warehouses(company)
	wip_wh = validate_leaf_company_warehouse(
		std.get("wip"), company, context=_("Final Assembly WIP Warehouse")
	)
	fg_wh = validate_leaf_company_warehouse(
		std.get("fg"), company, context=_("Final Assembly Target Warehouse")
	)

	for (item_code, _op), src_wh in row_sources.items():
		if src_wh == wip_wh:
			frappe.throw(
				_(
					"Work Order BOM {0} input item {1} resolves to WIP warehouse {2}. "
					"Final assembly input source warehouse cannot match WIP warehouse {2}."
				).format(frappe.bold(bom_no), frappe.bold(item_code), frappe.bold(wip_wh)),
				exc=ConsecutiveOperationWarehouseError,
			)

	unique_sources = {wh for wh in row_sources.values() if wh}
	header_source = next(iter(unique_sources)) if len(unique_sources) == 1 else None
	return WorkOrderWarehousePlan(
		use_operation_warehouses=True,
		stage_kind="final_assembly",
		skip_transfer=0,
		from_wip_warehouse=0,
		source_warehouse=header_source,
		wip_warehouse=wip_wh,
		fg_warehouse=fg_wh,
		item_source_warehouses=item_sources,
		bom_node=node,
		row_source_warehouses=row_sources,
	)


def _lookup_plan_row_warehouse(plan: WorkOrderWarehousePlan, row) -> str | None:
	lookup_code = getattr(row, "original_item", None) or row.item_code
	row_op = row.get("operation") or ""
	return (
		plan.row_source_warehouses.get((lookup_code, row_op))
		or plan.row_source_warehouses.get((row.item_code, row_op))
		or plan.item_source_warehouses.get(lookup_code)
		or plan.item_source_warehouses.get(row.item_code)
	)


def apply_operation_warehouses(wo_doc) -> WorkOrderWarehousePlan | None:
	"""Resolve and write operation-wise warehouses onto `wo_doc` header and `required_items`."""
	if not should_apply_operation_warehouses(wo_doc):
		return None

	plan = resolve_work_order_warehouses(wo_doc)

	wo_doc.custom_use_operation_warehouses = 1
	wo_doc.skip_transfer = plan.skip_transfer
	wo_doc.from_wip_warehouse = plan.from_wip_warehouse
	wo_doc.source_warehouse = plan.source_warehouse
	wo_doc.wip_warehouse = plan.wip_warehouse
	wo_doc.fg_warehouse = plan.fg_warehouse

	for row in wo_doc.get("required_items") or []:
		resolved_src = _lookup_plan_row_warehouse(plan, row)
		if resolved_src:
			row.source_warehouse = resolved_src
		elif not row.source_warehouse and plan.source_warehouse:
			row.source_warehouse = plan.source_warehouse

	return plan


def _is_allowed_same_warehouse_row(plan: WorkOrderWarehousePlan, row, row_wh: str) -> bool:
	"""Permit same source/WIP warehouse strictly for explicitly allowed consecutive BOM transitions."""
	if plan.stage_kind != "operation" or row_wh != plan.wip_warehouse:
		return False
	lookup_code = getattr(row, "original_item", None) or row.item_code
	row_op = row.get("operation") or ""
	return (
		(lookup_code, row_op) in plan.allowed_same_warehouse_rows
		or (row.item_code, row_op) in plan.allowed_same_warehouse_rows
		or (lookup_code, "") in plan.allowed_same_warehouse_rows
		or (row.item_code, "") in plan.allowed_same_warehouse_rows
	)


def validate_work_order_operation_warehouses(wo_doc) -> None:
	"""
	Validate an opted-in Draft or submitting Work Order (`custom_use_operation_warehouses == 1`)
	even if fields or rows were manually edited in Desk or via direct `submit()`.
	"""
	if not is_draft_or_submitting(wo_doc):
		return
	if not cint(wo_doc.get("custom_use_operation_warehouses")):
		return
	if not wo_doc.get("bom_no"):
		return

	plan = resolve_work_order_warehouses(wo_doc)
	company = wo_doc.company
	fg_wh = validate_leaf_company_warehouse(
		wo_doc.get("fg_warehouse"), company, context=_("Work Order Target Warehouse")
	)

	if plan.stage_kind == "zero_op_sfg":
		if not cint(wo_doc.get("skip_transfer")):
			frappe.throw(
				_("Zero-operation SFG Work Order {0} must have Skip Material Transfer enabled.").format(
					frappe.bold(wo_doc.name or wo_doc.bom_no)
				),
				exc=OperationWarehouseError,
			)
		if wo_doc.get("wip_warehouse"):
			frappe.throw(
				_("Zero-operation SFG Work Order {0} must not set a WIP Warehouse ({1}).").format(
					frappe.bold(wo_doc.name or wo_doc.bom_no),
					frappe.bold(wo_doc.get("wip_warehouse")),
				),
				exc=InvalidOperationWarehouseError,
			)
		if fg_wh != plan.fg_warehouse:
			frappe.throw(
				_("Zero-operation SFG Work Order {0} Target Warehouse must be {1}, not {2}.").format(
					frappe.bold(wo_doc.name or wo_doc.bom_no),
					frappe.bold(plan.fg_warehouse),
					frappe.bold(fg_wh),
				),
				exc=InvalidOperationWarehouseError,
			)
		for row in wo_doc.get("required_items") or []:
			row_wh = validate_leaf_company_warehouse(
				row.source_warehouse, company, context=_("Row #{0} ({1})").format(row.idx, row.item_code)
			)
			if row_wh != fg_wh:
				frappe.throw(
					_(
						"Row #{0}: Zero-operation SFG input {1} Source Warehouse must match Target Warehouse {2} (got {3})."
					).format(row.idx, frappe.bold(row.item_code), frappe.bold(fg_wh), frappe.bold(row_wh)),
					exc=InvalidOperationWarehouseError,
				)
		return

	if plan.stage_kind == "operation":
		if cint(wo_doc.get("skip_transfer")):
			frappe.throw(
				_("Operation Work Order {0} cannot enable Skip Material Transfer.").format(
					frappe.bold(wo_doc.name or wo_doc.bom_no)
				),
				exc=OperationWarehouseError,
			)
		if fg_wh != plan.fg_warehouse:
			frappe.throw(
				_("Operation Work Order {0} Target Warehouse must be {1}, not {2}.").format(
					frappe.bold(wo_doc.name or wo_doc.bom_no),
					frappe.bold(plan.fg_warehouse),
					frappe.bold(fg_wh),
				),
				exc=InvalidOperationWarehouseError,
			)

	if cint(wo_doc.get("skip_transfer")):
		for row in wo_doc.get("required_items") or []:
			row_wh = validate_leaf_company_warehouse(
				row.source_warehouse, company, context=_("Row #{0} ({1})").format(row.idx, row.item_code)
			)
			if row_wh == fg_wh:
				frappe.throw(
					_(
						"Row #{0}: Source Warehouse {1} for item {2} cannot be the same as Target Warehouse {1} when Skip Material Transfer is enabled."
					).format(row.idx, frappe.bold(fg_wh), frappe.bold(row.item_code)),
					exc=ConsecutiveOperationWarehouseError,
				)
	else:
		wip_wh = validate_leaf_company_warehouse(
			wo_doc.get("wip_warehouse"), company, context=_("Work Order WIP Warehouse")
		)
		if plan.stage_kind == "operation" and wip_wh != plan.wip_warehouse:
			frappe.throw(
				_("Operation Work Order {0} WIP Warehouse must be {1}, not {2}.").format(
					frappe.bold(wo_doc.name or wo_doc.bom_no),
					frappe.bold(plan.wip_warehouse),
					frappe.bold(wip_wh),
				),
				exc=InvalidOperationWarehouseError,
			)
		for row in wo_doc.get("required_items") or []:
			row_wh = validate_leaf_company_warehouse(
				row.source_warehouse, company, context=_("Row #{0} ({1})").format(row.idx, row.item_code)
			)
			if row_wh == wip_wh and not _is_allowed_same_warehouse_row(plan, row, row_wh):
				frappe.throw(
					_(
						"Row #{0}: Source Warehouse {1} for item {2} cannot be the same as WIP Warehouse {1}."
					).format(row.idx, frappe.bold(wip_wh), frappe.bold(row.item_code)),
					exc=ConsecutiveOperationWarehouseError,
				)


def validate_operation_doc(doc, method=None):
	"""DocEvent validate handler on `Operation`: validate single or product-family warehouses."""
	warehouse = doc.get("custom_operation_warehouse")
	family_rows = doc.get("custom_family_warehouses") or []

	if warehouse and family_rows:
		frappe.throw(
			_(
				"Operation {0} cannot set both Operation Warehouse and Product-Family Warehouses."
			).format(frappe.bold(doc.name)),
			exc=InvalidOperationWarehouseError,
		)

	if warehouse:
		wh_company = frappe.db.get_value("Warehouse", warehouse, "company")
		validate_leaf_company_warehouse(
			warehouse,
			wh_company or "",
			context=_("Operation {0}").format(doc.name),
		)

	seen_families = set()
	row_companies = set()
	for row in family_rows:
		family = row.get("product_family")
		if not family:
			frappe.throw(
				_("Operation {0} row #{1}: Product Family is required.").format(frappe.bold(doc.name), row.idx),
				exc=InvalidOperationWarehouseError,
			)
		if family in seen_families:
			frappe.throw(
				_("Operation {0}: duplicate Product Family {1} in Product-Family Warehouses.").format(
					frappe.bold(doc.name), frappe.bold(family)
				),
				exc=InvalidOperationWarehouseError,
			)
		seen_families.add(family)

		row_wh = row.get("warehouse")
		wh_company = frappe.db.get_value("Warehouse", row_wh, "company") if row_wh else None
		validate_leaf_company_warehouse(
			row_wh,
			wh_company or "",
			context=_("Operation {0} ({1})").format(doc.name, family),
		)
		row_companies.add(wh_company)

	if len(row_companies) > 1:
		frappe.throw(
			_("Operation {0}: all Product-Family Warehouses must belong to the same Company.").format(
				frappe.bold(doc.name)
			),
			exc=InvalidOperationWarehouseError,
		)


def validate_manufacturing_settings_doc(doc, method=None):
	"""DocEvent validate handler on `Manufacturing Settings`: prevent duplicate company entries."""
	seen_companies = set()
	for row in doc.get("custom_op_warehouse_companies") or []:
		if row.company in seen_companies:
			frappe.throw(
				_("Duplicate Company {0} in Operation-Wise Warehouses Enabled Companies.").format(
					frappe.bold(row.company)
				),
				exc=InvalidOperationWarehouseError,
			)
		seen_companies.add(row.company)
