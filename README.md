# Fresh Threads Laundry Billing

Flask/SQLite staff application for bills, customers, services, prepaid wallets, delivery tracking, reports, and expenses.

## Run locally

The exact requirements are verified with Python 3.11. Create a Python 3.11 virtual environment, then:

```sh
python -m pip install -r requirements.txt
python configure.py
python app.py
```

The local app uses port **5001**. `configure.py` is for a new installation; skip it if `instance/config.py` already exists. The settings file contains a persistent session key and password hashes and must stay private. It is ignored by Git.

The existing local login and report password were preserved during the fix installation; they are now hashes in private settings. A fresh session key signs new logins, so log in again after restarting. Rotate inherited weak passwords before deploying publicly by replacing the corresponding hashes with `werkzeug.security.generate_password_hash` output.

The app expects the existing database at `database/fresh_threads.db`. It does **not** automatically create or migrate the business database. Restore a known-good backup for a new installation. Never run the test fixture schema against your business database.

## Local staff access

For this computer, `instance/config.py` sets `OUTSTANDING_PASSWORD_REQUIRED = False`. Staff still log in normally, and both outstanding-report views open without a second password. The default remains `True`, so the existing AWS report password stays enabled unless its private configuration is explicitly changed.

To change only the staff login password, activate the environment and run:

```sh
python configure.py --change-staff-password
```

Enter the new staff password twice; input stays hidden. The username and stored reports password stay unchanged. Restart the app and log in again. This command changes local private settings only.

## Change both local passwords

Run `python configure.py --change-passwords` in the activated project environment. Enter and confirm the new staff password, then the new reports password. Input is hidden. Both update together only after confirmation; the username stays the same. Restart the app and log in again. The command refuses to change local passwords when active `FT_*` environment overrides would take precedence.

## Deployment configuration

Environment values override the private local settings:

- `FT_SECRET_KEY`: a strong, persistent, private session key.
- `FT_LOGIN_USERNAME`: staff username.
- `FT_LOGIN_PASSWORD_HASH`: Werkzeug password hash for staff login.
- `FT_ADMIN_PASSWORD_HASH`: Werkzeug password hash for the outstanding-report password.
- `FT_DB_PATH`: optional absolute database path.
- `FT_COOKIE_SECURE=1`: set when served through HTTPS.
- `FT_PUBLIC_ORIGIN`: the exact public staff URL when HTTPS terminates at a reverse proxy (for example, `https://sta.freshthreadslaundry.co.in`). This lets request protection validate the real browser origin even when the proxy connects to Flask over HTTP.
- `FT_PUBLIC_ORIGINS`: comma-separated exact origins for the separate customer invoice site. Needed only for cross-origin browser requests to `/api/bill-info/<token>`. No cross-origin access is granted to staff APIs.

Private configuration can also set `PUBLIC_ORIGIN`, `PUBLIC_ORIGINS`, and `SESSION_COOKIE_SECURE=True` when using a graceful worker reload without changing service environment variables.

For the payment website currently linked by the invoices, configure `FT_PUBLIC_ORIGINS=https://pay.freshthreadslaundry.co.in` on the backend. Add any other real customer-site origin explicitly if used. The local settings file is not uploaded by Git, so configure these secrets on the server before deploying this version.

`render.yaml` describes a Render deployment but is not evidence of where the app currently runs. This change does not deploy or restart a server. Preserve the current persistent database storage and backup process.

PDF export now uses ReportLab. It creates a PDF directly and needs no Windows executable or wkhtmltopdf installation. Amounts and customer/order details come from the same calculation as HTML invoices; the PDF uses a simple paginated A4 layout and spells currency as INR. Existing on-screen/print invoice styling remains unchanged.

## Amount meanings

- **Subtotal:** sum of saved line totals. For new bills each line is quantity × rate, rounded to paise on the server.
- **Sales / full bill value:** subtotal minus discount plus express charge, before wallet and advance.
- **Final Bill / final_payable:** full bill value minus wallet usage, before advance. This existing API field keeps its meaning for compatibility.
- **Balance Amount:** final bill minus advance, clamped at zero; this records the balance calculated at billing/edit time.
- **Amount Due / amount_due:** balance still to collect; zero for paid or cancelled bills.

Payment status and delivery status remain separate. “Mark Paid” does not rewrite the original balance or record a bank receipt. No automatic UPI payment verification is added.

The separate payment website is outside this repository. Its API now includes `amount_due`, `advance_paid`, `balance_amount`, and `is_cancelled` alongside the existing fields. That website must use `amount_due` for UPI payment and suppress payment for paid/cancelled bills. Its source and deployed behavior were not changed here.

## Wallet rules

A paid subscription top-up credits the configured amount once. A normal bill automatically uses available wallet credit, but a bill containing an active subscription product never spends the wallet. The frontend now recognizes subscription products using the same database mapping as the backend.

Cancelling a normal bill restores its wallet deduction once. Cancelling a credited top-up removes its credited amount once, using an `ADJUST` ledger entry labelled “Subscription credit removed on bill cancellation”. Cancellation is blocked if available funds cannot cover that reversal; the bill and wallet remain unchanged. A cancelled bill cannot later be marked paid/delivered. No automatic refund of an external UPI/cash payment is performed.

Discount edits retain express charges, wallet usage, and advances. Paid/cancelled bills cannot be edited. A discount that would put the full bill value below wallet funds already used is rejected; cancel and recreate the bill through the existing workflow.

## Checks

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Tests use temporary SQLite databases with synthetic records. They never use the business database. See [FIXES.md](FIXES.md) for each before/after change and validation details.

## Outstanding and arrears

Outstanding defaults to bills with delivery dates after 31 May 2026 (1 June onwards). View Arrears loads earlier outstanding bills, including 31 May, in the same bill table layout as Outstanding. Each view has its own totals. Missing or invalid delivery dates appear in a separate on-demand view when present.

Payment and delivery remain separate: an unpaid or undelivered bill stays outstanding; paid bills show zero amount due. Cancelled and fully settled/delivered bills remain excluded. This reporting change does not modify existing bills, dates, balances, or wallet records.

## Manager growth dashboard

Before: operational totals in Store pulse. Now: aggregate business growth charts compare the latest 15 calendar days (including today so far, Hyderabad date) with the preceding 15 days. They are available on a dedicated staff-only Insights page, linked from Home, and are not loaded or calculated by Reports. Refresh insights reloads the snapshot. The overview never renders customer names, phone numbers or bill identifiers.

- A 30-day daily sales graph separates saved Online and Walk-in order types; other/missing channels remain explicit. Zero-sales dates are included. Daily figures can be expanded.
- New versus repeat compares unique customers and their sales share per period. New means the first recorded non-cancelled bill is in that period; repeat means an earlier bill exists. Multiple orders do not count a customer twice. Available history determines classification.
- Channel volume, full sales value and average bill compare both periods. Sales are after discounts/express charges and before wallets/advances, not cash receipts.
- Service mix allocates bill value proportionally across line values, reconciling to the bill to the paise. Service IDs/canonical names group quantity variants. Top five services plus the remaining services combined are shown.
- Weekday demand uses average bills per actual weekday occurrence in each 15-day period, including zero-order dates.
- Early retention measures a second non-cancelled bill within 15 days of the first. It compares two older 15-day acquisition cohorts with complete follow-up: days -29 through -15 versus -44 through -30, relative to today. Recent cohorts are excluded; an empty cohort has no rate.

Cancelled bills and future-dated bills are excluded. Invalid/missing bill dates are counted in a warning. Undefined percentage growth (zero previous sales) is labelled as no baseline. Existing billing records, outstanding date scopes, credentials and report controls are unchanged.

Historical invalid amounts do not block Reports. Only the displayed 30-day bills need sales calculations; older dated bills still establish customer history. Invalid amounts inside that window are excluded from monetary aggregates with an explicit incomplete-sales warning. Bill counts and customer classifications remain intact; channel average bill values divide by the count of valid-valued bills. Stored records are never corrected by the analytics.

Insights navigation/mobile update: Home now has an Insights button to /insights. Refresh stays on /insights, with Home navigation back. On phones the page uses stacked panels, 44px minimum navigation targets, safe-area padding, compact channel comparison cards, and horizontally scrollable charts/tables. Layout checked at 360px and 390px in browser preview frames using synthetic data. No app package or AWS deployment was performed; a hosted WebView app needs the website deployment to receive these changes.

## Report action position

Before: Paid/Delivered actions replaced a long report with a short loading message, collapsing the document and moving desktop users upward. Now: action refreshes keep the existing report visible until new totals and rows arrive, retain expanded customer groups and table horizontal position, and restore a visible bill anchor after rendering. If a settled row disappears, the surrounding report remains in view. Errors leave the prior report visible.

Action buttons now read Paid and Delivered, with rounded colour-coded styling, keyboard focus indicators, and a disabled/busy state during the request. Their accessible labels still describe the action. Existing payment/delivery endpoints and business rules are unchanged. Desktop checks used a 75-bill disposable report; no real bill status was modified.

## Laundry-themed Home

Home now has self-contained laundry artwork, a warm cream/green palette, subtle floating bubbles, and navigation cards. Billing remains first and Insights second; all seven existing destinations remain available. Phone navigation uses two columns with Expense Types across the last row. No external fonts, images or JavaScript are required for the decoration. Animation respects reduced-motion settings and links have visible keyboard focus. Business data and billing behaviour are unchanged.

## Reports visual design

Reports now has a lavender/coral/golden paperwork illustration, bold introductory heading and pastel report panels, distinct from the laundry-themed Home page. On desktop, Sales spans the tools grid above two paired rows; phone panels stack vertically. Existing forms, control IDs, report scopes, status actions and position-preserving refresh remain intact. Panel headings are native buttons for keyboard activation. Decorative movement respects reduced-motion preferences. No customer information or fabricated statistics is introduced by the illustration. Local browser checks covered the default desktop layout, 390px phone fit and loading Outstanding from the new panel.

## Garment tags

See [GARMENT_TAGS.md](GARMENT_TAGS.md) for the synthetic demo, 37 × 50 mm taffeta label preview, TSPL output, mock/store agent, recovery semantics and hardware checklist. Tagging defaults off and requires explicit table initialization/configuration for a real database. Do not run demo/test schemas against a business database.


## Interactive Insights

Open Insights, choose dates/comparison and an analysis, then Run analysis. Date shortcuts cover today, 7/30 days, this/last month and year-to-date. Customize channel, service, new/existing customers, payment/delivery status, invoice/scheduled-delivery date, membership lines, daily/weekly/monthly buckets, metric and 15/30/60-day retention. Ranges are limited to 366 days. Comparison supports the preceding equal-length period, last year's dates, custom earlier dates or none. Service tables include comparison sales.

Tap trend bars, service/channel/segment/status links or View matching bills to inspect the filtered invoices, 50 per page. Open invoices retain a Back link to the analysis. CSV exports the matching selection (and drilled date bucket), with text formula protection; it includes customer names and is staff-only. Overview aggregates do not expose customer names. Up to ten named views can be saved per browser; dates remain fixed. URLs can also be bookmarked.

Sales use saved invoice totals after discount/express charges and before wallet/advance. Service and membership-line filters allocate bill value proportionally; money due remains the whole outstanding amount on matching bills. Membership top-ups can be excluded to avoid counting wallet funding as garment revenue. Cancelled/future invoices are excluded. Payment/delivery statuses are current, not historical. Scheduled delivery dates do not prove actual handover. Invalid values are flagged, not corrected. New/repeat classification uses the full non-cancelled invoice history before filters. Retention includes only mature cohorts and measures the second invoice across any service/channel. No business data is changed.

### Customer portal staff view

When configured, Customers shows a **View customer portal** POST button. It uses
existing staff authentication and CSRF checks, then posts a signed, single-use,
60-second customer-scoped handoff to the portal. It does not add a separate staff
login page. Configure `FT_PORTAL_ORIGIN` (HTTPS, or loopback HTTP locally) and
`FT_PORTAL_HANDOFF_SECRET` (32+ characters) or `FT_PORTAL_HANDOFF_SECRET_FILE`.
The portal must share the key, trust the billing origin, consume tickets once
and enforce read-only staff sessions. No business database migration is needed.
The feature stays hidden when the origin/key is unconfigured. Never commit the
shared secret. The local review uses an isolated database copy on port 8087;
production deployment is not part of this change.

### Production manager-review release — 13 December 2026

The customer dashboard is hosted under the existing authenticated billing domain
at `/customer-portal/`. Enable it with `FT_PORTAL_STAFF_ENABLED=1` and
`FT_PORTAL_ORIGIN=https://sta.freshthreadslaundry.co.in/customer-portal`.
When a separate handoff secret is not configured, a dedicated signing key is
derived from the existing server secret without changing it. Staff handoffs
also bind to the current billing session. Sessions and consumed-ticket audit
records live in private `instance/customer-portal/` SQLite files shared by the
Gunicorn workers, separate from the business database.

Production serves account assets only after staff authentication and a valid
customer handoff. There is no customer login page or MSG91 endpoint in this
release. Profile updates are blocked; account data is read from the live database
through read-only connections. The public Netlify website is not deployed or
modified. The dashboard retains the two-card engagement layout and three-hour
threshold for displayed estimates.

Deployment backup and rollback tooling are on AWS under
`/home/ec2-user/freshthreads-deployments/staff-portal-20261213/`. The backup uses
SQLite's online backup API and preserves affected source and private settings.
Rollback restores application files and the feature-flag service drop-in; it
intentionally does not restore the business database, avoiding loss of bills
created after the backup. Run `python3 .../rollback.py` only when reverting this
release is intended.

## Bank statement matching

Staff can open **Home → Bank Matching** or the link on Reports and upload an
original bank **PDF** (or `.xls` / `.xlsx` export). For Excel, the first worksheet must contain Date,
Remarks/Narration and Credit/Deposit columns; Debit and Reference/UTR are optional.
Selecting a file immediately inspects its dates without querying the billing
records, fills **From/To** with the whole statement's earliest/latest dates, and
allows edits before **Compare**. Blank dates also default to the full statement.
Uploads are limited to 5 MB, 10,000 rows, 100 columns and 500 selected credits;
date inspection supports a larger credit count so staff can narrow the period.
Original uploads are processed in memory and are not saved by the application.

Text-based PDFs with the supported bank table layout (Date/Value Date,
Particulars, Reference, Type, Debit, Credit, Balance) are read with `pypdf`.
The web-export layout (Date, Value Date, CHQ, Remarks, COD, Debit, Credit, Balance)
uses visible table-cell boundaries via `pdfplumber`, including blank amount cells
and vertically centred dates beside multiline narrations.
Wrapped narrations, amount cells on continuation lines and transaction blocks
across page breaks are combined before reading monetary columns. The parser
checks debit/credit direction, adjacent running balances and any printed totals.
It rejects unreadable/ambiguous rows instead of guessing. Small footer differences
consistent with rounding are shown as warnings only when running balances
reconcile; matching always uses individual printed transaction amounts. PDFs
are limited to 50 pages and bounded expanded content/text sizes. Scanned,
partially unreadable, password-required and unsupported layouts are rejected.
An encryption flag alone is not treated as a password requirement: PDFs that
authenticate with the standard empty opening password are read normally. No
password guessing or removal is performed.

PDF page/transaction provenance is retained in match details and CSV exports.
UPI references remain unchanged across PDF and Excel imports, so duplicate
receipt protection also applies when the same UPI payment is reuploaded in a
different format. No PDFs are saved to the server or sent to an external service.

Only unpaid, non-void bills with a positive pending balance, a bill date on or
after **1 October 2026**, and no later than the receipt date can be suggested.
The cutoff applies before individual/combined matching and confidence scoring;
older bills cannot be paid using a previously issued bank-matching suggestion.
This does not change historical bills or the separate outstanding report. Paid bills are excluded from both
individual and combined suggestions. Receipts previously applied through this
feature are excluded, preventing their reassignment to another pending bill.
Results start from every non-void outstanding bill with a positive balance dated
on or after 1 October 2026, including bills with no matching statement credit.
The From/To fields filter statement payments, not the outstanding bill list.
Paid bills never appear. Unmatched bills retain View Bill and delivery actions;
Mark Paid requires a supported payment suggestion.

Results use a compact table: bill customer name (with bill numbers), account name
from the statement, final bill amount, bank paid amount, confidence, Mark Paid, Mark
Delivered and View Bill. At mobile widths the first seven columns fit the screen;
View Bill is reached by horizontal scrolling. Confidence filters are **High
(>85%)**, **Medium (70–85%, inclusive)** and **Low (<70%)**. A separate **No match** filter shows bills without a supported statement payment.
Each bill initially shows its highest scoring payment in the selected filter;
the name cell expands alternative payments. All supported bill suggestions are
retained, including those beyond the previous 20 suggestions per receipt.
A receipt may appear against more than one bill; it is not allocated until
confirmed. Combined-payment actions explicitly identify every bill being settled. Tapping a confidence score shows its estimated range,
evidence, current pending balance, date and bank reference. CSV exports all
suggestions matching the active confidence/search filters, including alternatives,
with formula-like text neutralized for Excel.

The matcher retains the existing heuristic scores, normalized names/substrings,
spelling variants, exact amounts, small differences, and combinations of up to
four of a named customer's 12 latest pending bills within 90 days. Scores/ranges
are not statistical probabilities. Dates without bank times cannot establish
intraday ordering. Repeated payer credits remain separate.

Review and confirm each **Mark Paid** or **Mark Delivered** action. Mark Paid
fully settles bill status; it does not record a partial payment or turn excess
money into wallet credit. Amount differences and weak name evidence require a
review note. Because paid bills leave this pending-only list, the payment
confirmation offers an optional, unchecked **Also mark Delivered** checkbox. If
selected, both changes are atomic and the choice is included in the audit note.
Without it, payment leaves delivery status unchanged. Separate delivery actions
use the existing staff endpoint and leave payment pending.

Confirmed applications are audited in `bank_reconciliation_receipts` and
`bank_reconciliation_allocations`, including actor, reference, amount, bill IDs,
prior dues and review note. Tables are created on first explicit payment action.
Signed proposals expire after an hour; the server rechecks bills atomically and
prevents receipt reuse across staff sessions/reuploads. Manual payment actions
outside this feature do not establish a bank-reference link.

Production deployment requires explicit signoff under AGENTS.md/DEPLOYMENT.md.
For the AWS Nginx proxy, the existing route-specific upload limit script is
`deployment/bank_matching_upload_limit.py`; both date inspection and comparison
use the same analysis endpoint. The proxy permits 6 MB of multipart data, while
the application enforces a 5 MB statement-file limit.
