// Copyright (c) 2026, Esoft and contributors
// For license information, please see license.txt

function is_job_card_mtm_draft(frm) {
	return Boolean(
		frm.doc.docstatus === 0 &&
			frm.doc.purpose === "Material Transfer for Manufacture" &&
			frm.doc.job_card &&
			frm.doc.work_order &&
			!cint(frm.doc.is_return)
	);
}

frappe.ui.form.on("Stock Entry", {
	fg_completed_qty(frm) {
		if (!is_job_card_mtm_draft(frm) || frm._syncing_jc_batch_qty) {
			return;
		}
		const fg_qty = flt(frm.doc.fg_completed_qty);
		if (fg_qty <= 0) {
			return;
		}

		frappe
			.xcall("esoft_custom_bom.overrides.job_card.get_job_card_transfer_items", {
				job_card: frm.doc.job_card,
				qty: fg_qty,
			})
			.then((planned) => {
				if (!Array.isArray(planned)) return;
				const by_jc_item = {};
				planned.forEach((p) => {
					by_jc_item[p.job_card_item] = flt(p.qty_to_transfer);
				});

				frm._syncing_jc_row_qty = true;
				const updates = [];
				(frm.doc.items || []).forEach((row) => {
					if (
						row.job_card_item &&
						Object.prototype.hasOwnProperty.call(by_jc_item, row.job_card_item)
					) {
						const cf = flt(row.conversion_factor) || 1;
						const next_qty = flt(by_jc_item[row.job_card_item] / cf, precision("qty", row));
						if (flt(row.qty) !== next_qty) {
							updates.push(frappe.model.set_value(row.doctype, row.name, "qty", next_qty));
						}
					}
				});
				Promise.all(updates).finally(() => {
					frm._syncing_jc_row_qty = false;
					refresh_field("items");
				});
			});
	},
});

frappe.ui.form.on("Stock Entry Detail", {
	qty(frm, cdt, cdn) {
		if (!is_job_card_mtm_draft(frm) || frm._syncing_jc_row_qty) {
			return;
		}
		const row = locals[cdt][cdn];
		if (!row || !row.job_card_item || !row.s_warehouse) {
			return;
		}

		frappe
			.xcall("esoft_custom_bom.overrides.job_card.get_partial_transfer_context", {
				job_card: frm.doc.job_card,
			})
			.then((ctx) => {
				if (!ctx || !Array.isArray(ctx.items) || !ctx.items.length) return;

				const row_qty_by_jc_item = {};
				(frm.doc.items || []).forEach((r) => {
					if (r.job_card_item && r.s_warehouse) {
						const stock_qty = flt(r.qty) * (flt(r.conversion_factor) || 1);
						row_qty_by_jc_item[r.job_card_item] =
							(row_qty_by_jc_item[r.job_card_item] || 0) + stock_qty;
					}
				});

				let min_supported_fg = null;
				ctx.items.forEach((p) => {
					const ratio = flt(p.item_ratio);
					if (ratio <= 0) return;
					const se_qty = flt(row_qty_by_jc_item[p.job_card_item] || 0);
					const total_wip = flt(p.wo_transferred_qty) + se_qty;
					const supported_batch =
						total_wip / ratio - flt(ctx.already_executed_op) - flt(ctx.open_draft_transferred);
					if (min_supported_fg === null || supported_batch < min_supported_fg) {
						min_supported_fg = supported_batch;
					}
				});

				if (min_supported_fg === null) return;
				let next_fg = Math.max(0, min_supported_fg);
				if (!ctx.allow_excess && flt(ctx.max_transferable_qty) > 0) {
					next_fg = Math.min(next_fg, flt(ctx.max_transferable_qty));
				}
				next_fg = flt(next_fg, precision("fg_completed_qty", frm.doc));
				if (next_fg > 0 && next_fg !== flt(frm.doc.fg_completed_qty)) {
					frm._syncing_jc_batch_qty = true;
					frm.set_value("fg_completed_qty", next_fg).finally(() => {
						frm._syncing_jc_batch_qty = false;
					});
				}
			});
	},
});
