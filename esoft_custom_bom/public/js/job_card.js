// Copyright (c) 2026, Esoft and contributors
// For license information, please see license.txt

function esoft_compute_total_completed_qty(frm) {
	let total = 0;
	(frm.doc.time_logs || []).forEach((d) => {
		if (d.completed_qty) {
			total += flt(d.completed_qty);
		}
	});
	frm.doc.total_completed_qty = flt(total, precision("total_completed_qty", frm.doc));
	refresh_field("total_completed_qty");
}

function esoft_bind_job_card_events(frm) {
	if (!frm || !frm.events) {
		return;
	}
	frm.events.set_total_completed_qty = esoft_compute_total_completed_qty;

	// ERPNext v16.32.3+ hides Start Job / Complete Job inside make_dashboard when any row has
	// transferred_qty < required_qty. Unlock dashboard actions when partial transfer or WIP coverage exists.
	if (
		frm.events.setup_job_action_buttons &&
		frm.events.make_dashboard &&
		!frm.events.make_dashboard._esoft_wrapped
	) {
		const orig_make_dashboard = frm.events.make_dashboard;
		const wrapped_make_dashboard = function (target_frm, has_items) {
			const doc = target_frm?.doc || {};
			const partial_or_wip_ready =
				doc.docstatus === 0 &&
				!doc.finished_good &&
				(flt(doc.transferred_qty) > 0 || Boolean(doc.__onload && doc.__onload.esoft_wip_covered));
			return orig_make_dashboard.call(this, target_frm, partial_or_wip_ready ? false : has_items);
		};
		wrapped_make_dashboard._esoft_wrapped = true;
		frm.events.make_dashboard = wrapped_make_dashboard;
	}
}

frappe.ui.form.off("Job Card", "set_total_completed_qty");
frappe.ui.form.off("Job Card", "complete_job_card");
frappe.ui.form.off("Job Card", "make_stock_entry");
frappe.ui.form.off("Job Card", "pending_qty");

frappe.ui.form.on("Job Card", {
	setup(frm) {
		esoft_bind_job_card_events(frm);
	},

	refresh(frm) {
		esoft_bind_job_card_events(frm);

		if (frm.doc.docstatus === 1 && !frm.doc.track_semi_finished_goods) {
			const settled_qty = flt(frm.doc.total_completed_qty) + flt(frm.doc.process_loss_qty);
			if (flt(frm.doc.for_quantity) <= settled_qty) {
				frm.remove_custom_button(__("Material Transfer"), __("Create"));
				frm.remove_custom_button(__("Material Request"), __("Create"));
			}
		}
	},

	pending_qty(frm) {
		// On ERPNext v16.32.3+, validate bounds without auto-converting remainder into process_loss_qty.
		if (flt(frm.doc.pending_qty) < 0) {
			frm.doc.pending_qty = 0.0;
			refresh_field("pending_qty");
			frappe.throw(__("Pending Quantity cannot be less than 0"));
		}
		const max_pending = Math.max(
			0,
			flt(frm.doc.for_quantity) - flt(frm.doc.total_completed_qty) - flt(frm.doc.process_loss_qty)
		);
		if (flt(frm.doc.pending_qty) > max_pending) {
			frm.doc.pending_qty = max_pending;
			refresh_field("pending_qty");
			frappe.throw(__("Pending Quantity cannot exceed {0}", [max_pending]));
		}
	},

	set_total_completed_qty(frm) {
		// Override ERPNext handler so pending unfinished quantity is NOT auto-written as process_loss_qty.
		esoft_compute_total_completed_qty(frm);
	},

	complete_job_card(frm) {
		const has_pending_sub_ops = Boolean(
			frm.doc.sub_operations && frm.doc.sub_operations.some((d) => d.status === "Pending")
		);
		const time_logs = frm.doc.time_logs || [];
		let open_target_rows = [];
		if (!frm.doc.sub_operations?.length) {
			const emp_names = (frm.doc.employee || []).map((e) => e.employee).filter(Boolean);
			const open_rows = !emp_names.length
				? time_logs.filter((d) => !d.to_time && d.from_time)
				: time_logs.filter((d) => !d.to_time && d.employee === emp_names[emp_names.length - 1]);
			if (open_rows.length) {
				open_target_rows = [open_rows[open_rows.length - 1]];
			}
		}

		// Open target row(s) are updated (overwritten) by server add_time_logs(), not added onto.
		const open_row_set = new Set(open_target_rows);
		const open_row_qty = open_target_rows.reduce((acc, d) => Math.max(acc, flt(d.completed_qty)), 0);
		const closed_completed = time_logs.reduce((acc, d) => {
			if (open_row_set.has(d)) {
				return acc;
			}
			return acc + flt(d.completed_qty);
		}, 0);
		const prec = precision("total_completed_qty", frm.doc);
		const already_completed = frm.doc.sub_operations?.length
			? flt(frm.doc.total_completed_qty, prec)
			: flt(closed_completed, prec);

		const current_loss = flt(frm.doc.process_loss_qty);
		const remaining_pending = Math.max(
			0,
			flt(flt(frm.doc.for_quantity) - already_completed - current_loss, prec)
		);
		const transferred_qty = flt(frm.doc.transferred_qty);
		let default_batch_qty = remaining_pending;
		if (open_row_qty > 0) {
			default_batch_qty = Math.min(remaining_pending, open_row_qty);
		} else if (
			!frm.doc.skip_material_transfer &&
			transferred_qty > already_completed + current_loss &&
			transferred_qty < flt(frm.doc.for_quantity)
		) {
			default_batch_qty = Math.min(
				remaining_pending,
				flt(transferred_qty - already_completed - current_loss, prec)
			);
		}

		const has_stock_entry = Boolean(frm.doc.__onload && frm.doc.__onload.has_stock_entry);

		let fields = [
			{
				fieldtype: "Float",
				label: __("Qty to Manufacture"),
				fieldname: "for_quantity",
				reqd: 1,
				read_only: has_stock_entry ? 1 : 0,
				default: frm.doc.for_quantity,
			},
		];

		if (already_completed > 0) {
			fields.push({
				fieldtype: "Float",
				label: __("Already Completed (Earlier Logs)"),
				fieldname: "already_completed_qty",
				read_only: 1,
				default: already_completed,
			});
		}

		fields.push(
			{
				fieldtype: "Float",
				label: already_completed > 0 ? __("Completed Quantity (This Batch)") : __("Completed Quantity"),
				fieldname: "completed_qty",
				reqd: 1,
				default: default_batch_qty,
				description:
					already_completed > 0
						? __("Enter only additional qty for this batch ({0} already recorded; {1} pending).", [
								already_completed,
								remaining_pending,
						  ])
						: __("Unfinished remainder stays pending for future batches."),
			},
			{
				fieldtype: "Float",
				label: __("Process Loss Quantity"),
				fieldname: "process_loss_qty",
				default: current_loss,
				description: __("Enter only genuine scrap/loss for this batch."),
			},
			{
				fieldtype: "Check",
				label: __("Submit Job Card Now (Move Batch to Next Process)"),
				fieldname: "auto_submit",
				default: has_pending_sub_ops ? 0 : 1,
				description: __(
					"Submits this completed batch so Work Order / next operation can proceed, leaving uncompleted balance pending on the Work Order."
				),
			},
			{
				fieldtype: "Section Break",
			}
		);

		if (frm.doc.sub_operations?.length) {
			fields.push({
				fieldtype: "Link",
				label: __("Sub Operation"),
				fieldname: "sub_operation",
				options: "Operation",
				get_query() {
					let non_completed_operations = frm.doc.sub_operations.filter(
						(d) => d.status === "Pending"
					);
					return {
						filters: {
							name: ["in", non_completed_operations.map((d) => d.sub_operation)],
						},
					};
				},
				reqd: 1,
			});
		}

		let completed_rows = (frm.doc.time_logs || []).filter((d) => d.to_time);
		let last_completed_row = completed_rows.length ? completed_rows[completed_rows.length - 1] : null;
		let last_row =
			frm.doc.sub_operations?.length && frm.doc.time_logs?.length
				? frm.doc.time_logs[frm.doc.time_logs.length - 1] || {}
				: {};

		if (!last_completed_row || !last_completed_row.to_time || !last_row.to_time) {
			fields.push({
				fieldtype: "Datetime",
				label: __("End Time"),
				fieldname: "end_time",
				default: frappe.datetime.now_datetime(),
			});
		}

		frm.job_completion_dialog = frappe.prompt(
			fields,
			(data) => {
				const batch_completed = flt(data.completed_qty);
				const batch_loss = flt(data.process_loss_qty || 0);
				if (batch_completed < 0 || batch_loss < 0) {
					frappe.throw(__("Completed Quantity and Process Loss Quantity cannot be negative."));
				}
				if (batch_completed + batch_loss <= 0) {
					frappe.throw(__("Enter Completed Quantity or Process Loss Quantity greater than 0."));
				}

				const target_qty = flt(data.for_quantity);
				if (flt(already_completed + batch_completed + batch_loss, prec) > flt(target_qty, prec)) {
					frappe.throw(
						already_completed > 0
							? __(
									"Earlier Logs ({0}) + This Batch ({1}) + Process Loss ({2}) = {3} cannot exceed Qty to Manufacture ({4}).",
									[
										already_completed,
										batch_completed,
										batch_loss,
										flt(already_completed + batch_completed + batch_loss, prec),
										target_qty,
									]
							  )
							: __(
									"Completed ({0}) + Process Loss ({1}) cannot exceed Qty to Manufacture ({2}).",
									[batch_completed, batch_loss, target_qty]
							  )
					);
				}

				frm.call({
					method: "complete_job_card",
					doc: frm.doc,
					args: {
						qty: batch_completed,
						process_loss_qty: batch_loss,
						for_quantity: target_qty,
						end_time: data.end_time,
						sub_operation: data.sub_operation,
						auto_submit: data.auto_submit ? 1 : 0,
					},
					callback() {
						frm.reload_doc();
					},
				});
			},
			__("Complete Partial / Full Job"),
			__("Update")
		);
	},

	make_stock_entry(frm) {
		if (frm.doc.is_corrective_job_card || frm.doc.track_semi_finished_goods) {
			frappe.model.open_mapped_doc({
				method: "erpnext.manufacturing.doctype.job_card.job_card.make_stock_entry",
				frm: frm,
				run_link_triggers: true,
			});
			return;
		}

		frappe
			.xcall("esoft_custom_bom.overrides.job_card.get_partial_transfer_context", {
				job_card: frm.doc.name,
			})
			.then((ctx) => {
				if (!ctx) return;

				if (ctx.all_transferred_in_wip) {
					frappe.msgprint({
						title: __("Already in WIP"),
						indicator: "green",
						message: __(
							"All required materials for Job Card {0} are already available in WIP Warehouse {1}. You can proceed to Complete Job without a duplicate Material Transfer.",
							[frm.doc.name, frm.doc.wip_warehouse || ""]
						),
					});
					return;
				}

				const default_qty = flt(ctx.max_transferable_qty);
				if (default_qty <= 0 && !ctx.allow_excess) {
					frappe.msgprint(__("No pending quantity left to transfer on this Job Card."));
					return;
				}

				const wip_notes = (ctx.items || [])
					.filter((r) => flt(r.qty_to_transfer) <= 0 && flt(r.wo_transferred_qty) > 0)
					.map((r) => r.item_code);
				let desc = __("Pending on Job Card: {0}", [default_qty]);
				if (wip_notes.length) {
					desc += " | " + __("Already covered in WIP: {0}", [wip_notes.join(", ")]);
				}

				frappe.prompt(
					[
						{
							fieldtype: "Float",
							label: __("Batch Quantity to Transfer"),
							fieldname: "qty",
							reqd: 1,
							default: default_qty,
							description: desc,
						},
					],
					(data) => {
						const qty = flt(data.qty);
						if (qty <= 0) {
							frappe.throw(__("Batch Quantity must be greater than 0."));
						}
						if (!ctx.allow_excess && qty > default_qty) {
							frappe.throw(
								__("Quantity ({0}) cannot exceed pending transferable quantity ({1}).", [
									qty,
									default_qty,
								])
							);
						}

						frappe
							.xcall("esoft_custom_bom.overrides.job_card.make_stock_entry_for_partial_qty", {
								source_name: frm.doc.name,
								qty: qty,
							})
							.then((stock_entry) => {
								frappe.model.sync(stock_entry);
								frappe.set_route("Form", stock_entry.doctype, stock_entry.name);
							});
					},
					__("Select Batch Quantity for Material Transfer"),
					__("Create")
				);
			});
	},
});
