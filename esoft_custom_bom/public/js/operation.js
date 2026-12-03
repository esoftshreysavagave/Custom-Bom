// Copyright (c) 2026, Esoft and contributors
// For license information, please see license.txt

frappe.ui.form.on("Operation", {
	setup(frm) {
		const leafFilter = () => ({
			filters: {
				is_group: 0,
				disabled: 0,
			},
		});
		frm.set_query("custom_operation_warehouse", leafFilter);
		frm.set_query("warehouse", "custom_family_warehouses", leafFilter);
	},
});
