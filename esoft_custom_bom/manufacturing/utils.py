# Copyright (c) 2026, esoft_custom_bom and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt


def get_upstream_work_orders(downstream_wo, item_code):
	"""
	Determine all upstream Work Orders that produce `item_code` for the specific
	logical manufacturing chain of `downstream_wo` within the same Production Plan.
	"""
	if isinstance(downstream_wo, str):
		downstream_wo = frappe.get_doc("Work Order", downstream_wo)

	if not downstream_wo.production_plan:
		return []

	# 1. Identify downstream item and target finished goods chain (production_plan_item)
	target_ppi = None
	if downstream_wo.production_plan_sub_assembly_item:
		sa_info = frappe.db.get_value(
			"Production Plan Sub Assembly Item",
			downstream_wo.production_plan_sub_assembly_item,
			["name", "production_item", "parent_item_code", "production_plan_item", "bom_level"],
			as_dict=True,
		)
		if sa_info:
			downstream_item = sa_info.production_item
			target_ppi = sa_info.production_plan_item
		else:
			downstream_item = downstream_wo.production_item
	else:
		downstream_item = downstream_wo.production_item
		target_ppi = downstream_wo.production_plan_item

	# 2. Find candidate subassembly requirement rows in this Production Plan
	candidate_rows = frappe.get_all(
		"Production Plan Sub Assembly Item",
		filters={
			"parent": downstream_wo.production_plan,
			"production_item": item_code,
		},
		fields=["name", "production_item", "parent_item_code", "production_plan_item", "qty"],
		order_by="idx asc",
	)

	if not candidate_rows:
		return []

	# 3. Match candidate rows belonging to downstream_wo's chain
	if len(candidate_rows) == 1:
		# Single subassembly requirement in the Production Plan (or combined subassembly)
		matching_sa_rows = candidate_rows
	else:
		# Filter by parent_item_code matching downstream_item
		matching_sa_rows = [r for r in candidate_rows if r.parent_item_code == downstream_item]
		if target_ppi:
			ppi_matches = [r for r in matching_sa_rows if r.production_plan_item == target_ppi]
			if ppi_matches:
				matching_sa_rows = ppi_matches

		if not matching_sa_rows:
			# Candidate rows exist for this item in the Production Plan, but for unrelated parent items
			return []

		# Check for genuine ambiguity (multiple conflicting rows with distinct chains)
		unique_ppis = {r.production_plan_item for r in matching_sa_rows if r.production_plan_item}
		if len(unique_ppis) > 1 and not target_ppi:
			frappe.throw(
				_(
					"Cannot determine upstream Work Order for item {0} in Production Plan {1}: "
					"multiple subassembly chains exist and downstream Work Order {2} is not linked to a specific plan item."
				).format(
					frappe.bold(item_code),
					frappe.bold(downstream_wo.production_plan),
					frappe.bold(downstream_wo.name),
				),
				title=_("Ambiguous Production Chain"),
			)

	matching_sa_names = [r.name for r in matching_sa_rows]

	# 4. Query submitted upstream Work Orders matching these subassembly rows (including Closed/Stopped
	# since submitted WOs retain real produced_qty in stock).
	upstream_wos = frappe.get_all(
		"Work Order",
		filters={
			"production_plan": downstream_wo.production_plan,
			"production_item": item_code,
			"docstatus": 1,
			"name": ("!=", downstream_wo.name),
			"production_plan_sub_assembly_item": ("in", matching_sa_names),
		},
		fields=["name", "produced_qty", "qty", "status", "production_plan_sub_assembly_item"],
		order_by="creation asc",
	)

	if not upstream_wos:
		# Fallback for Work Orders created without production_plan_sub_assembly_item populated
		general_wos = frappe.get_all(
			"Work Order",
			filters={
				"production_plan": downstream_wo.production_plan,
				"production_item": item_code,
				"docstatus": 1,
				"name": ("!=", downstream_wo.name),
			},
			fields=["name", "produced_qty", "qty", "status", "production_plan_sub_assembly_item"],
			order_by="creation asc",
		)
		if general_wos:
			linked_elsewhere = [
				w
				for w in general_wos
				if w.production_plan_sub_assembly_item
				and w.production_plan_sub_assembly_item not in matching_sa_names
			]
			if len(linked_elsewhere) == len(general_wos):
				return []

			unlinked = [w for w in general_wos if not w.production_plan_sub_assembly_item]
			if unlinked and len(candidate_rows) == 1:
				upstream_wos = unlinked
			elif unlinked and len(candidate_rows) > 1:
				frappe.throw(
					_(
						"Cannot determine upstream Work Order for item {0} in Production Plan {1}: "
						"multiple chains exist and matching Work Orders lack subassembly links."
					).format(
						frappe.bold(item_code),
						frappe.bold(downstream_wo.production_plan),
					),
					title=_("Ambiguous Production Chain"),
				)

	return upstream_wos


def get_upstream_work_order(downstream_wo, item_code):
	"""
	Backward-compatible wrapper returning the first matching upstream Work Order.
	"""
	wos = get_upstream_work_orders(downstream_wo, item_code)
	return wos[0] if wos else None


def get_downstream_work_order_names(downstream_wo, item_code=None, upstream_wo_names=None):
	"""
	Determine all non-cancelled Work Orders belonging to the same logical downstream pool
	that consume `item_code` from the same upstream Work Order(s) within the Production Plan.
	Includes Closed/Stopped submitted Work Orders so prior claimed quantities remain accounted for.
	"""
	if isinstance(downstream_wo, str):
		downstream_wo = frappe.get_doc("Work Order", downstream_wo)

	if not downstream_wo.production_plan:
		return [downstream_wo.name]

	result_names = {downstream_wo.name}

	if downstream_wo.production_plan_sub_assembly_item:
		result_names.update(
			frappe.get_all(
				"Work Order",
				filters={
					"production_plan": downstream_wo.production_plan,
					"production_plan_sub_assembly_item": downstream_wo.production_plan_sub_assembly_item,
					"docstatus": ("in", [0, 1]),
				},
				pluck="name",
			)
		)
	elif downstream_wo.production_plan_item:
		result_names.update(
			frappe.get_all(
				"Work Order",
				filters={
					"production_plan": downstream_wo.production_plan,
					"production_plan_item": downstream_wo.production_plan_item,
					"production_item": downstream_wo.production_item,
					"docstatus": ("in", [0, 1]),
				},
				pluck="name",
			)
		)

	# Include concurrent sibling Work Orders in the same Production Plan consuming `item_code`
	# from an overlapping upstream Work Order (e.g. combine_sub_items=1 across multiple po_items).
	if item_code and upstream_wo_names:
		upstream_set = set(upstream_wo_names)
		consumer_wos = frappe.db.sql(
			"""
			SELECT DISTINCT wo.name
			FROM `tabWork Order` wo
			INNER JOIN `tabWork Order Item` woi ON woi.parent = wo.name
			WHERE wo.production_plan = %(pp)s
			  AND wo.docstatus IN (0, 1)
			  AND woi.item_code = %(item_code)s
			  AND wo.name NOT IN %(upstream_names)s
			""",
			{
				"pp": downstream_wo.production_plan,
				"item_code": item_code,
				"upstream_names": tuple(upstream_set),
			},
			pluck=True,
		)
		for cand_name in consumer_wos:
			if cand_name in result_names:
				continue
			cand_wo = frappe.get_doc("Work Order", cand_name)
			if not (cand_wo.production_plan_sub_assembly_item or cand_wo.production_plan_item):
				continue
			cand_upstream = get_upstream_work_orders(cand_wo, item_code)
			if any(u.name in upstream_set for u in cand_upstream):
				result_names.add(cand_name)

	return sorted(result_names)


def _compute_downstream_claimed_qty(downstream_wo_names, current_wo_name, item_code, for_update=False):
	"""
	Aggregate claimed quantities per downstream Work Order using net metrics:
	  net_transferred = max(0, transferred_qty - returned_qty)
	  net_consumed = max(0, consumed_qty - returned_qty)
	  claimed_wo = max(net_transferred, net_consumed)

	Why:
	- When `skip_transfer == 1`, `transferred_qty` stays 0 forever; consumption lives in `consumed_qty`.
	- When `skip_transfer == 0`, partial Manufacture batches advance `consumed_qty` toward `transferred_qty`
	  without double-claiming WIP stock already transferred.
	- Subtracting `returned_qty` avoids counting components returned back to upstream warehouse (ERPNext
	  adds `returned_qty` into `consumed_qty` in `WorkOrder.update_consumed_qty_for_required_items`).
	"""
	sql = """
		SELECT parent, transferred_qty, consumed_qty, returned_qty
		FROM `tabWork Order Item`
		WHERE parent IN %(parents)s
		  AND item_code = %(item_code)s
	"""
	if for_update:
		sql += " ORDER BY name FOR UPDATE"

	rows = frappe.db.sql(
		sql,
		{"parents": tuple(downstream_wo_names), "item_code": item_code},
		as_dict=True,
	)

	per_wo = {}
	for r in rows:
		bucket = per_wo.setdefault(r.parent, {"transferred": 0.0, "consumed": 0.0, "returned": 0.0})
		bucket["transferred"] += flt(r.transferred_qty)
		bucket["consumed"] += flt(r.consumed_qty)
		bucket["returned"] += flt(r.returned_qty)

	total_claimed = 0.0
	current_wo_net_wip = 0.0
	for parent, bucket in per_wo.items():
		net_transferred = max(0.0, bucket["transferred"] - bucket["returned"])
		net_consumed = max(0.0, bucket["consumed"] - bucket["returned"])
		total_claimed += max(net_transferred, net_consumed)
		if parent == current_wo_name:
			current_wo_net_wip = max(0.0, net_transferred - net_consumed)

	return total_claimed, current_wo_net_wip


def get_available_upstream_qty(downstream_wo, item_code, for_update=False):
	"""
	Calculate how much additional quantity of `item_code` produced by upstream Work Order(s)
	is available to be transferred or directly consumed by `downstream_wo`.

	When for_update=True:
	Acquires row-level exclusive locks (`FOR UPDATE`) in sorted lexicographical order across
	all involved upstream & downstream Work Orders and `tabWork Order Item` rows to serialize
	concurrent transfers and Manufacture submissions without deadlocks.
	"""
	if isinstance(downstream_wo, str):
		downstream_wo = frappe.get_doc("Work Order", downstream_wo)

	upstream_wos = get_upstream_work_orders(downstream_wo, item_code)
	if not upstream_wos:
		return None

	upstream_wo_names = [w.name for w in upstream_wos]
	downstream_wo_names = get_downstream_work_order_names(
		downstream_wo, item_code=item_code, upstream_wo_names=upstream_wo_names
	)

	if for_update:
		# Deterministic lock ordering: lock all upstream & downstream Work Orders in sorted order
		upstream_set = set(upstream_wo_names)
		all_wos_to_lock = sorted(upstream_set | set(downstream_wo_names))
		upstream_output = 0.0
		for wo_name in all_wos_to_lock:
			row = frappe.db.sql(
				"SELECT produced_qty FROM `tabWork Order` WHERE name = %s FOR UPDATE",
				(wo_name,),
				as_dict=True,
			)
			if row and wo_name in upstream_set:
				upstream_output += flt(row[0].produced_qty)

		already_transferred, current_wo_net_wip = _compute_downstream_claimed_qty(
			downstream_wo_names, downstream_wo.name, item_code, for_update=True
		)
	else:
		upstream_output = sum(flt(w.produced_qty) for w in upstream_wos)
		already_transferred, current_wo_net_wip = _compute_downstream_claimed_qty(
			downstream_wo_names, downstream_wo.name, item_code, for_update=False
		)

	available_to_transfer = max(0.0, upstream_output - already_transferred)

	return {
		"upstream_wo_name": ", ".join(upstream_wo_names),
		"upstream_wo_names": upstream_wo_names,
		"downstream_wo_names": downstream_wo_names,
		"upstream_output": upstream_output,
		"already_transferred": already_transferred,
		"current_wo_net_wip": current_wo_net_wip,
		"available_to_transfer": available_to_transfer,
	}


def lock_work_orders_for_items(downstream_wo, item_codes):
	"""
	Lock all upstream & downstream Work Orders and matching `Work Order Item` rows across
	multiple `item_codes` in one deterministic sorted pass before per-item validation.
	"""
	if isinstance(downstream_wo, str):
		downstream_wo = frappe.get_doc("Work Order", downstream_wo)

	items = sorted({c for c in item_codes if c})
	if not items:
		return

	all_wo_names = set()
	for item_code in items:
		upstream_wos = get_upstream_work_orders(downstream_wo, item_code)
		if not upstream_wos:
			continue
		upstream_wo_names = [w.name for w in upstream_wos]
		downstream_wo_names = get_downstream_work_order_names(
			downstream_wo, item_code=item_code, upstream_wo_names=upstream_wo_names
		)
		all_wo_names.update(upstream_wo_names)
		all_wo_names.update(downstream_wo_names)

	if not all_wo_names:
		return

	sorted_wos = sorted(all_wo_names)
	frappe.db.sql(
		"SELECT name FROM `tabWork Order` WHERE name IN %(names)s ORDER BY name FOR UPDATE",
		{"names": tuple(sorted_wos)},
	)
	frappe.db.sql(
		"""
		SELECT name FROM `tabWork Order Item`
		WHERE parent IN %(parents)s AND item_code IN %(items)s
		ORDER BY name FOR UPDATE
		""",
		{"parents": tuple(sorted_wos), "items": tuple(items)},
	)
