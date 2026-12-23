# Sending e-invoice lines with a Sales Invoice

This page is for developers who create Sales Invoices through the ERPNext REST API.

## What changes

The request gets one new field, `custom_einvoice_items`. The rest of the request stays as it is today.

- `items`: keep sending the summary row (or rows), as today. ERPNext books the invoice from these rows.
- `custom_einvoice_items`: put the full invoice lines here. The e-invoice that goes to the tax authority is built from these lines.

The value is a JSON object with one key, `items`. That key holds a list with one object per invoice line. Each line uses the field names of a Sales Invoice Item row.

Send the value as an object. ERPNext rejects a bare list (`"Value for E-Invoice Lines (JSON) cannot be a list"`).

## Example

`POST /api/resource/Sales Invoice`

```json
{
    "company": "<company>",
    "customer": "<customer>",
    "posting_date": "2026-12-16",
    "gold_id_no": "<GOLD invoice id>",
    "remarks": "<as today>",
    "items": [
        {"item_code": "SALES", "qty": 1, "uom": "Nos", "rate": 100.00, "item_tax_template": "Sales - UAE VAT 5%- <ABBR>"}
    ],
    "taxes": [
        {"charge_type": "Actual", "account_head": "<VAT account>", "description": "VAT 5%", "tax_amount": 5.00}
    ],
    "custom_einvoice_items": {
        "items": [
            {
                "item_code": "100234",
                "item_name": "Basmati Rice 5 kg",
                "qty": 2,
                "uom": "Nos",
                "rate": 20.00,
                "item_tax_template": "Sales - UAE VAT 5%- <ABBR>",
                "custom_item_type_codes": "G - Goods",
                "custom_hs_code_": "100630"
            },
            {
                "item_code": "100871",
                "item_name": "Olive Oil 1 L",
                "qty": 1,
                "uom": "Nos",
                "rate": 35.00,
                "item_tax_template": "Sales - UAE VAT 5%- <ABBR>",
                "custom_item_type_codes": "G - Goods",
                "custom_hs_code_": "150920"
            },
            {
                "item_code": "100552",
                "item_name": "Tomatoes",
                "qty": 2.5,
                "uom": "Kg",
                "rate": 10.00,
                "item_tax_template": "Sales - UAE VAT 5%- <ABBR>",
                "custom_item_type_codes": "G - Goods",
                "custom_hs_code_": "070200"
            }
        ]
    },
    "docstatus": 1
}
```

The three lines add up to 100.00, the same as the summary row. Their VAT at 5% is 5.00, the same as the tax row.

## Line fields

A line may hold only the fields below. They are the item fields that Covoro's e-invoice line needs. Any other field blocks the submit, and the error lists the allowed fields.

| Field | Required | Covoro line field | Notes |
| --- | --- | --- | --- |
| `item_code` | Yes, or `item_name` | Seller's item identifier | Your item code. It does not have to exist in ERPNext. |
| `item_name` | Recommended | Item name | Defaults to `item_code`. |
| `description` | No | Item description | Defaults to `item_name`. |
| `qty` | Yes | Invoiced quantity | Not 0. Covoro takes 2 decimals: 2.375 is sent as 2.38 and the unit price is adjusted, so the line amount stays the same. Negative on a return (credit note), as in `items`. |
| `uom` | Yes | Unit of measure code | The ERPNext unit name, such as `Nos` or `Kg`. |
| `rate` | Yes, or `amount` | Item gross price | Price per unit before VAT. |
| `amount` | No | | Defaults to `qty` × `rate`. |
| `net_rate` | No | Item net price | Send it when the invoice has a document discount. Defaults to `rate`. |
| `net_amount` | No | Invoice line net amount | Send it when the invoice has a document discount. Defaults to `amount`. |
| `item_tax_template` | Yes | Tax category and rate | The company's Item Tax Template, such as `Sales - UAE VAT 5%- <ABBR>` or `ZERO VAT - SALES - <ABBR>`. It gives the line's VAT category and rate. |
| `barcode` | For reverse charge (`AE`) | Item standard identifier (GTIN) | Defaults to the first barcode of the Item. |
| `custom_item_type_codes` | Yes, unless the item exists in ERPNext with it | Item type | `G - Goods`, `S - Services` or `B - Both`. |
| `custom_hs_code_` | For goods (`G`, `B`) | Item classification (HS) | HS code. |
| `custom_sac_code` | For services (`S`, `B`) | Service accounting code (SAC) | SAC code. |

`name`, `idx` and `doctype` are ignored: the position in the list is the line number.

## Checks on submit

ERPNext checks the lines when the invoice is submitted (`"docstatus": 1`, or a later submit):

1. The value is `{"items": [...]}` with at least one line.
2. Each line uses only the fields in the table above. The error names any other field.
3. Each line has the required fields from the table above.
4. The line net amounts add up to the invoice's Net Total, within 0.01.
5. The line VAT (net amount × the line's VAT rate) adds up to the invoice's Total Taxes and Charges, within 0.01.

If a check fails, the API returns HTTP 417 and the invoice is not submitted. The message starts with `E-Invoice Lines (JSON):` and names the line or the total. Example:

```
E-Invoice Lines (JSON): the lines do not add up to the invoice. Net Total: lines 75.00, invoice 100.00; VAT: lines 3.75, invoice 5.00. The difference may be at most 0.01.
```

Work out the VAT from the invoice's line total, not by rounding each line and adding the results. On an invoice with many lines, rounding each line can move the total by more than 0.01.

## When the lines are used

Only for a company whose e-invoicing settings read the JSON lines. For other companies, ERPNext stores the field and ignores it. An invoice without `custom_einvoice_items` is e-invoiced from `items`, as today.
