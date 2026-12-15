# Copyright (c) 2026, Esoft and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

NCI_COMPANY = "Nidhi Cookware Industries LLP(26-27)"
NCI_PARENT_WAREHOUSE = "All Warehouses - NCI"

APPROVED_NCI_OPERATION_WAREHOUSES = (
	("OP-000-Induction Disc Attachment", "W - Induction Disc Attachment - NCI", "W - Induction Disc Attachment - NCI"),
	("OP-001-Pressing", "W - Pressing - NCI", "W - Pressing - NCI"),
	("OP-002-Emery", "W - Emery - NCI", "W - Emery - NCI"),
	("OP-003-Sand Blasting", "W - Blasting - NCI", "W - Blasting - NCI"),
	("OP-005-Buffing", "W - Buffing - NCI", "W - Buffing - NCI"),
	("OP-006-Anodising", "W - Anodising - NCI", "W - Anodising - NCI"),
	("OP-007-Painting", "W - Painting - NCI", "W - Painting - NCI"),
	("OP-008-Glossing", "W - Glossing - NCI", "W - Glossing - NCI"),
	("OP-009-Grooving", "W - Grooving - NCI", "W - Grooving - NCI"),
)

APPROVED_NCI_OPERATION_FAMILY_WAREHOUSES = {
	"OP-004-Charak": (
		("HA", "W - Charak HA - NCI", "W - Charak HA - NCI"),
		("NS", "W - Charak NS - NCI", "W - Charak NS - NCI"),
	),
}

CUSTOM_FIELDS = {
	"Operation": [
		{
			"fieldname": "custom_operation_warehouse",
			"label": "Operation Warehouse",
			"fieldtype": "Link",
			"options": "Warehouse",
			"in_list_view": 1,
			"insert_after": "workstation",
			"description": "Default leaf warehouse used as WIP and output warehouse for 1:1 operations.",
		},
		{
			"fieldname": "custom_family_warehouses",
			"label": "Product-Family Warehouses",
			"fieldtype": "Table",
			"options": "Operation Family Warehouse",
			"insert_after": "custom_operation_warehouse",
			"description": "Optional per-product-family (HA/NS) warehouses used instead of a single Operation Warehouse.",
		},
	],
	"Production Plan": [
		{
			"fieldname": "custom_use_operation_warehouses",
			"label": "Use Operation-Wise Warehouses",
			"fieldtype": "Check",
			"default": "0",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 0,
			"insert_after": "sub_assembly_warehouse",
			"description": "Automatically enabled on newly created qualifying Production Plans using operation-wise warehouse routing.",
		},
	],
	"Work Order": [
		{
			"fieldname": "custom_use_operation_warehouses",
			"label": "Use Operation-Wise Warehouses",
			"fieldtype": "Check",
			"default": "0",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 0,
			"insert_after": "skip_transfer",
			"description": "Automatically enabled on newly created qualifying Work Orders using operation-wise warehouse routing.",
		},
		{
			"fieldname": "custom_last_completed_qty",
			"label": "Last Completed Qty",
			"fieldtype": "Float",
			"default": "0",
			"read_only": 1,
			"in_list_view": 1,
			"no_copy": 1,
			"insert_after": "produced_qty",
		},
		{
			"fieldname": "custom_pending_qty",
			"label": "Pending Qty",
			"fieldtype": "Float",
			"default": "0",
			"read_only": 1,
			"in_list_view": 1,
			"no_copy": 1,
			"insert_after": "custom_last_completed_qty",
		},
		{
			"fieldname": "custom_total_completed_qty",
			"label": "Total Completed Qty",
			"fieldtype": "Float",
			"default": "0",
			"read_only": 1,
			"in_list_view": 1,
			"no_copy": 1,
			"insert_after": "custom_pending_qty",
		},
		{
			"fieldname": "custom_total_process_loss_qty",
			"label": "Total Process Loss Qty",
			"fieldtype": "Float",
			"default": "0",
			"read_only": 1,
			"in_list_view": 1,
			"no_copy": 1,
			"insert_after": "custom_total_completed_qty",
		},
	],
	"Manufacturing Settings": [
		{
			"fieldname": "custom_op_warehouse_section",
			"label": "Operation-Wise Warehouses",
			"fieldtype": "Section Break",
			"insert_after": "set_op_cost_and_secondary_items_from_sub_assemblies",
		},
		{
			"fieldname": "custom_enable_operation_warehouses",
			"label": "Enable Operation-Wise Warehouses",
			"fieldtype": "Check",
			"default": "0",
			"insert_after": "custom_op_warehouse_section",
			"description": "Master kill-switch for operation-wise warehouse routing on new Work Orders and Production Plans.",
		},
		{
			"fieldname": "custom_enable_manual_wo_op_warehouses",
			"label": "Apply to New Manual Work Orders",
			"fieldtype": "Check",
			"default": "1",
			"depends_on": "eval:doc.custom_enable_operation_warehouses",
			"insert_after": "custom_enable_operation_warehouses",
			"description": "When enabled, newly created manual Work Orders for configured companies also use operation-wise routing.",
		},
		{
			"fieldname": "custom_op_warehouse_companies",
			"label": "Enabled Companies",
			"fieldtype": "Table",
			"options": "Operation Warehouse Company",
			"depends_on": "eval:doc.custom_enable_operation_warehouses",
			"insert_after": "custom_enable_manual_wo_op_warehouses",
			"description": "Only listed and enabled companies will activate operation-wise warehouse routing.",
		},
	],
	"Job Card": [
		{
			"fieldname": "custom_partial_completion_logs",
			"label": "Partial Completion Logs",
			"fieldtype": "Table",
			"options": "Job Card Partial Batch",
			"insert_after": "time_logs",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 1,
			"description": "Persistent batch-level audit history for partial Job Card completions.",
		},
		{
			"fieldname": "custom_total_process_loss_qty",
			"label": "Total Process Loss Qty",
			"fieldtype": "Float",
			"default": "0",
			"read_only": 1,
			"in_list_view": 1,
			"no_copy": 1,
			"insert_after": "process_loss_qty",
		},
	],
	"Warehouse": [
		{
			"fieldname": "custom_operation",
			"label": "Operation",
			"fieldtype": "Link",
			"options": "Operation",
			"insert_after": "warehouse_type",
			"ignore_user_permissions": 1,
			"description": "Operation mapped to this warehouse for automatic manufacturing routing.",
		},
	],
}


def _cleanup_legacy_operation_warehouse_table():
	"""Migrate any legacy Operation Warehouse Mapping rows into Operation.custom_operation_warehouse and drop old schema."""
	if frappe.db.table_exists("Operation Warehouse Mapping"):
		rows = frappe.db.sql(
			"""
			SELECT parent, company, warehouse
			FROM `tabOperation Warehouse Mapping`
			WHERE parenttype = 'Operation'
			  AND IFNULL(warehouse, '') != ''
			ORDER BY CASE WHEN company = %s THEN 0 ELSE 1 END, idx ASC
			""",
			(NCI_COMPANY,),
			as_dict=True,
		)
		seen = set()
		for row in rows:
			if row.parent in seen:
				continue
			seen.add(row.parent)
			if not frappe.db.get_value("Operation", row.parent, "custom_operation_warehouse"):
				frappe.db.set_value(
					"Operation", row.parent, "custom_operation_warehouse", row.warehouse, update_modified=False
				)

	for legacy_cf in (
		"Operation-custom_operation_warehouses",
		"Operation-custom_operation_warehouses_section",
	):
		if frappe.db.exists("Custom Field", legacy_cf):
			frappe.delete_doc("Custom Field", legacy_cf, ignore_missing=True, force=True)

	if frappe.db.exists("DocType", "Operation Warehouse Mapping"):
		frappe.delete_doc("DocType", "Operation Warehouse Mapping", ignore_missing=True, force=True)

	if frappe.db.table_exists("Operation Warehouse Mapping"):
		frappe.db.sql_ddl("DROP TABLE IF EXISTS `tabOperation Warehouse Mapping`")

	frappe.clear_cache(doctype="Operation")


def ensure_custom_fields():
	"""Create or update required Custom Fields idempotently."""
	fields = {
		dt: [{"module": "Esoft Custom Bom", **df} for df in dfs]
		for dt, dfs in CUSTOM_FIELDS.items()
	}
	create_custom_fields(fields, update=True)
	_cleanup_legacy_operation_warehouse_table()


def _iter_approved_nci_warehouses():
	"""Yield deduplicated `(warehouse_label, warehouse_name)` pairs for all approved NCI op warehouses."""
	seen = set()
	for _, wh_label, wh_name in APPROVED_NCI_OPERATION_WAREHOUSES:
		if wh_name not in seen:
			seen.add(wh_name)
			yield wh_label, wh_name
	for entries in APPROVED_NCI_OPERATION_FAMILY_WAREHOUSES.values():
		for _, wh_label, wh_name in entries:
			if wh_name not in seen:
				seen.add(wh_name)
				yield wh_label, wh_name


def ensure_nci_warehouses():
	"""Reuse existing `W - * - NCI` warehouses and create missing approved leaf warehouses under All Warehouses - NCI."""
	if not frappe.db.exists("Company", NCI_COMPANY):
		frappe.throw(_("Required Company {0} does not exist.").format(NCI_COMPANY))

	parent = frappe.db.get_value(
		"Warehouse",
		NCI_PARENT_WAREHOUSE,
		["name", "company", "is_group", "disabled"],
		as_dict=True,
	)
	if not parent:
		frappe.throw(_("Required parent Warehouse {0} does not exist.").format(NCI_PARENT_WAREHOUSE))
	if parent.company != NCI_COMPANY or not parent.is_group or parent.disabled:
		frappe.throw(
			_("Parent Warehouse {0} must be an enabled group warehouse belonging to {1}.").format(
				NCI_PARENT_WAREHOUSE, NCI_COMPANY
			)
		)

	summary = {"created": [], "reused": []}
	for wh_label, expected_name in _iter_approved_nci_warehouses():
		existing = frappe.db.get_value(
			"Warehouse",
			expected_name,
			["name", "warehouse_name", "company", "parent_warehouse", "is_group", "disabled"],
			as_dict=True,
		)
		if existing:
			if (
				existing.company != NCI_COMPANY
				or existing.parent_warehouse != NCI_PARENT_WAREHOUSE
				or existing.is_group
				or existing.disabled
			):
				frappe.throw(
					_(
						"Existing Warehouse {0} conflicts with approved hierarchy/settings "
						"(company={1}, parent={2}, is_group={3}, disabled={4})."
					).format(
						expected_name,
						existing.company,
						existing.parent_warehouse,
						existing.is_group,
						existing.disabled,
					)
				)
			summary["reused"].append(expected_name)
			continue

		doc = frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": wh_label,
				"company": NCI_COMPANY,
				"parent_warehouse": NCI_PARENT_WAREHOUSE,
				"is_group": 0,
				"disabled": 0,
			}
		)
		doc.insert(ignore_permissions=True)
		if doc.name != expected_name:
			frappe.throw(
				_("Created Warehouse name {0} did not match expected approved name {1}.").format(
					doc.name, expected_name
				)
			)
		summary["created"].append(doc.name)

	return summary


def ensure_nci_operation_mappings():
	"""Populate idempotent 1:1 and product-family Operation -> Warehouse mappings for NCI active Operations."""
	summary = {"added": [], "reused": []}
	for operation_name, _, warehouse_name in APPROVED_NCI_OPERATION_WAREHOUSES:
		if not frappe.db.exists("Operation", operation_name):
			frappe.throw(_("Approved Operation {0} does not exist.").format(operation_name))
		if not frappe.db.exists("Warehouse", warehouse_name):
			frappe.throw(_("Approved Warehouse {0} does not exist.").format(warehouse_name))

		op_doc = frappe.get_doc("Operation", operation_name)
		existing_wh = op_doc.get("custom_operation_warehouse")
		has_family_rows = bool(op_doc.get("custom_family_warehouses"))
		if existing_wh == warehouse_name and not has_family_rows:
			summary["reused"].append((operation_name, warehouse_name))
			continue
		if existing_wh and existing_wh != warehouse_name:
			frappe.throw(
				_("Operation {0} already maps to {1} (expected {2}).").format(
					operation_name, existing_wh, warehouse_name
				)
			)

		op_doc.custom_operation_warehouse = warehouse_name
		op_doc.set("custom_family_warehouses", [])
		op_doc.save(ignore_permissions=True)
		summary["added"].append((operation_name, warehouse_name))

	for operation_name, family_entries in APPROVED_NCI_OPERATION_FAMILY_WAREHOUSES.items():
		if not frappe.db.exists("Operation", operation_name):
			frappe.throw(_("Approved Operation {0} does not exist.").format(operation_name))

		expected_map = {}
		for family, _, warehouse_name in family_entries:
			if not frappe.db.exists("Warehouse", warehouse_name):
				frappe.throw(_("Approved Warehouse {0} does not exist.").format(warehouse_name))
			expected_map[family] = warehouse_name

		op_doc = frappe.get_doc("Operation", operation_name)
		current_map = {
			row.product_family: row.warehouse
			for row in (op_doc.get("custom_family_warehouses") or [])
		}
		if not op_doc.get("custom_operation_warehouse") and current_map == expected_map:
			summary["reused"].append((operation_name, dict(expected_map)))
			continue

		op_doc.custom_operation_warehouse = None
		op_doc.set("custom_family_warehouses", [])
		for family, _, warehouse_name in family_entries:
			op_doc.append(
				"custom_family_warehouses",
				{"product_family": family, "warehouse": warehouse_name},
			)
		op_doc.save(ignore_permissions=True)
		summary["added"].append((operation_name, dict(expected_map)))

	return summary


def ensure_nci_activation_config():
	"""Configure Manufacturing Settings explicitly for NCI only (keeping NCIL untouched)."""
	settings = frappe.get_doc("Manufacturing Settings")
	settings.custom_enable_operation_warehouses = 1
	settings.custom_enable_manual_wo_op_warehouses = 1

	existing = next(
		(row for row in (settings.get("custom_op_warehouse_companies") or []) if row.company == NCI_COMPANY),
		None,
	)
	if existing:
		existing.enabled = 1
	else:
		settings.append(
			"custom_op_warehouse_companies",
			{
				"company": NCI_COMPANY,
				"enabled": 1,
			},
		)
	settings.save(ignore_permissions=True)
