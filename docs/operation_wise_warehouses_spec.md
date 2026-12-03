# Implementation Specification: Operation-Wise Warehouses (`esoft_custom_bom`)

## 1. Environment & Scope Verification

- **Target Environment (Authorized Development Only)**: Restored Nidhi backup site `nidhing` (`sites/nidhicookware.local`) inside `/home/varun/frappe/frappe-bench-v16`, MariaDB database `_0f9f9f948a861ecd` (`MUMLAP4004:3306`), localhost webserver port `8001`.
- **Installed Versions**:
  - DB backup metadata: `frappe 16.31.0`, `erpnext 16.32.3`, `hrms 16.16.0`, `india_compliance 16.8.4`, `esoft_custom_bom 0.0.1`.
  - Bench source checkout: `frappe v16.18.3`, `erpnext v16.19.1`, `esoft_custom_bom 0.0.1`.
  - Reference upstream verification: ERPNext `v16.32.3` source code checked directly alongside local execution tests.
- **Company Scope**:
  - Activated ONLY for `Nidhi Cookware Industries LLP(26-27)` (`NCI`).
  - `Nidhi Cookware Industries LLP` (`NCIL`) remains completely untouched and excluded from the `Manufacturing Settings` company allowlist.
- **Strict Legacy Boundary**:
  - `Production Plan.custom_use_operation_warehouses` and `Work Order.custom_use_operation_warehouses` default to `0`, are `read_only = 1`, `no_copy = 1`, and `allow_on_submit = 0`.
  - All `165` pre-cutover Work Orders (`<= MFG-WO-2026-00656`: `12` Draft, `140` Submitted, `13` Cancelled) and `29` pre-cutover Production Plans (`<= MFG-PP-2026-00046`) retain `custom_use_operation_warehouses = 0` and execute unmodified legacy behavior.
  - Amendments of cancelled legacy Work Orders/Production Plans and newly added Work Orders linked to legacy Production Plans or plans containing legacy Work Orders (`custom_use_operation_warehouses = 0`) stay legacy (`0`) permanently.
  - Existing WIP stock remains in `Work In Progress - NCI` (and `RMT-ALHA-0011-IC0` in `Stores - NCI`). No historical SLEs or balances are migrated.
  - `track_semi_finished_goods` remains disabled (`0`). No ERPNext core files are modified.

## 2. Schema, Master Data & Approved Mapping

### New Child DocTypes (`Esoft Custom Bom`)
- `Operation Warehouse Company` (`operation_warehouse_company`): `company` (`Link Company`, `reqd`), `enabled` (`Check`, `default 1`) on `Manufacturing Settings`.
- `Operation Family Warehouse` (`operation_family_warehouse`): `product_family` (`Select` `"HA\nNS"`, `reqd`), `warehouse` (`Link Warehouse`, `reqd`) on `Operation`.

### Custom Fields (`create_custom_fields` + `patches.setup_operation_warehouses` + `after_migrate`)
- `Operation`:
  - `custom_operation_warehouse` (`Link -> Warehouse`, `in_list_view=1`, `insert_after=workstation`)
  - `custom_family_warehouses` (`Table -> Operation Family Warehouse`, `insert_after=custom_operation_warehouse`)
- `Production Plan`:
  - `custom_use_operation_warehouses` (`Check`, `default=0`, `read_only=1`, `no_copy=1`, `allow_on_submit=0`, `insert_after=sub_assembly_warehouse`)
- `Work Order`:
  - `custom_use_operation_warehouses` (`Check`, `default=0`, `read_only=1`, `no_copy=1`, `allow_on_submit=0`, `insert_after=skip_transfer`)
- `Manufacturing Settings`:
  - `custom_op_warehouse_section` (`Section Break`)
  - `custom_enable_operation_warehouses` (`Check`, `default=0` on fresh sites, set `1` on authorized NCI dev setup — master kill-switch)
  - `custom_enable_manual_wo_op_warehouses` (`Check`, `default=1` — manual WO kill-switch)
  - `custom_op_warehouse_companies` (`Table -> Operation Warehouse Company`)

### Approved Operation-to-Warehouse Mappings (`NCI`)
Reused `9` existing enabled leaf `W - * - NCI` warehouses and created `2` missing enabled leaf warehouses (`W - Induction Disc Attachment - NCI` and `W - Glossing - NCI`) under `All Warehouses - NCI` for `Nidhi Cookware Industries LLP(26-27)` (`W - Semi Finished goods - NCI` remains unused):

1. `OP-000-Induction Disc Attachment` -> `W - Induction Disc Attachment - NCI` *(newly created)*
2. `OP-001-Pressing` -> `W - Pressing - NCI` *(reused)*
3. `OP-002-Emery` -> `W - Emery - NCI` *(reused)*
4. `OP-003-Sand Blasting` -> `W - Blasting - NCI` *(reused)*
5. `OP-004-Charak` (`custom_family_warehouses`, `custom_operation_warehouse = None`):
   - `HA` (`Item.item_group == "SFA-CH"`) -> `W - Charak HA - NCI` *(reused)*
   - `NS` (`Item.item_group == "SFA-CN"`) -> `W - Charak NS - NCI` *(reused)*
   - Other Item Groups -> `UnknownProductFamilyError` (no `Item.custom_product_family` field, no item-code substring guessing)
6. `OP-005-Buffing` -> `W - Buffing - NCI` *(reused)*
7. `OP-006-Anodising` -> `W - Anodising - NCI` *(reused)*
8. `OP-007-Painting` -> `W - Painting - NCI` *(reused; consecutive `OP-007-Painting -> OP-007-Painting` transitions explicitly permitted via `CONSECUTIVE_ALLOWED_OPERATION_PAIRS`)*
9. `OP-008-Glossing` -> `W - Glossing - NCI` *(newly created)*
10. `OP-009-Grooving` -> `W - Grooving - NCI` *(reused)*

Excluded (`0` active BOMs): `OP-010-Packing`, `Rebuffing`.

## 3. Centralized Warehouse Resolution & Lifecycle Hooks

### Centralized Engine (`esoft_custom_bom/manufacturing/operation_warehouses.py`)
1. **Activation & Cutover Gate**: `is_operation_warehouse_enabled(company, for_manual_wo)` checks `Manufacturing Settings` switches + `Operation Warehouse Company` row; `is_qualifying_production_plan` and `is_qualifying_work_order` enforce legacy/amendment/sibling cutover rules (with `is_unsaved_doc()` supporting both `frappe.new_doc` and `frappe.get_doc({...})` dicts).
2. **BOM Graph Traversal (`resolve_bom_node`)**:
   - Follows exact `BOM Item.bom_no` references, respects `BOM.with_operations`, filters non-stock items unless phantom, and flattens phantom sub-BOM rows inline.
   - Resolves `OP-004-Charak` family per BOM node using `resolve_item_product_family(bom.item)` from `Item.item_group` (`SFA-CH` -> `HA`, `SFA-CN` -> `NS`), raising `UnknownProductFamilyError` otherwise.
   - Enforces acyclic BOMs (`CyclicBOMError`), mapped enabled leaf company warehouses (`MissingOperationWarehouseError` / `InvalidOperationWarehouseError`), consecutive stage distinction (`ConsecutiveOperationWarehouseError` except `("OP-007-Painting", "OP-007-Painting")`), and unambiguous `0-op` subassemblies (`AmbiguousZeroOpSubAssemblyError`).
   - Resolves leaf raw/consumable/packing inputs per row (`(item_code, operation)` key + `item_code` fallback) via: `BOM Item.source_warehouse` -> `Item Default (company)` -> `Stock Settings.default_warehouse` (`company` verified) -> company `Stores`.
3. **Routing Rules (`resolve_work_order_warehouses`)**:
   - **Operation-based BOM**: `wip_warehouse = fg_warehouse = last_op_warehouse`; `skip_transfer = 0`; each `required_items[i].source_warehouse` resolved individually (mixing e.g. `W - Buffing - NCI` + `Stores - NCI` for `OP-006-Anodising`); header `source_warehouse` set only when all rows share one warehouse, else blank (`None`).
   - **Zero-op `*-SFG` Subassembly BOM**: `skip_transfer = 1`, `from_wip_warehouse = 0`, `wip_warehouse = None`, `source_warehouse = fg_warehouse = dynamically resolved last-op warehouse`, `required_items[0].source_warehouse = last_op_warehouse`. Rejects `use_multi_level_bom = 1` cleanly with `InvalidOperationWarehouseError`.
   - **Zero-op `FGD-*` Final Assembly BOM**: `skip_transfer = 0`, `wip_warehouse = Work In Progress - NCI`, `fg_warehouse = Finished Goods - NCI`, header `source_warehouse = None` when mixed, each `required_items[i].source_warehouse` resolved individually (`*-SFG` from last op warehouse, raw/packing items from `Stores - NCI`). For `use_multi_level_bom = 1` manual FGD Work Orders, filters `BOM Explosion Item` by `Item.is_stock_item = 1` and matches tree operations in reversed BFS order matching `WorkOrder.set_work_order_operations()`.

### Controller Integration
- `CustomWorkOrder` ([overrides/work_order.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/overrides/work_order.py)):
  - Stamps `custom_use_operation_warehouses = 1` on `before_insert` only for newly created qualifying WOs, and explicitly resets `custom_use_operation_warehouses = 0` for non-qualifying Work Orders (e.g., `NCIL`).
  - Uses `is_draft_or_submitting()` so both Draft saves AND direct `wo.submit()` / dirty-form Desk Submit transitions (`docstatus` transitioning `0 -> 1` or direct `docstatus = 1` insert) run resolution and validation (`before_validate`, `validate`, `before_submit`, `get_items_and_operations_from_bom`).
  - Validates `fg_warehouse`, `wip_warehouse`, `skip_transfer`, and every `required_items[i].source_warehouse` across all stage types (`zero_op_sfg` enforces `skip_transfer = 1`, empty `wip_warehouse`, and `row.source_warehouse == fg_warehouse == plan.fg_warehouse`; `operation` enforces `skip_transfer = 0`, `wip_warehouse == plan.wip_warehouse`, and `fg_warehouse == plan.fg_warehouse`; non-SFG rejects `row.source_warehouse == wip_warehouse` or `fg_warehouse` unless explicitly allowed by `allowed_same_warehouse_rows` for `OP-007 -> OP-007`).
  - Keeps already opted-in Draft Work Orders and Production Plans (`custom_use_operation_warehouses == 1`) consistent even if global kill-switches are subsequently disabled for new orders, while refusing retroactive activation on legacy Work Orders/Production Plans (`custom_use_operation_warehouses == 0`), their amendments, or plans containing legacy Work Orders.
  - Known edge note: On `FGD-*` Work Orders where `reserve_stock = 1` and a Sales Order specifies an alternate warehouse, enforcing `fg_warehouse = Finished Goods - NCI` may conflict with `WorkOrder.validate_fg_warehouse_for_reservation()`; confirm before using Stock Reservation on non-standard FG warehouses.
- `CustomProductionPlan` ([overrides/production_plan.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/overrides/production_plan.py)):
  - Stamps `custom_use_operation_warehouses` on `before_insert` / `validate` and refuses flip-on for NCIL, legacy amendments, or plans with legacy Work Orders.
  - `create_work_order`: applies resolved warehouses after standard `set_required_items(reset_source_warehouse=True)` and validates before `wo.insert()`, keeping opted-in PPs consistent even if global flags turn off afterward.
  - `get_sub_assembly_items`: for opted-in NCI Production Plans (`In House` rows when `manufacturing_type` is not `Subcontract` or `Material Request`), evaluates `skip_available_sub_assembly_item` stock availability in each sub-assembly BOM's resolved operation warehouse (including `OP-004` `HA`/`NS`) using `(item_code, target_warehouse)` keys and shared `consumed_projected_qty[(item_code, wh_name)]` balances across all `po_items` rows, while keeping `Subcontract` / `Material Request` rows and non-enabled companies on standard fallback behavior.
- Client UX convenience ([public/js/work_order.js](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/public/js/work_order.js), [public/js/operation.js](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/public/js/operation.js)): sets `use_multi_level_bom = 0` (with stale-BOM race guard) when picking a subassembly-containing BOM on new manual qualifying NCI WOs, and filters both `Operation.custom_operation_warehouse` and `Operation.custom_family_warehouses.warehouse` to enabled leaf warehouses (`is_group = 0`, `disabled = 0`).
- Property Setter Preservation: Existing `Job Card.wip_warehouse` global Property Setter remains untouched (`Work In Progress - NCI\n`); `WorkOrder.create_job_card` explicitly passes the clean operation `wip_warehouse` onto each generated `Job Card`.

## 4. Upstream Quantity & Concurrency Safeguards

Updated in [`manufacturing/stock_entry.py`](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/manufacturing/stock_entry.py) and [`manufacturing/utils.py`](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/manufacturing/utils.py):
- Guards `"Material Transfer for Manufacture"` (skipping `is_return = 1`), `"Manufacture"`, and `"Material Consumption for Manufacture"` with `lock_work_orders_for_items` pre-locking all involved Work Orders and `Work Order Item` rows across all requested items in one global sorted `FOR UPDATE` pass before deterministic `sorted(requested_by_item.items())` checks.
- Retains submitted (`docstatus = 1`) `"Closed"` and `"Stopped"` upstream Work Orders and Draft/Submitted `"Closed"`/`"Stopped"` sibling downstream Work Orders in the upstream pool so partial production and prior claimed quantities cannot be bypassed or double-drawn by closing/stopping a Work Order.
- Computes net claimed quantity per downstream Work Order using `max(max(0, transferred_qty - returned_qty), max(0, consumed_qty - returned_qty))`:
  - Prevents double-counting WIP material across `skip_transfer = 0` partial `Manufacture` batches (`current_wo_net_wip = max(0, net_transferred - net_consumed)`).
  - Enforces upstream Production Plan production limits on `skip_transfer = 1` SFG Work Orders (whose `transferred_qty` stays `0`) during `Manufacture`.
  - Correctly frees pool capacity when components are returned via `is_return = 1` transfers (`ERPNext` adds `returned_qty` into `consumed_qty`, so subtracting `returned_qty` recovers net consumption).
- Extends `get_downstream_work_order_names` to pool across concurrent active sibling WOs within the same Production Plan sharing the same upstream WO(s) (e.g., `combine_sub_items = 1`).
- Handles Stock Entry cancellations cleanly by restoring upstream pool availability.

## 5. Live NCI BOM Audit (`1,632` Submitted Active BOMs)

Auditing all `1,632` active submitted `NCI` BOMs (`resolve_work_order_warehouses` with `use_multi_level_bom = 0`) yields **`1,407` PASS**, **`211` REVIEW** (standalone `0-op SFA-FG` BOMs with no parent FGD BOM yet), **`7` BLOCKED (`ConsecutiveOperationWarehouseError`)**, and **`7` BLOCKED (`UnknownProductFamilyError`)**:
- **`OP-007-Painting -> OP-007-Painting` (`9` edges, `19` BOMs)**: now **PASS** (explicitly permitted by business approval via `CONSECUTIVE_ALLOWED_OPERATION_PAIRS`, verified on `BOM-RMT-ALCS-0008-NS1-001`, `BOM-RMT-ALCS-0001-HT10-001`, and `BOM-FGD-DAMT-0018-001`).
- **`OP-009-Grooving -> OP-009-Grooving` (`1` edge, `2` BOMs — BLOCKED `ConsecutiveOperationWarehouseError`)**:
  - `BOM-RMT-ALHA-0008-IC0-DK0-GR0-001` (`OP-009` -> `W - Grooving - NCI` pulling `BOM-RMT-ALHA-0008-IC0-DK0-GL0-001` `OP-009` -> `W - Grooving - NCI`), `BOM-RMT-ALHA-0008-IC0-DK0-SFG-001`.
- **`OP-003-Sand Blasting -> OP-003-Sand Blasting` (`1` edge, `5` BOMs — BLOCKED `ConsecutiveOperationWarehouseError`)**:
  - `BOM-RMT-ALNS-0008-DT0-NS0-001` (`OP-003` -> `W - Blasting - NCI` pulling `BOM-RMT-ALNS-0008-DT0-BL0-001` `OP-003` -> `W - Blasting - NCI`), `BOM-RMT-ALNS-0008-DT0-CN0-001`, `BOM-RMT-ALNS-0008-DT0-GR0-001`, `BOM-RMT-ALNS-0008-DT0-HT2-001`, `BOM-RMT-ALNS-0008-DT0-SFG-001`.
- **`OP-004-Charak` Unknown Product Family (`1` edge, `7` BOMs — BLOCKED `UnknownProductFamilyError`)**:
  - `BOM-RMT-ALNS-0025-IC0-TO0-EM0-001` (`Item.item_group = "SFA-EM"`, wrongly configured with `OP-004-Charak` instead of `OP-002-Emery`) plus its `6` downstream BOMs: `BOM-RMT-ALNS-0025-IC0-TO0-BL0-001`, `-CN0-001`, `-GR0-001`, `-NS6-001`, `-HT16-001`, `-SFG-001`.

## 6. Production Deployment Prerequisites & Rollback

### Deployment Prerequisites (Separate Authorized Cutover Only)
1. Deploy updated `esoft_custom_bom` app (`bench migrate` syncs child DocTypes & Custom Fields; clear cache + restart bench/workers).
2. Review and remediate the `14` blocked live BOMs (`7` consecutive non-Painting BOMs + `7` `SFA-EM` Charak BOMs) or acknowledge that those `14` BOMs stay blocked until BOM master data is corrected.
3. In authorized maintenance window on production, execute:
   - `esoft_custom_bom.manufacturing.setup.ensure_nci_warehouses`
   - `esoft_custom_bom.manufacturing.setup.ensure_nci_operation_mappings`
   - `esoft_custom_bom.manufacturing.setup.ensure_nci_activation_config`
4. Drain or finish legacy WOs still pointing to `Work In Progress - NCI` as usual (`custom_use_operation_warehouses = 0` keeps them and their amendments/PP chains unaffected).

### Instant Rollback Procedure
- **Immediate Functional Rollback (zero schema/data loss)**: Set `Manufacturing Settings -> Enable Operation-Wise Warehouses` (`custom_enable_operation_warehouses`) to `0` (or uncheck `custom_enable_manual_wo_op_warehouses` for manual WOs only). New WOs and Production Plans immediately revert to legacy ERPNext behavior. Already opted-in Draft Work Orders and opted-in Production Plans retain their operation-wise warehouse assignments consistently.
- **Full Rollback**: On local `nidhing`, delete Draft test records `MFG-WO-2026-00657`–`00667` and `MFG-PP-2026-00047`; revert `esoft_custom_bom` changes; run `bench migrate && bench clear-cache && bench restart`; remove the 2 newly created empty warehouses (`W - Induction Disc Attachment - NCI`, `W - Glossing - NCI`) if unused.

## 7. Independent Review Reconciliation, Test Suite & Real-Data Draft Verification

- **Dec 02 Phase 4 Independent Code Review Reconciliation**:
  - **High 1 Fixed (`test_01` baseline scoping)**: Scoped `test_01` legacy flag assertions to pre-cutover `Work Order <= MFG-WO-2026-00656` (`165`) and `Production Plan <= MFG-PP-2026-00046` (`29`) so post-cutover Draft records do not break master-data tests.
  - **High 2 Fixed (`zero_op_sfg` + `use_multi_level_bom=1`)**: `resolve_work_order_warehouses` explicitly rejects `use_multi_level_bom = 1` on `zero_op_sfg` Work Orders with `InvalidOperationWarehouseError` instead of colliding in validation.
  - **Medium 3 Fixed (Opted-in `Production Plan` kill-switch consistency)**: Updated `is_qualifying_work_order` (honoring `pp_opted_in`), `CustomProductionPlan.create_work_order` (`ignore_feature_flags=True`), and `get_bom_stage_output_warehouse_for_availability(..., ignore_feature_flags=...)` so already opted-in Production Plans stay internally consistent if global switches are subsequently disabled.
  - **Medium 4 Fixed (Strict `operation`-stage validation)**: `validate_work_order_operation_warehouses` now enforces `skip_transfer == 0`, `wip_warehouse == plan.wip_warehouse`, and `fg_warehouse == plan.fg_warehouse` on `stage_kind == "operation"` Work Orders.
  - **Medium 5 Fixed (`use_multi_level_bom=1` edge cases)**: Added `Item.is_stock_item == 1` filtering for `BOM Explosion Item` and availability checks, replaced DFS operation collection with reversed BFS `_collect_tree_operation_warehouses`, and added per-operation deque matching for mixed HA+NS trees.
  - **Medium 6 Fixed (Cross-item `FOR UPDATE` lock ordering)**: Added `lock_work_orders_for_items()` in `utils.py` to pre-lock all involved Work Orders and `Work Order Item` rows across multi-item Stock Entries in one sorted pass.
  - **Low Cleanups & Added `test_20`**: Removed unused imports/columns, fixed trailing newline in `patches.txt`, and added `test_20_review_hardening_and_edge_cases` covering every hardening fix, legacy PP amendments, `NCIL` PP isolation, `OP-004-Charak` `NS` end-to-end PP, operation/settings validation, and Stock Entry cancellation pool restoration.
- **Latest Verified Automated Suite (`bench --verbose --site nidhing run-tests --app esoft_custom_bom`)**:
  - **Result**: `Ran 20 tests in 39.211s — OK` (`test_01` through `test_20`, `20/20` passed, `0` failed, `0` errors, `0` skipped).
  - **Syntax Checks**: `python3 -m py_compile` across `manufacturing/*.py`, `overrides/*.py`, `test_operation_warehouses.py` and `node --check` (`operation.js`, `work_order.js`) exited `0`.
- **Phase 3 Real-Data Draft Verification (`FGD-DAMT-0005` / `BOM-FGD-DAMT-0005-001`)**:
  - Created Draft Production Plan **`MFG-PP-2026-00047`** (`docstatus=0`, `custom_use_operation_warehouses=1`, `skip_available_sub_assembly_item=1`) and `11` Draft Work Orders (`docstatus=0`, `custom_use_operation_warehouses=1`): **`MFG-WO-2026-00657`–`00665`** (PP-generated across all `9` stages) plus manual single-level **`MFG-WO-2026-00666`** and manual multi-level **`MFG-WO-2026-00667`**.
  - **Post-Phase-3 Historical DB Baseline**: `21,497` SLEs (`5441508.07`), `1,466` Bins (`actual_qty=5443807.75`, `planned_qty=7371.0`, `reserved_qty_for_production=1105.0`, `reserved_qty_for_production_plan=4115.336`), `165` pre-cutover Work Orders (`0` opted in), `29` pre-cutover Production Plans (`0` opted in), `1,873` Stock Entries, `37` Job Cards — **100% unchanged** (`0` Stock Entries or Job Cards created during Draft verification).
