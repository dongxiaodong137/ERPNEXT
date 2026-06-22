// Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
// License: GNU General Public License v3. See license.txt

frappe.query_reports["Accounts Payable"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			reqd: 1,
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "report_date",
			label: __("Posting Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
		{
			fieldname: "finance_book",
			label: __("Finance Book"),
			fieldtype: "Link",
			options: "Finance Book",
		},
		{
			fieldname: "cost_center",
			label: __("Cost Center"),
			fieldtype: "MultiSelectList",
			get_data: function (txt) {
				return frappe.db.get_link_options("Cost Center", txt, {
					company: frappe.query_report.get_filter_value("company"),
				});
			},
			options: "Cost Center",
		},
		{
			fieldname: "project",
			label: __("Project"),
			fieldtype: "MultiSelectList",
			options: "Project",
			get_data: function (txt) {
				return frappe.db.get_link_options("Project", txt, {
					company: frappe.query_report.get_filter_value("company"),
				});
			},
		},
		{
			fieldname: "party_account",
			label: __("Payable Account"),
			fieldtype: "Link",
			options: "Account",
			get_query: () => {
				var company = frappe.query_report.get_filter_value("company");
				return {
					filters: {
						company: company,
						account_type: "Payable",
						is_group: 0,
					},
				};
			},
		},
		{
			fieldname: "ageing_based_on",
			label: __("Ageing Based On"),
			fieldtype: "Select",
			options: "Posting Date\nDue Date\nSupplier Invoice Date",
			default: "Due Date",
		},
		{
			fieldname: "calculate_ageing_with",
			label: __("Calculate Ageing With"),
			fieldtype: "Select",
			options: "Report Date\nToday Date",
			default: "Report Date",
		},
		{
			fieldname: "range",
			label: __("Ageing Range"),
			fieldtype: "Data",
			default: "30, 60, 90, 120",
		},
		{
			fieldname: "payment_terms_template",
			label: __("Payment Terms Template"),
			fieldtype: "Link",
			options: "Payment Terms Template",
		},
		{
			fieldname: "party_type",
			label: __("Party Type"),
			fieldtype: "Autocomplete",
			options: get_party_type_options(),
			on_change: function () {
				frappe.query_report.set_filter_value("party", "");
				frappe.query_report.toggle_filter_display(
					"supplier_group",
					frappe.query_report.get_filter_value("party_type") !== "Supplier"
				);
			},
		},
		{
			fieldname: "party",
			label: __("Party"),
			fieldtype: "MultiSelectList",
			options: "party_type",
			get_data: function (txt) {
				if (!frappe.query_report.filters) return;

				let party_type = frappe.query_report.get_filter_value("party_type");
				if (!party_type) return;

				return frappe.db.get_link_options(party_type, txt);
			},
		},
		{
			fieldname: "supplier_group",
			label: __("Supplier Group"),
			fieldtype: "Link",
			options: "Supplier Group",
			hidden: 1,
		},
		{
			fieldname: "group_by_party",
			label: __("Group By Supplier"),
			fieldtype: "Check",
		},
		{
			fieldname: "based_on_payment_terms",
			label: __("Based On Payment Terms"),
			fieldtype: "Check",
		},
		{
			fieldname: "show_remarks",
			label: __("Show Remarks"),
			fieldtype: "Check",
		},
		{
			fieldname: "show_future_payments",
			label: __("Show Future Payments"),
			fieldtype: "Check",
		},
		{
			fieldname: "in_party_currency",
			label: __("In Party Currency"),
			fieldtype: "Check",
		},
		{
			fieldname: "for_revaluation_journals",
			label: __("Revaluation Journals"),
			fieldtype: "Check",
		},
		{
			fieldname: "ignore_accounts",
			label: __("Group by Voucher"),
			fieldtype: "Check",
		},
		{
			fieldname: "handle_employee_advances",
			label: __("Handle Employee Advances"),
			fieldtype: "Check",
		},
	],
	collapsible_filters: true,
	separate_check_filters: true,

	formatter: function (value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (data && data.bold) {
			value = value.bold();
		}
		return value;
	},

	get_datatable_options(options) {
		return Object.assign(options, { checkboxColumn: true });
	},

	onload: function (report) {
		report.page.add_inner_button(__("Accounts Payable Summary"), function () {
			var filters = report.get_values();
			frappe.set_route("query-report", "Accounts Payable Summary", { company: filters.company });
		});

		if (frappe.boot.sysdefaults.default_ageing_range) {
			report.set_filter_value("range", frappe.boot.sysdefaults.default_ageing_range);
		}

		if (frappe.model.can_create("Payment Entry")) {
			report.page.add_inner_button(
				__("Create Payment Entries"),
				function () {
					erpnext.accounts.create_payment_entries_from_payable_report(report);
				},
				__("Actions")
			);
		}
	},
};

frappe.provide("erpnext.accounts");
erpnext.accounts.create_payment_entries_from_payable_report = function (report) {
	const datatable = report.datatable;
	if (!datatable) return;

	const rows = datatable.rowmanager
		.getCheckedRows()
		.map((i) => datatable.datamanager.data[i])
		.filter((r) => r && r.voucher_type === "Purchase Invoice" && r.voucher_no);

	if (!rows.length) {
		frappe.msgprint(__("Select one or more Purchase Invoice rows"));
		return;
	}

	// build per-supplier summary
	const supplierMap = {};
	for (const r of rows) {
		if (!supplierMap[r.party]) {
			supplierMap[r.party] = { count: 0, outstanding: 0 };
		}
		supplierMap[r.party].count += 1;
		supplierMap[r.party].outstanding += r.outstanding || 0;
	}

	const overviewData = Object.entries(supplierMap).map(([supplier, d]) => ({
		supplier,
		invoices: d.count,
		outstanding: d.outstanding,
	}));

	const groupingData = Object.entries(supplierMap)
		.filter(([, d]) => d.count > 1)
		.map(([supplier]) => ({ supplier, group: 1 }));

	const overviewFields = [
		{
			fieldtype: "Data",
			fieldname: "supplier",
			label: __("Supplier"),
			read_only: 1,
			in_list_view: 1,
			width: "50%",
		},
		{
			fieldtype: "Int",
			fieldname: "invoices",
			label: __("Invoices"),
			read_only: 1,
			in_list_view: 1,
			width: "20%",
		},
		{
			fieldtype: "Float",
			fieldname: "outstanding",
			label: __("Outstanding"),
			read_only: 1,
			in_list_view: 1,
			width: "30%",
		},
	];

	const groupingFields = [
		{
			fieldtype: "Data",
			fieldname: "supplier",
			label: __("Supplier"),
			read_only: 1,
			in_list_view: 1,
			width: "80%",
		},
		{
			fieldtype: "Check",
			fieldname: "group",
			label: __("Group"),
			default: 1,
			in_list_view: 1,
			width: "20%",
		},
	];

	const dialog = new frappe.ui.Dialog({
		title: __("Create Payment Entries"),
		fields: [
			{
				fieldname: "supplier_overview",
				fieldtype: "Table",
				label: __("Supplier Overview"),
				cannot_add_rows: true,
				cannot_delete_rows: true,
				fields: overviewFields,
				data: overviewData,
			},
			{
				fieldname: "group_by_supplier",
				fieldtype: "Check",
				label: __("Group invoices by supplier"),
				description: __("Combines invoices from the same supplier into a single Payment Entry"),
				default: 0,
			},
			{
				fieldtype: "Section Break",
				depends_on: "eval:doc.group_by_supplier",
			},
			{
				fieldname: "supplier_grouping",
				fieldtype: "Table",
				label: __("Select suppliers to group"),
				depends_on: "eval:doc.group_by_supplier",
				cannot_add_rows: true,
				cannot_delete_rows: true,
				fields: groupingFields,
				data: groupingData,
			},
		],
		primary_action_label: __("Create"),
		secondary_action_label: __("Cancel"),
		secondary_action() {
			dialog.hide();
			report.datatable.rowmanager.checkAll(false);
		},
		primary_action(values) {
			dialog.hide();

			const groupedSuppliers = new Set(
				values.group_by_supplier
					? (values.supplier_grouping || []).filter((r) => r.group).map((r) => r.supplier)
					: []
			);

			const grouped_invoices = [];
			const ungrouped_invoices = [];
			for (const r of rows) {
				const payload = {
					voucher_no: r.voucher_no,
					supplier: r.party,
					party_account: r.party_account,
				};
				(groupedSuppliers.has(r.party) ? grouped_invoices : ungrouped_invoices).push(payload);
			}

			frappe
				.call({
					method: "erpnext.accounts.bulk_payment.create_payment_entries",
					args: { grouped_invoices, ungrouped_invoices },
				})
				.then(() => {
					report.datatable.rowmanager.checkAll(false);
				});
		},
	});
	dialog.show();
};

erpnext.utils.add_dimensions("Accounts Payable", 10);

function get_party_type_options() {
	let options = [];
	frappe.db
		.get_list("Party Type", { filters: { account_type: "Payable" }, fields: ["name"] })
		.then((res) => {
			res.forEach((party_type) => {
				options.push(party_type.name);
			});
		});
	return options;
}
