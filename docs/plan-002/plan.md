# Plan 002 — Catalogue
Status: planned (draft v1, awaiting owner approval and independent review of price rights) · Created: 2026-12-09 · Requirement: [ROADMAP M1 plan-002](../ROADMAP.md) · BRD [01 §2, §4](../BRD/01-storefront.md), [04 §3–6](../BRD/04-portal.md), [08 §6](../BRD/08-menus.md), [09 §1](../BRD/09-returns.md), [00 §6.1 Q24, Q29](../BRD/00-overview.md) · Decisions [D0002](../decisions/0002-i18n-browser-detect.md), [D0007](../decisions/0007-product-variants.md), [D0008](../decisions/0008-solid-coding-principles.md), [D0009](../decisions/0009-mobile-first.md) · Architecture [data-model §3](../architecture/data-model.md)

## Goal and acceptance criteria
All 52 demo products and their categories, occasions and recipients are in PostgreSQL. Every product sells through at least one variant (D0007). Owner and staff can list, find, edit, photograph and activate products in the portal on a phone, in a **Table** or a **Site view**. Only the owner can set prices. **Not in this plan:** storefront pages (plan-003), stock (plan-004), offers (plan-010). The catalogue imports none of them; it offers hooks they plug into.

### Functional
| # | Criterion |
|---|---|
| F1 | New `catalogue` app with `Category, Occasion, Recipient, Product, ProductImage, ProductOption, OptionValue, Variant` (see Data). `docs/architecture/data-model.md` §1 and §3 are updated in the same change. |
| F2 | Every product has at least 1 variant and **exactly one** `is_default` variant. `create_product` creates the default variant in the same transaction. A product has at most **2 options**. A variant's values are unique per product, also for products without options. |
| F3 | **Products** at `/portal/products/` has a `Table \| Site view` toggle, remembered per user (`portal.PortalPreference`). `?view=table\|site` overrides it for one request. Search covers name IT/EN and SKU. Filters: category, status (active / inactive / needs price / demo), tag (new / pin). Sort: name, price, newest. 50 per page with "Load more". |
| F4 | Table columns: image, name (+ SKU), category, price (`€ 49,00`; `da € 35,00` when variant prices differ), variants count, status. Columns are defined as data (`apps/portal/catalogue/tables.py`), so plan-004 adds **stock** and plan-010 adds **offer price** without changing the view. |
| F5 | Bulk actions on selected rows: **activate / deactivate** (owner, staff); **change price** (owner only: set / ± % / ± €, preview then one confirm, all-or-nothing); **export CSV** (filtered or selected rows, one row per variant). |
| F6 | **Site view** shows the shop product card from the shared partial `templates/catalogue/partials/product_card.html` (reused by plan-003), with a ✎ button on each card. Inactive cards are dimmed and carry a status pill. |
| F7 | **Product form** fields: name, short text, description, contents (one item per line) and origin, each in IT/EN; category; occasions; recipients; tags *new* and *bestseller pin*; returnable (required Yes / No). Single-variant products also show SKU, price, compare-at price (owner) and weight inline. A **live card preview** updates while typing and writes nothing. A stale save returns 409. |
| F8 | **Images**: up to 6 per product, from the phone camera or gallery. Each has alt text IT/EN, can move up/down, and can be deleted. Every upload is re-encoded to WebP (long side ≤ 1600 px), plus a 480 × 600 WebP card thumb. |
| F9 | **Options and variants**: add, rename and remove options (max 2) and their values (IT/EN); generate missing combinations; add or edit a variant (values, SKU, weight, image picked from the gallery, low-stock threshold (default 3), active; price and compare-at are owner-only); set the default variant; delete a variant (owner). |
| F10 | **Duplicate**: the copy is always inactive. An owner's copy keeps the prices; a staff copy has no prices. **Delete** (owner) works only when no later-plan hook reports the product as in use; otherwise the page says "deactivate instead". |
| F11 | A product can be **active** only with an IT name, a category, at least 1 image and at least 1 active variant with a price. The last active variant of an active product cannot be deactivated. |
| F12 | Every create, text change, price / compare-at change, active change and image change writes an `ActivityLog` row on `catalogue.product:<id>` (no PII). The owner sees these rows on the product's **History** page. |
| F13 | **Categories** at `/portal/categories/` (owner only) has three tabs: Categories · Occasions · Recipients. The owner can add, edit IT/EN, set an image (category, occasion), set active (category), move up/down, and delete. A category can be deleted only when it has no products; deleting an occasion or recipient only removes its links. |
| F14 | `manage.py seed_demo_catalogue` loads 9 categories, 7 occasions and 5 recipients (IT + EN labels), and the 52 `data.js` products with one default variant each. It is idempotent. Images come through an adapter, or as generated placeholders offline. `--remove` deletes the demo products (Q29). |
| F15 | Hooks and helpers for later plans: `on_variant_created` and `delete_blockers` hooks, a card selector, and `money` / `tr` template filters (BRD 01 §2 price format; EN falls back to IT). |

### Quality (SOLID, D0008)
| # | Criterion |
|---|---|
| Q1 | Layers: `catalogue/models.py` (data + DB constraints), `catalogue/services/*.py` (writes, transactions, price rights), `catalogue/selectors.py` (reads), `catalogue/hooks.py`. Portal views in `apps/portal/catalogue/` only parse input, call services / selectors and render. Forms validate fields. No logic in templates, admin or `save()`. No file over ~400 lines. |
| Q2 | import-linter layers: `portal \| storefront` > **`catalogue`** > `notify` > `accounts` > `audit` > `core`. `requests` is imported only in `integrations/`. mypy also covers `apps/*/services/*.py`. |
| Q3 | Money is `Decimal(10,2)` through `core.money.quantize_money`. Inputs accept `49,90` and `49.90`. Never float. |
| Q4 | Tests lock the query counts of the list (both views), the edit page and the CSV export; they stay constant as the number of products grows. |
| Q5 | `ruff`, `mypy`, `lint-imports`, `makemigrations --check` and `pytest` are green. |

### Mobile (D0009)
| # | Criterion |
|---|---|
| M1 | Every new page passes at **360 / 390 / 768 / 1280 px**: no horizontal scroll, tap targets ≥ 44 px, inputs ≥ 16 px, no console errors. |
| M2 | On the phone: the table becomes compact rows (one markup, CSS only); the bulk bar sticks above the bottom bar; forms are one column with a sticky Save; the edit page has `Edit \| Preview` and `IT \| EN` tabs; number fields use `inputmode="decimal"` / `"numeric"`; image upload offers camera or gallery. |
| M3 | Lighthouse mobile on `/portal/products/` and `/portal/products/?view=site`: Performance ≥ 85, Accessibility ≥ 90. |

### Security
| # | Criterion |
|---|---|
| S1 | **Only the owner sets price / compare-at price.** Staff forms have no price fields, the service checks the actor's role, and bulk price is owner-only. Services take `actor: User \| SYSTEM`; `None` is refused. Staff-created variants have no price and stay inactive. |
| S2 | Every endpoint checks the role: anonymous → login, customer → 403, owner-only endpoint → 403 for staff. |
| S3 | Nested ids (image, option, value, variant) must belong to the product in the URL, otherwise 404. |
| S4 | Uploads: type checked by content (JPEG / PNG / WebP / GIF; SVG and HEIC refused), ≤ 12 MB, ≤ 40 MP (decompression bomb). Files are re-encoded, which strips EXIF including GPS, and saved under random names. Public media is served with `nosniff` (Caddy, plan-001). |
| S5 | CSV: a cell starting with `=`, `+`, `-`, `@`, tab or CR gets a `'` prefix. |
| S6 | Seed downloader: CLI only, HTTPS, host allowlist (`images.unsplash.com`), no redirects, timeout, size cap. Downloaded bytes go through the same checks and re-encoding as uploads. |
| S7 | CSP unchanged: no inline script or style, no `hx-on`. Product texts are plain text and autoescaped (no `\|safe`). `next` must be same-site. Bulk ids are capped at 200. |
| S8 | `ActivityLog.data` holds only ids, SKUs, prices and changed field names (no PII). |

## Approach (and rejected alternatives)
- **Domain in `apps/catalogue`, portal screens in `apps/portal/catalogue/`.** A sub-package of the portal app (top layer) that calls catalogue services and selectors and owns forms, tables and templates. Rejected: views inside `catalogue`; they need portal pieces (preferences, menu) and the layers forbid `catalogue → portal`.
- **Services split by area** (`services/products.py`, `variants.py`, `options.py`, `images.py`, `prices.py`, `taxonomy.py`, `bulk.py`). Every price change goes through **one** function, `prices.set_variant_price(variant, price, compare_at, *, actor)`: it locks the row (`select_for_update`), checks the owner role, and logs old → new.
- **Variant values are `FK OptionValue` with `on_delete=RESTRICT`.** Deleting a whole product cascades options, values and variants together; deleting a value a variant uses is refused. Uniqueness is `UNIQUE (product, value1, value2) NULLS NOT DISTINCT`, so a product without options can hold only one value-less variant. Rejected: free-text labels on the variant (drift on rename) and JSON combinations (no DB uniqueness).
- **Default variant:** a partial unique index allows at most one default per product; services keep at least one (create, delete-default moves the default to the lowest id, duplicate). A test checks the invariant. Rejected: a deferred constraint trigger (heavy for one rule).
- **Price is nullable until the owner sets it.** CHECKs: `price > 0` when set, and an active variant must have a price. Staff can create products (BRD 08 §6: "products without prices") without choosing a price. Rejected: forbidding staff from creating products (contradicts BRD 04 / 08).
- **Tags are two booleans** (`is_new`, `is_bestseller_pin`), matching BRD 01 §4. Rejected: a tag table (no free tags required).
- **Images:** the service re-encodes every upload with Pillow (`apps/core/imaging.py`, reused by plan-009 banners) to WebP ≤ 1600 px plus a 480 × 600 card thumb. This drops EXIF/GPS and neutralises polyglot files. `Variant.image` is an `FK ProductImage (SET_NULL)`. The full `srcset` / AVIF pipeline stays in plan-015. Rejected: keeping originals (size, GPS) and on-request thumbnail libraries.
- **Site view reuses the real card.** `templates/catalogue/partials/product_card.html` gets a `mode` (`portal` now; plan-003 adds `shop`). The `.pc*` and `.price` rules move **verbatim** from `style.css` to `static/storefront/css/cards.css`, linked **before** `style.css` in the storefront and by the portal Site view. Rejected: an iframe of the storefront (blocked by `X-Frame-Options DENY`) and a separate portal card (would drift from the shop, breaking BRD 04 §6.2).
- **Card data as a DTO:** `selectors.product_cards(products) -> list[ProductCard]` (name with EN → IT fallback, category, two thumbs, `price_from`, `price_varies`, `compare_at`, `badge` sale > new > top, `sale_pct`, `active`). The live preview uses the same builder via `selectors.card_from_values(...)`. plan-003 uses it unchanged.
- **Table columns as data** (`Column(key, label, roles, sortable, annotate, render)`): plan-004 and plan-010 append a column (open/closed).
- **Hooks** (`catalogue/hooks.py`): `register_variant_created(fn)` (plan-004 creates the `VariantStock` row) and `register_delete_blocker(fn(variant_ids) -> list[str])` (plan-005 / 010 / 011). Later plans' `PROTECT` FKs to `Variant` are the backstop; `ProtectedError` maps to the same "deactivate instead" answer.
- **View preference** lives in `portal.PortalPreference(user, key, value)`, keys validated against a registry, reusable by every list (BRD 04 §6.1). Rejected: the session (lost after 12 h, per device) and a `User` column (UI concern in `accounts`).
- **Slugs:** a product gets `slug_it` / `slug_en`, unique per column, generated once from the IT name (accents stripped; collisions get `-2`, `-3`). `slug_en` equals `slug_it` until `name_en` is first filled, then is set once. Slugs never change on rename; only the owner can edit them. Category / Occasion / Recipient have **one language-neutral slug** (BRD 01 uses `?cat=box-regalo`).
- **Stale edit protection:** the product form carries `loaded_at` (`updated_at`); a mismatch at save time gives 409.
- **HTMX** only for "Load more", live preview, image / option / variant fragments and toggles. Filters are a plain GET form (back button works). `portal/base.html` htmx-config adds `responseHandling` so **409 and 422 fragments are swapped**. Fragments use Django 6 template partials.
- **Seed** reads a checked-in `apps/catalogue/seed/demo_catalogue.json`, hand-converted from `data.js` (rejected: parsing JS at runtime). Images come through `integrations/imagefetch` (Protocol + requests client + fake). Placeholders are generated with Pillow for offline use and CI.
- **CSV** uses Italian Excel format (`;`, decimal comma, UTF-8 BOM) through `apps/core/csv_export.py`, reused by plan-014.
- **Search** is `icontains` on `name_it`, `name_en` and `sku` (enough for hundreds of products). A `pg_trgm` index can come later.

## Work packages (non-overlapping files)
Order: **WP0 → WP1 → WP2 → (WP3 ∥ WP4 ∥ WP5 ∥ WP6) → WP7.** URL names are fixed in the API contract, so WP4 (urls) and WP5 / WP6 (views) can be built in parallel.

| WP | Files it owns | Content |
|---|---|---|
| **WP0 Setup** | `config/settings/base.py`, `config/urls.py`, `pyproject.toml`, `uv.lock`, `.importlinter`, `apps/catalogue/{__init__,apps}.py`, `docker/Caddyfile` | Register `apps.catalogue` after `apps.notify` and before `apps.portal`. Settings: `PRODUCT_IMAGE_MAX_BYTES = 12 MB`, `IMAGE_MAX_PIXELS = 40_000_000`, `PRODUCT_IMAGES_MAX = 6`, `IMAGE_FETCH_CLIENT`, `IMAGE_FETCH_ALLOWED_HOSTS = ["images.unsplash.com"]`. DEBUG-only serving of `/media/` from public storage. Add `pillow`. Add `apps/*/services/*.py` to mypy `files`. Update the layers contract. Caddy `request_body` max 16 MB on `/portal/*`. |
| **WP1 Models** | `apps/catalogue/models.py`, `apps/catalogue/migrations/0001_initial.py`, `apps/catalogue/admin.py`, `docs/architecture/data-model.md` | Models, CHECK / UNIQUE constraints, indexes from Data. Upload paths `catalogue/products/<product_id>/<uuid4>.webp` (+ `_card.webp`) and `catalogue/terms/<uuid4>.webp`. Read-only owner-admin registration. Data-model §1 / §3 updated. |
| **WP2 Domain** | `apps/catalogue/services/{__init__,products,variants,options,images,prices,taxonomy,bulk}.py`, `apps/catalogue/selectors.py`, `apps/catalogue/hooks.py`, `apps/catalogue/errors.py`, `apps/core/imaging.py`, `apps/core/csv_export.py`, `apps/core/templatetags/{__init__,shop_format}.py` | **products**: `create_product`, `update_product(loaded_at)`, `set_product_active`, `duplicate_product`, `delete_product` (blockers, files deleted `on_commit`), slugs. **variants**: `add_variant`, `update_variant`, `set_default_variant`, `delete_variant`, `generate_variants`, `next_sku`. **options**: add / update / remove option and values. **images**: `add_product_image` (product row lock, max 6), `update_image_alt`, `move_image`, `delete_image`. **prices**: `set_variant_price` (owner or SYSTEM only). **bulk**: `bulk_set_active`, `preview_price_change` (signed token, 15 min), `apply_price_change`. **taxonomy**: save / move / delete for category, occasion, recipient. **selectors**: `product_list(filters, sort)` (annotations `price_min`, `price_max`, `variant_count`, `needs_price`), `product_detail`, `product_cards`, `card_from_values`, `term_list(kind)` with counts, `export_rows`, `products_with_bad_default`, `product_history(product_id)`. **core**: `normalize_image(file, *, max_side, max_pixels) -> Processed`, `csv_export.safe_cell` / `writer`, filters `money` (IT `€ 1.240,00` / EN `€1,240.00`) and `tr` (`<field>_<lang>` with IT fallback). |
| **WP3 Seed + adapter** | `integrations/imagefetch/{__init__,protocol,client,fake}.py`, `apps/catalogue/seed/{__init__,loader}.py`, `apps/catalogue/seed/demo_catalogue.json`, `apps/catalogue/management/{__init__,commands/__init__,commands/seed_demo_catalogue}.py` | `ImageFetcher.fetch(url) -> bytes` and `ImageFetchError` (HTTPS, allowlist, `allow_redirects=False`, timeout (5, 20) s, streamed with byte cap). Options `--images=download\|placeholder\|none` (default download, per-image placeholder fallback), `--remove [--yes]`. The loader only calls catalogue services with `actor=SYSTEM`. |
| **WP4 Portal shell + shared card** | `apps/portal/models.py`, `apps/portal/migrations/0001_initial.py`, `apps/portal/services.py`, `apps/portal/selectors.py`, `apps/portal/menu.py`, `apps/portal/urls.py`, `apps/portal/catalogue/{__init__,urls}.py`, `templates/portal/base.html`, `static/portal/portal.css`, `static/portal/catalogue.js`, `templates/catalogue/partials/product_card.html`, `static/storefront/css/cards.css`, `static/storefront/css/style.css`, `templates/storefront/base.html` | `PortalPreference` + `set_preference` / `get_preference` (registry `{"products.view": {"table", "site"}}`). Menu paths: products → `/portal/products/`, categories → `/portal/categories/`, quick-add new-product → `/portal/products/new/`. Catalogue URLs included **above** the `<slug:slug>/` catch-all. htmx `responseHandling` (swap 409 / 422). CSS: `.p-toolbar`, `.p-seg`, `.p-chips`, `.p-pill`, `.p-table` (rows on phone), `.p-grid` (2 / 3 / 4 / 5 columns), `.p-thumb`, `.p-bulkbar`, `.p-tabs`, `.p-savebar`, `.p-edit` (44 px). `catalogue.js`: select mode, select-all, `Edit \| Preview` and `IT \| EN` tabs (works without JS: sections stacked). Card partial (portal mode) and the verbatim CSS move. |
| **WP5 Portal products** | `apps/portal/catalogue/views/{__init__,products,parts,bulk}.py`, `apps/portal/catalogue/forms/{__init__,products}.py`, `apps/portal/catalogue/tables.py`, `templates/portal/products/*.html` | List (table / site, rows partial), view toggle, new / edit / preview / active / duplicate / delete / history, image / option / value / variant fragments, bulk, bulk price, CSV. Forms: `ProductForm` with `OwnerPriceMixin` (price fields only for the owner), `VariantForm`, `OptionForm`, `ImageForm`, `BulkPriceForm`, `MoneyField` (accepts a comma). |
| **WP6 Portal categories** | `apps/portal/catalogue/views/taxonomy.py`, `apps/portal/catalogue/forms/taxonomy.py`, `templates/portal/categories/*.html` | Tabs, list with counts and an "EN missing" pill, form, move up/down, delete confirm. |
| **WP7 Tests + CI** | `apps/catalogue/tests/*`, `apps/core/tests/{test_imaging,test_shop_format,test_csv_export}.py`, `apps/portal/tests/test_catalogue_*.py`, `apps/portal/tests/test_portal.py`, `tests/e2e/test_catalogue_layout.py`, `lighthouserc.json`, `lighthouse/portal-login.js`, `.github/workflows/{ci,nightly}.yml` | T01–T30. CI e2e and nightly run `seed_demo_catalogue --images=placeholder` after `create_owner`. Lighthouse logs in with a puppeteer script. |

## Data / migrations
```text
catalogue.Category: slug (unique), name_it (CHECK not blank), name_en, image (null, WebP), sort (≥ 0), active (default true)
  index (active, sort)
catalogue.Occasion: slug (unique), name_it (not blank), name_en, image (null), sort
catalogue.Recipient: slug (unique), name_it (not blank), name_en, sort
catalogue.Product: slug_it (unique), slug_en (unique), name_it (CHECK not blank), name_en, short_it/en (≤ 300),
  description_it/en (text), contents_it/en (text, one item per line), origin_it/en (≤ 120)
  category (FK Category, PROTECT), occasions (M2M), recipients (M2M), is_new, is_bestseller_pin, returnable,
  active (default false), is_demo (default false), created_at (default now, settable by seed), updated_at (auto),
  rating_avg Decimal(3,2) default 0 CHECK 0–5, rating_count ≥ 0 default 0   (cache, written by plan-013)
  index (active, category), (created_at)
catalogue.ProductImage: product (FK CASCADE), image (WebP ≤ 1600 px), thumb (480×600 WebP), width, height,
  alt_it/en (≤ 200), sort, created_at          index (product, sort); ≤ 6 per product (service, product row lock)
catalogue.ProductOption: product (FK CASCADE), position CHECK IN (1,2), name_it (not blank), name_en
  UNIQUE (product, position)
catalogue.OptionValue: option (FK CASCADE), value_it (not blank), value_en, sort      UNIQUE (option, value_it)
catalogue.Variant: product (FK CASCADE), sku (unique, CHECK ^[A-Z0-9][A-Z0-9-]{2,31}$),
  value1 / value2 (FK OptionValue, null, RESTRICT), price Decimal(10,2) null, compare_at_price Decimal(10,2) null,
  weight_g (≥ 0, default 0), image (FK ProductImage, null, SET_NULL), low_stock_threshold (≥ 0, default 3),
  is_default, active (default false), created_at, updated_at
  CHECK price IS NULL OR price > 0
  CHECK compare_at_price IS NULL OR (price IS NOT NULL AND compare_at_price > price)
  CHECK NOT active OR price IS NOT NULL
  CHECK value2 IS NULL OR value1 IS NOT NULL
  UNIQUE (product, value1, value2) NULLS NOT DISTINCT      (UniqueConstraint nulls_distinct=False, PostgreSQL ≥ 15)
  UNIQUE (product) WHERE is_default                         (at most one; "at least one" by services + T04)
  index (product, active)
portal.PortalPreference: user (FK CASCADE), key (≤ 40), value (≤ 40), updated_at      UNIQUE (user, key)
```
- **Rules the DB cannot express** (services + tests): a value belongs to the same product's option at the right position; `Variant.image` belongs to the same product; every variant has `value1` set exactly when option 1 exists (same for `value2`); at most 6 images.
- **SKU:** auto `NR-<product id, 5 digits>` for the first variant, then `-2`, `-3`, … Stored upper-case, editable by owner and staff. Demo SKUs are `DEMO-001` … `DEMO-053` (no 043).
- **Migrations:** `catalogue.0001_initial` (no dependency on other project apps), then `portal.0001_initial` (depends on `accounts.0001`). All additive: **nothing destructive, no backfill, no data migration.** Seeding is a command, so tests and production start empty. PostgreSQL 17 everywhere, so `NULLS NOT DISTINCT` works.
- **Seed rules** (`demo_catalogue.json`):
  - 9 categories with `CAT_IMG` images; 7 occasions (6 with `OCC_TILES` images, "Grazie" has none); 5 recipients; EN labels for the 21 taxonomy terms (e.g. Fiori → Flowers, Box Regalo → Gift boxes, Lei → For her).
  - Products are IT only (EN empty → IT shown). `short_it` = `desc`; `description_it` = `desc` + the demo's "Ideale per: …" sentence; `contents_it` = `contents` joined by newlines; `origin_it` = `origin`.
  - `price` from `price`; `compare_at_price` from `was` (3 products). `tag` "top" → `is_bestseller_pin` (9); "nuovo" → `is_new` (8).
  - `returnable` = false for Fiori, Pasticceria, Gastronomia (BRD 09), true otherwise.
  - `weight_g` per category: Fiori 1500, Pasticceria 800, Gastronomia 1500, Casa 1200, Bellezza 400, Gioielli 200, Pelletteria 900, Cartoleria 500, Box Regalo 2500.
  - Images `img` then `alt` from `https://images.unsplash.com/photo-<id>?fm=jpg&fit=crop&w=1200&h=1500&q=80`.
  - `created_at` = now − 60 days for products not tagged "nuovo" (so plan-003's 30-day "Novità" rule matches the demo). `is_demo` = true, active = true. With `--images=none` products stay inactive (F11). Re-runs match products by SKU.
- **ActivityLog actions:** `catalogue.product_created | product_updated (fields) | product_activated | product_deactivated | product_duplicated | product_deleted | variant_created | variant_updated | variant_activated | variant_deactivated | variant_deleted | price_changed {variant_id, sku, old, new, compare_at_old, compare_at_new, bulk} | image_added | image_removed`, all on `catalogue.product:<id>`. Taxonomy actions use `catalogue.category|occasion|recipient:<id>`.

## API contract
Portal only. HTML pages and HTMX fragments; no DRF, no public API. All POSTs need CSRF. Codes: 200 OK · 302 redirect (anonymous → login) · 403 wrong role (customer everywhere; staff on owner-only routes) · 404 unknown id or nested id of another product · 405 wrong method · 409 conflict (stale edit, in use, limit, activation rule) · 422 validation errors.

| Method + path (name `portal:…`) | Who | Request → Response |
|---|---|---|
| `GET /portal/products/` (`product_list`) | owner, staff | `q, cat, status=active\|inactive\|no_price\|demo, tag=new\|pin, sort=name\|-name\|price\|-price\|-created, page, view?` → page. With `HX-Request` and `page > 1` → rows fragment + "Load more". |
| `POST /portal/products/view/` (`product_view_pref`) | owner, staff | `view=table\|site`, `next` (same-site) → 302; bad value → 400 |
| `GET /portal/products/export.csv` (`product_export`) | owner, staff | same filters + `ids=1,2,…` (≤ 500) → `text/csv; charset=utf-8` attachment, one row per variant |
| `POST /portal/products/bulk/` (`product_bulk`) | owner, staff | `action=activate\|deactivate`, `ids` (1–200) → 302 + message "N done, M skipped: reason" |
| `GET/POST /portal/products/bulk/price/` (`product_bulk_price`) | **owner** | `ids`, `mode=set\|pct\|amount`, `value`, `clear_compare_at?` → preview (old → new per variant); `step=confirm` + signed `token` → 302. Any new price ≤ 0 or compare-at conflict → 422. Prices changed since preview → new preview, nothing applied. |
| `GET/POST /portal/products/new/` (`product_new`) | owner, staff | product form → 302 to edit page; 422 |
| `POST /portal/products/new/preview/`, `/portal/products/<id>/preview/` | owner, staff | form fields → card fragment; nothing saved |
| `GET/POST /portal/products/<id>/` (`product_edit`) | owner, staff | form + `loaded_at` → 302; 422; 409 stale |
| `POST /portal/products/<id>/active/` | owner, staff | `active=1\|0` → status fragment; 409 with the failed rule |
| `POST /portal/products/<id>/duplicate/` | owner, staff | → 302 to the copy's edit page |
| `GET/POST /portal/products/<id>/delete/` | **owner** | confirm → 302; in use → 409 page with reasons + "Deactivate" |
| `GET /portal/products/<id>/history/` | **owner** | log rows, 50 per page |
| `POST /portal/products/<id>/images/` | owner, staff | multipart `image`, `alt_it?`, `alt_en?` → images fragment; 422 bad file; 409 already 6 |
| `POST /portal/products/<id>/images/<img>/` | owner, staff | `alt_it, alt_en` or `move=up\|down` → fragment |
| `POST /portal/products/<id>/images/<img>/delete/` | owner, staff | → fragment; variants using it lose the image; last image of an active product → 409 |
| `POST /portal/products/<id>/options/` | owner, staff | `name_it, name_en, values` → variants fragment; 409 when 2 options exist |
| `POST /portal/products/<id>/options/<opt>/` | owner, staff | `op=rename\|add_value\|rename_value\|move_value` + fields → fragment |
| `POST /portal/products/<id>/options/<opt>/delete/` | owner, staff | only the highest position; 409 if variants would collide |
| `POST /portal/products/<id>/options/<opt>/values/<val>/delete/` | owner, staff | → fragment; 409 when a variant uses it |
| `POST /portal/products/<id>/variants/generate/` | owner, staff | creates missing combinations (owner: price copied from default; staff: no price, inactive) → fragment |
| `GET/POST /portal/products/<id>/variants/new/`, `…/variants/<v>/` | owner, staff (price fields owner only) | variant page → 302; 422 |
| `POST /portal/products/<id>/variants/<v>/default/` | owner, staff | → fragment |
| `POST /portal/products/<id>/variants/<v>/delete/` | **owner** | → fragment; 409 when last variant or in use |
| `GET /portal/categories/?tab=categories\|occasions\|recipients` | **owner** | page |
| `GET/POST /portal/categories/<kind>/new/`, `…/<kind>/<id>/` | **owner** | `kind=category\|occasion\|recipient`; form → 302; 422 |
| `POST /portal/categories/<kind>/<id>/move/` | **owner** | `dir=up\|down` → list fragment |
| `GET/POST /portal/categories/<kind>/<id>/delete/` | **owner** | → 302; category with products → 409 |

## UI (pages, states)
| Page | Phone (360 px) | Desktop (≥ 1024 px) |
|---|---|---|
| Products: Table | Title + count, "+ New" (44 px). Full-width search. Row with "Filters" (bottom sheet), `Table \| Site` control, "Select". **Compact rows**: 56 px thumb, name (2 lines), "Category · € 49,00", status pill; whole row (≥ 72 px) opens edit. Select mode: 44 px checkboxes and a **sticky bulk bar above the bottom bar** (Activate · Deactivate · More → Price (owner), Export). "Load more". | Inline filters above a real `<table>`: checkbox, 48 px image, name + SKU, category, price, variants, status, ✎. Sortable headers are links. |
| Products: Site view | Same toolbar. Card grid **2 columns** (3 at 768). Shop card (4:5 image, category, name, price / "da €"). ✎ 44 px top-right. Inactive cards dimmed with a pill. | 5 columns |
| Product new / edit | Header: back, name, status pill, "⋯" sheet (Duplicate, Delete (owner), History (owner)). `Edit \| Preview` tabs. Panels: **Texts** (`IT \| EN` tabs; empty EN shows "Italian is shown"), **Classification** (category, occasion / recipient chips ≥ 44 px, tag switches, returnable Yes / No), **Price & shipping** for single-variant products (SKU, price `inputmode=decimal`; staff see "Price set by the owner" read-only; compare-at; weight), **Images** (3-column thumbs with ↑ ↓ ✕, "Add photo" = camera or gallery), **Options & variants**, **Status** switch with rule hints. **Sticky Save bar**. | Two columns: form (2/3) and sticky live card preview (1/3) |
| Variant new / edit | One column: option values, SKU, price / compare-at (owner), weight, image picker (radio tiles ≥ 44 px), low-stock threshold, active; sticky Save | Narrower centred form |
| Options & variants panel | Option chips (rename, add value). Variant rows "S / Rosso · DEMO-001-2 · € 49,00 · ★ default · active". Buttons: Add variant, Generate missing, Add option (if < 2). | Small table |
| Bulk price (owner) | Mode select, value, "Remove old 'was' prices", Preview → rows "SKU · name · € 49,00 → € 53,90"; conflicts red; sticky Confirm | Table |
| Delete confirm (owner) | Name, "N variants and N photos will be deleted", red Delete (52 px). Blocked: reasons + "Deactivate". | Centred card |
| History (owner) | Rows: date, who, what ("Price DEMO-001: € 49,00 → € 53,90"); pagination | Table |
| Categories (owner) | Tabs Categories · Occasions · Recipients. Rows: thumb, IT name ("EN missing" pill), product count, ↑ ↓ (44 px); tap → form (IT / EN name, slug auto, image via camera / gallery, active). "+ New" | Wider |

**States (all pages):** loading (HTMX indicator, buttons disabled while sending); empty ("No products yet" + New product; "No products match" + Clear filters; "No changes yet"); error (422 messages next to fields + summary; 409 banner; upload errors under the image panel); not allowed (403 page in portal layout); success (flash message).

## Risks
| Risk | Mitigation |
|---|---|
| Staff change a price with a crafted POST | Staff form has no price fields; `set_variant_price` checks the role; owner-only routes; T06 |
| Image upload abuse (bomb, polyglot, GPS EXIF, huge photos) | Sniff + size + pixel limit, re-encode to WebP, random names, `nosniff`; Caddy body limit; T11 |
| Two people edit the same product | `loaded_at` check → 409; price changes lock the variant row |
| Cross-product option values / images (DB cannot check) | Service validation + IDOR 404s; T05, T10 |
| "Exactly one default variant" only half in the DB | Partial unique index (≤ 1) + services + `products_with_bad_default` (T04) |
| Moving card CSS changes the storefront look | Verbatim move, `cards.css` before `style.css`, 640 px `.pc-add` override stays in `style.css`; T30 + plan-001 e2e |
| Demo card buttons (`.pc-fav` 36 px, `.pc-add` 38/34 px) fail 44 px | Not shown in portal mode; **flag for plan-003** |
| Unsplash unreachable (CI, offline) | `--images=placeholder` in CI; per-image fallback; fake fetcher in tests |
| Demo photos are not the owner's | `is_demo` badge, `--remove` before go-live (Q29, P4) |
| Orphan files after rollback or delete | Files deleted `on_commit`; failed create removes its files; cleanup command suggested for later |
| Slow list with many images | Constant query count (T16), 50 per page, 480 × 600 WebP thumbs, `loading=lazy` after first row |
| htmx does not swap 4xx fragments | `responseHandling` swaps 409 / 422 (check against htmx 2.0.8 at build) |
| A later plan makes catalogue import stock / orders / offers | import-linter layers; hooks + column registry |
| Slug change breaks shared links | Slugs generated once, owner-only edit; redirects belong to plan-003 / 015 |
| Demo `origin` and long `desc` have no matching field in data-model v0.2 | `origin_it/en` added (A14); `desc` feeds both short and long text |

## Verification
```bash
uv sync
uv run python manage.py migrate
uv run python manage.py seed_demo_catalogue                        # downloads images (fallback: placeholders)
uv run python manage.py seed_demo_catalogue                        # second run: "0 created"
uv run python manage.py seed_demo_catalogue --images=placeholder   # offline / CI variant on a fresh DB

uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run python manage.py makemigrations --check --dry-run
uv run pytest --cov
uv run pytest tests/e2e -m mobile          # needs a running server + seeded DB + e2e owner
npx @lhci/cli autorun                      # incl. /portal/products/ and ?view=site via portal-login.js
```
**Tests**
| # | Test |
|---|---|
| T01 | DB CHECKs (ORM `update()` bypassing services): price ≤ 0, compare-at ≤ price, compare-at without price, active variant without price, value2 without value1, bad SKU, blank `name_it`, option position 3 → `IntegrityError` |
| T02 | DB UNIQUE: second (product, NULL, NULL) variant; same (product, v1, NULL); second `is_default`; duplicate SKU; duplicate `slug_it` / `slug_en`; duplicate (product, position); duplicate (option, value_it) |
| T03 | `create_product` creates product + one default variant atomically; a failure in the variant step leaves nothing |
| T04 | Exactly one default variant after create, add variant, delete default, generate, duplicate, remove option |
| T05 | Options: max 2; adding option 1 assigns its first value to existing variants; generate creates only missing combinations; remove option refused when variants would collide; value from another product refused; used value delete refused (RESTRICT) while deleting the whole product works |
| T06 | **Price rights**: staff POST with `price` / `compare_at_price` leaves prices unchanged; `set_variant_price(actor=staff)` raises; `actor=None` raises; staff on bulk price → 403; staff-created / generated variants have no price and are inactive; staff duplicate has no prices; owner duplicate keeps them |
| T07 | Activation: refused (409 + reason) without image, category or active priced variant; deactivating the last active variant refused; deleting the last image of an active product refused |
| T08 | Log: single and bulk price changes write `catalogue.price_changed` with sku / old / new and no email; activate / deactivate logged; History 200 for owner, 403 for staff |
| T09 | Permission matrix over **every** catalogue route: anonymous → 302, customer → 403, staff → as in API table, owner → 200 |
| T10 | IDOR: image / option / value / variant id of another product → 404 on every nested route |
| T11 | Uploads: SVG, HEIC, text renamed `.jpg`, > 12 MB, > 40 MP refused; EXIF GPS stripped; WebP with random names; 7th image → 409; two parallel uploads at 5 images end with 6 |
| T12 | Delete: unused product deleted (files removed after commit); registered blocker → 409, nothing deleted; staff → 403; category with products refused; occasion delete removes links only |
| T13 | Stale edit: old `loaded_at` → 409, nothing saved |
| T14 | Bulk: skipped products reported with reasons; > 200 ids → 400; price set / pct / amount rounds half up; result ≤ 0 → 422 and nothing changes; price changed after preview → new preview; expired token refused |
| T15 | CSV: one row per variant, `;`, UTF-8 BOM, decimal comma; `=`, `+`, `-`, `@` prefixed with `'`; staff may export; filtered export equals filtered list |
| | T15 is superseded by plan-025 (Excel/PDF, no CSV): `products/export.xlsx`. |
| T16 | Query counts constant for 5 and 50 products (list table, site view, edit page, CSV) |
| T17 | Filters / sort: search IT / EN / SKU, category, `no_price`, `demo`, tags; price sort uses min active variant price; `?view=site` overrides without saving; POST view saves per user; off-site `next` → list |
| T18 | Card selector: badge order sale > new (flag or ≤ 30 days) > top; "da / from"; EN falls back to IT; `money` formats it / en |
| T19 | Live preview renders from unsaved data; DB and ActivityLog unchanged |
| T20 | Slugs: accents stripped, collision → `-2`; `slug_en` = `slug_it` until `name_en` set; no change on rename; staff POST of slugs ignored |
| T21 | Seed: category counts Fiori 5, Pasticceria 10, Gastronomia 8, Casa 7, Bellezza 4, Gioielli 6, Pelletteria 3, Cartoleria 3, Box Regalo 6; 7 occasions, 5 recipients with EN labels; 52 products and default variants `DEMO-001…053` without 043; 3 compare-at, 9 pins, 8 new; contents on 6 boxes; second run creates nothing; placeholder mode works offline; fetch failure → placeholder; `--remove` deletes only `is_demo` |
| T22 | `imagefetch` client (requests mocked): non-HTTPS, other host, redirect, oversize, timeout → `ImageFetchError` |
| T23 | `lint-imports`: catalogue below portal / storefront and above notify; no `requests` outside `integrations/` |
| T24 | No inline script, `style=` or `hx-on` in new templates; CSP header on every new page; `<script>x</script>` product name renders escaped in table, card and history |
| T25 | Menu: Products, Categories, New product link to real pages; Categories hidden for staff and 403 on direct access |
| T26 | Categories: move up / down swaps `sort`; "EN missing" pill; slug auto from IT name |
| T27 | e2e (Playwright) at 360 / 390 / 768 / 1280 on `/portal/products/`, `?view=site`, product edit, `/portal/products/new/`, `/portal/categories/`: no horizontal scroll, taps ≥ 44, fonts ≥ 16, no console errors. Flow: owner edits a seeded IT name → Save → new name in table. |
| T28 | Lighthouse mobile on `/portal/products/` and `?view=site` (logged in): Performance ≥ 85, Accessibility ≥ 90 |
| T29 | Hooks: `on_variant_created` once per new variant (create, add, generate, duplicate, seed) inside the transaction; delete blockers receive all variant ids |
| T30 | `.pc*` / `.price` rules only in `cards.css`; storefront base links `cards.css` before `style.css`; portal Site view links `cards.css` |

**ui-verifier** (owner from `create_owner`; a staff user via `create_staff`; DB seeded; screenshots to `.x/.tmp/` at 360, 390, 768, 1280):
1. `/portal/products/`: compact rows; select 2 rows at 360: bulk bar above bottom bar, last row not hidden; Deactivate → message, pills change.
2. Toggle to Site view, reload: still Site view. Cards in 2 / 3 / 5 columns; ✎ opens edit.
3. Edit page at 360: `Edit | Preview` tabs; typing the IT name changes the preview; Save → message. At 1280 the preview sits beside the form.
4. Upload a JPEG → thumb appears. 7th upload → inline error.
5. Add option "Taglia" with "S, L" → Generate → 2 variants.
6. Staff: price read-only; Categories hidden; `/portal/categories/` → 403 page.
7. `/portal/categories/`: tabs; ↑ ↓ reorder.

**Done when:** on a fresh DB, `seed_demo_catalogue` puts all 52 demo products in `/portal/products/` (both views). The owner can edit every field including prices; staff can edit texts, images, variants and status but not prices. All checks above are green, and an independent architect review of price rights and delete rules is done (CLAUDE.md §6 practice).

## Assumptions and open owner questions
**Assumptions**
| # | Assumption |
|---|---|
| A1 | Site view is built now with the shared card partial; the live **product page** preview is added by plan-003. |
| A2 | Stock (plan-004) and offer price (plan-010) columns appear only when those plans add them through the column registry. |
| A3 | Tags = `is_new` + `is_bestseller_pin` booleans. |
| A4 | Images: WebP ≤ 1600 px + 480 × 600 thumb now; `srcset` / AVIF in plan-015. `Variant.image` points at a gallery image. Limit 12 MB / 40 MP. |
| A5 | Variant values are FKs to `OptionValue` (RESTRICT); uniqueness is NULL-safe (`NULLS NOT DISTINCT`). |
| A6 | Exactly one default variant: at most one by the DB, at least one by the services. |
| A7 | Category / Occasion / Recipient have one language-neutral slug; products have `slug_it` / `slug_en`, generated once. |
| A8 | Staff see prices but never set them (also not by duplicating or generating). |
| A9 | SKU auto `NR-00012`, `NR-00012-2`, editable, upper-case; demo `DEMO-0xx`. |
| A10 | Hard delete only when unused (hooks), otherwise deactivate; later `PROTECT` FKs are the backstop. |
| A11 | CHECKs: price > 0, compare-at > price, active ⇒ price, value2 ⇒ value1, SKU format. |
| A12 | View preference stored in `portal.PortalPreference`. |
| A13 | `rating_avg` / `rating_count` added now (default 0), written by plan-013. |
| A14 | Fields beyond data-model v0.2: `origin_it/en`, `is_demo`, `updated_at`, `ProductImage.thumb/width/height`, `Occasion.image`. Data-model is updated in WP1. |
| A15 | Seed: product texts IT only; EN labels for the 21 taxonomy terms; weights per category; `created_at` backdated for non-new products; returnable = false for Fiori, Pasticceria, Gastronomia (BRD 09). |
| A16 | Returnable is a required Yes / No choice on new products. |

**Owner questions**
| # | Question | Default if no answer |
|---|---|---|
| P1 | May staff create new products and variants? They stay hidden until the owner sets the price. | Yes |
| P2 | Must a product have at least one photo before it can go online? | Yes |
| P3 | CSV export in Italian Excel format (`;` separator, decimal comma)? | Yes |
| P4 | The demo products use free Unsplash photos. OK on the test site until demo products are replaced or removed before go-live? | Yes (`seed_demo_catalogue --remove`) |

## Change log
- v1 (2026-12-09): first draft by the architect agent. **Library facts not yet checked with context7** (confirm at build time): Pillow WebP save, `ImageOps.exif_transpose`, `MAX_IMAGE_PIXELS` / `DecompressionBombError`, current Pillow version; Django `UniqueConstraint(nulls_distinct=False)` and `on_delete=RESTRICT` on Django 6.1; Django 6 template partials; htmx 2.0.8 `responseHandling` config; Lighthouse CI `puppeteerScript` login; Unsplash `fm=jpg`; Caddy `request_body max_size` with a path matcher.
- Plan-001 files this plan changes: `apps/portal/{menu,urls}.py`, `apps/portal/tests/test_portal.py`, `templates/portal/base.html`, `static/storefront/css/style.css` (lines 129–152 move to `cards.css`), `templates/storefront/base.html`, `config/urls.py`, `.importlinter`, `pyproject.toml`, `config/settings/base.py`, `docker/Caddyfile`.
