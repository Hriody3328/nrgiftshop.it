# Plan 003 — Storefront
Status: approved 2026-12-14 (all owner-question defaults adopted) · Created: 2026-12-14 · Requirement: [BRD 01 §1–4](../BRD/01-storefront.md), [BRD 08 §1–4](../BRD/08-menus.md), [BRD 06](../BRD/06-non-functional.md), [ROADMAP plan-003 row](../ROADMAP.md) · Decisions D0001, D0002, D0007, D0008, D0009 · Architecture [data-model §1, §3, §9](../architecture/data-model.md) · Feeds plan-005 Build B (`storefront/partials/add_to_cart.html`), 007, 009, 010, 013, 015, 016

> **Owns:** the public pages Home, Shop, Product, About, Contact, Wishlist and Privacy (placeholder), plus header, mobile menu and footer with real links. Also the public read selectors, the `content` app (only `ContactMessage` for now), and the shop's social / WhatsApp fields.
>
> **Not in this plan (hooks only):**
> - Cart drawer, checkout and order tracking: plan-005 Build B.
> - Offers filter, strip and "Offerte" menu item: plan-010.
> - Stars and reviews: plan-013.
> - Account and Google login: plan-007.
> - Content and legal pages, and the hero / promo banner editor: plan-009.
> - AI chat: plan-016.
> - Sitemap and structured data: plan-015. The existing hreflang stays.
>
> **D0006 holds:** no path here creates an order or touches money. Storefront still must not import `apps.orders.services.ledger_paypal` (the import-linter contract stays).
>
> **Unchecked library details** (no context7 when this plan was written; the implementer checks them with context7):
> - Django 6.x translated `i18n_patterns` routes with converters.
> - htmx `hx-replace-url`, `hx-swap-oob` and `HX-History-Restore-Request` in the vendored version.
> - CSS `:has()` support.
> - Lighthouse CLI flags.

## Goal and acceptance criteria
**Done when:** every demo page works with DB data in IT and EN on mobile and desktop (ROADMAP).

### Functional
| # | Criterion |
|---|---|
| F1 | **Home** `/it/` `/en/`. Sections, in order: hero (template text) · categories with live public counts · "Novità" with tabs (All + up to 4 categories) and 12 cards · 2 promo blocks (template text) · "I più amati" 12 cards · "Per ogni occasione" 6 tiles · about strip · 4 services. |
| F2 | **Shop** `/it/negozio/` `/en/shop/`. Filters: category, occasion and recipient (each multi-select), price buckets 0–25 / 25–50 / 50–100 / 100+, custom min/max, "Novità", text search `q`. Each option shows a **faceted count** (the count ignores its own group's filter); zero-count options are dimmed but stay clickable. Also: "N products", sort (featured · best · new · price · -price), 5 or 6 cards per row on ≥ 960 px (kept in localStorage), every filter in the URL, 30 cards per "Show more" step. |
| F3 | **Header live search:** from 2 characters, the top 5 products (thumb, name, price). Enter opens the shop with `?q=`. |
| F4 | **Product** `/it/prodotto/<slug_it>/` `/en/product/<slug_en>/`. A slug from the other language → 301 to the right one. The page has: breadcrumb, gallery with thumbs, name, category, price ("da/from" when variants differ), compare-at price and −% badge, option pickers (max 2). **Price, compare-at, stock state and image follow the chosen variant.** `?v=<variant_id>` preselects a variant. Stock state: *Disponibile / In stock* · *Solo N rimasti / Only N left* · *Esaurito / Sold out*. A sold-out variant stays selectable but greyed and cannot be bought; the product is "Esaurito" only when every variant is. Also on the page: the "Cosa c'è nella box" list (`contents_*`, one item per line), origin, description, accordion (Details · Shipping with the real fees and threshold from `shop` · Returns as template text), and 6 related products (same category +2, shared occasion +1, shared recipient +1). |
| F5 | **Add-to-bag placeholder:** the partial `storefront/partials/add_to_cart.html` renders the layout (qty 1–20, gift note ≤ 200, gift wrap, button, heart). Its fields use the names plan-005 specifies (`variant_id`, `qty`, `gift_note`, `gift_wrap`). While `STOREFRONT_CART_ENABLED=False` the fieldset is `disabled` and shows "Ordini online in arrivo — scrivici" with a link to Contact (`?product=<slug>`). The cart icon is hidden (owner question 1). |
| F6 | **About** `/it/chi-siamo/` `/en/about/`: intro, 4 values, about strip. Template text (plan-009 replaces it). |
| F7 | **Contact** `/it/contatti/` `/en/contact/`. Info card from `ShopSettings`: address, phone, email, WhatsApp, hours. Form: name, email, phone (optional), message, privacy consent. The message is **saved** (`content.ContactMessage`) and **emailed to the shop** via `notify` in the same transaction. Rate limited, honeypot + time token, PRG success state. 5 FAQ items as template text. |
| F8 | **Header / mobile menu / footer** with real links (BRD 08 §2–4). Data from `ShopSettings`: address, phone, hours, P.IVA, social, WhatsApp. "Negozio ▾" opens a categories dropdown. The top bar takes the free-shipping threshold from settings. Hidden until their plan: Offerte, Account, Cart, Track order, and the Cookie / Terms / Shipping / Returns / FAQ pages. |
| F9 | **Language switch** (header + mobile menu) keeps the page. On a product it goes to the other language's slug. `hreflang` on product pages points to the right slugs. |
| F10 | **Wishlist** in localStorage only (`nr-wish`, product ids, max 100). Hearts on cards and the product page, a count in the header, and the page `/it/preferiti/` `/en/wishlist/` filled from `…/schede/?ids=`. Nothing is stored on the server. |
| F11 | **Privacy placeholder** `/it/privacy/` `/en/privacy/`: the contact-form notice (controller = `ShopSettings`, purpose, retention). Linked from the form and the footer. plan-009 replaces it at the same URL. |
| F12 | **Visibility:** shown only when the product is active, its category is active and it has ≥ 1 active variant with a price. Inactive variants are never listed, picked or put in JSON. |
| F13 | **Shop settings additions:** `whatsapp`, `instagram_url`, `facebook_url` on `ShopSettings`, edited on portal Shop info. Empty = hidden (owner question 3). |

### Security / privacy
| # | Invariant (each has a test) |
|---|---|
| S1 | CSP unchanged (`self` only). No inline `<script>` except `type="application/json"` from `json_script`, no `style=` attributes, no `hx-on`. The existing regex test scans every new template. |
| S2 | **Contact anti-abuse:** CSRF. Honeypot `website` filled, or < 3 s since the signed `ts` token → fake success, nothing saved or sent. `ts` older than 2 h → form error. Rate limits: per `ip_key` (5/h, 20/day), per email hash (3/h), global (200/day); refused → 429 with `Retry-After`. Length limits are enforced in the form, re-checked in the service and backed by DB CHECKs. |
| S3 | Email to the shop: the subject has **no user text** ("Nuovo messaggio dal sito #<id>"). The HTML is autoescaped. Control characters are stripped from name and phone, and `\r`/`\n` are refused in name. |
| S4 | No PII in logs: the service logs only `contact_message_id`. `ip_key` (salted hash) is stored, never the raw IP. |
| S5 | Public selectors never return inactive products, inactive categories, inactive or unpriced variants, cost, `low_stock_threshold`, or an exact stock number. The one exception is "only N left" when the state is `low`. |
| S6 | Query params are parsed by forms. Bad values are dropped (never 500, never 400). Slug lists ≤ 20 each, `q` ≤ 80, `page` 1..10, wishlist `ids` ≤ 100 integers. |

### Quality (D0008) and mobile (D0009)
| # | Criterion |
|---|---|
| Q1 | Views only parse, call and render. Reads live in `catalogue/public_selectors.py`, `stock/selectors/stock.py`, `orders/public_selectors.py` and `storefront/selectors/*`. Writes live in `content/services/contact.py`. No business rule in templates (stock wording comes from a selector DTO). |
| Q2 | Fixed query counts: home ≤ 14, shop full page ≤ 14, shop HTMX ≤ 11, product ≤ 12, suggest ≤ 4, wishlist cards ≤ 5. Tested with `django_assert_max_num_queries`, independent of the product count. |
| Q3 | `ruff`, `ruff format --check`, `mypy`, `lint-imports`, `makemigrations --check` and `pytest` are all green. |
| M1 | Every page passes at 360 / 390 / 768 / 1280: no horizontal scroll, taps ≥ 44 px (card heart and `.pc-add` fixed in `cards.css`), inputs ≥ 16 px, no console errors. |
| M2 | Lighthouse mobile on home, shop and product: Performance ≥ 85, Accessibility ≥ 90 (gate). |
| M3 | **Without JS everything still works:** filters submit as a GET form, "Show more" is a link, variant chips are `?v=` links, gallery thumbs are links, and the menu works via `<details>`. |

## Approach (and rejected alternative)
1. **Server-rendered pages + HTMX** (D0001). `storefront/base.html` loads `static/vendor/htmx.min.js` with the same `htmx-config` meta as `portal/base.html` (`includeIndicatorStyles:false`, `allowEval:false`, `selfRequestsOnly:true`, `historyCacheSize:0`). Behaviour lives in small static files: `storefront.js` (shell), `wishlist.js`, `shop.js`, `product.js`. There is no `data.js` and no client-side catalogue.
   **Rejected:** a JSON API + client-side filtering like the demo. It sends the whole catalogue to every phone (bad LCP), copies the visibility and stock rules into JS, and breaks without JS and for SEO.
2. **Shop filtering with HTMX:**
   - The sidebar is one `<form id="shop-filters" method="get">` with `hx-get` (same URL), `hx-trigger="change, submit"`, `hx-target="#shop-results"`, `hx-replace-url="true"` and `hx-indicator`. The toolbar sort select uses `form="shop-filters"`.
   - For `HX-Request` (but not `HX-History-Restore-Request`) the view returns `shop/_results.html` (count, grid, "Show more"). It also returns **OOB swaps** for every count `<span id="fc-<group>-<slug>">`, the "Filtri (n)" badge and the "Mostra N prodotti" button.
   - The checkbox the user tapped is never re-rendered, so focus stays.
   - Zero counts carry `data-zero` on the span; CSS dims `label:has(.fc[data-zero])`.
   - All responses send `Vary: HX-Request`. The full page is rendered for normal GETs and for `HX-History-Restore-Request`.
3. **Faceted counts in PostgreSQL:**
   - `base = public_products()` + `q`. Each group's count query applies **all other** groups' filters and none of its own.
   - M2M filters use `Exists(...)`, not joins, so there are no duplicate rows and no `DISTINCT`.
   - `price_from` is a `Subquery` (lowest price of an active variant).
   - **Query shape** (5 queries, each on the indexed product table):
     ```sql
     -- category
     SELECT category_id, COUNT(*) FROM (<base + occ + rec + price + new>) p GROUP BY category_id;
     -- occasion (same for recipient with the recipients through table)
     SELECT occasion_id, COUNT(*) FROM catalogue_product_occasions
      WHERE product_id IN (SELECT id FROM <base + cat + rec + price + new>) GROUP BY occasion_id;
     -- price buckets: one row, conditional aggregation
     SELECT COUNT(*) FILTER (WHERE price_from < 25) b0, COUNT(*) FILTER (WHERE price_from >= 25 AND price_from < 50) b1,
            COUNT(*) FILTER (WHERE price_from >= 50 AND price_from < 100) b2, COUNT(*) FILTER (WHERE price_from >= 100) b3
       FROM (<base + cat + occ + rec + new, annotated price_from>) p;
     -- new
     SELECT COUNT(*) FROM <base + cat + occ + rec + price> WHERE is_new OR created_at >= now() - 30 days;
     ```
   - **ORM:**
     - `qs.values("category_id").annotate(n=Count("pk"))`
     - `Product.occasions.through.objects.filter(product_id__in=qs.values("pk")).values("occasion_id").annotate(n=Count("product_id"))`
     - `qs.aggregate(b0=Count("pk", filter=Q(price_from__lt=25)), …)`
   - **Filter rules:** AND across groups, OR inside a group. The custom min/max replaces the price bucket. `price_from` is used for the price filters and the price sort.
4. **URLs:**
   - Routes are translated with `gettext_lazy` inside `i18n_patterns`. The IT strings live in `locale/it/LC_MESSAGES/django.po`, written by WP0 so tests see `/it/negozio/` early.
   - Query keys are language-neutral: `cat, occ, per, price, min, max, new, sort, q, page, v`. Term values are the language-neutral slugs, so `/it/negozio/?cat=box-regalo` and `/en/shop/?cat=box-regalo` both work.
   - **Product slugs** are per language. The view looks up `slug_<lang>`. If that misses, it looks up the other language's slug and answers **301** to the canonical URL; otherwise 404. This makes `set_language` + `translate_url` (which keeps the old slug) land on the right page.
   - The product view puts `alternate_paths={"it": …, "en": …}` in the context. `hreflang_links` and `language_switch.html` use it when present.
5. **"Show more", not numbered pages:**
   - A full GET with `page=N` (N ≤ 10) renders the first `N×30` cards, so reload and back keep the position.
   - The HTMX "Show more" button sits **inside the grid** (`grid-column:1/-1`) with `hx-get="?…&page=N+1"`, `hx-target="this"`, `hx-swap="outerHTML"` and `hx-replace-url`. The response holds only that page's cards plus the next button.
   - Without JS the button is a plain link.
   - **Rejected:** infinite scroll (footer unreachable, a11y) and numbered pages (worse on phones).
6. **Sorting** (sold-out products go last where noted):
   - `featured` = pin desc, new desc, `sold_90d` desc, name; sold-out last.
   - `best` = pin desc, `sold_90d` desc, name; sold-out last.
   - `new` = new desc, `created_at` desc.
   - `price` / `-price` = by `price_from`.
   - `sold_90d` = `orders.public_selectors.units_sold_subquery(90)`: Σ `OrderLine.qty` for orders in confirmed / shipped / ready_for_pickup / delivered / partially_returned with `created_at` ≥ now − 90 days. Read-only; uses the existing `ord_status_created` index.
7. **Card data:**
   - `catalogue.selectors.product_cards()` is reused unchanged. Storefront wraps it in `ShopCard(card, product_id, url_slug, sold_out)`.
   - `sold_out` comes from `stock.annotate_product_stock` (`stock_available <= 0`).
   - The shared partial `templates/catalogue/partials/product_card.html` gets `mode == "shop"`: a stretched link to the product, a heart `<button data-wish>`, a sold-out ribbon, and no `.pc-add` while the cart is off.
8. **Product page:**
   - `storefront.selectors.product.product_page(slug, lang)` returns a `ProductPage` DTO: images, options with values, variants with pre-formatted money strings, state and label, a `chip_targets` map, the default variant, related products and breadcrumb.
   - The variant JSON is emitted with `json_script` (allowed by the CSP test). `product.js` swaps the price, compare-at, badge, state, image and hidden `variant_id`, then calls `history.replaceState(?v=)`.
   - Without JS each chip is `<a href="?v=<target>">` and the server renders the chosen variant.
   - **Chip target:** keep the other option's value if that combination is active; else the first in-stock active variant with this value; else the first active one.
   - **Default variant:** `is_default` if active and in stock → first active in-stock variant → `is_default` if active → first active.
9. **Stock state:** one rule, `stock.rules.stock_state`, reached through a new public selector `public_variant_stock(ids) -> dict[id, PublicStock(available_hint, state)]`. `never` and `out` both show "Esaurito". `available_hint` is set only for `low`.
10. **Images:**
    - Cards use `thumb` (480×600 WebP) only, with `loading="lazy"`, `decoding="async"` and width/height set.
    - The product main image uses `srcset="{thumb} 480w, {image} {width}w"` and `sizes="(min-width:960px) 50vw, 100vw"`. The first image is eager with `fetchpriority="high"`; thumbs are lazy.
    - The home hero is CSS-only (gradient + text) until plan-009 banners exist (owner question 8), so the LCP element is text.
11. **Caching:** no cross-request cache in v1 (catalogue < 1,000 products; prices and stock must be fresh). The context processor is lazy (`SimpleLazyObject`): `get_settings()` and the nav terms run only when a template reads them, so portal pages pay nothing. Static files go through the existing `STORAGES`.
12. **Search:**
    - `icontains` on `name_*`, `short_*` and category `name_*`. No new index; a trigram GIN index is in Risks for > 2,000 products.
    - Suggest uses the same filter, orders `name_<lang> istartswith q` first and then by name, limit 5.
13. **Contact flow:**
    1. `ContactForm.is_valid()`.
    2. Bot check → fake success.
    3. `ratelimit.check_all(...)`, **outside** any transaction.
    4. `content.services.contact.submit_contact_message(...)`: atomic, saves the row and calls `notify(template="contact_message", to_address=ShopSettings.email, dedupe_key=f"contact:{id}")`. When the shop email is blank it notifies every active owner via `user=`.
    5. 302 to `?sent=1`.

## Work packages (non-overlapping files)
**Order:**
- First, in parallel: WP0, WP1, WP6.
- Then, in parallel: WP2, WP3, WP4, WP5 (they need WP0's URLs and shell and WP1's selectors).
- Last: WP7.

**Shared-file rule:**
- Only WP0 edits `config/settings/base.py`, `apps/storefront/urls.py`, `style.css`, `utilities.css`, `cards.css`, `base.html` and the shell partials.
- WP0 creates **stub** view modules (each view returns a minimal template); the owning WP replaces that module.
- `locale/…/django.po` is edited by WP0 (route strings only), then by WP7 (all other strings).

File markers: C = create, M = modify, D = delete, R = replace a WP0 stub.

| WP | Files | Content |
|---|---|---|
| **WP0 Shell, URLs, i18n** | M `config/settings/base.py` (context processor `apps.storefront.context_processors.storefront`; `INSTALLED_APPS += "apps.content"`; `STOREFRONT_CART_ENABLED=False`, `CONTACT_PRIVACY_VERSION="contact-2026-12-v0"`, `CONTACT_RETENTION_DAYS=730`) · C `apps/content/{__init__,apps}.py` (empty skeleton) · M `apps/storefront/urls.py` (all routes, see the API table) · C `apps/storefront/views/{__init__,home,shop,product,pages,contact,wishlist}.py` (stubs) · D `apps/storefront/views.py`, `templates/storefront/home_placeholder.html` · C `apps/storefront/context_processors.py` · M `apps/storefront/templatetags/storefront_tags.py` (`hreflang_links` honours `alternate_paths`; new `wish_button`, `qs_with` query-string builder) · M `templates/storefront/base.html` (htmx meta + script, `extra_head` css block, top bar from settings), `partials/{header,mobile_menu,footer,language_switch}.html` · C `partials/search_box.html` · M `static/storefront/css/{style,utilities,cards}.css` (demo `style=` → classes, 44 px heart / burger / icons, dropdown, `.pc-link` stretched link, sold-out ribbon), `static/storefront/js/storefront.js` (adds `html.js`, Negozio dropdown, search popover Esc / click-away, combobox arrow keys) · C `static/storefront/js/wishlist.js` · M `templates/catalogue/partials/product_card.html` (`mode="shop"`) · M `locale/it/LC_MESSAGES/django.po` + `.mo` (route strings) · C `apps/storefront/tests/{conftest,test_shell,test_i18n_urls}.py` · M `apps/storefront/tests/test_storefront.py` (paths) | Shell, nav and footer from DB / settings, hreflang override, card shop mode, wishlist JS (hearts, header count, `nr-wish`). |
| **WP1 Public read primitives** | C `apps/catalogue/public_selectors.py` · M `apps/stock/selectors/stock.py` (+`PublicStock`, `public_variant_stock`, add to `__all__`) · C `apps/orders/public_selectors.py` · C `apps/storefront/selectors/{__init__,cards}.py` · C `apps/stock/management/__init__.py`, `management/commands/{__init__,seed_demo_stock}.py` · C tests `apps/catalogue/tests/test_public_selectors.py`, `apps/stock/tests/test_public_stock.py`, `apps/orders/tests/test_public_selectors.py`, `apps/storefront/tests/test_cards.py` | Visibility rule, slug lookup, terms with public counts, stock state DTO, units sold, `ShopCard` builder. `seed_demo_stock` refuses unless `DEBUG` or `--force`, touches only `is_demo` products, and uses `stock.services.purchases.receive_purchase` with `SYSTEM` and a "Demo" supplier. |
| **WP2 Shop + search** | C `apps/storefront/forms.py` (`ShopFilterForm`, `WishlistIdsForm`, `SuggestForm`) · C `apps/storefront/selectors/shop.py` · R `views/shop.py` (`shop`, `search_suggest`) · C `templates/storefront/shop/{page,_filters,_results,_grid_page,_facet_oob,_toolbar}.html`, `templates/storefront/partials/_suggest.html` · C `static/storefront/css/shop.css`, `static/storefront/js/shop.js` (filter sheet open/close, density 5/6, custom price on Enter) · C `apps/storefront/tests/{test_shop_selectors,test_shop_views,test_search}.py` | F2, F3, Approach 2/3/5/6/12. |
| **WP3 Product page** | C `apps/storefront/selectors/product.py` · R `views/product.py` · C `templates/storefront/product/{page,_gallery,_pickers,_info,_accordion,_related}.html`, `templates/storefront/partials/add_to_cart.html` · C `static/storefront/css/product.css`, `static/storefront/js/product.js` · C `apps/storefront/tests/{test_product_selectors,test_product_views}.py` | F4, F5, F9 product slugs, Approach 8/9/10. |
| **WP4 Home, About, Wishlist, Privacy** | C `apps/storefront/selectors/home.py` · R `views/home.py` (`home`, `home_new`), `views/pages.py` (`about`, `privacy`), `views/wishlist.py` (`wishlist`, `wishlist_cards`) · C `templates/storefront/{home,about,privacy,wishlist}.html`, `templates/storefront/home/{_new_grid,_occasions,_categories}.html`, `templates/storefront/wishlist/_cards.html` · C `static/storefront/css/pages.css` · C `apps/storefront/tests/{test_home,test_pages,test_wishlist}.py` | F1, F6, F10 page, F11. |
| **WP5 Contact** | C `apps/content/{models,errors,selectors,tasks}.py`, `services/{__init__,contact}.py`, `migrations/{__init__,0001_initial}.py`, `tests/{__init__,conftest,test_models,test_contact_service,test_purge}.py` · M `apps/content/apps.py` (`ready()` registers tick task `content.purge_contact_messages`) · C `apps/storefront/forms_contact.py` (`ContactForm`, time token) · R `views/contact.py` · C `templates/storefront/contact.html`, `templates/notify/contact_message/{email.html,email.txt,email_subject.txt,telegram.txt}` · M `.importlinter` (layer `apps.content` between catalogue and notify), `tests/test_architecture.py` · C `apps/storefront/tests/test_contact_views.py` | F7, S2–S4. |
| **WP6 Shop social fields** | M `apps/shop/models.py` · C `apps/shop/migrations/0005_social_whatsapp.py` · M `apps/shop/validators.py` (`normalize_whatsapp`, `check_social_url`), `apps/shop/services/settings.py` (`update_shop_info(..., whatsapp="", instagram_url="", facebook_url="")`; the defaults keep old callers working), `apps/portal/shopsettings/forms.py`, `templates/portal/settings/shop_info.html` · tests `apps/shop/tests/test_services_settings.py`, `apps/portal/tests/test_settings_pages.py` | F13. |
| **WP7 e2e, translations, docs** | M `tests/e2e/conftest.py` (move `make_page` here) · M `tests/e2e/test_portal_shell.py` (import it) · M `tests/e2e/test_mobile_layout.py` (`PUBLIC_PAGES` += every storefront page, incl. one product and the shop with filters) · C `tests/e2e/test_storefront_ui.py` · M `locale/it/LC_MESSAGES/django.po` + `.mo` (polib) · M `docs/architecture/data-model.md` (content app starts in plan-003; `ContactMessage` fields; ShopSettings social fields), `docs/ROADMAP.md` (plan-003 status), `docs/plan-005/plan.md` (hand-off note: `add_to_cart.html` field names, `STOREFRONT_CART_ENABLED`, header cart slot) | E1–E9 below, IT strings. |

### Contracts
```python
# apps/catalogue/public_selectors.py
NEW_DAYS = 30  # reuse selectors.NEW_DAYS
def public_products() -> QuerySet[Product]            # active & category.active & Exists(active priced variant)
def new_q(now: datetime | None = None) -> Q            # is_new OR created_at >= now-30d
def price_from_subquery() -> Subquery                  # min price of active variants
def with_card_related(qs) -> QuerySet[Product]         # = selectors._with_related, variants prefetch active only
def find_public_product(slug: str, lang: str) -> tuple[Product | None, str | None]
    # (product, canonical_slug_if_redirect_needed); prefetches occasions, recipients, images,
    # options__values, active variants select_related value1/value2/image
def public_terms(kind: str) -> list[Term]              # Term(id, slug, name_it, name_en, image_url, count)
    # categories: active only; counts = public products; image fallback = first public product thumb
def nav_terms() -> NavTerms                            # categories + occasions for header/footer, 2 queries

# apps/stock/selectors/stock.py
@dataclass(frozen=True) class PublicStock: state: Literal["ok","low","out"]; available_hint: int | None
def public_variant_stock(variant_ids: Iterable[int]) -> dict[int, PublicStock]   # 1 query; never -> out

# apps/orders/public_selectors.py
SOLD_STATUSES = (CONFIRMED, SHIPPED, READY_FOR_PICKUP, DELIVERED, PARTIALLY_RETURNED)
def units_sold_subquery(days: int = 90, ref: str = "pk") -> Subquery    # int, Coalesce 0 by caller

# apps/storefront/selectors/cards.py
@dataclass(frozen=True) class ShopCard: card: ProductCard; product_id: int; slug: str; sold_out: bool
def shop_cards(qs: QuerySet[Product], *, lang: str) -> list[ShopCard]   # qs annotated with stock

# apps/storefront/selectors/shop.py
@dataclass(frozen=True) class ShopQuery: cats: tuple[str,...]=(); occs=(); pers=(); price: str=""
    min_price: Decimal|None=None; max_price: Decimal|None=None; new: bool=False; q: str=""
    sort: str="featured"; page: int=1
@dataclass(frozen=True) class FacetOption: slug: str; name: str; count: int; selected: bool
@dataclass(frozen=True) class Facets: cats, occs, pers, prices: list[FacetOption]; new_count: int
@dataclass(frozen=True) class ShopResult: cards: list[ShopCard]; total: int; page: int; has_next: bool
    facets: Facets | None; active_filters: int
PER_PAGE = 30; MAX_PAGE = 10; PRICE_BUCKETS = {"0-25": (0,25), "25-50": (25,50), "50-100": (50,100), "100-": (100,None)}
def shop_page(query: ShopQuery, *, lang: str, only_page: bool = False) -> ShopResult
    # only_page=True: rows of `page` only, facets None (Show more)
def suggest(q: str, *, lang: str, limit: int = 5) -> list[ShopCard]

# apps/storefront/selectors/product.py
@dataclass(frozen=True) class VariantView: id; v1_id; v2_id; price_text; compare_text; sale_pct
    state; state_label; image_index; sold_out
@dataclass(frozen=True) class ProductPage: product; name; category; images; options; variants: list[VariantView]
    selected: VariantView; chip_targets: dict[tuple[int,int], int]; related: list[ShopCard]
    sold_out: bool; alternate_paths: dict[str,str]; contents: list[str]; variants_json: list[dict]
def product_page(product: Product, *, lang: str, variant_id: int | None) -> ProductPage
def related_products(product: Product, *, lang: str, limit: int = 6) -> list[ShopCard]

# apps/storefront/selectors/home.py
def home_sections(lang: str) -> HomeSections   # categories, new_tabs (<=4), new_cards(12), best_cards(12), occasions(6)
def new_cards(lang: str, cat_slug: str | None) -> list[ShopCard]

# apps/content/services/contact.py   (errors: ContactInvalid -> 422)
def submit_contact_message(*, name: str, email: str, phone: str, message: str, language: str,
                           ip_key: str, privacy_version: str) -> ContactMessage
# apps/content/tasks.py
def purge_contact_messages() -> str     # deletes created_at < now - CONTACT_RETENTION_DAYS
```
- Price strings come from `apps.core.templatetags.shop_format.money(value, lang)`, so JS never formats money.
- Translated texts fall back EN → IT (`tr` filter / DTO).
- `ContactMessage` lives in a new `apps.content` app, not in storefront. data-model gives the table to `content` (plan-009), and the portal must be able to list the messages later. Portal and storefront are sibling layers that cannot import each other.

## Data / migrations
```text
content.ContactMessage                      (new app `content`, data-model §9 owner plan-009, started here)
  id bigint · name varchar(100) CHECK not blank · email varchar(254) · phone varchar(20) blank
  message text CHECK char_length between 10 and 2000 · language varchar(2) CHECK in ('it','en')
  privacy_version varchar(40)   -- string until plan-009 adds FK to PageVersion (additive migration then)
  ip_key varchar(64) blank      -- salted hash from audit.context.ip_key, never the raw IP
  created_at timestamptz default now · handled_by FK accounts.User null SET_NULL · handled_at null
  INDEX (created_at)            -- purge job and a future portal inbox
  Not in Django admin.
shop.ShopSettings (+ migration shop/0005_social_whatsapp, additive, defaults '')
  whatsapp varchar(16) blank CHECK '' or ^\+?[0-9]{8,15}$
  instagram_url varchar(200) blank · facebook_url varchar(200) blank  (validator: https only,
  host instagram.com / facebook.com incl. www.)
```
- No destructive change and no data backfill.
- No catalogue migration. The existing indexes are enough: `cat_product_active_category`, `cat_product_created`, `cat_variant_product_active`, the M2M FK indexes, `ord_status_created`.
- No trigram index (see Risks).
- Migrations run on the local dev and e2e DBs only. Ask before any shared DB.

## API contract
- Every route is under `i18n_patterns` (`/it/…`, `/en/…`), namespace `storefront`.
- HTML only, no JSON API. Every GET is idempotent.

| Name | IT path | EN path | Method | Params / body | Response |
|---|---|---|---|---|---|
| `home` | `/it/` | `/en/` | GET | — | 200 full |
| `home_new` | `/it/novita/` | `/en/new-arrivals/` | GET | `cat` | HX: 200 `home/_new_grid.html` · non-HX: 302 → shop `?new=1&cat=` |
| `shop` | `/it/negozio/` | `/en/shop/` | GET | `cat*`, `occ*`, `per*` (repeat or comma), `price`, `min`, `max`, `new=1`, `q`, `sort`, `page` | 200 full · HX: `_results.html` + `_facet_oob.html` · HX + `page>1` + `more=1`: `_grid_page.html` · `Vary: HX-Request` |
| `search_suggest` | `/it/cerca/suggerimenti/` | `/en/search/suggest/` | GET | `q` | 200 `partials/_suggest.html` (empty under 2 chars) |
| `product` | `/it/prodotto/<slug>/` | `/en/product/<slug>/` | GET | `v` (variant id) | 200 · 301 other-language slug · 404 unknown / not public |
| `about` | `/it/chi-siamo/` | `/en/about/` | GET | — | 200 |
| `contact` | `/it/contatti/` | `/en/contact/` | GET, POST | GET `product`, `sent=1`; POST `name`, `email`, `phone`, `message`, `privacy=on`, `website` (honeypot), `ts`, `csrfmiddlewaretoken` | GET 200 · POST 302 `?sent=1` (also for bots) · 422 form errors · 429 rate limited (`Retry-After`) · 403 CSRF |
| `wishlist` | `/it/preferiti/` | `/en/wishlist/` | GET | — | 200 shell (filled by JS) |
| `wishlist_cards` | `/it/preferiti/schede/` | `/en/wishlist/cards/` | GET | `ids=1,2,3` (≤ 100 ints) | 200 `wishlist/_cards.html` (public products only, in the given order) |
| `privacy` | `/it/privacy/` | `/en/privacy/` | GET | — | 200 |

**Unchanged:** `/` → language redirect, and `POST /i18n/setlang/`.

**Hidden hooks** (off until their plan):
- The `offer` param is ignored (plan-010).
- `{% if sf.offers_active %}` is always False (plan-010 sets it).
- `{% if sf.cart_enabled %}` (plan-005 Build B).
- `{% if sf.account_enabled %}` (plan-007).

## UI (pages, states)
**Shared shell:**
- **Phone header:** top bar (one line, ellipsis) · ☰ · logo · ♥ (count) · [👤 hidden] · [🛍 hidden].
- **Mobile menu** (full-screen sheet): search · Home · Negozio `<details>` with categories · Chi siamo · Contatti · Preferiti · IT|EN · Phone / WhatsApp buttons (44 px).
- **Desktop:** nav + "Negozio ▾" dropdown + live search + icons.
- **Footer:** 4 columns on desktop; on phone, stacked `<details>` groups plus the contact strip.

| Page | Phone 360 px | Desktop | States |
|---|---|---|---|
| Home | Hero text block (no image) · categories strip scrolling **inside** its container (the page never scrolls sideways) · Novità chips scroll + 2-col grid · promos stacked · occasions 2×3 · about strip · services 2×2 | Demo layout, 4–6 cols | No new products → Novità hidden · no sales → "I più amati" falls back to pins / newest · category without image → first product thumb · empty catalogue → "Il negozio apre presto" |
| Shop | Toolbar: "Filtri (n)" button · count · sort select. Full-screen filter sheet, groups as `<details>`, sticky "Mostra N prodotti" (closes the sheet). 2-col grid · "Show more" full width | Sidebar 260 px + grid 4/5/6 with density toggle (≥ 960 px) | Loading: `aria-busy` + dimmed grid · 0 results: "Nessun prodotto" + "Azzera filtri" link · zero-count options dimmed · bad params ignored · no JS: visible "Applica" submit, Show more as a link |
| Search popover | In the mobile menu: Enter → shop `?q=` | Dropdown under the input, 5 rows (44 px), "Vedi tutti" | < 2 chars: nothing · no match: "Nessun risultato" · Esc / click-away closes |
| Product | Breadcrumb (truncated) · gallery full-width scroll-snap + thumbs row · name, price, badge · state line · chips wrap (≥ 44 px) · qty stepper on its own row, then the add button full width (fixes `.pdp-buy`) · ♥ · perks · contents list · accordion `<details>` · related 2×3 | Two columns (gallery / info), 6 related in a row | Sold-out variant: chip greyed + "Esaurito", button disabled · all sold out: ribbon + disabled · one image: no thumbs · no image: placeholder · no options: no pickers · cart off: disabled fieldset + Contact link · unknown / inactive: 404 template · other-language slug: 301 |
| About | One column: intro, values in 1 column, strip | Demo grid | Static |
| Contact | Info card (address, `tel:`, `mailto:`, WhatsApp `https://wa.me/<digits>`, hours `linebreaksbr`) · form in one column (`autocomplete` name/email/tel, `type=email`, `inputmode=tel`, 16 px) · consent checkbox (label 44 px) · FAQ `<details>` | Info + form side by side | Field errors next to fields (422) · 429 banner "Troppi messaggi, riprova tra N minuti" · success state after PRG (form hidden, "Grazie, ti rispondiamo entro 1 giorno lavorativo") · `?product=slug` prefills "Prodotto: <name>" · empty settings fields hidden |
| Wishlist | 2-col grid of cards | Grid 4–6 | Loading skeleton · empty: "Nessun preferito" + shop link · no JS: text "Attiva JavaScript per vedere i preferiti" in the shell (no `<noscript>`), hidden by `html.js` |
| Privacy | Text, one column | Same | Static placeholder |

## Security & privacy
- **Contact form:**
  - CSRF.
  - Honeypot `website`: hidden by a CSS class, `tabindex=-1`, `autocomplete=off`.
  - Time token: `ts` = `TimestampSigner(salt="contact").sign(int(time))`.
  - **Rate-limit scopes (`check_all`):**
    - `contact:ip` 5/3600 and `contact:ip-day` 20/86400, keyed by `audit.context.ip_key(get_client_ip(request))`;
    - `contact:email` 3/3600, keyed by sha256(lower email);
    - `contact:all` 200/86400.
  - The limits count only valid, non-bot submissions, so typos do not burn quota.
  - **Email:** autoescaped HTML and plain text; the subject is fixed text + id.
  - **Retention:** the outbox JSON holds the message (same DB and protection as the row). Both are purged after `CONTACT_RETENTION_DAYS`; the purge job also deletes outbox rows of the `contact_message` template older than the window.
- **Wishlist:** localStorage only. Ids are parsed with `parseInt` and capped at 100. The server returns only public products and escapes everything. The JS inserts the server HTML (same origin, `selfRequestsOnly`).
- **Visibility:**
  - Inactive products and categories return 404 and are left out of every list, count, suggest, related list and wishlist.
  - Inactive or unpriced variants are left out of the pickers, the JSON and the price range, and are ignored in `?v=`.
  - `is_demo` products are visible (owner question 9; plan-015 removes them).
- **No leaks:** no costs, thresholds or exact stock (except the `low` hint), and no SKU in the JSON.
- **Open redirects:** `set_language` already rejects an off-site `next`. The 301 target is built by `reverse`, never from input.
- **HTMX:** `allowEval:false`, `allowScriptTags:false`, no `hx-on`. Partials are autoescaped.
- **Abuse of public reads:**
  - `page ≤ 10`, and list sizes are capped.
  - Suggest is not rate limited: it is cheap, with a fixed query count.
  - Rate limiting at the proxy is a plan-015 job.

## Risks
- **Performance:**
  - Facet queries scale with catalogue size (5 aggregate queries + correlated `price_from` / stock subqueries). They are fine below ~2,000 products. Beyond that: a trigram GIN on `name_it` / `name_en` and a materialised `price_from` (plan-015 suggestion).
  - htmx (~15 KB gz) is added to every storefront page and must be deferred.
- **Lighthouse:** preload the self-hosted fonts; the hero has no image.
- **i18n:**
  - Translated routes need the `.mo` compiled (polib) before tests; WP0 commits it.
  - `translate_url` keeps the product slug; the 301 covers it (tested).
  - The hreflang test asserts exact strings, so keep the format.
- **HTMX history:** `historyCacheSize:0` makes back navigation refetch with `HX-History-Restore-Request`. The view must then return the full page, or the user sees a bare fragment (test V7).
- **Focus and a11y:** OOB swaps update counts only, never the inputs. `aria-live="polite"` on the result count.
- **Compatibility:**
  - `product_card.html` changes affect the portal Site view: keep the `mode="portal"` output byte-identical (snapshot test), and the plan-002 e2e must stay green.
  - `update_shop_info` gains keyword args with defaults.
  - Adding `apps.content` to the import-linter layers changes the architecture test.
- **Dev data:** the 52 demo products have no stock lots, so without them every product shows "Esaurito". e2e and the demo run `seed_demo_stock`, which must never run in prod (DEBUG guard + `is_demo` only).
- **Email:**
  - The mail client has no `Reply-To` support, so the owner copies the customer address from the email (suggestion for plan-008 goes to `.x/.ai-suggest-me/`).
  - Gmail has a daily sending limit; the global 200/day cap stays under it.
- **Legal:** the privacy placeholder text needs the owner's approval before go-live (plan-015 checklist).
- **Library:** see the "unchecked library details" note at the top. The implementer checks them with context7. For CSS `:has()` the fallback is a server-side `class="zero"` on full renders.

## Owner questions (defaults adopted unless the owner says otherwise)
1. **"Add to bag" and the cart icon before plan-005 Build B?** Default:
   - the add-to-bag fieldset is visible but disabled, with "Ordini online in arrivo — scrivici" and a Contact link;
   - the cart icon is hidden;
   - the card "+" buttons are hidden.
2. **Account icon before plan-007?** Default: hidden.
3. **WhatsApp and social links?** Default: add `whatsapp`, `instagram_url`, `facebook_url` to Shop info now; empty = not shown.
4. **Top bar text?** Default: fixed translatable text with the threshold from settings ("Spedizione gratuita sopra i € 60 · Confezione regalo sempre inclusa"). The threshold part is hidden when it is empty. Editable text comes in plan-009.
5. **Legal links before plan-009?** Default: only a short Privacy page (the contact-form notice) is linked. Cookie, Terms, Shipping, Returns and FAQ links are hidden.
6. **Product "Resi / Returns" accordion text and the 5 contact FAQs?** Default: template text from the demo, with the claims the owner has not confirmed removed. The owner reviews the wording; plan-009 replaces it.
7. **About page "makers" and stats?** Default: dropped (the demo names and figures are fictional) until the owner supplies real ones.
8. **Home hero and promo images?** Default: text on a brand gradient, no photo, until plan-009 banners. The owner may supply 3 photos earlier.
9. **Demo products visible on the site?** Default: yes, until go-live (plan-015 deletes or replaces them).
10. **Shop "Solo preferiti" checkbox?** Default: replaced by a "I tuoi preferiti (n)" link to the wishlist page.
11. **"In offerta" filter based on the old "was" price?** Default: not shown (plan-010 owns offers). Cards still show the −% badge from `compare_at_price`.
12. **Novità tabs?** Default: "Tutti" + the first 4 active categories (by sort) that have new products.
13. **Contact messages: where do they go?** Default:
    - email to the Shop info email (fallback: all active owners);
    - no Telegram (no customer data in Telegram);
    - no portal inbox yet (plan-008/009);
    - kept for 24 months.
14. **Opening hours "today" highlight?** Default: no; hours stay free text.
15. **Shop page size?** Default: 30 cards per "Show more" step, at most 300 on one page.
16. **Footer "Regali aziendali"?** Default: link to Contact. "Traccia ordine" stays hidden until plan-005 Build B.
17. **Sold-out products in the sort order?** Default: last in "In evidenza" and "Più amati"; in their normal place for price and new.

## Verification
### Unit / integration tests
Folders: `apps/storefront/tests`, `apps/catalogue/tests`, `apps/stock/tests`, `apps/orders/tests`, `apps/content/tests`, `apps/shop/tests`, `apps/portal/tests`, `tests/test_architecture.py`.

**Public selectors (P):**
- **P1 Visibility:** an inactive product, an inactive category, and a product with only inactive or unpriced variants are absent from home, shop, counts, suggest, related and wishlist cards; their product URL is 404.
- **P2** `find_public_product`: right slug 200; other-language slug 301 to the canonical URL (IT and EN); unknown 404.
- **P3** `public_variant_stock`: never → out, 0 → out, ≤ threshold → low with hint, else ok (no hint).
- **P4** `units_sold_subquery` counts only SOLD_STATUSES within 90 days.
- **P5** `shop_cards`: sold_out when all active variants are out.

**Shop (F-shop, V):**
- **F-shop1 Facets:**
  - with `cat=fiori`, the category counts ignore `cat` but the occasion counts apply it;
  - price buckets are exact at the boundaries (25.00 is in 25–50);
  - M2M filters make no duplicate rows (a product in 2 occasions is counted once per occasion and once in the total).
- **F-shop2:** each sort order (featured / best / new / price / -price, sold-out last).
- **F-shop3:** bad params (`price=x`, `page=999`, `cat=<script>`, 50 slugs) → 200, ignored or capped.
- **F-shop4:** `page=3` full render shows 90 cards; HX `more=1` returns 30 + the next button; the last page has no button.
- **V1** query counts (Q2) with 5 and with 40 products are equal.
- **V2** the HX response has the OOB ids and `Vary: HX-Request`.
- **V7** `HX-History-Restore-Request` → full page.

**Product (D):**
- **D1:**
  - chip targets follow the keep-other-value rule;
  - `?v=` of an inactive or foreign variant is ignored;
  - the default-variant rule holds;
  - the variant image follows the variant;
  - the JSON has no SKU, threshold or cost.
- **D2** related order: same category (+2) beats one shared occasion.
- **D3** `alternate_paths` / hreflang use the per-language slugs; setlang from a product lands (after the 301) on the EN slug.
- **D4** the accordion shipping text shows the real fees and threshold from `shop`.

**Contact (C):**
- **C1** valid POST → 1 row + 1 outbox row (template `contact_message`, `to_address` = shop email), 302 `?sent=1`.
- **C2** blank shop email → one outbox row per active owner.
- **C3** honeypot or < 3 s → 302, 0 rows, 0 outbox.
- **C4** expired `ts` → 422.
- **C5** 6th POST from the same IP within the hour → 429 + `Retry-After`; nothing saved.
- **C6** lengths and CHECKs (DB level too); a name with `\n` → 422.
- **C7** HTML in the message is escaped in `email.html`; the subject has no user text.
- **C8** no name, email or message in the captured logs (`caplog`).
- **C9** the purge deletes rows older than 730 days (and their outbox rows) and keeps newer ones.
- **C10** missing CSRF → 403.

**Shell and others (H, W, S-shop, A):**
- **H1** the `test_storefront.py` CSP / no-inline scan covers all new templates.
- **H2** the hreflang exact-string test still passes.
- **H3** the portal Site view card markup is unchanged (snapshot).
- **H4** the context processor runs no queries on a portal page that does not read it.
- **H5** the footer shows the settings address / phone / P.IVA, hides empty ones, and lists the DB occasions.
- **W1–W3** `wishlist_cards`: order kept, > 100 ids capped, non-ints ignored, inactive dropped.
- **S-shop1** WhatsApp / social validation (http and foreign hosts refused); the service saves and logs one ActivityLog row; the portal form round-trips.
- **A1** `lint-imports` passes with the new `apps.content` layer; storefront does not import `ledger_paypal`.

### e2e
File `tests/e2e/test_storefront_ui.py`, marker `mobile`, seeded with `seed_demo_catalogue --images=placeholder` + `seed_demo_stock`.
- **E1 Layout** at 360 / 390 / 768 / 1280 (via `test_mobile_layout.py` CHECK_JS) on:
  - `/it/`, `/en/`;
  - `/it/negozio/`, `/it/negozio/?cat=box-regalo&sort=price`;
  - one product with variants (IT and EN);
  - `/it/chi-siamo/`, `/it/contatti/`, `/it/preferiti/`, `/it/privacy/`.
- **E2 Shop at 360:** open Filtri, tick a category → count and badge update without a full reload, URL updated, "Mostra N prodotti" closes the sheet; a reload keeps the filter.
- **E3** "Show more" appends 30 cards; back and forward work.
- **E4** live search "cand" shows ≤ 5 rows; Enter → shop `?q=cand`.
- **E5 Product:** picking another variant changes price, image and state, and the URL gets `?v=`; a sold-out variant disables the button.
- **E6 Wishlist:** heart on a card → header count 1 → the wishlist page shows it → unheart → empty state.
- **E7** the language switch on a product goes to the EN slug, and back.
- **E8 Contact:** submit → success state; 6 quick submits → rate-limit banner (the e2e DB is reset between runs).
- **E9** with JS disabled (`java_script_enabled=False`): shop filter via Apply, the product chip link and the contact form all work.

### Commands
```bash
.venv/Scripts/python.exe manage.py check
.venv/Scripts/python.exe manage.py makemigrations --check --dry-run
ruff check apps tests && ruff format --check apps tests
.venv/Scripts/python.exe -m mypy
.venv/Scripts/lint-imports
.venv/Scripts/python.exe -m pytest apps tests --ignore=tests/e2e -q -p no:cacheprovider
.venv/Scripts/python.exe -m pytest apps/storefront apps/content -q -p no:cacheprovider
# e2e on a separate port with the e2e DB (see .x/RESUME.md)
PYTHONPATH=.x/.tmp DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python.exe manage.py migrate
PYTHONPATH=.x/.tmp DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python.exe manage.py seed_demo_catalogue --images=placeholder
PYTHONPATH=.x/.tmp DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python.exe manage.py seed_demo_stock --qty 8 --force
PYTHONPATH=.x/.tmp DJANGO_SETTINGS_MODULE=e2e_settings .venv/Scripts/python.exe manage.py runserver 8001 --noreload
E2E_BASE_URL=http://localhost:8001 .venv/Scripts/python.exe -m pytest tests/e2e -m mobile --browser-channel chrome
# Lighthouse mobile (gate: Performance >= 85, Accessibility >= 90)
npx --yes lighthouse http://localhost:8001/it/ --only-categories=performance,accessibility --output=json --output-path=.x/.tmp/lh-home.json --chrome-flags="--headless=new"
npx --yes lighthouse "http://localhost:8001/it/negozio/" --only-categories=performance,accessibility --output=json --output-path=.x/.tmp/lh-shop.json --chrome-flags="--headless=new"
npx --yes lighthouse http://localhost:8001/it/prodotto/<a-seeded-slug>/ --only-categories=performance,accessibility --output=json --output-path=.x/.tmp/lh-product.json --chrome-flags="--headless=new"
```
Run Lighthouse against a non-DEBUG server with collected static files, or note in the report that DEBUG static serving lowers the Performance score.

### ui-verifier
At 360 / 390 / 768 / 1280, screenshots to `.x/.tmp/`:
1. `/it/`: the categories strip and the Novità chips scroll inside their box, not the page. A tab switches the cards.
2. `/it/negozio/`: Filtri sheet, counts update, zero options dimmed, density toggle only at 1280.
3. A product with 2 options: variant switching, sold-out variant greyed, disabled add-to-bag with the Contact link.
4. `/en/…`: the same in EN, and the language switch on a product.
5. `/it/contatti/`: send a message → success, and the email row is visible in the outbox (portal / DB).
6. Wishlist add / remove.
7. No console errors, taps ≥ 44 px, no horizontal scroll.
8. Lighthouse mobile on home, shop and product meets the gates.

## Hand-off to later plans
- **plan-005 Build B:**
  - make `storefront/partials/add_to_cart.html` work: `STOREFRONT_CART_ENABLED=True`, `hx-post` to `/cart/items/`;
  - show the cart icon (`sf.cart_enabled`) and the footer "Traccia ordine" link;
  - card `.pc-add` shows when the cart is on.
- **plan-007:** account icon / menu (`sf.account_enabled`); sync `nr-wish` into `WishlistItem` on login.
- **plan-009:**
  - replace the template text (hero, promos, about, FAQ, returns, privacy) at the same URLs;
  - `ContactMessage.privacy_version` → FK `PageVersion` (additive migration);
  - portal inbox uses `handled_by` / `handled_at`.
- **plan-010:** set `sf.offers_active`, add the `offer` param to `ShopQuery`, the home strip and the "Offerte" menu item.
- **plan-013:** stars on cards and the product page (`rating_count > 0`).
- **plan-015:** sitemap, structured data, canonical on filtered shop URLs, trigram search index if needed, delete the demo products.
