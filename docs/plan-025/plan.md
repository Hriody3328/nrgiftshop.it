# Plan 025: Report viewer with PDF and Excel download (no CSV)
Status: built 2026-12-25 · Created: 2026-12-25

Requirement: owner 2026-12-25. "On the order detail page (/portal/orders/NR-2026-000021/) there are two reports, packing slip and receipt. These and ALL reports must show in an iframe, and from there it must be possible to download PDF and Excel. No CSV format anywhere; Excel instead."

Owner decision: PDF engine = **WeasyPrint**. Each Windows dev PC installs MSYS2 + Pango once; production builds it into the Docker image.

## Scope
- **In:**
  - packing slip, receipt, supplier ledger (Reports), and the Tax Free monthly list (owner, for the commercialista; a CSV today);
  - the products export, which becomes an Excel download only: it is a data export, not a document (Q6);
  - the viewer pattern that plan-014 R1–R8 will use.
- **Out:**
  - the shipping label: it is the carrier's PDF, not a report, and Excel makes no sense for it;
  - the storefront "My orders" receipt (Q5);
  - the supplier ledger picker: it is a list, not a report.

## Goal and acceptance criteria
- **AC1 Viewer.**
  - Slip, receipt, supplier ledger and Tax Free month each open as a portal page: the report in a same-origin `<iframe>`, with Back, Download PDF, Download Excel and Print.
  - The page works after a boosted click (no reload, `window.__spa` kept) and on a direct load.
  - The URLs `/portal/orders/<n>/slip/`, `/receipt/` and `/portal/suppliers/<id>/ledger/` stay; they become the viewers.
- **AC2 One HTML source.**
  - The iframe, browser Print and the PDF render the same document template and stylesheet.
  - PDF paper: A4 portrait for slip, receipt and ledger; A4 landscape for Tax Free.
  - Page numbers; table heads repeat on each page; Inter and Playfair fonts and the logo are embedded.
- **AC3 Excel.**
  - The `.xlsx` is built from the same presenter data as the document, never parsed from HTML.
  - It has a header row, frozen panes on list reports and set column widths.
  - Money is numbers in € format, dates are real dates, and text is always a string (never a formula).
  - Each report has its own sheet name and file name.
- **AC4 No CSV.**
  - `tax-free.csv`, `ledger.csv` and `products/export.csv` are removed (404), and `apps/core/csv_export.py` is deleted.
  - No template says "CSV". A test guards this.
- **AC5 Roles unchanged.** Every endpoint (viewer, doc, pdf, xlsx) checks the role of its report:
  - slip and receipt: owner + staff (`PORTAL_ROLES`);
  - ledger and Tax Free: owner only;
  - products export: owner + staff.
  - Anonymous users get a 302 to login; customers get a 403.
  - The receipt's coupon-code rule (only the owner sees the code) is the same in HTML, PDF and Excel.
- **AC6 Headers.**
  - Only the document responses may be framed: `X-Frame-Options: SAMEORIGIN` and CSP `frame-ancestors 'self'`, with `script-src 'none'`. Every other page keeps DENY / `'none'`.
  - PDF and XLSX responses are attachments with a safe filename, `nosniff` and `Cache-Control: no-store, private`.
  - PDF responses also send `Content-Security-Policy: sandbox`.
- **AC7 Adapter.**
  - The PDF engine sits behind `integrations/pdf`: a `Protocol`, a WeasyPrint client and a fake.
  - WeasyPrint is imported lazily, so the suite passes on a PC without Pango.
  - The real-render tests run where Pango exists (CI, Docker smoke) and are skipped elsewhere.
- **AC8 No fetches during PDF render.** The `url_fetcher` serves only local static files on an allowlist: no network, no `file:`, no media, no path traversal.
- **AC9 Errors.**
  - A missing or failing engine gives a 503 portal page with a Back link. The log holds only the exception class (no PII).
  - A frame that fails to load shows an error state with "Reload page".
- **AC10 Mobile first.**
  - At 360 / 390 / 768 / 1280: no horizontal scroll on the page or inside the frame, taps ≥ 44 px, no console errors.
  - Lighthouse mobile Perf ≥ 85 and A11y ≥ 90 on the slip viewer and the ledger viewer.
- **AC11 Docs.**
  - A Windows setup doc.
  - The Dockerfile and CI install the native libraries.
  - The ROADMAP plan-014 row says PDF + Excel through the viewer, no CSV.
  - Decision D0013 records the pattern.

## Approach (and rejected alternatives)
- **Four endpoints per report.** Each report has a presenter (a data dict plus a `Sheet` builder) over the existing selectors, and serves:
  1. **viewer:** a portal page (`portal/reports/viewer.html`) with the toolbar and `<iframe src=doc>`;
  2. **doc:** a standalone HTML document (`portal/reports/docs/<name>.html`, extending `portal/reports/doc_base.html`; no portal shell, no scripts) with frame-able headers;
  3. **pdf:** the same doc HTML string passed to `integrations.pdf.get_pdf_renderer().render(html)`;
  4. **xlsx:** `apps.core.xlsx_export.workbook_bytes([...])` from the presenter data.
- **Same bytes everywhere.** The doc HTML is rendered with `render_to_string(template, ctx)` without a request (no context processors), so the iframe and the PDF get byte-for-byte the same markup.
- **Phone fit: responsive, not scaled.**
  - The base CSS is the paper layout; that is what WeasyPrint (media `print`) and browser print use. `@media screen` adds the sheet look.
  - `@media screen and (max-width: 639px)` (899 px for the 9-column Tax Free doc, `.r-wide`) turns table rows into stacked cards with `td[data-label]::before`.
  - Media queries inside an iframe use the frame's own width, so a 328 px frame at 360 shows cards and a 736 px frame at 768 shows paper.
  - The parent page sizes the iframe to its content height (same origin), so the page scrolls once.
  - This follows D0009: A4 for print, and the same data as a phone-readable page.
  - Paper CSS uses blocks, tables and simple flex only (no grid, no `color-mix`), because WeasyPrint supports less CSS than browsers.
- **Excel library: XlsxWriter** (write-only, fast, keeps types). openpyxl is a dev dependency only, so tests can read the files back.
- **CSV routes are removed, not redirected.** Only our own templates link to them and nothing imports CSV. A `.csv` URL answering with an xlsx would confuse. A tab open from before the deploy gets one 404; the asset-version rule (D0011) reloads it on the next click anyway.
- **Rejected alternatives:**
  - Browser "Save as PDF" only, as today: the owner wants a real download, and print-to-PDF on a phone is clumsy.
  - A scaled A4 preview in the frame on phones: at about 45 % the text is roughly 5 px, which breaks D0009.
  - Headless Chromium: about 300 MB more in the image, plus process management, and the owner chose WeasyPrint. xhtml2pdf was declined by the owner (plain look).
  - Client-side PDF (jsPDF / html2canvas): needs CSP exceptions, gives image-only PDFs and adds heavy JS.
  - Excel from HTML (an HTML table saved as `.xls`): Excel warns about the format mismatch, values lose their types, and there is a formula risk.
  - The viewer as a modal on the detail page: a page has its own URL, so direct load, Back and D0011 work without new modal or history code.
  - Links inside the document handled by the parent: complex, and documents are paper with no links (Q2).

## Layers (D0008)
- **Selectors (existing, unchanged):**
  - `apps.orders.selectors.staff_order_view`
  - `apps.orders.customer_selectors.receipt_view`
  - `apps.orders.portal_selectors.tax_free_month`
  - `apps.stock.selectors.supplier_ledger.ledger_with_cost`
  - `apps.catalogue.selectors.export_rows`
- **Services:** none (read only).
- **Adapter:** `integrations/pdf` (`PdfRenderer` Protocol).
- **Format writer:** `apps/core/xlsx_export.py`. It is a local file format with no I/O, so it needs no Protocol.
- **Portal presenters:** `apps/portal/orders/reports.py`, `apps/portal/stock/ledger_report.py`, `apps/portal/catalogue/export.py`.
- **HTTP helpers:** `apps/portal/reports/http.py`.

## Work packages (no file in two packages)
Order: WP1, then WP2 and WP5a in parallel, then WP3 and WP4 in parallel, then WP5b, then WP6. Build only after the online-badge changes are committed: `apps/portal/orders/views.py`, `urls.py` and `tests/e2e/ops_seed.py` carry them now.

### WP1: engines, helpers, dependencies, ops
- **`pyproject.toml`:**
  - dependencies: `weasyprint>=N,<N+1` (N = current major, checked on PyPI / context7) and `xlsxwriter>=3.2,<4`;
  - dev group: `openpyxl>=3.1` and `pypdf` (reads PDF text in the real-render test);
  - mypy `files`: add `apps/core/xlsx_export.py`, `apps/core/checks.py`, `apps/portal/reports`, `apps/portal/orders/reports.py`, `apps/portal/stock/ledger_report.py` and `apps/portal/catalogue/export.py`.
- **`uv.lock`:** run `.x/.tmp/uvtool/bin/uv.exe add "weasyprint>=N,<N+1" "xlsxwriter>=3.2,<4"`, then `uv add --group dev openpyxl pypdf`.
- **`integrations/pdf/protocol.py`:**
  - `PdfError(Exception)`, and `PdfUnavailable(PdfError)` for a missing engine or native libraries;
  - `PdfRenderer(Protocol)` with `render(html: str) -> bytes`;
  - `BASE_URL = "https://report.invalid/"` (a non-routable host).
- **`integrations/pdf/assets.py`:** `resolve(url) -> Asset(data, mime)`; raises `AssetRefused`.
  - Only scheme `https`, host `report.invalid` and paths under `settings.STATIC_URL` are accepted.
  - The query (`?v=`) is dropped and the path unquoted.
  - Refused: `..`, `\`, NUL, a leading `/` after the prefix, and `data:`, `file:`, `http:`, `/media/` or any other host.
  - Suffix allowlist: `.css .woff2 .woff .ttf .png .jpg .jpeg .webp .svg`.
  - The file is read through `django.contrib.staticfiles.finders.find()` (which uses `safe_join`); size cap 5 MB.
- **`integrations/pdf/weasy.py`: `WeasyPdfRenderer`.**
  - It imports `weasyprint` inside `render()`; `ImportError` / `OSError` become `PdfUnavailable(<class name>)`.
  - It calls `HTML(string=html, base_url=BASE_URL, url_fetcher=_fetch).write_pdf()`; `_fetch` adapts `assets.resolve` to WeasyPrint's fetcher contract.
  - Any engine exception becomes `PdfError(type(exc).__name__)` raised `from None`, so no HTML reaches a traceback.
  - It offers `available() -> bool` for the system check.
- **`integrations/pdf/fake.py`: `FakePdfRenderer`.** Class-level `rendered: list[str]`, `reset()` and `fail: type[PdfError] | None`, the same as `FakeMailClient.sent`. It returns `b"%PDF-1.7\n%fake\n"`.
- **`integrations/pdf/__init__.py`:** `get_pdf_renderer()` reads `settings.PDF_RENDERER` (`import_string`) and refuses the fake unless `PDF_FAKE_ALLOWED`.
- **`apps/core/xlsx_export.py`:**
  - API:
    - `Col(header, kind="text"|"int"|"money"|"date"|"datetime"|"bool", width=14)`;
    - `Info(rows)` (kind inferred from each value);
    - `Table(cols, rows, total=None, freeze=True, autofilter=True)`;
    - `Sheet(name, blocks)`;
    - `workbook_bytes(sheets, *, title) -> bytes`;
    - `safe_sheet_name()` (at most 31 characters, none of `[]:*?/\`);
    - `XLSX_MIME`.
  - Workbook options: `in_memory`, and `strings_to_formulas`, `strings_to_urls`, `strings_to_numbers` all False.
  - Text goes through `write_string` only. A `quote_prefix` format is used when it starts with `= + - @ \t \r \n` or the full-width `＝ ＋ － ＠`. Text is cut at 32 767 characters.
  - Money: `write_number(float(Decimal))` with `'#,##0.00 [$€-410];-#,##0.00 [$€-410]'`.
  - Dates: `write_datetime` with `dd/mm/yyyy`. Datetimes are localtime made naive, with `dd/mm/yyyy hh:mm`.
  - None is written blank; booleans as "Yes" / "No".
  - The header row is bold with a bottom border. The first frozen table freezes below its header. Autofilter covers each table, and a blank row separates blocks.
  - Properties: title and author "NR Gift Shop", never a user's name.
- **`apps/core/checks.py`** (registered in `apps/core/apps.py` `ready()`):
  - `core.E001`: `PDF_RENDERER` is the fake outside the test settings;
  - `portal.W001` (tag `deploy`): WeasyPrint cannot load.
- **`config/settings/base.py`:** `PDF_RENDERER = "integrations.pdf.weasy.WeasyPdfRenderer"`, `PDF_FAKE_ALLOWED = False`, and the `weasyprint` and `fontTools` loggers at ERROR.
- **`config/settings/test.py`:** the fake renderer and `PDF_FAKE_ALLOWED = True`.
- **`.importlinter`:**
  - add `weasyprint` to `no-sdk-outside-integrations`;
  - only `apps.core.xlsx_export` imports `xlsxwriter`;
  - `integrations.pdf` is imported only by `apps.portal` and `apps.core`.
- **`docker/Dockerfile`** (dev and prod stages):
  - `apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fontconfig fonts-dejavu-core`, then `fc-cache -f`;
  - prod smoke step before `USER app`: `python -c "from weasyprint import HTML; assert HTML(string='<p>ok</p>').write_pdf().startswith(b'%PDF')"`;
  - check the package names against the image's Debian release.
- **`.github/workflows/ci.yml`:** install `libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0` in the checks job and the e2e job.
- **`docs/ops/pdf-windows.md`** (new):
  1. Install MSYS2 (default `C:\msys64`).
  2. In the "MSYS2 UCRT64" shell, run `pacman -S mingw-w64-ucrt-x86_64-pango`.
  3. Run `setx WEASYPRINT_DLL_DIRECTORIES "C:\msys64\ucrt64\bin"` and restart VS Code and the terminals. A `.env` line also works, because `config/env.py` loads it.
  4. `uv sync`.
  5. Check that `python -c "import weasyprint"` works and that `pytest tests/integrations/test_pdf.py -k real -rs` passes (not skipped).
  - Troubleshooting: "cannot load library 'gobject-2.0-0'".
- **`README.md`:** one setup line that points to `docs/ops/pdf-windows.md`.
- **Tests:**
  - `tests/integrations/test_pdf.py`:
    - fetcher allow and refuse cases;
    - the lazy import (importing `integrations.pdf.weasy` leaves `weasyprint` out of `sys.modules`);
    - `OSError` becomes `PdfUnavailable`;
    - the fake gate;
    - a real render, skipped without Pango: output starts with `%PDF-`; the fetcher served css, woff2 and the logo; `http://127.0.0.1:9/x.png` and `file:///etc/passwd` are refused without I/O; the `pypdf` text holds the reference.
  - `apps/core/tests/test_xlsx_export.py` and `apps/core/tests/test_pdf_checks.py`.

### WP2: shared viewer and document shell
- **`apps/portal/reports/__init__.py`.**
- **`apps/portal/reports/http.py`:**
  - `render_doc_html(template, ctx)`, rendered without a request;
  - `doc_response(html)`: sets `response._csp_config = doc_csp()` and `X-Frame-Options: SAMEORIGIN`, then `protect(form=False)`;
  - `doc_csp()`: a deep copy of `SECURE_CSP` with `frame-ancestors 'self'` and `script-src`, `connect-src`, `form-action`, `base-uri` all `'none'`, built per request like `apps/payments/csp.py`;
  - `pdf_response(html, *, filename, back_url)`: on `PdfUnavailable` / `PdfError` it renders `portal/reports/pdf_failed.html` with status 503 and logs the class name only;
  - `xlsx_response(data, *, filename)`;
  - `safe_filename(*parts, ext)`: only `[A-Za-z0-9._-]`, at most 100 characters, through `content_disposition_header`;
  - `viewer_context(...)`.
- **`templates/portal/reports/viewer.html`:**
  - extends `portal/base.html`; blocks `report_tools` (filters) and `report_note`;
  - `<iframe id="r-frame" class="r-frame" data-report-frame src="{{ report.doc_url }}" title="{{ report.title }}" sandbox="allow-same-origin allow-modals" referrerpolicy="same-origin">`.
- **`templates/portal/reports/doc_base.html`:**
  - `<meta name="report-doc" content="1">`;
  - `storefront/css/fonts.css` and `portal/css/report-doc.css`;
  - a brand header (logo and shop name) and `{% block doc %}`;
  - no script, no inline style.
- **`templates/portal/reports/pdf_failed.html`.**
- **`templates/portal/partials/icon.html`:** new `printer` and `sheet` icons.
- **`static/portal/css/reports.css`:** the viewer chrome.
- **`static/portal/css/report-doc.css`:** the paper.
  - `@page { size: A4; margin: 14mm 12mm 16mm; @bottom-right { content: counter(page) " / " counter(pages) } }`;
  - a named `landscape` page;
  - `thead { display: table-header-group }` and `tr { break-inside: avoid }`;
  - `color-scheme: light`;
  - the screen and phone rules from Approach.
- **`static/portal/js/report-viewer.js`:** starts on `htmx:load`.
  - On the frame's `load`, or at start when it is already complete and not `about:blank`:
    - with the `meta[name=report-doc]` marker present: set `data-state="ready"`, then size the frame to `documentElement.scrollHeight`, again after `fonts.ready`, and again on a debounced resize;
    - with no marker, or when the frame throws: `data-state="error"`.
  - After 20 s without a load: `data-state="error"`.
  - Print stays disabled until the state is ready. The height is set through CSSOM.
- **`static/portal/js/print.js`:** a `[data-print][data-print-frame]` button prints the frame (`contentWindow.focus(); contentWindow.print()`); otherwise it calls `window.print()` as now.
- **`templates/portal/base.html`:** loads `portal/js/report-viewer.js` (defer).
- **Tests: `apps/portal/tests/test_report_http.py`.**
  - doc headers, and that a normal portal page still sends DENY / `'none'`;
  - PDF and XLSX headers;
  - the 503 page;
  - caplog holds no HTML and no names;
  - `safe_filename`.

### WP3: order documents and the Tax Free list
- **`apps/portal/orders/reports.py`** (new):
  - `slip_data(number)`: the context moved out of today's `order_slip`; and `slip_sheet(d)`;
  - `receipt_data(number, *, owner)`: today's `order_receipt` context, including the `order_code_for_viewer` rule; and `receipt_sheet(d)`;
  - `parse_month(raw)`: moved from `views_tax_free._month_of`, with its year bound kept;
  - `month_nav(year, month, today)`;
  - `tax_free_data(year, month)` and `tax_free_sheet(d)`.
- **`apps/portal/orders/views_reports.py`** (new):
  - `order_slip` (the viewer), `order_slip_doc`, `order_slip_pdf` and `order_slip_xlsx`;
  - the same four for the receipt;
  - each with `@require_role(*PORTAL_ROLES)` and `@require_GET`.
- **`apps/portal/orders/views.py`:**
  - delete `order_slip` and `order_receipt`;
  - `_tax_free_csv_links` becomes `_tax_free_links` (viewer URLs), and the context key `tf_csv` becomes `tf_links`.
- **`apps/portal/orders/views_tax_free.py`:**
  - delete `tax_free_csv`, `_slash`, `io` and `csv_export`;
  - add `tax_free_report`, `tax_free_doc`, `tax_free_pdf` and `tax_free_xlsx`, each with `@require_role(Role.OWNER)`.
- **`apps/portal/orders/urls.py`:** the new routes. The Tax Free routes come before `orders/<order_number:number>/`.
- **`apps/portal/menu.py`:** Reports > "Tax Free" (`OWNER_ONLY`, path `/portal/orders/tax-free/`) (Q4).
- **Templates:**
  - delete `templates/portal/orders/slip.html` and `receipt.html`;
  - new `templates/portal/reports/docs/slip.html`, `docs/receipt.html` and `docs/tax_free.html`;
  - new `templates/portal/orders/tax_free_report.html` (extends the viewer; the month nav goes in `report_tools`);
  - `templates/portal/orders/list.html`: the link label becomes "Tax Free list for the accountant". These are now plain boosted links, because they lead to pages, not downloads.
- **`static/portal/css/orders.css`:**
  - remove `.o-print*`, `.o-paper*`, `.o-nofiscal*` and the slip/receipt print block;
  - keep `.o-gift-box`, `.o-sum` and `.o-rows-plain` (used by `_lines.html` and `payments/order.html`);
  - `.or-csv` becomes `.or-tf`.
- **Tests:**
  - `apps/portal/tests/test_slip_receipt.py` (rewrite);
  - `test_tax_free_pages.py` (the CSV section becomes xlsx and viewer);
  - `test_placeholder_routes.py`;
  - `test_coupon_fix1.py` (the receipt content is read from the doc URL);
  - any menu test that counts the Reports items.

### WP4: supplier ledger
- **`apps/portal/stock/ledger_report.py`** (new):
  - `_type_label` and `_present` move here;
  - `ledger_data(supplier, date_from, date_to, voided, *, max_rows=1000)`: totals stay range-wide, and a cap note shows when there are more rows;
  - `ledger_sheet(d)`: every row, the old CSV columns, the opening row and a bold total row.
- **`apps/portal/stock/views_supplier_ledger.py`:**
  - `supplier_ledger` becomes the viewer; `LedgerFilterForm`, the date error alert and `protect(form=True)` are kept;
  - add `supplier_ledger_doc`, `_pdf` and `_xlsx`, each with `@require_role(Role.OWNER)`;
  - delete `supplier_ledger_csv`, `_csv_*` and `csv_export`;
  - the doc, pdf and xlsx URLs carry the same validated query string.
- **`apps/portal/stock/urls.py`.**
- **`templates/portal/suppliers/ledger.html`:** extends the viewer, with the filter form in `report_tools`.
- **`templates/portal/reports/docs/supplier_ledger.html`** (new):
  - summary and notes;
  - one table with `data-label` on every cell;
  - allocations shown open and voided rows struck through.
- **`static/portal/stock.css`:**
  - remove `.s-ledger-cards`, `.s-lrow*`, `.s-ledger-table*`, `.s-ledger-sum`, `.s-ledger-tablewrap` and the ledger print block;
  - keep `.s-ledger-filter`, `-dates`, `-void` and `-acts`.
- **Tests:** `test_supplier_ledger_pages.py` and `test_supplier_refund_pages.py`. The CSV tests become xlsx tests with the same meaning.

### WP5: products export and CSV removal
- **WP5a** (after WP1):
  - `apps/portal/catalogue/export.py` (new):
    - `PRODUCT_COLUMNS`: Price and Compare at as money, Weight as int, the three flags as bool;
    - `products_sheet(rows)`.
  - `apps/portal/catalogue/views/products.py`: `product_export` writes xlsx and adds `protect(form=False)` (no-store is missing today).
  - `apps/portal/catalogue/urls.py`: `products/export.xlsx`; the name `product_export` is kept.
  - `templates/portal/products/list.html`: "Export Excel" in all 3 places.
  - Tests: `test_catalogue_export.py`, `test_catalogue_shell.py` and `test_spa_shell.py`.
- **WP5b** (after WP3 and WP4):
  - delete `apps/core/csv_export.py` and its test;
  - new `apps/core/tests/test_no_csv.py`: outside tests there is no `text/csv`, `csv_export` or `import csv` in `apps/`, and no "CSV" in `templates/`.

### WP6: e2e and docs
- **e2e:**
  - `tests/e2e/test_reports_ui.py` (new; flows under Verification);
  - `test_spa_nav.py`: the download is `.xlsx`;
  - `test_orders_ui.py`: the receipt number is read from the frame (`page.frame_locator("#r-frame")`);
  - `test_supplier_refund_ui.py`: the ledger text is read from the frame;
  - `test_mobile_layout.py`: add the ledger and Tax Free viewers;
  - `ops_seed.py`: a Tax Free record on the counter sale, if it is not seeded yet.
- **Docs:**
  - `docs/ROADMAP.md`: the plan-014 row says "PDF + Excel through the plan-025 report viewer (no CSV)"; add a plan-025 row.
  - `docs/decisions/0013-report-viewer-pdf-excel.md` (new) and `docs/decisions/README.md`.
  - `docs/decisions/0011-spa-navigation.md`: "CSV export" becomes "Excel / PDF".
  - `docs/BRD/04-portal.md`, `05-reports.md` and `12-coupons.md`: CSV becomes Excel (owner 2026-12-25).
  - A one-line "superseded by plan-025" note in plan-002 (T15), plan-020 (CSV) and plan-023 (AC7).
- **Recipe for plan-014:**
  - a selector, then a portal presenter (`data()` + `sheet()`), then `docs/<name>.html`;
  - a viewer template with a date-range `report_tools` block;
  - routes `reports/<name>/`, `reports/<name>/doc/`, `reports/<name>.pdf` and `reports/<name>.xlsx`;
  - a menu `path`.

## Data / migrations
None: no model changes, no setting rows, no backfill, nothing destructive.

## URL contract
All endpoints are GET only (anything else gets 405). Anonymous users get a 302 to login. A customer or the wrong role gets 403. An unknown order or supplier gets 404 on every endpoint. Every response sends `no-store, private`.

| Name | Path | Role | Response |
|---|---|---|---|
| order_slip | `/portal/orders/<n>/slip/` | owner, staff | viewer HTML (portal shell) |
| order_slip_doc | `/portal/orders/<n>/slip/doc/` | owner, staff | document HTML, SAMEORIGIN, doc CSP |
| order_slip_pdf | `/portal/orders/<n>/slip.pdf` | owner, staff | `application/pdf` attachment `packing-slip-<n>.pdf`, CSP `sandbox`; 503 page if the engine fails |
| order_slip_xlsx | `/portal/orders/<n>/slip.xlsx` | owner, staff | XLSX attachment `packing-slip-<n>.xlsx` |
| order_receipt / _doc / _pdf / _xlsx | `/portal/orders/<n>/receipt/`, `receipt/doc/`, `receipt.pdf`, `receipt.xlsx` | owner, staff | as above, `receipt-<n>.*` |
| tax_free_report / _doc | `/portal/orders/tax-free/?month=YYYY-MM`, `/portal/orders/tax-free/doc/?month=` | owner | viewer / doc; a bad or impossible month gives this month |
| tax_free_pdf / _xlsx | `/portal/orders/tax-free.pdf?month=`, `.xlsx?month=` | owner | `tax-free-YYYY-MM.pdf` (A4 landscape) / `.xlsx` |
| supplier_ledger / _doc | `/portal/suppliers/<id>/ledger/?from=&to=&voided=1`, `…/ledger/doc/?…` | owner | viewer (with the filter form) / doc |
| supplier_ledger_pdf / _xlsx | `/portal/suppliers/<id>/ledger.pdf?…`, `.xlsx?…` | owner | `supplier-ledger-<id>-<YYYYMMDD>.pdf` / `.xlsx` |
| product_export | `/portal/products/export.xlsx?q=&category=&status=&tag=&ids=` | owner, staff | `products-YYYYMMDD.xlsx`; 400 on bad or too many ids |
| removed | `/portal/orders/tax-free.csv`, `/portal/suppliers/<id>/ledger.csv`, `/portal/products/export.csv` | — | 404 |

## UI
### Viewer (slip, receipt, ledger, Tax Free)
- **States:**
  - **Loading:** a pulse box "Loading report…" (`aria-busy`, min-height 60vh). Print is disabled; the downloads already work.
  - **Error:** "The report did not load. Your session may have ended." with a "Reload page" button (a boosted link).
  - **Success:** the frame at its full content height; Print is enabled.
  - **Empty:**
    - ledger: "No purchases or payments yet" or "Nothing in this range", with "Clear filters" in the tools when filters are set;
    - Tax Free: "No Tax Free records in <Month YYYY>";
    - the PDF and Excel of an empty report still download.
- **360 / 390:**
  - a header with ← (44 px) and the title (the kind label above the number, cut with an ellipsis);
  - filters under the header:
    - ledger: From / To in two columns, the Voided toggle, Apply / Clear;
    - Tax Free: ‹ prev | Month YYYY | next ›, with next disabled for future months; every control ≥ 44 px;
  - the frame at full width; inside it (about 328 / 358 px) the tables become stacked cards;
  - a sticky tools bar above the bottom nav (`bottom: calc(var(--bottom-h) + var(--safe-b))`, the `.sa-bar` look) with 3 equal buttons, each ≥ 44 px: PDF (download icon), Excel (sheet icon) and Print (printer icon).
- **768:**
  - the tools move to the right of the header;
  - the frame is about 736 px and shows the paper layout on a fluid sheet. Tax Free stays as cards below a 900 px frame width.
- **1280:**
  - sidebar plus main, with the tools in the header;
  - the sheet is 210 mm wide (297 mm for Tax Free), centred, with a shadow on a grey background;
  - in the dark theme the chrome follows the theme and the paper stays white.
- **Document phone cards:**
  - **slip:** name and option in bold, SKU small, Qty large on the right, the gift-note box full width;
  - **receipt:**
    - line 1: name / option;
    - line 2: "2 × €12.50" on the left, the line total on the right;
    - the summary in two columns, and the payments as a list;
  - **ledger:** line 1 has the date and type, line 2 the ref and invoice; the ± amount sits on the right with the balance line under it;
  - **Tax Free:** the date and order, then the operator and form number, the state, and the totals.
- **Text size:** 16 px body text in the frame on phones and tablets; 10 pt in the PDF.

### PDF failed page (503)
- A card with "The PDF could not be made. Try again, or use Print."
- Under DEBUG it adds: "PDF tools are not installed on this computer, see docs/ops/pdf-windows.md".
- A Back button (44 px). One column at every width.

### Changed pages
- **Orders list** (Counter tab filter panel): two "<Month YYYY>" links under "Tax Free list for the accountant".
- **Products list:** "Export Excel" in 3 places.
- **Order detail and counter done:** the links are unchanged (same URLs).

## Security
- **Framing:**
  - Only `*_doc` responses get `X-Frame-Options: SAMEORIGIN` and `frame-ancestors 'self'`.
  - The doc has `script-src 'none'` and loads with `sandbox="allow-same-origin allow-modals"` (no `allow-scripts`, so it can never lift its sandbox).
  - Documents have no forms or actions, so being framed offers nothing to clickjack.
- **SSRF and local file reads:**
  - Templates are autoescaped, so gift notes and names stay text.
  - The fetcher allows static files only; the base URL is on `.invalid`. The engine never touches the network.
- **Excel injection:**
  - Text is always written as a string type, with `strings_to_formulas` and `strings_to_urls` off.
  - Dangerous leading characters get a quote prefix.
  - Filenames are built from validated parts only.
- **Caching and headers:**
  - no-store on viewer, doc, PDF and XLSX;
  - `nosniff`;
  - PDF responses send CSP `sandbox`, the same as `order_label_pdf`.
- **Roles:** every one of the four endpoints carries its own `require_role`. Tests cover every endpoint × anonymous / customer / staff / owner.
- **PII:**
  - logs hold the exception class only;
  - no `logger.exception` around the render, because frames would hold HTML with names;
  - PDF and XLSX metadata say only "NR Gift Shop" and the title.
- **DoS:**
  - owner and staff only;
  - doc and PDF are capped at 1000 ledger rows.

## Risks
- **CPU and time:** WeasyPrint takes about 0.3–2 s per document; a 1000-row ledger can take about 10 s (gunicorn timeout 30 s, 3 sync workers). The row cap limits this; measure it in the real-render check.
- **Dev PC without Pango:** PDF downloads answer 503 there, while everything else works and the tests pass (fake plus skip).
- **Fonts:** the Inter / Playfair latin subsets have no CJK glyphs, so those names show as boxes. DejaVu covers latin-ext, Greek and Cyrillic.
- **iOS Safari:** `iframe.contentWindow.print()` may print the top page. The viewer's own print CSS hides the chrome, and the PDF download is the reliable path on phones.
- **Old links:** the CSV URLs are gone, so an old tab gets a 404. The commercialista now gets `.xlsx` with the same columns (Q8).
- **Excel number format:** check that `[$€-410]` displays correctly in Excel and LibreOffice.

## Verification
- **Static:**
  - `ruff check .` and `ruff format --check .`
  - `mypy`
  - `lint-imports` (new contracts kept)
  - `makemigrations --check --dry-run`
  - `manage.py check`
  - on a Pango PC with prod settings: `check --deploy --fail-level WARNING`
- **Unit:** the full suite (separate `TEST_DB_NAME`). It includes:
  - `tests/integrations/test_pdf.py`
  - `apps/core/tests/test_xlsx_export.py`, `test_pdf_checks.py`, `test_no_csv.py`
  - `apps/portal/tests/test_report_http.py`, `test_slip_receipt.py`, `test_tax_free_pages.py`
  - `test_supplier_ledger_pages.py`, `test_supplier_refund_pages.py`
  - `test_catalogue_export.py`, `test_spa_shell.py`
- **Excel read-back with openpyxl:**
  - `"=SUM(A1)"` has data type "s", its value is unchanged, and the quote prefix is set;
  - money is numeric with the € format;
  - dates are dates;
  - the header row is frozen.
- **Real PDF:** on a PC with Pango and in CI, `pytest tests/integrations/test_pdf.py -k real -rs` passes, not skipped.
- **Docker:** `docker build -f docker/Dockerfile --target prod` (runs the smoke step), then import weasyprint in the image.
- **Manual PDF** (Pango PC):
  - slip, receipt, ledger and Tax Free;
  - A4, and landscape for Tax Free;
  - page numbers, and the table head repeated on page 2;
  - fonts embedded and the logo present;
  - the look matches the frame at 1280.
- **Manual Excel:** in Excel or LibreOffice the € amounts sum, dates sort, and a product named `=1+1` shows as text.
- **e2e** (serial): `test_reports_ui.py`, `test_spa_nav.py`, `test_orders_ui.py` and `test_supplier_refund_ui.py`. `test_reports_ui.py` runs at 360 and 1280:
  1. Order detail → Packing slip in place (`window.__spa` kept):
     - the frame holds the order number;
     - `expect_download` gives `.pdf` and `.xlsx` while the page stays;
     - Print with a stubbed `print` in the frame calls the stub;
     - Back returns in place.
  2. Counter done → Receipt → the frame holds the number.
  3. Reports > Supplier ledger → a supplier:
     - the viewer shows; From is set and applied in place;
     - the frame `src` has `from=`;
     - the downloads work.
  4. Reports > Tax Free (owner):
     - the viewer shows;
     - prev month works in place;
     - the empty state shows.
  5. With `**/slip/doc/**` routed to a 500: the error state and Reload are visible.
  6. A layout check inside each frame (no horizontal scroll).
  7. A direct `goto` of each viewer loads the frame.
  - Without Pango the PDF asserts are skipped with a reason; CI runs them.
- **ui-verifier** at 360 / 390 / 768 / 1280, light and dark:
  - slip and receipt viewers;
  - ledger viewer (filters, empty range, a voided row);
  - Tax Free viewer (month nav, empty month);
  - products Export Excel (it downloads, no reload);
  - Lighthouse mobile on the slip and ledger viewers: Perf ≥ 85, A11y ≥ 90.
- **Review:**
  - reviewer + security-auditor (headers, fetcher, injection);
  - an independent adversarial review (architect), because this reads orders, payments and the Tax Free export and changes security headers (CLAUDE.md §6).

## Open questions for the owner (the build uses the default)
- **Q1** Receipt paper: A4 or an 80 mm roll? **Default: A4**, because no receipt printer is known.
- **Q2** The supplier ledger becomes a document: purchase numbers are plain text, with no tap-through. **Default: yes.**
- **Q3** Old CSV links: removed (404), not redirected. **Default: removed.**
- **Q4** "Tax Free" in the Reports menu (owner only)? **Default: yes.**
- **Q5** A PDF download for the customers' "My orders" receipt? **Default: not in this plan.**
- **Q6** Products export: Excel only, with no viewer and no PDF? **Default: Excel only.**
- **Q7** Slip and receipt Excel: one sheet, with the order block on top and no frozen panes? **Default: yes.**
- **Q8** The Tax Free Excel keeps the old CSV's columns? **Default: yes.**
- **Q9** A small logo and the shop name on top of the slip and receipt? **Default: yes.**

## Not verified (context7 was not available to the architect; the implementer checks before building)
- **WeasyPrint:**
  - the current major version and minimum Python;
  - the exact `url_fetcher` contract, and whether `data:` URLs reach a custom fetcher;
  - WOFF2 support;
  - media `print` and flex support;
  - `@page` margin boxes and named pages;
  - WebP images (fallback: `storefront/img/logo.jpg`).
- **Debian package names:** check them for the Docker base image.
- **Windows:** the MSYS2 package `mingw-w64-ucrt-x86_64-pango` and how `WEASYPRINT_DLL_DIRECTORIES` behaves.
- **XlsxWriter:** the workbook options, the `quote_prefix` format and `write_datetime` with naive datetimes. Also check that openpyxl reads `quotePrefix`.
- **Browsers:** whether Chromium and Firefox `print()` work on a sandboxed same-origin iframe with `allow-modals`.

## Review 1: adversarial (architect, 2026-12-25). Binding changes for the build
No blockers. The security design is confirmed: per-response CSP (`response._csp_config`, Django 6.1.4 `middleware/csp.py:18-31`), SAMEORIGIN only on doc responses, the scriptless `allow-same-origin allow-modals` sandbox, and the static-only fetcher. These changes override the sections above.

- **M1 Downloads unboosted.** Every PDF and Excel anchor on the viewers gets `hx-boost="false"`; no `download` attribute, so a 503 page still shows. Otherwise nav.js would fetch the PDF twice. Add a unit test per viewer (as `test_spa_shell.py:80-82`).
- **M2 Frame sizing.**
  - Measure a wrapper (`.r-doc` `getBoundingClientRect().height`), or reset the height before reading, so the frame can also shrink.
  - Re-measure on: iframe `load`; a `ResizeObserver` on the iframe in the parent; timers at 250 ms, 1 s and 3 s; and `fonts.ready` when it resolves.
  - Treat a null `contentDocument` (a DENY page: login, 403, 404, 500) as error.
  - The doc screen CSS uses no `vh` or `%` heights on html/body.
  - Load `reports.css` from `base.html` so the boosted-swap race goes away.
- **M3 Sheet width.**
  - Sheets are `width: 100%; max-width: 210mm` (`297mm` for Tax Free), never a fixed width; `.p-page` caps the frame at about 960 px.
  - Tax Free stays as cards up to the real frame width.
  - ui-verifier also checks 1024 px.
- **M4 Ledger rows.** Default (owner question 10):
  - the viewer and doc keep the 100-row pages, with the page control in `report_tools`;
  - the PDF covers the whole range up to a measured cap;
  - the xlsx has every row.
  - Do not truncate to the oldest 1000.
- **M5 PDF CPU.**
  - One render at a time across workers (`cache.add("pdf-render", 1, 60)` on the DB cache, or `pg_try_advisory_lock`, released in `finally`). When busy, answer 503 "busy, try again".
  - Set the row cap from a measured time (target under 10 s; gunicorn has 3 sync workers with a 30 s timeout, `docker/compose.prod.yml:76-77`).
  - Consider `--max-requests 500 --max-requests-jitter 50`.
- **M6 Tests that depend on the PC.**
  - The lazy-import test runs in a subprocess (as `tests/test_architecture.py:175-185`).
  - Real-render tests are skipped through a helper that catches `(ImportError, OSError)`, not `importorskip`.
- **M7 e2e inside a scriptless frame.**
  - Spike first, in WP2.
  - Fallback: read from the parent with `document.getElementById('r-frame').contentDocument.body.innerText`, and stub print with `contentWindow.print = ...` from the parent.
- **M8 plan-014 recipe.**
  - Presenters take `owner: bool` (or the user).
  - doc, pdf and xlsx are built from one role-filtered dict.
  - Each report gets a staff-xlsx test with no cost or profit headers or values.
  - Charts are server-side inline SVG (no JS in the frame).
- **M9 Order.**
  - `xlsx_response`, `safe_filename` and a local no-store helper move to WP1, in `apps/portal/reports/http.py`. That file does not import `protect` from `apps.portal.orders.views`.
  - Each work package adds its own files to mypy `files`.
  - Precondition: the working tree is clean (the online badge is committed) before WP1.

### Minor changes
1. `pdf_response(request, html, *, filename, back_url)`: the 503 page needs the request for the portal shell.
2. The fetcher:
   - checks `hostname == "report.invalid"`, that there is no port and no userinfo;
   - checks `..` per segment after unquoting;
   - allows only `[A-Za-z0-9._/-]` in the path;
   - catches `SuspiciousFileOperation` from `finders.find`.
   - Test fixtures add a CSS `@import url(http://…)`, `@font-face src:url(file:…)` and `<link rel=attachment>`.
3. Only one autofilter per worksheet (on the main table), or use `add_table()`.
4. The money format is `€#,##0.00;-€#,##0.00` (symbol first, `.x/.memory/feedback-amounts.md`), not `[$€-410]`.
5. The coupon rule as it really is (`apps/marketing/selectors.py:230-241`): a personal code is masked for non-owners, and a public code is shown to everyone. The tests follow this rule.
6. `.o-gift-box` and `.o-rows-plain` are used only by slip and receipt, so the doc CSS defines its own. Only `.o-sum` is shared with `_lines.html`.
7. CI and regression coverage:
   - `.github/workflows/nightly.yml` also installs Pango.
   - `tests/e2e/test_supplier_pay_ui.py:287-296` joins the WP6 regression list, and the viewer header keeps `a.p-back[aria-label]`.
8. The logo is the static brand logo (`storefront/img/logo-120.webp`, fallback `logo.jpg`); the uploaded media logo is not fetched.
9. `doc_base` sets `<html lang>` with `{% get_current_language %}`, and the presenter passes the shop name (no context processors run).
10. The parent's print CSS shows "Use Print or PDF" (Ctrl+P on the viewer, iOS). Do one manual check of the iOS / WebKit frame.

### Nits
- `doc_csp()` also sets `sandbox allow-same-origin allow-modals`.
- Fix the remaining "CSV" in `docs/plan-004/plan.md:15`, `docs/plan-010/plan.md:6`, `apps/catalogue/selectors.py:332`, `apps/orders/portal_selectors.py:576` and `apps/portal/orders/tax_free.py:75`.
- Sheet names and PDF `<title>` are constants or order numbers, never user text.
- The W001 check goes in `apps/portal/checks.py`.
- WeasyPrint's documented Windows default is MINGW64 (`C:\msys64\mingw64\bin`, no env var needed). Verify this in WP1 and write the simpler path into `docs/ops/pdf-windows.md`.

### More owner questions (the build uses the default)
- **Q10** Ledger viewer: keep 100-row pages (**default**), or show the newest N rows with a brought-forward balance?
- **Q11** Receipt document language: English as the portal (D0012, **default**), or Italian for customers?

## Build notes (2026-12-25)
- **WeasyPrint 70** takes a `URLFetcher` instance, not a function: `integrations/pdf/weasy.py` subclasses `weasyprint.urls.URLFetcher` and replaces `fetch` completely.
- **Pillow flag:** importing WeasyPrint sets `ImageFile.LOAD_TRUNCATED_IMAGES` for the whole process, which would weaken the upload check; the adapter puts the old value back.
- **PDF row cap:** the ledger PDF holds the newest 500 rows (Tax Free PDF: the first 500 records). Measured render times: 100 rows 1.4 s, 500 rows 4.9 s, 1000 rows 11.5 s.
- **mypy:** the presenters' imports reach 4 older modules with typing gaps (`apps.accounts.permissions`, `apps.portal.orders.present`, `apps.portal.stock.forms`, `apps.portal.stock.texts`); they have `ignore_errors` overrides.
- **Receipt on phones:** the lines are labelled rows (Qty, Price, Total), not the "2 × €12.50" line in the UI section.

## Review 2: code review and security audit (2026-12-25), fixed
No blocker, no major, no medium or higher security finding. Fixed:
- **PDF lock** (`apps/portal/reports/http.py`): the value is the holder's token and only the holder deletes it; the expiry is 35 s (gunicorn's 30 s timeout and a margin, so a killed worker frees it); a caller waits up to 4 s (every 250 ms) before the "busy" page. `pdf_response` takes a `build()` callable and builds the document under the lock, so a busy engine costs no queries. The log names the engine's exception class too.
- **Ledger:** the PDF reads only the newest `PDF_MAX_ROWS` rows with an SQL LIMIT (`ledger_with_cost(newest=...)`, after the summary query gives the count). The viewer page reads only the row count for its pager (`ledger_row_count`); the rows are read once, by the framed document. In the Excel sheet the opening balance is an Info block above the table, so sorting never moves it.
- **Tax Free PDF:** at most 500 records (the first of the month, SQL LIMIT); the document says so and the Excel file has them all.
- **Excel writer:** the formula guard also checks the text after leading whitespace; text or "" in a money or int column no longer raises (blank or text).
- **Checks:** the engine check is `portal.W001` and also warns when `PDF_RENDERER` cannot be imported.
- **Small:** the orders list's Tax Free month links use `date_format` like the viewer; the ledger document has no arrow character (not in the Inter latin subset).
- Kept: the mypy `ignore_errors` list stays at 4 modules (without it, `permissions` and `stock.forms` report unused `type: ignore` comments).
- Left for later (`.x/.ai-suggest-me/2026-12-25-plan-025-followups.md`): a `report_order` selector for the presenters; a per-user rate limit on PDFs.

## Change 1 (owner 2026-12-25): packing slip and receipt open in a modal
Owner: "they run as a page; they must run in an iframe inside a modal that opens with a nice animation."

**What changes**
- On the order detail page (Packing slip, Receipt) and the counter done page (Receipt), a tap opens the report in a modal over the page. The URL and the page stay as they are, with no navigation and no history entry. Inside the modal:
  - the head: kind and ref, PDF, Excel, Print, Close;
  - the stage: the same sandboxed, scriptless `*_doc` frame as the viewer.
- The links keep `href` = the viewer page. With Ctrl, Cmd, Shift, a middle click, or no JS, they open the viewer page as before. The viewer pages stay for direct loads and for the ledger and the Tax Free list, which keep their filters, pager and month nav on the page.
- The modal is one `<dialog>` (`templates/portal/reports/_modal.html`), included once by the portal base. The frame is made on open and removed on close, so nothing loads in the background. It is opened with `showModal()`, which gives focus trap, Esc, the backdrop and inert page behind it.

**Motion** (`prefers-reduced-motion`: none)
- Phone (< 768 px): a sheet slides up from the bottom (92dvh, rounded top), 300 ms; it slides down on close.
- From 768 px: a centred panel `min(960px, 100vw - 48px)` × `min(92dvh, 1100px)` fades in and scales from .96 with a 12 px rise, 260 ms, ease-out.
- The backdrop fades to 50 % ink with a light blur.
- While the frame loads, the stage shows a paper skeleton with a shimmer. When it is ready, the frame fades in over 200 ms.

**Behaviour**
- Close with ✕, Esc, or a tap on the backdrop. Each close animates first, then calls `dialog.close()`, and focus returns to the link.
- A boosted page change or a history restore closes the modal at once.
- States work as in the viewer: loading, ready (Print enabled) and error. The error state offers "Open as a page", which goes to the viewer URL. The timeout is 20 s.
- `print.js` prints the frame of the box the button is in (the modal or the viewer).
- No inline script or style (D0011): the frame's size comes from CSS (it fills the stage and scrolls inside).

**Files**
- `apps/portal/reports/http.py` gets `report_link(kind, ref, name, kwargs)`, which returns the URLs of one report for a link.
- `apps/portal/orders/views.py` and `apps/portal/sales/views_counter.py` put it in the context.
- Templates:
  - `templates/portal/reports/_modal.html`;
  - `templates/portal/reports/_modal_link.html`;
  - `templates/portal/base.html` (includes the modal);
  - `templates/portal/orders/_head.html` and `templates/portal/counter/done.html` (use the link partial).
- Static files: `static/portal/js/report-modal.js` (new, loaded by the base), `static/portal/css/reports.css` (the `.rm-*` rules) and `static/portal/js/print.js`.

**Tests**
- Unit: the links carry `data-report-modal` and the doc, PDF and Excel URLs; the base has one dialog and no inline script or style; the viewer pages are unchanged.
- e2e (`tests/e2e/test_reports_ui.py`, 360 and 1280 px), from the order detail page and the counter done page:
  - the modal opens with no navigation (`window.__spa`, the same URL);
  - the frame holds the number, with no horizontal scroll;
  - Excel and PDF download and the page stays;
  - Print prints the frame;
  - Esc and ✕ close the modal, and focus returns to the link.
- `test_orders_ui` reads the receipt from the modal's frame.
