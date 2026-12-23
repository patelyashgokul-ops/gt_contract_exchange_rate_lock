# Contract Exchange Rate Lock

Golok Technology · Odoo 20 Community · 20.0.1.0.0 · OPL-1

Agree a conversion rate once on a foreign currency quotation. Sales can then invoice in stages while Finance can see how each invoice compares with the agreed rate. Standard domestic sales and quotations without contract control follow the usual workflow.

## Install and configure

1. Back up your database and filestore. Put the intact `gt_contract_exchange_rate_lock` directory on the server addons path and restart Odoo. In developer mode update the Apps list, clear the Apps filter, search by technical name and install. Sales Management (`sale_management`) brings in Sales and Invoicing. There is no separate application menu.
2. Activate the document currency and set up a foreign pricelist and dated exchange rates. In Settings → Invoicing → Contract Exchange Rates check the company, enable the feature, select a default policy and save. Use an administrator with Accounting Manager rights. Repeat for each company. New approvals use that company's setting. Switching companies or changing the default leaves existing approvals intact.
3. Under Settings → Users & Companies, assign **Contract Rate User** to sales proposers and **Contract Rate Approver** to independent finance reviewers. Both need internal access to edit the quotation and access to its company. Check group membership in developer mode if needed. A reviewer with the two roles still cannot review their own submission. Billing and posting require normal accounting permissions.
4. **Reference Only** retains Odoo's invoice conversion and any permitted accountant adjustments. **Apply Approved Rate** uses the reciprocal of the contract rate as the native invoice rate. Check which policy your accounting requirements permit before approval.

## From quotation to invoice

Choose the customer, billing address and foreign pricelist. Add the sale lines. On **Contract Exchange Rate**, select **Use Contract Rate**. Enter company currency per one document unit. For an INR company selling in USD, enter 85 for INR 85 per USD. Supply the agreed date and contract reference. Save and choose **Submit for Approval**.

In Quotations clear My Quotations if necessary and filter by **Pending Rate Approval**. Check the pair, terms and policy. Choose **Approve Rate** or **Reject Rate** and give a reason. Withdraw a pending proposal or revise a rejected one before resubmission. Changes to approved rate terms or customer and currency identity require renewed approval. This approval covers the conversion agreement. Continue to use your usual controls for quantities and prices.

Confirm the approved quotation to lock the terms. **Rate History** shows events you have permission to read. Cancellation retains the lock and history. To replace the agreement, duplicate and submit a new proposal. There is no confirmed amendment or unlock operation.

Use **Create Invoice**. Invoice eligible ordered or delivered quantities under the product policy. For an installment, check the quantity on the existing draft line and invoice the remaining eligible quantity later. Use percentage or fixed advances through the standard wizard and deduct them on the final invoice. Check taxes, deductions and remaining quantities. Changing a draft invoice date refreshes the saved comparison while retaining the approved rate. Check the due date too.

Odoo's normal grouping rules still apply. Only matching policies, company currencies and full-precision rates can share a protected invoice. Ordinary orders stay separate. Check source approvals with sales read access. Use the original invoice's credit note action and adjust existing quantities for a partial credit. Credit amounts are displayed as magnitudes. Subtract a USD 5,000 credit at 85 from a USD 20,000 invoice to obtain a net contract value of INR 1,275,000.

## Read the numbers

- Contract equivalent equals the tax-inclusive document total times the approved rate, rounded in company currency. For USD 20,000 at 85 this gives INR 1,700,000. Odoo's native rate is USD per INR, or 1/85 under Apply Approved Rate. Actual Accounting Rate displays the conversion in the contract direction.
- The reference uses Odoo's dated rates for the company. The invoice date is provisional until set. At 87 the reference is INR 1,740,000. Reference less contract gives +40,000 INR. The percentage compares rates relative to the approved rate (+2.3529%). Posted snapshots retain the posting comparison.
- A Contract Rate User can enter a dated bank quote on a locked order. Billing users can enter one separately on a draft invoice. Replace a quote with another positive dated quote. At 86.50 the estimated invoice proceeds are INR 1,730,000, or +30,000 versus contract before fees.
- Neither comparison measures realized gains or promises settlement proceeds. Register and reconcile payments normally. Odoo determines payment conversion, residuals and exchange differences separately.

## Troubleshooting and support

| Symptom | Check |
|---|---|
| Missing tab or submit action | Select the correct company, enable the feature, use an active foreign pricelist and verify proposer rights and draft status. |
| Review unavailable | Use a different authorized reviewer, check sales record access and reload after a new submission or policy change. |
| Invalid rate or blocked confirmation | Use a finite positive amount in the displayed direction with up to 12 decimal places. Check the date, reference and current approval. |
| Reference unavailable | Check active currencies and historical rates effective for the company and date. A missing comparison does not mean zero variance. |
| Grouping or posting fails | Separate incompatible orders. Keep original products, links, billing address and currency. Check invoice date, native rate and rounding. Do not force balances or override an applied rate. |
| Credit or locked document cannot be edited | Reverse from the original invoice. Keep its source lines. Respect fiscal locks and secured journals. Retain audited records. |
| Installation or upgrade fails | Check server version, addons path, dependencies and duplicate module directories. Restart and update the module on a backup copy first. Uninstalling removes custom fields and approval history. Reinstalling cannot recover them. |

This module supplies no live forex feed, bank connection, hedge or forward execution, purchases, vendor bill integration or custom reconciliation. Validate localizations and reporting requirements before deployment.

Contact [Golok Technology](mailto:patelyash.gokul@gmail.com). Include Odoo and module versions, steps, currency pair, policy, sanitized errors and anonymized screenshots. Omit passwords, API secrets, bank credentials and confidential customer information.
