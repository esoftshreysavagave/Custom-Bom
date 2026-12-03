// Copyright (c) 2026, Esoft and contributors
// For license information, please see license.txt

frappe.ui.form.on("Work Order", {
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
