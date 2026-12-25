# 0013 — Reports: a framed viewer with PDF and Excel downloads, no CSV

_Status: **accepted** · 2026-12-25 · Owner request: "all reports must show in an iframe, with PDF and Excel download from there; no CSV anywhere" · Plan: [plan-025](../plan-025/plan.md)_

## Context
Reports were portal pages with their own print CSS and, for some, a CSV download. The owner wants every report to look like a document on screen, to download as PDF and Excel, and no CSV at all. plan-014 adds eight more reports, so the way of building one has to be fixed.

## Decision
**One presenter, four endpoints per report**, each with its own `require_role`:

| Endpoint | Answer |
|---|---|
| `…/<report>/` | viewer: a portal page (`portal/reports/viewer.html`) with Back, PDF, Excel, Print and an `<iframe>` |
| `…/<report>/doc/` | the standalone document (`portal/reports/docs/<name>.html`, no portal shell, no script) |
| `…/<report>.pdf` | the same document HTML, rendered by `integrations/pdf` (WeasyPrint behind a `Protocol`, with a fake) |
| `…/<report>.xlsx` | a workbook built from the presenter's data by `apps.core.xlsx_export`, never parsed from HTML |

- **One HTML source.** The document is rendered without a request, so the frame, browser Print and the PDF get the same markup and `static/portal/css/report-doc.css`. It is responsive: paper on wide frames, cards on narrow ones (D0009).
- **Headers.** Only `doc` responses may be framed: `X-Frame-Options: SAMEORIGIN` and a per-response CSP with `frame-ancestors 'self'`, `script-src`, `connect-src`, `form-action` and `base-uri` `'none'`, and `sandbox allow-same-origin allow-modals`. Every other page keeps DENY / `'none'`. PDF responses send CSP `sandbox`. All four send `no-store, private`; downloads are attachments with `nosniff` and a filename built from safe characters.
- **Sandbox.** The iframe has `sandbox="allow-same-origin allow-modals"` without `allow-scripts`. The parent (`portal/js/report-viewer.js`) sizes the frame, finds a failed load (no `meta[name=report-doc]`) and prints it.
- **PDF fetcher.** It serves only local static files with an allowed suffix from the non-routable base `https://report.invalid/`: no network, `file:`, `data:`, media or path traversal.
- **PDF errors and load.** One render at a time across the workers (a cache lock holding the holder's token, 35 s expiry; a caller waits up to 4 s). The document is built under the lock. A PDF holds at most 500 rows; the Excel file has them all. A busy, missing or failing engine answers a 503 portal page; the log holds class names only.
- **Downloads** are plain loads (`hx-boost="false"`, D0011) without a `download` attribute, so the 503 page shows.
- **Excel.** Money is numbers in € format, dates are dates, text is always a string (never a formula).
- **No CSV.** No `text/csv`, `csv_export` or `import csv` in `apps/`, no "CSV" in templates (`apps/core/tests/test_no_csv.py`). The old `.csv` URLs are 404.

## Recipe for a new report (plan-014)
1. A selector, then a portal presenter with `data()` and `sheet()`. Presenters take `owner: bool` (or the user).
2. `doc`, PDF and Excel are built from **one role-filtered dict**.
3. `templates/portal/reports/docs/<name>.html`, and a viewer template with a date-range `report_tools` block.
4. Routes `reports/<name>/`, `reports/<name>/doc/`, `reports/<name>.pdf`, `reports/<name>.xlsx`, and a menu `path`.
5. A staff-xlsx test with no cost or profit headers or values.
6. Charts are server-side inline SVG (no script runs in the frame).
7. Unit tests for every endpoint × anonymous / customer / staff / owner, and an e2e flow as in `tests/e2e/test_reports_ui.py`.

## Consequences
- Every PC and server that makes PDFs needs Pango (`docs/ops/pdf-windows.md`, the Dockerfile, CI). Without it only the PDF download fails (503).
- WeasyPrint supports less CSS than a browser: blocks, tables and simple flex only.
- The Inter / Playfair subsets have no CJK glyphs.
