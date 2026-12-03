# Final Deployment-Readiness Audit — Operation-Wise Warehouses (`esoft_custom_bom`)

- **Audit Date:** 2026-12-02
- **Mode:** Strictly Audit-Only (0 code edits, 0 test edits, 0 core file edits, 0 database writes/submissions/stock movements)
- **Target Bench & Site:** `/home/varun/frappe/frappe-bench-v16`, site `nidhicookware.local` (alias `nidhing`), MariaDB schema `_0f9f9f948a861ecd`
- **Target Company:** `Nidhi Cookware Industries LLP(26-27)` (`NCI`); excluded sister company `Nidhi Cookware Industries LLP` (`NCIL`)
- **Bench Versions:** `frappe v16.18.3`, `erpnext v16.19.1`, `hrms v16.7.0`, `india_compliance v16.5.0`, `esoft_custom_bom v0.0.1` *(note: Dec 02 production backup metadata prior to local restore indicated `frappe 16.31.0` / `erpnext 16.32.3`)*

---

## 1. Executive Summary

**Final Verdict:** **READY WITH CONDITIONS**

The Operation-Wise Warehouse customization in `esoft_custom_bom` satisfies all approved business rules (`OP-004-Charak` HA/NS routing strictly by `Item.item_group`, unknown-family & malformed `SFA-EM` rejection, `OP-000` & `OP-008` dedicated warehouses, consecutive `OP-007-Painting` allowance with non-Painting self-loops blocked, zero-op `*-SFG` `skip_transfer = 1` in the last operation warehouse, mixed-source handling, final `FGD` routing, strict `NCIL` & legacy cutover preservation, upstream/concurrency guards, and kill switches). Static checks pass, **20/20** automated integration tests pass on `nidhicookware.local` in `37.956s` (`0` failures, `0` skipped), the live `1,632`-BOM audit matches expected behavior (`1,407` pass, `211` review, `14` expected blocked), and historical ledger/bin/transaction baselines are completely intact.

Deployment is **READY WITH CONDITIONS** (not unconditional) because:
1. **All changes in `apps/esoft_custom_bom` are currently uncommitted in the working tree** on branch `main` (`HEAD: 3a08e60`) and must be committed before production pull/deploy.
2. **Interactive Desk browser verification did not run** (`BROWSER_CONNECTION_FAILED`: `DevToolsActivePort` unavailable); JS UI behavior (`work_order.js`, `operation.js`) and visual Desk forms (`MFG-PP-2026-00047`, `MFG-WO-2026-00657`–`00667`) require manual Desk UAT before production cutover.
3. **Production runs `erpnext 16.32.3` / `frappe 16.31.0` while local bench tests ran on `erpnext v16.19.1` / `frappe v16.18.3`**, so `CustomProductionPlan` / `CustomWorkOrder` overrides should be smoke-verified on matching staging versions prior to go-live.
4. **Two non-critical code defects (documented below with minimal fixes, not edited during audit):** clean-site `install-app` lacks `after_install` / `required_apps = ["erpnext"]` in [hooks.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/hooks.py), and [operation_warehouses.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/manufacturing/operation_warehouses.py#L749) omits forwarding `ignore_feature_flags` during recursive multi-child `0-op` availability lookup.
5. **Manual live setup & `14` blocked BOMs:** Production rollout requires explicit `bench build`, `bench migrate`, setup helper execution, and acknowledgment/remediation of the `14` blocked BOMs (`7` non-Painting self-loops + `7` `SFA-EM` Charak chain BOMs).

---

## 2. Files Changed & Repository State

- **Active Git Branch / Remote (`apps/esoft_custom_bom`):** `main` tracking `upstream` (`https://github.com/esoftshreysavagave/Custom-Bom`), `HEAD = 3a08e60`.
- **Core & Sibling App Check:** `apps/frappe`, `apps/erpnext`, `apps/hrms`, `apps/india_compliance` have **0 modified or untracked files** and zero conflicting `override_doctype_class` registrations (`hrms`: `Employee`, `Timesheet`, `Payment Entry`, `Project`; `india_compliance`: `Customize Form`). (`apps/custom_dashbords` has pre-existing uncommitted files in bench, unrelated and not installed on `nidhicookware.local`.)
- **Pre-existing Unrelated Code in `esoft_custom_bom` (`HEAD` baseline):** `custom_bom.py`, `patches/bom_validate.py`, `hooks_handlers/bom.py`, `overrides/purchase_order.py` (deprecated pass), `overrides/job_card.py`, `api/`, `page/`, `report/`.

### Modified Tracked Files (`4`)
- [hooks.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/hooks.py) — `doctype_js`, `after_migrate`, `override_doctype_class` (`Work Order`, `Production Plan`), `doc_events` (`Operation`, `Manufacturing Settings`, `Stock Entry`).
- [patches.txt](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/patches.txt) — added `esoft_custom_bom.patches.setup_operation_warehouses`.
- [stock_entry.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/manufacturing/stock_entry.py) — extended upstream qty guard to `"Manufacture"` and `"Material Consumption for Manufacture"`, skipping `is_return=1`, added `lock_work_orders_for_items` pre-lock.
- [utils.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/manufacturing/utils.py) — retained `Closed`/`Stopped` WOs in pool, net transferred/consumed/returned math, sibling PP pooling, `lock_work_orders_for_items()`.

### Untracked New Files (`20` code/DocType/test/doc items)
- Child DocTypes:
  - [operation_family_warehouse.json](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/esoft_custom_bom/doctype/operation_family_warehouse/operation_family_warehouse.json), [operation_family_warehouse.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/esoft_custom_bom/doctype/operation_family_warehouse/operation_family_warehouse.py), [__init__.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/esoft_custom_bom/doctype/operation_family_warehouse/__init__.py)
  - [operation_warehouse_company.json](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/esoft_custom_bom/doctype/operation_warehouse_company/operation_warehouse_company.json), [operation_warehouse_company.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/esoft_custom_bom/doctype/operation_warehouse_company/operation_warehouse_company.py), [__init__.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/esoft_custom_bom/doctype/operation_warehouse_company/__init__.py)
- Core Customization Modules:
  - [operation_warehouses.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/manufacturing/operation_warehouses.py)
  - [setup.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/manufacturing/setup.py)
  - [production_plan.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/overrides/production_plan.py)
  - [work_order.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/overrides/work_order.py)
  - [setup_operation_warehouses.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/patches/setup_operation_warehouses.py)
  - [operation.js](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/public/js/operation.js)
  - [work_order.js](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/public/js/work_order.js)
- Tests & Docs:
  - [tests/__init__.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/esoft_custom_bom/tests/__init__.py), [test_operation_warehouses.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/esoft_custom_bom/tests/test_operation_warehouses.py)
  - [docs/operation_warehouse_new_structure_implementation_plan.md](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/docs/operation_warehouse_new_structure_implementation_plan.md), [docs/operation_wise_warehouses_spec.md](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/docs/operation_wise_warehouses_spec.md), [docs/existing_work_orders_read_only_audit.md](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/docs/existing_work_orders_read_only_audit.md), [docs/real_data_operation_warehouse_audit.md](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/docs/real_data_operation_warehouse_audit.md), [docs/operation_warehouse_manual_test_data.md](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/docs/operation_warehouse_manual_test_data.md), [progress.md](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/progress.md)
  - **Added by this audit:** [docs/final_deployment_readiness_audit.md](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/docs/final_deployment_readiness_audit.md)

---

## 3. Requirement-to-Code Mapping

| Business Requirement | Implementation File & Symbol(s) | Observed Behavior | Test Coverage & Result | Uncovered Edge Notes |
|---|---|---|---|---|
| Company-specific gating (`NCI` only, `NCIL` unaffected) | `operation_warehouses.py`: `is_operation_warehouse_enabled`, `validate_leaf_company_warehouse`, `validate_manufacturing_settings_doc` | Checks `Manufacturing Settings` switches + `Operation Warehouse Company` (`enabled=1`); validates `Warehouse.company == company`; resets `NCIL` WO/PP flags to `0` | `test_01`, `test_07`, `test_09`, `test_14`, `test_17`, `test_20` (**PASS**) | `Operation Warehouse Company.enabled = 0` row state & `Warehouse.disabled = 1` not explicitly toggled in tests |
| `OP-004-Charak` via `Item.item_group` (`SFA-CH`->HA, `SFA-CN`->NS, unknown/malformed `SFA-EM` rejected) | `operation_warehouses.py`: `ITEM_GROUP_PRODUCT_FAMILY`, `resolve_item_product_family`, `get_operation_warehouse`; `setup.py` `APPROVED_NCI_OPERATION_FAMILY_WAREHOUSES` | Classifies strictly via `Item.item_group`; raises `UnknownProductFamilyError` otherwise (blocks `BOM-RMT-ALNS-0025-IC0-TO0-EM0-001` & 6 downstream BOMs); no `Item.custom_product_family` field | `test_01`, `test_02`, `test_03`, `test_15`, `test_20` (**PASS**) | Mixed HA+NS `OP-004` with `len(sub_boms) > 1` on a 0-op PP availability node hits Finding #2 (`L749`) if switch turns off mid-plan |
| `OP-000` (`W - Induction Disc Attachment - NCI`) & `OP-008` (`W - Glossing - NCI`) | `setup.py`: `APPROVED_NCI_OPERATION_WAREHOUSES`, `ensure_nci_warehouses`, `ensure_nci_operation_mappings` | Both created as enabled non-group leaf warehouses under `All Warehouses - NCI`; mapped on `Operation` | `test_01`, `test_03`, `test_15`, `test_20` (**PASS**) | None |
| Consecutive `OP-007-Painting -> OP-007-Painting` allowed; others blocked | `operation_warehouses.py`: `CONSECUTIVE_ALLOWED_OPERATION_PAIRS`, `is_consecutive_warehouse_allowed`, `_validate_consecutive_operation_warehouses`, `_is_allowed_same_warehouse_row` | Permits `("OP-007-Painting", "OP-007-Painting")` in `W - Painting - NCI` while still blocking manual/non-BOM same-WH edits and all other same-WH transitions (`OP-003`, `OP-009`, `T-OPWH-DUP-*`) | `test_02`, `test_06`, `test_11`, `test_16` (**PASS**) | Consecutive `OP-007 -> OP-007` with `transfer_material_against="Job Card"` & within a single multi-op BOM not explicitly asserted |
| New `0-op SFG` keeps `skip_transfer=1` in last op warehouse (no `W - Semi Finished goods - NCI`) | `operation_warehouses.py`: `resolve_bom_node`, `_is_zero_op_sfg_work_order`, `resolve_work_order_warehouses`, `validate_work_order_operation_warehouses` | Sets `skip_transfer=1`, `wip_warehouse=None`, `source=fg=<last_op_wh>`; rejects `use_multi_level_bom=1` & `wip_warehouse` / `skip_transfer=0` edits | `test_01`, `test_03`, `test_04`, `test_10`, `test_11`, `test_16`, `test_20` (**PASS**) | Manual standalone `SFA-FG` BOM not referenced in an `FGD` BOM relies on `Item Default = Work In Progress - NCI` (verified `214/214` in live DB) |
| Final `FGD` assembly & mixed-source `required_items` | `operation_warehouses.py`: `resolve_bom_node`, `get_raw_item_warehouse`, `resolve_work_order_warehouses`, `apply_operation_warehouses`; `work_order.py` | Preserves `Work In Progress - NCI` / `Finished Goods - NCI`; sets per-row `source_warehouse` (`*-SFG` -> op wh, packing/raw -> `Stores - NCI`); clears header `source_warehouse` when mixed (`OP-006`, `FGD`) | `test_03`, `test_05`, `test_15`, `test_17` (**PASS**) | `reserve_stock=1` on SO with non-`Finished Goods - NCI` warehouse documented as potential conflict with `WorkOrder.validate_fg_warehouse_for_reservation()` |
| Legacy WOs, legacy PPs, amendments, & legacy sibling preservation | `operation_warehouses.py`: `is_unsaved_doc`, `is_draft_or_submitting`, `is_qualifying_production_plan`, `is_qualifying_work_order`, `should_apply_operation_warehouses*`; `production_plan.py`; `work_order.py` | Pre-cutover `custom_use_operation_warehouses=0` docs, amendments, and WOs added to legacy PPs/sibling-legacy PPs stay legacy (`0`) permanently; opted-in Draft WOs & PPs stay consistent | `test_01`, `test_09`, `test_14`, `test_19`, `test_20` (**PASS**) | Direct `docstatus=1` API insert bypassing `save`/`submit` does not call `validate_work_order_operation_warehouses` after `apply_operation_warehouses` |
| Kill switches (`custom_enable_operation_warehouses`, `custom_enable_manual_wo_op_warehouses`) | `operation_warehouses.py`: `is_operation_warehouse_enabled`, `should_apply_*`; `production_plan.py`; `work_order.py` | Disables new auto/manual routing immediately when `0`; preserves opted-in Draft WOs & opted-in PPs (`pp_opted_in`) | `test_09`, `test_14`, `test_19`, `test_20` (**PASS**) | Line `749` recursion in `get_bom_stage_output_warehouse_for_availability` drops `ignore_feature_flags` on multi-child 0-op BOMs |
| Production Plan `get_sub_assembly_items` & `create_work_order` | `overrides/production_plan.py`: `CustomProductionPlan`; `operation_warehouses.py`: `get_bom_stage_output_warehouse_for_availability` | Evaluates `skip_available_sub_assembly_item` against resolved `W - * - NCI` bins across `po_items` rows, populates `fg_warehouse`, applies/validates WO warehouses | `test_03`, `test_10`, `test_13`, `test_16`, `test_18`, `test_20` (**PASS**) | `Subcontract` / `Material Request` `manufacturing_type` fallback to `super()` only verified by code inspection (`L89-93`) |
| Upstream qty guards, concurrency, partial batch, process loss, returns, Job Card | `stock_entry.py`, `utils.py`, `overrides/job_card.py` | Guards MTM/Manufacture/Material Consumption; retains `Closed`/`Stopped` WOs; `max(net_tr, net_con)` pooling; `lock_work_orders_for_items` sorted `FOR UPDATE`; `CustomJobCard` preserves partial batch & `process_loss_qty`; `Job Card` receives op WIP wh | `test_03`, `test_08`, `test_12`, `test_18`, `test_20` (**PASS**) | `"Closed"` WO status uses same `docstatus=1` path as `"Stopped"` (tested via `"Stopped"` only) |

---

## 4. Automated Test Coverage Matrix (`test_operation_warehouses.py`)

Inspected all `20` tests (`test_01`–`test_20`, lines `251`–`2084` of [test_operation_warehouses.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/esoft_custom_bom/tests/test_operation_warehouses.py)):

| Requirement / Domain | Tests Covering | Positive Cases | Negative Cases | Result | Missing Coverage | Residual Risk |
|---|---|---|---|---|---|---|
| Master data, warehouses, Property Setter | `test_01` | 9 1:1 ops + 2 Charak wh, CF/DocType checks, `165` WOs / `29` PPs `=0`, `JC` PS | Legacy DocType/CFs absent (`Item-custom_product_family`) | **PASS** | `Warehouse.disabled=1`, `Company` table `enabled=0` | Low |
| Live 1,632-BOM audit | `test_02` | `1,407` pass + `211` review (`FGD-DAMT-0005`, `NS1`, `HT10`) | `7` consecutive (`OP-003`/`009`) + `7` unknown family (`EM0-001`) | **PASS** | Multi-level `use_multi_level_bom=1` sweep across all `1,632` BOMs | Low (default UI mode is `0`) |
| `OP-000`, `OP-008`, `OP-004` HA/NS | `test_03`, `test_15`, `test_20` | `OP-000`, `OP-008`, `SFA-CH`->HA, `SFA-CN`->NS (manual + PP E2E) | `SFA-EM` synthetic + `EM0-001` (`UnknownProductFamilyError`), dual map | **PASS** | `SFA-EM` inside PP `get_sub_assembly_items` UI dialog | Low |
| Consecutive `OP-007` exception & blocking | `test_02`, `test_06`, `test_16` | Live `NS1` + full PP->FGD `OP-007->OP-007` E2E | Non-Painting loops (`OP-003`, `OP-009`, `DUP-A/B`), dirty raw-paint row | **PASS** | `OP-007->OP-007` w/ `Job Card` transfer & intra-BOM `OP-007->OP-007` | Low |
| `0-op SFG`, mixed sources, `FGD` | `test_03`–`05`, `test_11`, `test_17`, `test_20` | `OP-005`/`007`/`008`/`009` SFGs (`skip=1`), `OP-006` mixed + MR/SE, `FGD` WIP/FG | Ambiguous SFG, `0-op SFG` with `skip=0` or `use_multi_level=1`, mixed/wip dirty edits | **PASS** | Manual `SFA-FG` BOM missing `Item Default` when unlinked in BOM Item | Low (0 live anomalies) |
| PP availability & `create_work_order` | `test_03`, `test_10`, `test_13`, `test_20` | Op-wh availability ignoring `WIP`/`Semi Finished`, shared multi-PO qty | None (`Subcontract`/`MR` path) | **PASS** | `Subcontract`/`MR` `manufacturing_type` in PP; `len(sub_boms) > 1` recursive switch-off | Low-Med (see Finding #2) |
| Manual WOs & multi-level BOM | `test_05`, `test_15`, `test_17`, `test_20` | `get_items_and_operations_from_bom`, `use_multi_level=0/1`, mixed HA+NS tree | Unmapped/group/wrong-co op, cycle, manual op WIP/FG/`skip=1` edits | **PASS** | Direct UI click in Chrome browser | Med (UAT needed) |
| Upstream qty, SEs, Job Cards, process loss | `test_08`, `test_12`, `test_18`, `test_20` | `Job Card` MTM, `9/10` partial + `1` loss, returns, SE cancel pool restore, multi-item SE | `skip=1` > produced, sibling pool excess, `Material Consumption`, `Stopped` WOs, upstream cancel | **PASS** | Explicit `"Closed"` WO status (vs `"Stopped"`), multi-thread DB lock contention test | Low |
| Legacy cutover, `NCIL`, kill switches | `test_09`, `test_14`, `test_19`, `test_20` | Legacy Draft save, amended WO/PP (`0`), manual WO on legacy PP (`0`), `NCIL` manual+PP (`0`), opted-in preservation | `NCIL` payload `=1` reset, kill switches OFF (`0`) | **PASS** | Clean empty-DB install without Nidhi fixtures | Medium (clean-site `hooks.py`) |

---

## 5. Verification Execution Results (`2026-12-02`)

1. **Python Compilation (`python3 -m py_compile`):** Exited `0` across all `.py` files in `manufacturing/`, `overrides/`, `patches/`, both child DocTypes, `tests/`, and `hooks.py`.
2. **JavaScript Syntax (`node --check`):** Exited `0` on `public/js/operation.js` and `public/js/work_order.js`.
3. **Full Test Suite (`bench --verbose --site nidhicookware.local run-tests --app esoft_custom_bom`):**
   - **Result:** `Ran 20 tests in 37.956s — OK` (`20/20` passed, `0` failures, `0` errors, `0` skipped).
   - **`test_02` Output:** `LIVE_BOM_AUDIT total=1632 pass=1407 review=211 blocked_consecutive=7 blocked_family=7`.
4. **In-Flight Draft Stock Entry Validation Check (Read-Only):** Running `validate_stock_entry_upstream_qty()` in memory against all `11` pre-existing WO-linked Draft Stock Entries confirmed legacy completed/cancelled drafts without over-draw pass (`02374`, `02395`, `02430`) and genuine over-draw / unproduced upstream drafts are accurately guarded (`02999`, `03010`, `03011`, `03025`, `03028`, `03029`, `03085`, `PO-JOB00103` — e.g., `MFG-WO-2026-00642` produced `9.0`, transferred `5.0`, leaving `4.0`).

---

## 6. Database, Warehouse & Configuration Audit (`nidhicookware.local`, Read-Only)

- **Warehouses (`tabWarehouse`, `NCI`: `21` total):**
  - Newly created (`2`): `W - Induction Disc Attachment - NCI`, `W - Glossing - NCI` (`company = Nidhi Cookware Industries LLP(26-27)`, `parent_warehouse = All Warehouses - NCI`, `is_group = 0`, `disabled = 0`).
  - Pre-existing `W - * - NCI` (`10`): `W - Pressing - NCI`, `W - Emery - NCI`, `W - Blasting - NCI`, `W - Charak HA - NCI`, `W - Charak NS - NCI`, `W - Buffing - NCI`, `W - Anodising - NCI`, `W - Painting - NCI`, `W - Grooving - NCI`, `W - Semi Finished goods - NCI` (all enabled leaves under `All Warehouses - NCI`).
  - **Bin stock in ALL `W - * - NCI` warehouses:** `0` Bin rows (`0` unexpected stock movements).
  - **`NCIL` Warehouses:** Only the `6` standard `NCIL` warehouses (`All`, `Finished Goods`, `Goods In Transit`, `Rejected Goods`, `Stores`, `Work In Progress - NCIL`); `0` `W -` warehouses added.
- **Operation Mappings & Family Table:** Verified all `9` 1:1 operations (`OP-000`–`003`, `005`–`009`), `OP-004-Charak` (`custom_operation_warehouse = NULL`, `Operation Family Warehouse`: `HA -> W - Charak HA - NCI`, `NS -> W - Charak NS - NCI`), and unmapped `OP-010-Packing` & `Rebuffing`.
- **Settings, Custom Fields, Permissions, Property Setters:**
  - `Manufacturing Settings`: `custom_enable_operation_warehouses = 1`, `custom_enable_manual_wo_op_warehouses = 1`, `Operation Warehouse Company = [{"company": "Nidhi Cookware Industries LLP(26-27)", "enabled": 1}]`.
  - All `8` Custom Fields (`Manufacturing Settings`, `Operation`, `Production Plan`, `Work Order`) present under module `Esoft Custom Bom`; `Item-custom_product_family` absent; `Operation Warehouse Mapping` DocType absent.
  - `Patch Log` shows `esoft_custom_bom.patches.setup_operation_warehouses`.
  - `Job Card-wip_warehouse-default` Property Setter intact (`"Work In Progress - NCI\n"`).
  - `User Permission`: `0` Warehouse restrictions; `2` Company permissions (`ecommnidhi1@gmail.com` -> `NCIL`, `nidhicookware3@gmail.com` -> `NCI`). Standard Manufacturing roles have normal read/write/create permissions on parent DocTypes; child tables have `istable = 1`.
- **Baseline & Draft Test Records Comparison:**
  - `tabStock Ledger Entry`: `21,497` rows, `SUM(actual_qty) = 5441508.07` (unchanged).
  - `tabBin`: `1,466` rows, `actual_qty = 5443807.75`, `planned_qty = 7371.0`, `reserved_qty_for_production = 1105.0`, `reserved_qty_for_production_plan = 4115.336` (unchanged).
  - `tabStock Entry`: `1,873`; `tabJob Card`: `37` (unchanged).
  - Pre-cutover `Work Order` (`<= MFG-WO-2026-00656`): `165` (`0` opted in); pre-cutover `Production Plan` (`<= MFG-PP-2026-00046`): `29` (`0` opted in); `NCIL` opted in: `0`.
  - **Persisted Draft Test Records (`docstatus = 0`, `custom_use_operation_warehouses = 1`):**
    - `MFG-PP-2026-00047` (`FGD-DAMT-0005`, `qty=1`, `skip_available_sub_assembly_item=1`, `8` sub-assembly rows mapped to `W - * - NCI`)
    - PP-linked Draft WOs (`9`): `MFG-WO-2026-00657` (`FGD`), `MFG-WO-2026-00658` (`-SFG`, `skip_transfer=1`, `wip=None`, `fg=W - Grooving - NCI`), `00659` (`-GR0`), `00660` (`-GL0`), `00661` (`-AN0`, mixed `W - Buffing - NCI` + `Stores - NCI`), `00662` (`-BU0`), `00663` (`-CH0`, `W - Charak HA - NCI`), `00664` (`-SP0`), `00665` (`-IC0`, `W - Induction Disc Attachment - NCI`)
    - Manual Draft WOs (`2`): `MFG-WO-2026-00666` (`use_multi_level_bom=0`), `MFG-WO-2026-00667` (`use_multi_level_bom=1`).

---

## 7. UI Verification Evidence (Strict Epistemic Accounting)

- **Browser Check Status:** `BROWSER_CONNECTION_FAILED` on both Dec 01 (`12:00:23Z`) and Dec 02 (`13:58:42Z`) because Chrome DevTools remote debugging is unavailable (`/home/varun/.config/google-chrome/DevToolsActivePort` missing).
- **Existing Image Artifacts:** Both uploaded PNGs in the session artifacts directory show Linux Downloads archive folders (`20261201_150303...`, `20261202_155641...`), **not** ERPNext Desk screens.
- **Asset Symlink Check:** `sites/assets/esoft_custom_bom -> apps/esoft_custom_bom/esoft_custom_bom/public` exists cleanly.
- **Verification Matrix:**
  - **Backend integration tests (`test_01`–`test_20`):** Verified `CustomProductionPlan`, `CustomWorkOrder`, `should_default_single_level_bom`, and all warehouse calculations.
  - **DB inspection (`nidhicookware.local`):** Verified saved values on `MFG-PP-2026-00047` and `MFG-WO-2026-00657`–`00667`.
  - **Static syntax check (`node --check`):** Verified JS syntax of `work_order.js` and `operation.js`.
  - **Interactive Browser UI (`NOT YET VERIFIED`):** Desk form rendering, `work_order.js` client trigger firing, `operation.js` link dropdown filtering, and visual inspection of `MFG-PP-2026-00047` / `MFG-WO-2026-00657`–`00667` in Chrome remain **unverified**.

---

## 8. Known Issues & Defects Found During Audit (Not Modified)

1. **Defect #1 — Clean-Site `install-app` Missing `after_install` & `required_apps` (`MEDIUM` for clean installs, `LOW` for existing Nidhi live site):**
   - *Where:* [hooks.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/hooks.py#L11), [hooks.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/hooks.py#L102-L104)
   - *Details:* Verified in [installer.py](file:///home/varun/frappe/frappe-bench-v16/apps/frappe/frappe/installer.py#L329-L333) that `bench install-app` marks patches completed without running them and invokes `after_install` (currently commented out), **not** `after_migrate`. Installing `esoft_custom_bom` on a clean Frappe/ERPNext v16 site without running `bench migrate` afterward omits creating `custom_use_operation_warehouses` Custom Fields, causing SQL `Unknown column` errors on Work Order / Production Plan operations until `bench migrate` runs. `required_apps = ["erpnext"]` is also commented out.
   - *Proposed minimal fix:* Set `required_apps = ["erpnext"]` and `after_install = "esoft_custom_bom.manufacturing.setup.ensure_custom_fields"` in `hooks.py`.
2. **Defect #2 — Recursive `ignore_feature_flags` Dropped on Multi-Child `0-op` BOM Availability (`LOW`):**
   - *Where:* [operation_warehouses.py](file:///home/varun/frappe/frappe-bench-v16/apps/esoft_custom_bom/esoft_custom_bom/manufacturing/operation_warehouses.py#L749)
   - *Details:* `sub_whs = {get_bom_stage_output_warehouse_for_availability(sb.bom_no, company) for sb in sub_boms}` drops `ignore_feature_flags=ignore_feature_flags` (and caller `ancestors`). If an opted-in Draft PP has a `0-op` sub-BOM with `> 1` sub-BOM children and `get_sub_assembly_items()` re-runs after global switch `custom_enable_operation_warehouses` turns `0`, recursion returns `None` and raises `AmbiguousZeroOpSubAssemblyError`. (`0` live BOMs currently trigger this branch.)
   - *Proposed minimal fix:* Forward `ignore_feature_flags=ignore_feature_flags` in that recursive call.
3. **Uncommitted Working Tree (`HIGH` Operational Check):** Changes exist only as uncommitted edits/untracked files on `main` (`3a08e60`). Commit cleanly prior to production deployment.
4. **Framework Version Skew Between Local Bench (`erpnext v16.19.1`) and Production Backup (`erpnext v16.32.3`):** Subclassed `CustomProductionPlan.get_sub_assembly_items` and `create_work_order` should be verified against `erpnext v16.32.3` on staging.
5. **Known Blocked Master-Data BOMs (`14` Active Submitted `NCI` BOMs):**
   - `ConsecutiveOperationWarehouseError` (`7`): `BOM-RMT-ALHA-0008-IC0-DK0-GR0-001`, `-SFG-001` (`OP-009` self-loop); `BOM-RMT-ALNS-0008-DT0-NS0-001`, `-CN0-001`, `-GR0-001`, `-HT2-001`, `-SFG-001` (`OP-003` self-loop).
   - `UnknownProductFamilyError` (`7`): `BOM-RMT-ALNS-0025-IC0-TO0-EM0-001` (`Item.item_group = SFA-EM` wrongly using `OP-004-Charak`) + `6` downstream (`-BL0-001`, `-CN0-001`, `-GR0-001`, `-NS6-001`, `-HT16-001`, `-SFG-001`).

---

## 9. Missing Tests Identified

1. `OP-007-Painting -> OP-007-Painting` executed with `transfer_material_against = "Job Card"`.
2. Consecutive `OP-007-Painting -> OP-007-Painting` inside a single multi-operation BOM (`BOM Operation` rows `1 & 2`).
3. Explicit `status = "Closed"` upstream/sibling Work Order test (currently only `"Stopped"` is directly exercised in `test_12`).
4. `Operation Warehouse Company.enabled = 0` row state and `Warehouse.disabled = 1` validation checks.
5. Multi-child `0-op` SFG (`len(sub_boms) > 1`) re-running `pp.get_sub_assembly_items()` after kill-switch disablement (Defect #2 regression test).
6. Clean-site unit tests independent of pre-loaded Nidhi company master data (current `test_01`/`test_02` require Nidhi DB).
7. Live Chrome Desk UI automation (`work_order.js`, `operation.js`, Form views).

---

## 10. Deployment Plan & Prerequisites (Do Not Execute Here)

### Can `esoft_custom_bom` Be Installed Safely on a Clean Frappe/ERPNext v16 Site?
- **Only with `bench migrate` immediately after `bench install-app esoft_custom_bom`** (unless Defect #1 adds `after_install` & `required_apps`). Once migrated, schema & Custom Fields are company-agnostic (kill-switch defaults to `0`). Site-specific `ensure_nci_*` functions in `setup.py` intentionally do **not** run automatically on migrate/install and would fail on non-Nidhi sites unless Nidhi Company/Operations/Parent Warehouse exist.

### Live Production Cutover Sequence (When Approved)
1. **Prerequisites & Hygiene:**
   - Decide whether to apply minimal fixes for Defect #1 (`after_install` / `required_apps`) and Defect #2 (`L749` `ignore_feature_flags`) first.
   - Commit and push all verified `esoft_custom_bom` changes cleanly on `main`.
   - Take a full database + files backup (`bench --site <prod> backup --with-files`).
2. **App Install / Update & Dependencies:**
   - Ensure `frappe` & `erpnext` v16 are installed (`esoft_custom_bom` uses standard stdlib/Frappe/ERPNext Python imports; zero extra PyPI/npm packages required).
   - Pull code into `apps/esoft_custom_bom`.
3. **Assets, Migration & Patch Execution:**
   - Build static assets so JS loads cleanly: `bench build --app esoft_custom_bom`.
   - Migrate database (executes `patches.txt` `setup_operation_warehouses` + `after_migrate` `ensure_custom_fields`; feature stays OFF because `custom_enable_operation_warehouses` defaults to `0`):
     `bench --site <prod> migrate`
   - Clear cache & restart bench workers (`bench --site <prod> clear-cache`, restart supervisor/gunicorn).
4. **Master Data & Permissions Setup (Must Be Created/Verified on Live — NOT Included Automatically in Code Migrate):**
   - Verify permissions: `Manufacturing User` / `Manufacturing Manager` can read/write/create `Operation`, `Production Plan`, `Work Order`; `Manufacturing Manager` can write `Manufacturing Settings`; `Item Manager` can create `Warehouse`.
   - Ensure the `10` pre-existing `W - * - NCI` warehouses exist on live (or reconcile list), then create `W - Induction Disc Attachment - NCI` & `W - Glossing - NCI`:
     `bench --site <prod> execute esoft_custom_bom.manufacturing.setup.ensure_nci_warehouses`
   - Populate `Operation.custom_operation_warehouse` and `OP-004-Charak` `Product-Family Warehouses`:
     `bench --site <prod> execute esoft_custom_bom.manufacturing.setup.ensure_nci_operation_mappings`
   - Acknowledge or fix the `14` blocked BOMs in Engineering (`BOM-RMT-ALNS-0025-IC0-TO0-EM0-001`, `ALHA-0008-IC0-DK0-GL0`, `ALNS-0008-DT0-NS0`).
5. **Feature-Flag Activation Sequence:**
   - Explicitly enable for `NCI` only:
     `bench --site <prod> execute esoft_custom_bom.manufacturing.setup.ensure_nci_activation_config`
   - Verify `Manufacturing Settings` shows `Enabled = 1`, `Apply to New Manual Work Orders = 1`, `Enabled Companies = Nidhi Cookware Industries LLP(26-27)` only (`NCIL` absent).
6. **Post-Deployment Smoke Tests (Non-Destructive First):**
   - Confirm historical open/submitted WOs & PPs retain `custom_use_operation_warehouses = 0`.
   - Create a single small Draft `Production Plan` (`FGD-DAMT-0005`, `qty = 1`) -> verify `8` sub-assemblies resolve to `W - * - NCI` -> generate Draft WOs -> inspect `W - Charak HA - NCI`, `OP-006` mixed source, `0-op SFG` `skip_transfer=1`, and Final `FGD`; verify `NCIL` Draft WO stays legacy (`0`); verify `work_order.js` single-level default in browser Desk. (Delete Draft smoke test if unwanted, or run full E2E controlled test batch.)
7. **Data & Stock Safety Precautions:**
   - Do **not** migrate existing `Work In Progress - NCI` (`25,304` units across `31` Bins) or `Stores - NCI` `RMT-ALHA-0011-IC0` balances mid-flight; allow pre-cutover WOs (`custom_use_operation_warehouses = 0`) to finish naturally.
   - Maintain DB lock monitoring on concurrent Stock Entry submissions during early live shifts.

---

## 11. Rollback Plan

1. **Immediate Zero-Downtime Functional Rollback:**
   - In **Manufacturing Settings**, uncheck `Enable Operation-Wise Warehouses` (`custom_enable_operation_warehouses = 0`) or uncheck `Apply to New Manual Work Orders` (`custom_enable_manual_wo_op_warehouses = 0`). All newly created Work Orders and Production Plans revert immediately to legacy `Work In Progress - NCI` routing; historical WOs remain unaffected and already opted-in drafts remain internally consistent.
2. **Full Code & Configuration Rollback:**
   - Cancel/delete any post-cutover Draft test/unsubmitted WOs/PPs (`MFG-WO-2026-00657`–`00667`, `MFG-PP-2026-00047` on local dev).
   - Check out pre-customization `esoft_custom_bom` commit (`3a08e60`), run `bench build --app esoft_custom_bom`, `bench --site <site> migrate`, `bench --site <site> clear-cache`, and restart workers.
   - New empty warehouses (`W - Induction Disc Attachment - NCI`, `W - Glossing - NCI`) can be left benignly or deleted only if they have `0` Stock Ledger Entries / Bins / transaction links.

---

## 12. Final Deployment Recommendation

- **Verdict:** **READY WITH CONDITIONS**
- **Conditions Required Before Production Go-Live:**
  1. Commit all verified `esoft_custom_bom` changes cleanly to git (and resolve/schedule Defect #1 `after_install`/`required_apps` and Defect #2 `L749` `ignore_feature_flags`).
  2. Perform manual Chrome Desk UI UAT on `nidhicookware.local` (`http://localhost:8001`) verifying `MFG-PP-2026-00047`, `MFG-WO-2026-00657`–`00667`, `work_order.js`, and `operation.js`.
  3. Smoke-test on an `erpnext v16.32.3` staging replica (matching production backup version) before executing the live deployment sequence above.
  4. Engineering reviews or acknowledges the `14` blocked live BOMs prior to cutover.
