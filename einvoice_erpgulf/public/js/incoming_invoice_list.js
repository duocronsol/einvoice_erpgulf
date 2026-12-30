frappe.listview_settings["E-Invoice Incoming Invoice"] = {
    get_indicator(doc) {
        const colors = { Matched: "green", "Self-billed": "blue", "Amount Differs": "orange", "To Match": "red" };
        return doc.match_status
            ? [__(doc.match_status), colors[doc.match_status], `match_status,=,${doc.match_status}`]
            : [__(doc.status), "gray", `status,=,${doc.status}`];
    },
    add_fields: ["match_status", "status", "currency"],
    onload(listview) {
        if (!frappe.model.can_write("Purchase Invoice")) {
            return;
        }
        listview.page.add_inner_button(__("Get Received Invoices"), () =>
            frappe
                .call({
                    method: "einvoice_erpgulf.countries.ae.providers.covoro.adapter.pull_incoming_invoices",
                    freeze: true,
                    freeze_message: __("Getting the invoices from Covoro..."),
                })
                .then((r) => {
                    frappe.show_alert({ message: __("New invoices: {0}", [r.message.count]), indicator: "green" }, 7);
                    listview.refresh();
                })
        );
    },
};
