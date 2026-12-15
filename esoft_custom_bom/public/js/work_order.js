// Copyright (c) 2026, Esoft and contributors
// For license information, please see license.txt

frappe.ui.form.on("Work Order", {
	refresh(frm) {
		if (frm.is_new() || !frm.doc.name) return;

		frm.remove_custom_button(__("Finish"));
		if (
			frm.doc.docstatus === 1 &&
			!["Stopped", "Completed", "Closed"].includes(frm.doc.status) &&
			flt(frm.doc.produced_qty) < flt(frm.doc.qty)
		) {
			frm.add_custom_button(
				__("Record Production"),
				() => open_record_production_dialog(frm),
				null,
				"primary"
			);
		}

		frappe
			.xcall("esoft_custom_bom.overrides.work_order.get_work_order_production_summary", {
				work_order: frm.doc.name,
			})
			.then((s) => {
				if (!s || !frm.dashboard || !frm.dashboard.$wrapper) return;
				frm.dashboard.$wrapper.find(".esoft-wo-prod-summary").remove();
				frm.dashboard.add_section(
					`<div class="esoft-wo-prod-summary p-2" style="font-size: 12px;">
						<div class="row">
							<div class="col-sm-3"><strong>${__("Planned Qty")}:</strong> ${s.planned_qty}</div>
							<div class="col-sm-3"><strong>${__("Completed Good")}:</strong> ${s.completed_good_qty}</div>
							<div class="col-sm-3"><strong>${__("Total Process Loss")}:</strong> ${s.process_loss_qty}</div>
							<div class="col-sm-3"><strong>${__("Pending Qty")}:</strong> ${s.pending_qty}</div>
						</div>
						<div class="row mt-1">
							<div class="col-sm-4"><strong>${__("Manufactured Qty")}:</strong> ${s.manufactured_qty}</div>
							<div class="col-sm-4"><strong>${__("Eligible for Manufacture")}:</strong> ${s.eligible_for_manufacture}</div>
							<div class="col-sm-4"><strong>${__("Available Downstream")}:</strong> ${s.available_downstream_qty}</div>
						</div>
					</div>`,
					__("Production Quantity Summary")
				);
			});
	},

	bom_no(frm) {
		if (!frm.is_new() || frm.doc.amended_from || !frm.doc.bom_no || !frm.doc.company) {
			return;
		}
		if (cint(frm.doc.use_multi_level_bom) !== 1) {
			return;
		}

		const picked_bom = frm.doc.bom_no;
		frappe.call({
			method: "esoft_custom_bom.overrides.work_order.should_default_single_level_bom",
			args: {
				bom_no: picked_bom,
				company: frm.doc.company,
				production_plan: frm.doc.production_plan || null,
				amended_from: frm.doc.amended_from || null,
			},
			callback(r) {
				if (
					r.message &&
					frm.doc.bom_no === picked_bom &&
					cint(frm.doc.use_multi_level_bom) === 1 &&
					frm.is_new()
				) {
					frm.set_value("use_multi_level_bom", 0);
				}
			},
		});
	},
});

function open_record_production_dialog(frm) {
	frappe
		.xcall("esoft_custom_bom.overrides.work_order.get_work_order_production_summary", {
			work_order: frm.doc.name,
		})
		.then((s) => {
			if (!s) return;
			const eligible = flt(s.eligible_for_manufacture);
			const unbooked_loss = flt(s.unbooked_process_loss);
			const is_loss_only = eligible <= 0 && unbooked_loss > 0;
			const max_qty = is_loss_only ? unbooked_loss : eligible;

			const render_summary = (current_qty) => {
				const se_total_qty = is_loss_only
					? flt(current_qty)
					: flt(current_qty) + unbooked_loss;
				return `
				<div class="esoft-wo-record-summary p-2 mb-2 border rounded" style="font-size: 12px; background: var(--bg-light-gray, #f8f9fa);">
					<div class="row">
						<div class="col-sm-6"><strong>${__("Planned Qty")}:</strong> ${flt(s.planned_qty)}</div>
						<div class="col-sm-6"><strong>${__("Completed Good Qty")}:</strong> ${flt(s.completed_good_qty)}</div>
					</div>
					<div class="row mt-1">
						<div class="col-sm-6"><strong>${__("Total Process Loss")}:</strong> ${flt(s.process_loss_qty)}</div>
						<div class="col-sm-6"><strong>${__("Remaining / Pending Qty")}:</strong> ${flt(s.pending_qty)}</div>
					</div>
					<div class="row mt-1">
						<div class="col-sm-6"><strong>${__("Already Manufactured")}:</strong> ${flt(s.manufactured_qty)}</div>
						<div class="col-sm-6"><strong>${__("Eligible for Manufacture")}:</strong> ${eligible}</div>
					</div>
					${
						unbooked_loss > 0
							? `<div class="row mt-1">
								<div class="col-sm-12"><strong>${__("Unbooked Process Loss")}:</strong> ${unbooked_loss}</div>
							</div>`
							: ""
					}
					<div class="row mt-2 pt-1 border-top">
						<div class="col-sm-12"><strong>${__("Qty Being Recorded Now")}:</strong> <span class="text-primary">${flt(current_qty)}</span>${
							!is_loss_only && unbooked_loss > 0
								? ` <span class="text-muted">(${__("Stock Entry Total incl. Process Loss")}: ${se_total_qty})</span>`
								: ""
						}</div>
					</div>
				</div>
			`;
			};

			const d = new frappe.ui.Dialog({
				title: __("Record Production"),
				fields: [
					{
						fieldtype: "HTML",
						fieldname: "summary_html",
						options: render_summary(max_qty),
					},
					{
						fieldtype: "Float",
						fieldname: "qty",
						label: is_loss_only
							? __("Process Loss Qty to Consume")
							: __("Quantity to Manufacture"),
						default: max_qty,
						reqd: 1,
						onchange() {
							d.fields_dict.summary_html.$wrapper.html(
								render_summary(flt(d.get_value("qty")))
							);
						},
					},
				],
				primary_action_label: is_loss_only
					? __("Create Material Consumption Entry")
					: __("Create Manufacture Stock Entry"),
				primary_action(values) {
					const qty = flt(values.qty);
					if (qty <= 0) {
						frappe.msgprint(__("Quantity must be greater than zero."));
						return;
					}
					if ((frm.doc.operations || []).length && qty > max_qty) {
						frappe.msgprint(
							is_loss_only
								? __("Quantity ({0}) cannot exceed Unbooked Process Loss ({1}).", [
										qty,
										max_qty,
									])
								: __("Quantity ({0}) cannot exceed Eligible for Manufacture ({1}).", [
										qty,
										eligible,
									])
						);
						return;
					}
					const purpose = is_loss_only ? "Material Consumption for Manufacture" : "Manufacture";
					const se_qty = is_loss_only ? qty : qty + unbooked_loss;
					d.hide();
					frappe.call({
						method: "erpnext.manufacturing.doctype.work_order.work_order.make_stock_entry",
						args: {
							work_order_id: frm.doc.name,
							purpose: purpose,
							qty: se_qty,
						},
						callback(r) {
							if (r.message) {
								const doc = frappe.model.sync(r.message);
								frappe.set_route("Form", doc[0].doctype, doc[0].name);
							}
						},
					});
				},
			});
			d.show();
		});
}

if (erpnext && erpnext.work_order && !erpnext.work_order._esoft_mr_wrapped) {
	erpnext.work_order._esoft_mr_wrapped = true;
	const _orig_make_mr = erpnext.work_order.make_material_request;
	erpnext.work_order.make_material_request = function (frm, purpose = "Material Transfer for Manufacture") {
		const native_max = this.get_max_requestable_qty(frm);
		if (native_max <= 0) {
			frappe.msgprint(__("All required items have already been transferred, requested or picked."));
			return;
		}
		frappe
			.xcall("esoft_custom_bom.overrides.work_order.get_downstream_requestable_qty", {
				work_order: frm.doc.name,
			})
			.then((info) => {
				let capped_max = native_max;
				if (info && info.has_upstream) {
					capped_max = Math.min(native_max, flt(info.eligible_wo_qty));
				}
				if (capped_max <= 0) {
					frappe.msgprint(__("No eligible upstream completed good quantity is available to request."));
					return;
				}
				this.show_prompt_for_qty_input(frm, purpose, {
					qty: capped_max,
					target: __("Material Request"),
				}).then((data) => {
					if (flt(data.qty) > capped_max) {
						frappe.msgprint(
							__("Cannot request {0} units. Maximum eligible quantity is {1}.", [
								flt(data.qty),
								capped_max,
							])
						);
						return;
					}
					frappe.model.open_mapped_doc({
						method: "erpnext.manufacturing.doctype.work_order.work_order.make_material_request",
						frm,
						args: { for_qty: data.qty },
					});
				});
			});
	};
}

if (erpnext && erpnext.work_order && !erpnext.work_order._esoft_se_wrapped) {
	erpnext.work_order._esoft_se_wrapped = true;
	const _orig_make_se = erpnext.work_order.make_se;
	erpnext.work_order.make_se = function (frm, purpose) {
		if (purpose !== "Material Transfer for Manufacture") {
			return _orig_make_se.call(this, frm, purpose);
		}
		frappe
			.xcall("esoft_custom_bom.overrides.work_order.get_downstream_requestable_qty", {
				work_order: frm.doc.name,
			})
			.then((info) => {
				if (!info || !info.has_upstream) {
					return _orig_make_se.call(this, frm, purpose);
				}
				const native_max = Math.max(
					0,
					flt(frm.doc.qty) - flt(frm.doc.material_transferred_for_manufacturing)
				);
				const capped_max = Math.min(native_max, flt(info.eligible_wo_qty));
				if (capped_max <= 0) {
					frappe.msgprint(
						__("No eligible upstream completed good quantity is available to transfer.")
					);
					return;
				}
				this.show_prompt_for_qty_input(frm, purpose, {
					qty: capped_max,
					target: __("Stock Entry"),
				}).then((data) => {
					if (flt(data.qty) > capped_max) {
						frappe.msgprint(
							__("Cannot transfer {0} units. Maximum eligible quantity is {1}.", [
								flt(data.qty),
								capped_max,
							])
						);
						return;
					}
					frappe.xcall("erpnext.manufacturing.doctype.work_order.work_order.make_stock_entry", {
						work_order_id: frm.doc.name,
						purpose: purpose,
						qty: data.qty,
					}).then((r) => {
						if (r) {
							const doc = frappe.model.sync(r);
							frappe.set_route("Form", doc[0].doctype, doc[0].name);
						}
					});
				});
			});
	};
}
