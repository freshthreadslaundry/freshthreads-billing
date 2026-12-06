# Garment tags: local development and store printing

Tagging is integrated into the existing Flask/SQLite application. No production infrastructure was changed. The existing database, private settings, passwords and financial workflow were preserved. The earlier `garment-tagging-prototype` is a separate 25 mm experiment; this module uses separate `tag_*` tables and a 37 × 30 mm profile. It does not migrate experimental IDs or use that experimental database.

## Test without a printer

Use the current virtual environment, or install `requirements-dev.txt` into a Python environment as described in README. There are no new package dependencies. All commands run from the billing project directory.

```sh
source .venv/bin/activate
python tag_demo.py init
python tag_demo.py serve
```

Open http://127.0.0.1:5003. Demo username: `demo`; password: `local-label-demo`. The launcher creates/uses only `tag-demo/demo.db`, a separate synthetic database; `init` refuses to overwrite it. Fixed demo credentials/token are for loopback use only and must never be used for AWS/store access. `serve` binds only to loopback. Never run `configure.py` to set up this demo.

Save ten shirts, or mixed lines such as 7 pieces of Wash and Fold KG plus 3 shirts. The saved invoice offers **Preview Tags** and **Print Tags**. Its first job is already queued automatically. Print Tags reuses outstanding work; it does not add another batch while an invoice job is pending/claimed/authorized. Preview shows every tag and allows an explicit whole-invoice or individual reprint. Each rendered form has an idempotency key, so resubmitting the same request cannot add duplicate work. A deliberate new reprint action creates another job referencing the same garment IDs. Preview refresh shows current job status.

In a separate terminal:

```sh
export FT_TAG_AGENT_TOKEN=local-demo-agent-only
python tag_agent.py --server http://127.0.0.1:5003 \
  --journal tag-demo/agent.sqlite --mode mock --target tag-demo/mock-output --once
```

Omit `--once` to poll continuously. Mock mode writes binary `.tspl` output files and acknowledges `mock_completed`; it never contacts a printer. Repeated runs with the same journal are safe. Each job also has a **Download TSPL** action. These are binary printer command streams, not text files or PDFs: do not open/save them through a text editor or send them to an unvalidated device. Preview images and TSPL use the same raster renderer.

The renderer includes Fresh Threads, invoice number, sequence/total, the current catalog's combined garment/service description. The UUID does not appear as a long printed text string. Mixed bill lines preserve their individual descriptions. Existing weight-based billing records the piece count in `bill_items.items`; the tag generator uses that count rather than kilograms. Label count equals the invoice Total Items: every saved bill line contributes its stored `items` count, without category exclusions or service-name/quantity inference. This includes any subscription or other line counted by the invoice. Invalid negative, missing or non-integral stored item counts block printing for review rather than generating a partial set. Existing incomplete tag sets are blocked without replacing IDs. The label description wraps to three lines and visibly abbreviates longer descriptions; the full description stays stored and appears in image alternative text. Weight-based lines do not contain individual garment types beyond what staff entered in the invoice, so the system does not invent them.

## Configuration (not enabled on the existing database)

Tagging is disabled by default. `tag_demo.py` enables it only for synthetic data. For a future separately approved installation, stop invoice writes and back up the configured database with SQLite's backup API before adding tables. Explicitly run:

```sh
python -m flask --app app tags-init
```

This adds tables only; it does not backfill or print historic invoices. Do not point the demo launcher at the business database. Configure private `instance/config.py` as follows only when ready:

```python
TAGS_ENABLED = True
TAG_AGENT_ID = 'hyderabad'
TAG_AGENT_TOKEN_HASH = '<SHA-256 hex digest of a strong random per-store agent token>'
TAG_PROFILE = {
    'width_mm': 37, 'length_mm': 30, 'dpi': 203,
    'speed': 2, 'density': 8, 'cutter': False,
}
```

Environment alternatives: `FT_TAGS_ENABLED=1` and `FT_TAG_AGENT_TOKEN_HASH`. Existing private config values take precedence for these defaults. The token itself belongs only in the agent's `FT_TAG_AGENT_TOKEN` environment or a private service credential file. Generate a random token with at least 32 random bytes; store only its SHA-256 digest on Flask. Do not commit tokens, journals or settings. Rotate/revoke by replacing the server hash; revoke and stop an old agent before replacing it. The current implementation supports one configured store identity/token, appropriate to the single Hyderabad store; it is not multi-tenant.

The supported software layout range is 30–100 mm across the head, 30–130 mm feed length, 203/300 dpi, 1–6 inches/second and density 0–15. These are renderer validation limits, not a promise of device/media compatibility at every setting. The TE210 profile defaults to 203 dpi. Continuous, non-adhesive taffeta plus a supplier-matched wash-care resin ribbon is the target. Speed/density require material testing. Cutter defaults off. Enabling `cutter=True` produces `SET CUTTER 1`; otherwise every job explicitly disables the cutter so a previous device setting is not inherited. The stream selects continuous mode with `GAP 0 mm,0 mm`, thermal transfer, page geometry and a monochrome BITMAP per label, with one print command per garment. It adds no decorative solid backgrounds. Feed length determines most continuous-ribbon consumption; reducing ink coverage alone does not imply equivalent ribbon savings. The text-only layout now uses a 30 mm pitch, reduced from 50 mm (40% less tape length per tag). Confirm this pitch and cutter offsets on the actual hardware.

Jobs freeze the profile, TSPL bytes and checksum at queue time. Existing downloads/dispatch never change after a configuration edit. Preview images show the **current configured profile**; if profile settings change after queuing, use a new explicit reprint to apply them. Keep one validated profile during normal operation.

## AWS-to-store architecture

The server exposes three narrow bearer-authenticated, JSON-only POST endpoints under `/api/tag-agent/`: claim, authorize and result. They do not use or accept a browser session as authorization; browser Origin/Fetch headers are rejected. The credential only authorizes the agent workflow, not staff data APIs. All staff previews, downloads, reprint and recovery forms retain existing login, origin and CSRF protection. Customer invoice/token endpoints have no tag access.

The store computer makes outbound HTTPS requests to Flask using certificate verification; redirects are refused, and plain HTTP is accepted only for loopback testing. No agent HTTP server, router forwarding or public printer port is needed. Protect the server with its existing HTTPS reverse proxy. Keep the device on the store LAN or connected by USB through the local OS print queue. No AWS settings, firewall rules, service credentials or infrastructure have been created or modified here.

SQLite transactions atomically store new label snapshots and their initial job alongside a successfully saved invoice. Label/rendering errors roll back only to a label savepoint, preserving the existing invoice/payment operation, logging the failure and showing a recovery notice. If tags could not be prepared, use Prepare / recover on the invoice. The explicit CLI below prepares *all* missing non-cancelled historic invoices and queues them, so do not run it casually on a business database:

```sh
python -m flask --app app tags-reconcile
```

This is a recovery tool, not an automatically enabled production backfill. Existing IDs are never regenerated. Discount/payment edits preserve tags; changing garment IDs, counts, quantities or descriptions after preparation blocks further printing and retains old IDs for review. Cancelled or changed invoices are rejected at claim and again at authorization immediately before sending. A cancellation during the final physical send cannot retract bytes already accepted by the printer; staff must remove/inspect any output.

## Retry and failure semantics

- A transaction claims one job for the configured store. Claims use durable random request keys; a lost response can be retrieved with the same key. Only one unresolved claim is allowed per store. Claims never expire back into the queue automatically.
- The agent uses a private SQLite journal with synchronous durable commits and an OS file lock. Keep one agent/journal per store, on persistent local storage. Do not delete, clone or restore an older journal while printing is in flight.
- Before dispatch, it verifies the payload checksum and checks authorization/cancellation. Before touching a printer, it durably records sending intent. After a crash in that phase, it reports `uncertain` and does **not** resend bytes.
- After sending, it durably records the outcome before acknowledging. Retrying a lost acknowledgement only resubmits that result; it never reprints the payload.
- `failed` means a preflight/validation failure prevented dispatch. `uncertain` means some or all labels may have been transmitted. `submitted` means the OS or TCP connection accepted the output; it does not prove the fabric printed, cut or was collected. `mock_completed` is software simulation only.
- Offline server requests leave the journal intact and retry. Offline/failed physical sends conservatively become uncertain. There are no automatic physical retries. Staff inspect output and choose an explicit reprint, preserving IDs.
- If the store journal is permanently lost, stop every agent process and inspect the device/spooler first. The staff recovery form marks a claimed/authorized job uncertain. Start with a new journal only after review; then explicitly reprint needed garments. Never run recovery against an active agent or retry spooler work and application work simultaneously.

This prevents duplicate sends on ordinary network retries with the intact journal. It does not promise exactly-once physical printing across disk loss, spooler/device recovery, copied agents or operator reprints. No software can retract or reliably distinguish partial physical output after a connection loss without device-specific evidence.

## Connecting hardware later

Physical modes are isolated in `tag_agent.HardwarePrinter`; mock remains default. Both require `--hardware-validated`, and jobs with cutter enabled additionally require `--cutter-validated`:

```sh
# USB printer via a locally installed raw CUPS queue on Mac/Linux
python tag_agent.py --server https://YOUR-STAFF-HOST \
  --journal /PRIVATE/PERSISTENT/agent.sqlite \
  --mode cups --target FreshThreadsTags --hardware-validated

# Printer on a private store LAN; no public listener or port forwarding
python tag_agent.py --server https://YOUR-STAFF-HOST \
  --journal /PRIVATE/PERSISTENT/agent.sqlite \
  --mode tcp --target 192.168.1.50 --hardware-validated
```

These are examples, not executed installation commands. CUPS uses `lp -o raw` without a shell; confirm the actual OS queue passes TSPL bytes unchanged. New macOS/CUPS versions may restrict raw queues; test before committing to that transport. TCP accepts only an explicit private IP and uses port 9100 locally. Direct Windows USB spooler support is not implemented; a Windows store computer can use private-LAN TCP, or needs a vendor-supported raw Windows spooler adapter. The module is small and does not change job identity or the server protocol. Device status polling, automatic Windows service/LaunchAgent installation, thermal calibration and cutter offsets are intentionally pending hardware validation.

## Manufacturer references and hardware checklist

The [TSC TE200-series datasheet](https://fs.tscprinters.com/system/files/te200_en_datasheet_web_20251030.pdf) lists TE210 TSPL-EZD support, continuous media, thermal transfer and a dealer-option guillotine cutter. This confirms a command-language candidate, not that a standard cutter can reliably cut washable fabric. Refer to the [current TE200-series manual](https://fs.tscprinters.com/system/files/31-0650003-00_te200_user_manual_en_c.pdf) and [TSC TSPL/TSPL2 programming manual](https://fs.tscprinters.com/system/files/31-0000001-00_tspl_tspl2_programming_3_0.pdf) for media loading, command syntax, raster polarity and cutter settings. Verify exact model/firmware and accessory specifications with the supplier.

Before purchasing or enabling physical mode:

- [ ] Obtain written approval for the exact non-adhesive washable taffeta, resin ribbon, 37 mm width, 30 mm feed length, thickness, winding, ribbon/core sizes and TE210/accessory combination.
- [ ] Demonstrate our TSPL on actual tape, not adhesive labels or paper. Confirm the raw driver/transport, 203 dpi raster, bit polarity, direction, margins, ribbon sensor and correct physical dimensions.
- [ ] Inspect text including longer garment/service descriptions. Test single labels, ten mixed garments and 100 consecutive labels without feed drift.
- [ ] For automatic separation, demand a compatible textile cutter demonstration and written fabric warranty. Confirm full cut after every label, cut position, no fraying, jams, stuck tags or unwanted blank feeds. Otherwise no manual-cut workflow has been validated.
- [ ] Perform the actual wash/dry/steam/press/dry-clean cycles and confirm resin/taffeta durability, attachment method and readability. Staff still attach tags manually.
- [ ] Disconnect server/printer before and during sends, exhaust ribbon/tape, jam cutter, restart agent and power-cycle printer. Verify partial-output handling and no automatic resend; compare IDs on explicit single/whole-invoice reprints.
- [ ] Test cancellations/garment changes and job recovery with the agent stopped. Record photos, scan results, dimensions, throughput, accessory SKUs and staff approval before purchase or production rollout.

## Validation

```sh
python -m unittest discover -s tests -v
python -m unittest discover -s tests -p test_tag_printing.py -v
```

All tests use disposable synthetic databases. Nine tag tests cover mixed garment counts matching Total Items across all invoice lines, single/whole reprint identity, request replay, concurrent preparation, claim replay, authentication/CSRF, shared bitmap/TSPL output, configuration rejection, cancellation and changed-invoice blocking, label-error isolation, mock dispatch, lost result acknowledgements, restart uncertainty and hardware preflight refusal. The existing route-security regression was extended to substitute the new job-id route parameter. An existing Insights fixture test was made independent of today's date; financial/dashboard application behavior did not change. No physical printer, cutter, OS print queue or production infrastructure has been tested or changed.

Final local validation on 5 December 2026: **83 tests passed in the actual billing checkout** (74 existing tests plus 9 tag tests). A separate synthetic invoice with 7 weight-based pieces and 3 shirts prepared ten preview images. The real outbound agent fetched that job over loopback HTTP, wrote one mock TSPL batch and persisted `mock_completed`. The label image was visually inspected. Interactive browser access was unavailable for this chat, so no browser interaction or physical printer verification is claimed. The demo server was left on loopback port 5003 for review; no polling agent was left running.

Count rule clarified: the invoice’s stored Total Items is authoritative for every line. Preview displays both labels prepared and invoice Total Items; dispatch/reprints reject an incomplete set without reassigning IDs.


## Test on a normal printer first

From an invoice choose Preview Tags, then **Print on Normal Printer — A4 PDF**. The PDF places tags in an A4 grid (up to 32 per sheet at the default 37 × 30 mm size), with light outlines for measuring. In your PDF viewer choose A4 paper, **100% / Actual size**, and disable Fit/Shrink to page. Measure one outlined tag with a ruler. Text artwork is the same raster used for TSPL output. This paper proof does not create another job, mark fabric tags printed, or require the store print agent. Paper tests demonstrate size/layout/readability; textile feeding, resin durability and cutter performance still require the actual hardware.

QR codes removed at staff request. Garment UUIDs remain internal for stable reprints; previews, A4 sheets and newly queued TSPL contain text only. Previously queued job snapshots remain historical output; create a reprint to apply the current layout.


## Two running counts

Each text-only tag now displays both `Bill 04/05` (fourth garment out of five on the invoice) and `Item 01/02` (first garment out of two on that invoice line). Item counts restart at each invoice line, including separate lines for the same garment with different services. They are calculated from the immutable saved label group before selecting any single-label reprint. Reprints preserve both original counts and garment identity. The compact 37 × 30 mm size is unchanged.
