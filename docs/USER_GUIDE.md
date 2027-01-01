# UAE E-Invoicing for ERPNext — End User Guide

This guide is for the accountant or administrator who sets up and uses e-invoicing inside ERPNext. It is written for a company in the **United Arab Emirates**; on a Company in another country the screens are the same and only the labels differ (the provider field is called *Peppol Access Point* in Belgium, the region field is *Governorate* in Oman, the ribbon names that country's tax authority). It assumes a working ERPNext site with the `einvoice_erpgulf` app installed (see the [README](../README.md) for installation) and an account with your chosen Accredited Service Provider (ASP).

Terms used throughout: **ASP** is the provider that carries your invoice to the FTA (Flick, Marmin or Suntech today). **TRN** is your 15-digit VAT registration number. **Peppol ID / Participant ID** is your identity on the Peppol network, derived from the TRN (scheme `0235`). **Reporting Status** is what the FTA said about the invoice; **E-Invoice Status** is whether the ASP accepted the submission.

---

## 1. One-time setup

### 1.1 Company

Open **Company** → your company → tab *UAE E-invoicing* (or scroll to the custom fields).

| Field | Set it to |
| --- | --- |
| E-Invoice Enabled | Tick. Until this is ticked the app does nothing for this company. |
| Accredited Service Providers | Your ASP. The dropdown lists every FTA-accredited ASP, but Company only saves with one that has an adapter in the app; the others are refused with a message naming the supported ones. |
| Allow credit-note without original invoice in the system | Tick only if you issue credit notes against invoices that were never in ERPNext (migration cases). |
| Tax ID | Your 15-digit TRN. In a VAT group, the TRN of the group. |
| TIN Number | UAE only: the company's own 10-digit TIN. Needed in a VAT group. Empty: the first 10 digits of Tax ID. |
| Address | The company's default address must have *Country* and, for the UAE, *Emirate* filled. |

#### Companies in a VAT group

The members of a VAT group share one TRN, but each member has its own TIN. The e-invoice needs both: the group TRN as the seller's tax number, and the member's own TIN as its electronic address. The Ministry of Finance does not allow the TIN of the group.

1. Set *Tax ID* on each member to the group TRN.
2. Set **TIN Number** on each member to its own 10-digit TIN. It is the first 10 digits of the member's own TRN, not of the group TRN.
3. Give each member its own *E-Invoice Enabled* tick, provider and E-Invoice Provider Settings row. The provider registers each TIN separately.

When companies share a TRN and TIN Number is empty, ERPNext does not log in to Covoro. It asks for the TIN Number.

#### Branches of one company

A branch has the TIN of its main company. When the main company is the direct parent in ERPNext, the branch can use the parent's setup:

1. On the parent company, set the TIN Number, *E-Invoice Enabled*, the provider and the E-Invoice Provider Settings row.
2. On the branch, tick **Use Parent Company's E-Invoicing**. The tick shows only on a company that has a *Parent Company* and is not a group. *E-Invoice Enabled* and the provider then hide on the branch.

How it works:

- The branch's invoices are sent with the parent's provider, credentials and TIN.
- The seller on the invoice (name, TRN, address) is still the branch.
- The branch must have the same Tax ID (TRN) and country as the parent. A different TRN stops the Company save, and the invoice submit, with a message. An empty TRN stops the invoice submit.
- A TIN that is not the parent's TIN stops the invoice submit. That company needs its own setup.
- Only one level: the tick uses the direct parent's setup, not the setup of the parent's parent.

When the main company is not the direct parent, give the branch its own Provider Settings row with the TIN and login of the main company.

The e-invoice buttons and the status ribbon show only on invoices of companies with e-invoicing on (their own setup or the parent's). After you change a company's setup, reload the page.

### 1.2 E-Invoice Provider Settings

**E-Invoice Provider Settings → New**. One row per company and provider; only one row per company may be *Enabled*.

| Field | Notes |
| --- | --- |
| Company, Provider | Provider must be exactly the name chosen on Company. |
| Enabled | Tick. Submissions use the enabled row for the company. |
| E-Invoicing Start Date | The go-live date. The *Not Submitted* counter on the workspace leaves out older invoices. Empty: it counts all invoices. A charge to a supplier (section 3.4) that is dated before it is not sent. |
| Auth Type | As your ASP's onboarding notes say (`oauth2` for the three current ASPs). |
| Client ID / Client Secret | From the ASP's portal. Copy without trailing spaces; a trailing space produces a 401 with an empty body. |
| Participant ID | Your Peppol ID as registered with the ASP (`0235:` + 10-digit TIN, or the TIN alone). |
| Base URL | The ASP's sandbox or production API root. *Base URL Override* is only for support cases. |
| Webhook Secret | Marmin and Suntech: the secret used to verify incoming webhooks. |

Save, then use the **E-Invoicing** button group:

- **Verify Token** — checks the credentials. *Last Test Status* becomes *Passed* or *Failed* and *Last Test Response* shows the ASP's reply. Do this first after every credential change.
- **Get Participant Details** — shows how the ASP has you registered (name, TRN, Peppol ID). Use it to confirm the Participant ID.
- **Get Access Token** — forces a fresh OAuth token; rarely needed.
- **Subscribe Webhook** (Flick) — registers the site's listener URL with the ASP so status updates arrive automatically. *Webhook UUID* is filled on success.
- **Get Subscription** / **Webhook Logs** (Flick) — show the current subscription and recent deliveries as reported by the ASP.
- Marmin and Suntech have no webhook API. Copy the *Webhook URL* that the settings row fills in after saving into the ASP's portal (Marmin: Developer Dashboard → Webhooks; Suntech: Settings → Webhooks, header name `X-TCA-Token`, no scheme) and paste the signing secret the portal shows into *Webhook Secret*. Pressing the webhook buttons for these ASPs shows a "not supported" message.

**Covoro** uses *Auth Type* `oauth2_password` and has these fields of its own:

| Field | Notes |
| --- | --- |
| TRN | The 15-digit TRN of the seller. Covoro ties the login to the TIN on the Company. When the Company has no TIN, ERPNext uses the first 10 digits of this TRN. |
| Client ID / Client Secret, Username / Password | From Covoro, for that TIN. |
| Send Attachments with Invoice | Off by default. On: the files attached to the invoice go to the buyer with the e-invoice (section 2.8). |
| Last Received Invoices Check | The last complete check for supplier invoices (section 3.2). Filled by ERPNext. |

Covoro has no webhooks. The webhook buttons do not apply to it.

The site must be reachable from the internet on HTTPS for webhooks. If it isn't, statuses still update, but only through the 5-minute scheduler.

### 1.3 Customers and Suppliers

On every **Customer** and **Supplier** you invoice electronically:

| Field | Notes |
| --- | --- |
| Tax ID | Their TRN. |
| TIN Number | UAE only: their own 10-digit TIN. Needed when they are in a VAT group: ask them for it. Empty: the first 10 digits of Tax ID. |
| Peppol ID | Their Peppol participant ID. Required by Marmin for every party. When it is filled, it is used in place of the TIN. |
| Legal Registration Identifier Type | *Commercial/Trade license*, *Emirates ID*, *Passport* or *Cabinet decision*. |
| Trade License Number, Legal Registration Authority | Shown when the type is *Commercial/Trade license*. |
| FZ Beneficiary ID | Free-zone beneficiary ID where applicable. |
| Is B2C Customer | (Customer only) tick for consumers without a TRN. |

Their **Address** needs *Country*, and *Emirate* for UAE addresses. Submissions fail with a clear message when either is missing.

### 1.4 Items and tax templates

On **Item**: *Item Type Codes* (Goods / Services / Both) and the matching *HS Code* or *SAC code*. The same fields exist on the invoice item rows and can be set per line.

On **Item Tax Template**: *VAT Category* and, when relevant, *VAT Exemption Reason Code* or *RCM Nature Code*. A template assigned to an invoice line overrides the invoice-level VAT category for that line.

### 1.5 Mode of Payment

On each **Mode of Payment** used for POS or payment entries, fill *Payment Means Codes* (e.g. `10` cash, `30` credit transfer, `48` bank card) so the invoice carries the right UNCL4461 code.

---

## 2. Sales Invoices

### 2.1 Fields to fill

| Field | When | Values |
| --- | --- | --- |
| VAT Category | Always | S Standard rated · Z Zero rated · E Exempt · AE Reverse charge · O Not subject to VAT · N Margin scheme |
| VAT Exemption Reason Code | VAT Category = E | DL8.46.1 – DL8.46.4 |
| RCM Nature Code | VAT Category = AE | DL8.48.x codes |
| Invoice Transaction Type Code | Always (mandatory for UAE companies with e-invoicing) | *Standard invoice* is the default. For a special supply, select the type: Free trade zone, Deemed supply, Margin scheme, Summary, Continuous, Disclosed agent, E-commerce, Export |
| Frequency Billing Code List, Invoice Note | Periodic / summary invoices | DLY, WKY, MTH … or OTH + note |
| Credit Note Reason Code | Credit notes (Is Return) | DL8.61.1.A Cancellation … VD Void |
| Skip Validation for Credit Note | Credit notes without an original invoice in ERPNext | Lets ERPNext accept a return whose items were never invoiced here |

Hover the small info icon next to each field for a one-line explanation; clicking it opens the field reference.

**Sales inside the VAT group.** A sale between members of one UAE VAT group is out of scope of VAT. When the customer's *Tax ID* is the selling company's TRN, saving the invoice sets *VAT Category* to **O - Not subject to VAT**. Covoro then sends it as type 480, or 81 for a credit note. This applies only to companies where e-invoicing is enabled. The taxes on the invoice do not change: leave out the VAT rows on these invoices. If you move a saved draft to another customer, *VAT Category* goes back to S.

**Discounts.** A discount on an item row (*Discount %* or *Discount Amount*) is applied to that row's rate by ERPNext and is sent to every ASP as the discounted line value; the FTA sees the net price, not a separate allowance. An invoice-level *Additional Discount* is sent as a document allowance by Suntech and Flick. With Marmin it is not transmitted yet, so the FTA copy would show the undiscounted total: until that is fixed, put discounts on the item rows when Marmin is the ASP, not in *Additional Discount*. Free-of-charge items (100% discount) go out as zero-rate lines.

### 2.2 What happens on Submit

1. Before submit, the app checks that the Company has *E-Invoice Enabled*, a provider selected, and an enabled Provider Settings row. Otherwise submit is blocked with a message naming what is missing.
2. On submit, the invoice is sent to the ASP. A dialog **E-Invoice Response** shows the HTTP status and the ASP's reply. Close it; the invoice is submitted either way.
3. The invoice now shows, in the *UAE E-Invoicing* section:
   - **E-Invoice Status**: *Success* (ASP accepted) or *Not Submitted* (ASP rejected or unreachable).
   - **Reporting Status**: *pending* right after submit, then *reported*, *rejected* or *failed* from the FTA.
   - **Document ID**: the ASP's reference; needed for every later status check.
   - **Submit Response** / **Document Status Response**: raw replies, for support.
   - A status badge image: *Pending*, *Reported*, *Not Reported* or *Failed*.
4. The XML and PDF returned by the FTA are attached to the invoice, immediately for Flick and Marmin, and within five minutes for Suntech (whose documents are generated after reporting).
5. A row is written to **E-Invoice Success Log** for every accepted submission.

### 2.3 Buttons on a submitted invoice

| Button | Where | Shown when | What it does |
| --- | --- | --- | --- |
| Send Invoice | *UAE E-Invoice* menu | Status is *Not Submitted*, or Reporting Status is *failed* | Resubmits the invoice to the ASP after you fixed the data |
| Get Document Status | Toolbar | Submitted and not yet *reported* | Asks the ASP for the latest FTA status and shows a **Document Status** dialog (green = reported, orange = pending, red = error) |
| Get Document → XML / PDF | *Get Document* menu | Submitted; hidden once the file is attached, and for a document the ASP does not return | Fetches the FTA XML or PDF and attaches it. Covoro returns no document: its XML button attaches the XML that was sent, and it has no PDF button |

You rarely need these: the scheduler performs the status check and attachment for every pending invoice every five minutes, and webhooks update the status as soon as the ASP sends them.

### 2.4 Cancelling is not allowed once sent

An invoice that has been sent for e-invoicing (ASP status *Success*, or Reporting Status *pending* / *reported*) cannot be cancelled or amended in ERPNext: the FTA already holds it, and cancelling here would leave the two out of step. Cancel is refused with "This invoice has already been sent for UAE e-invoicing … Create a Credit Note (Return) against it instead." Invoices whose submission *failed* or was *rejected*, or that were never sent, cancel normally.

### 2.5 Credit notes

Create the return from the original Sales Invoice (*Create → Return / Credit Note*) so *Return Against* is filled, choose a *Credit Note Reason Code*, and submit. It is sent as a credit note (type 381) referencing the original.

For a credit note against an invoice that is not in ERPNext: tick *Allow credit-note without original invoice in the system* on Company, create a new Sales Invoice with *Is Return* ticked, fill *Return Against For UAE E-invoice* with the original invoice number, tick *Skip Validation for Credit Note*, and submit.

### 2.6 Sending many invoices at once

In the **Sales Invoice list**, select two or more invoices → *Actions → Send Invoices to FTA Submission*. Draft invoices are submitted (which sends them); already-submitted ones are resent; invoices with status *Success* are skipped. The result dialog lists *Submitted Successfully*, *Skipped (Already Submitted)* and *Failed* with the reason for each failure. The action needs at least two selected invoices.

### 2.7 Invoice lines from an integration (JSON)

An integration that creates large Sales Invoices through the API can keep one summary row in the items table. It then sends the full invoice lines in the field *E-Invoice Lines (JSON)*. The e-invoice uses those lines when the Provider Settings row says so.

1. Open the company's **E-Invoice Provider Settings** row. For a branch that uses its parent's setup, open the parent company's row.
2. On the *Invoice Lines* tab, set **Invoice Lines From** to *JSON Field*.
3. Save.

With *JSON Field*:

- An invoice with JSON lines is e-invoiced with those lines. Its items table stays as it is in ERPNext.
- An invoice without JSON lines is e-invoiced with its items table, as before.
- The items do not have to exist in ERPNext. Each line brings its own item type, HS or SAC code and unit. The *Items* master is used only for a code that the line does not have.
- On submit, the app checks the JSON lines. Each line may hold only the item fields that Covoro needs, and must name its Item Tax Template. Their net amounts must add up to the invoice's *Net Total*, and their VAT to *Total Taxes and Charges*, each within 0.01. Otherwise submit is blocked with a message that names the line or the total.

The invoice form shows the lines in a collapsible section **E-Invoice Lines** under the items table, with a *Show JSON* button for the raw value. The section shows only on invoices that have JSON lines, with the item type, the HS code and the SAC code of each line. The field is read only: only the integration writes it.

**Units.** For a UAE company, the app changes the usual unit names to the code that the e-invoice needs: *Nos* to EA, *Kgs* to KGM, *Ctn* and *Carton* to XCT, *Box* to XBX, *Pack* and *12S* to XPK. For any other unit, open the **UOM** and enter the UN/ECE code in **Common Code**. A Common Code always wins over the app's own table.

The request format for the integration is in [JSON_LINES_API.md](JSON_LINES_API.md).

### 2.8 Sending files with an invoice (Covoro)

1. Tick *Send Attachments with Invoice* on E-Invoice Provider Settings.
2. Attach the files to the draft invoice, then submit it.

Covoro takes PDF, PNG, JPG, CSV, XLSX and XML files. Other files are not sent, and a message names them. Every file of these types is sent to the buyer, so do not attach internal papers. If Covoro refuses a file, the invoice is not sent. Its Submit Response shows the reason. Remove or correct the file, then press *Send Invoice*.

---

## 3. Purchase Invoices

### 3.1 Self-billed invoices

This section is about **self-billing**: your company, the buyer, issues the invoice for the supplier. For a charge that your company makes to the supplier, see section 3.4. The fields, buttons and statuses are the same as on the Sales Invoice (section 2), with these differences:

- *Payment Means Codes* is on the invoice itself (header level).
- A purchase return is sent as a self-billed credit note.
- **Covoro:** nothing is sent on submit. Press *E-Invoice > Send Invoice* on a self-billed invoice. ERPNext checks the supplier address and the transaction type only then, so a normal purchase invoice submits without them.
- **Flick, Marmin and Suntech:** every Purchase Invoice of an enabled company is sent on submit. With Flick, *Submit To FTA* must be ticked on the invoice.

### 3.2 Invoices your suppliers sent you: Covoro

Every hour, ERPNext gets the new supplier invoices from Covoro and saves each one in **E-Invoice Incoming Invoice**, with the XML and the supplier's files. *Get Received Invoices* on that list gets them at once. ERPNext does not create a Purchase Invoice from them. It links each one to the submitted Purchase Invoice that has the same supplier TRN, supplier invoice number (*Supplier Invoice No*) and buyer TRN. It never changes the Purchase Invoice.

| Match Status | Meaning | What to do |
| --- | --- | --- |
| Matched | Linked, and the totals agree within 0.01 | Nothing |
| Amount Differs | Linked, but the totals are different | Compare the two invoices, then correct the Purchase Invoice or ask the supplier for a credit note |
| To Match | No Purchase Invoice yet, or more than one. *Match Note* gives the reason. | Submit the Purchase Invoice, or press *Link Purchase Invoice*. ERPNext tries again every hour for 60 days. |
| Self-billed | A self-billed document that you sent | Nothing |

A supplier credit note is matched to a purchase return. GOLD puts its own number on a return, so *Match Note* names the return with the same total. Check it, then press *Link Purchase Invoice*.

### 3.3 Invoices your suppliers sent you: other providers

When a supplier's ASP delivers an invoice to your Peppol ID, your ASP pushes it to ERPNext by webhook and it appears in **E-Invoice Incoming Invoice** with status *Not Submitted* and the original JSON attached.

To turn them into Purchase Invoices: open **Purchase Invoice → New**, *Get Items From → Get FTA Incoming Invoices*. The dialog **FTA Incoming Invoices – Not Submitted** lists each document ID; tick the ones to import and click **Import Selected**. For every selected record a *draft* Purchase Invoice is created with the supplier (matched by Tax ID, then by name; the import fails with "Supplier not found" if neither matches, so create the supplier first), the lines and the VAT, and the incoming record moves to *Submitted*. The **Import Complete** dialog links to the new drafts. Review each draft, especially the expense accounts and tax template, before submitting it.

**Match & Approve** on a Purchase Invoice looks up the invoice's *Document ID* in E-Invoice Incoming Invoice and shows a green headline when the record exists. It is a convenience check that the invoice came through the FTA channel, not an FTA approval.

### 3.4 Charges to suppliers: debit notes with Output VAT (Covoro)

A rebate, shelf rent or listing fee is a sale from your company to the supplier. ERPNext books it as a Purchase Invoice with *Is Return*. The app sends it as a normal tax invoice: your company is the seller, the supplier is the buyer, and the amounts are positive.

The app sends a Purchase Invoice in this way only when all three are true:

1. *Is Return* is on.
2. *Debit Note* has a value.
3. That Debit Note record has *Output VAT* on.

**Set up**

1. Open each **Debit Note** record and check *Output VAT*.
2. Select *E-Invoice Transaction Type* on the record. Empty means Standard invoice.
3. Fill the supplier and its address: Tax ID, TIN Number (in a VAT group), Legal Registration Identifier Type with its number and authority, street, city, emirate, postal code, country, email and phone.
4. Fill *Item Type Codes* and the HS or SAC code on the items that these invoices use.
5. Check *E-Invoicing Start Date* on E-Invoice Provider Settings. Charges with an earlier date are not sent.

**What ERPNext fills in on save**

| Field | Value |
| --- | --- |
| Invoice Transaction Type Code | From the Debit Note record |
| From Date, To Date, Frequency Billing Code List | The month of the posting date, MTH. Only for Summary and Continuous. |
| Payment Means Codes | 1 - Instrument not defined |
| VAT Category | O - Not subject to VAT, when the supplier is in the same VAT group. Covoro refuses a Summary invoice without VAT, so the type is then Standard. |

ERPNext does not change a value that you or an integration entered.

**What happens on submit**

1. The invoice is submitted. *Submit Response* shows "Waiting to be sent."
2. Background jobs send the waiting invoices, the oldest first. Covoro needs about 8 seconds for each one, so a large batch takes some hours.
3. When data is missing, the invoice stays *Not Submitted*. The form shows the reason at the top.
4. Correct the data, then press *E-Invoice > Send Invoice*.

The supplier can have more than one address. ERPNext compares the address on the invoice, the supplier's primary address and the default address, and uses the one with the least missing data. So you can add a complete primary address after the submit.

To send many after a correction, open the **E-Invoice** workspace and click *Debit Notes Not Sent*. It shows the charges of the last 60 days. Select the invoices, then press *Actions > Send E-Invoices*.

A sent invoice cannot be cancelled in ERPNext. Ask your tax advisor how to correct a wrong charge that the supplier already received.

---

## 4. Dashboard and reports

**E-Invoice** workspace (under ERPNext Settings) gives the entry points.

**E-Invoice Dashboard** (*Detailed Dashboard* shortcut) shows, for Sales and Purchase separately, the counts of the last 30 days: *Reported* (with *delivered*), *Success From ASP*, *Failed*, *Not Submitted* and *Cancelled* invoices, a Reported-vs-Failed chart, and the last 20 invoices of each type with their statuses.

**E-Invoice Sales Status Report** and **E-Invoice Purchase Status Report** list invoices with *Reporting Status* and *UAE Status* for a date range. The *Status* filter takes `reported` (with `delivered`), `failed`, `Not Submitted` or `Cancelled`; leave it blank for all. The reports are available to Accounts Manager / Accounts User (and Purchase User, Auditor for purchases).

---

## 5. Logs (System Manager)

| DocType | What it holds |
| --- | --- |
| E-Invoice Success Log | One row per accepted submission: document ID, invoice, statuses, raw response |
| E-Invoice Webhook Log | One row per webhook delivery: event, document ID, status, raw body |
| E-Invoice Incoming Invoice | Supplier invoices received through the provider, with the original file and the match or import status |
| Error Log (Frappe) | Every failed call, with the full traceback. Titles start with *E-Invoice …* or the ASP name |

For support, send the invoice name, its *Submit Response* or *Document Status Response*, and the matching Error Log entry.

---

## 6. Messages you may see, and what to do

| Message | Cause | Fix |
| --- | --- | --- |
| Select an E-Invoice Provider on {company} before submitting e-invoices | Company has e-invoicing enabled but no provider | Company → Accredited Service Providers |
| No adapter is registered for provider '…' | A provider name without an integration was chosen | Choose Flick, Marmin or Suntech, or ask ERPGulf about the provider you need |
| No enabled E-Invoice Provider Settings found for {provider} under {company} | No settings row, or it is not Enabled, or Provider differs from Company | Create / enable the row; provider names must match exactly |
| 401 with an empty body on Verify Token | Credentials wrong or with trailing spaces | Re-paste Client ID and secret |
| Address {0} has no recognised Country / needs a recognised UAE emirate | Party or company address incomplete | Fill Country and Emirate on the Address |
| Invalid VAT Category: … | VAT Category left blank or an unexpected value | Pick one of S, Z, E, AE, O, N |
| Customer/Supplier … has no PEPPOL ID | Marmin requires a Peppol ID on every party | Fill Peppol ID on the Customer/Supplier |
| E-Invoice processing failed: … | The ASP call raised an error after the invoice was submitted | Read the message; fix the data; use *Send Invoice* to resend |
| … is not supported by {provider} | The button you pressed is not offered by this ASP (e.g. PDF download) | Nothing to fix; use the ASP portal for that document |
| Covoro does not accept Payment Means Code … | The code is not in Covoro's list (31, 42, 48 and 58 are refused) | Set 1, 10, 20, 21, 30, 49, 54, 55 or 68 on the Mode of Payment |
| These files were not sent with the e-invoice … | The file type is not one Covoro takes | Save the file as PDF. The invoice itself was sent. |
| Not sent: … | A charge to a supplier misses data, or is dated before the start date | Correct what the message names, then press *Send Invoice* |
| … is being sent now | Another user, or a background job, sends this invoice | Wait a minute, then reload the page |
| Failed to fetch document XML/PDF: XML not generated for document … | Documents are produced after reporting; not ready yet | Wait for the scheduler or try again later |

If a status seems stuck at *pending* for more than an hour: open the invoice and press *Get Document Status*. If the dialog shows an error, check Error Log and the ASP portal, and confirm that the webhook URL is reachable from the internet (test from a phone on mobile data, not from the office network).
