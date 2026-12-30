// A received supplier e-invoice. It is matched to a Purchase Invoice by itself
// (core/incoming_match.py); the button is for what the numbers cannot match.
frappe.ui.form.on("E-Invoice Incoming Invoice", {
    refresh(frm) {
        const colors = { Matched: "green", "Self-billed": "blue", "Amount Differs": "orange", "To Match": "red" };
        if (!frm.doc.match_status) {
            return;
        }
        frm.page.set_indicator(__(frm.doc.match_status), colors[frm.doc.match_status]);
        if (["To Match", "Amount Differs"].includes(frm.doc.match_status) && frappe.model.can_write("Purchase Invoice")) {
            frm.add_custom_button(__("Link Purchase Invoice"), () => link_purchase_invoice(frm));
        }
    },
});

function link_purchase_invoice(frm) {
    const filters = { docstatus: 1, is_return: frm.doc.document_type === "Credit Note" ? 1 : 0 };
    if (frm.doc.supplier) {
        filters.supplier = frm.doc.supplier;
    }
    if (frm.doc.company) {
        filters.company = frm.doc.company;
    }
    frappe.prompt(
        {
            fieldname: "purchase_invoice",
            fieldtype: "Link",
            options: "Purchase Invoice",
            label: __("Purchase Invoice"),
            description: __("{0} {1}, total {2}", [
                frm.doc.document_type,
                frm.doc.supplier_invoice_no,
                frappe.format(frm.doc.grand_total, frm.fields_dict.grand_total.df, { only_value: true }, frm.doc),
            ]),
            get_query: () => ({ filters }),
            reqd: 1,
        },
        ({ purchase_invoice }) =>
            frappe
                .call({
                    method: "einvoice_erpgulf.core.incoming_match.link_purchase_invoice",
                    args: { incoming: frm.doc.name, purchase_invoice },
                    freeze: true,
                })
                .then(() => frm.reload_doc()),
        __("Link Purchase Invoice"),
        __("Link")
    );
}
