# Plan 009 slice A: Home & banners
Status: built + committed 2026-12-26 (not pushed) (build approved by the owner 2026-12-26) · Created: 2026-12-26 · Requirement: BRD 04 §6.2 (home hero & promo banners), 01 §2–3 · Decisions: D0001, D0008, D0009, D0011, D0012

**Owner decisions (2026-12-26):**
- The layout stays as it is: 1 hero + 2 promos. There is no slideshow.
- A banner has a start and an optional end. When it ends, the slot falls back automatically to the next banner, or to the built-in default.
- Only banners now; Pages come later.
- Owner only.

> **What this slice owns:**
> - the `content.Banner` model, its rules, services and selectors;
> - the shared storefront partials for the hero and the promos, plus the built-in default content;
> - the owner portal "Home & banners": list, editor with a live preview in an iframe, publish / end / unpublish / duplicate / delete.
>
> **Money:** none. No orders, payments, coupons or stock, so no adversarial review is required (CLAUDE.md §6). reviewer + security-auditor still run after the build, because of the uploads and the iframe.
>
> **Read "Amendments v1.1" at the end first: it overrides the sections above it.**

## Scope (In / Out)
**In**
- 3 editable slots: `hero`, `promo_a` (left / first), `promo_b`.
- Each banner has:
  - a desktop image, plus an optional phone image;
  - IT/EN texts (EN falls back to IT);
  - links (picker or checked same-site path);
  - text position, text tone and a 3×3 focus point;
  - an optional start and end.
- Draft → Publish. Status (live / scheduled / waiting / ended) is derived, never stored.
- Live pick per slot, with automatic fallback to today's built-in content.
- Live preview:
  - the real partials in an iframe;
  - Desktop/Mobile and IT/EN switches;
  - unsaved images are shown.
- Image checks:
  - a hard minimum size;
  - ratio warnings;
  - a readability warning.
- Audit + Activity log labels. Owner only.

**Out**
- Content Pages (BRD 10). This is slice B; "Pages" stays a placeholder.
- Offer strip / shop banners as Banner rows (plan-010 keeps its own images).
- Slideshow, rotation, priority field, click analytics.
- Product picker (a custom path covers it).
- Changing a banner's slot after creation.
- A "preview on the real home page" URL.
- A free crop editor.
- HTML in texts.
- Storefront hx-boost (on hold, D0011).

## Goal and acceptance criteria
| # | Criterion (each has a test) |
|---|---|
| AC1 | **Owner only.** Every `/portal/banners/...` route: anonymous → login redirect; staff and customer → 403.<br>Menu item `banners` gets `path="/portal/banners/"` (`apps/portal/menu.py:122`). It resolves to a real view, not the catch-all (`apps/portal/urls.py:32`).<br>Opening it from the sidebar keeps `window.__spa` (no reload). |
| AC2 | **Draft.** The owner creates a draft for one slot: name, images, IT/EN texts, link(s), position, tone, focus, optional start/end. Drafts never show on the site.<br>Drafts are lenient: only `slot` and `name` are required. |
| AC3 | **Live preview.** The real storefront partials render inside an `<iframe srcdoc>`.<br>Desktop = 1280 px and Mobile = 390 px, both scaled to fit. IT/EN switch. It refreshes about 0.4 s after an input.<br>A chosen but unsaved image shows at once. The preview POST writes nothing (no rows, no files). |
| AC4 | **Image checks.** Type and bytes go through `validate_image_upload` (`apps/core/uploads.py:25`); pixels must be ≤ `IMAGE_MAX_PIXELS`.<br>Below the hard minimum per slot → 422. Wrong ratio or below the recommended size → warning.<br>"Text may be hard to read" (light text on a bright zone, dark text on a dark zone) shows on the editor, the preview and the publish page. Warnings never block. |
| AC5 | **Publish.** Only from Draft. It needs an image, an IT headline, an IT button text and a link (also enforced in the DB).<br>An empty or past start → now. The end must be later than the start and later than now.<br>The confirm page shows the schedule, the warnings, the preview and which banner it replaces now. |
| AC6 | **Live pick.** A published banner is in window when `starts_at ≤ now` and (`ends_at` is null or `now < ends_at`).<br>Per slot the latest `starts_at` wins; on a tie, the higher id wins.<br>When the winner ends, the next in-window banner shows. If there is none, the **built-in default** shows (today's texts, links and images exactly). A slot is never empty. |
| AC7 | **Storefront hero.** `<picture>` + `<img fetchpriority="high">`, not lazy. The two `<link rel="preload">` in `home.html` point at exactly the same URLs and media as the `<source>`/`<img>`.<br>Position, tone and focus are CSS classes only: no `style=`, no inline script, CSP unchanged.<br>The trust line and the offer card stay. With an active offer, the text is on the left from 961 px. |
| AC8 | **IT/EN.** Each EN text falls back to IT when empty (`shop_format.tr` rule, `apps/core/templatetags/shop_format.py:26-34`).<br>Links render per language (`/it/negozio/?cat=x`, `/en/shop/?cat=x`). |
| AC9 | **Links.** Kinds: `shop`, `new`, `offers`, `category`, `occasion`, `recipient`, `about`, `contact`, `path`.<br>A path must start with `/it/` or `/en/` and be ≤ 200 chars, with no `//`, no scheme, no `\`, and no whitespace or control chars. A full URL on this site (the `SITE_URL` host) is cut to its path. Anything else → 422.<br>The path is checked again at render; a bad one falls back to the shop. A `category` link to a category that is not public renders the shop. |
| AC10 | **Actions** by status (table below). A stale edit or publish → 409 "changed since you opened it". An Ended banner is read-only.<br>Duplicate copies the images into a new draft. Delete removes the files after commit. |
| AC11 | **Audit.** Every write logs `content.banner.{created,updated,published,ended,unpublished,duplicated,deleted}` with ids, slot and the names of the changed fields; no PII.<br>The Activity log shows the banner name, linked to the editor. |
| AC12 | **Performance / layout.** The home page costs +1 query. The portal list has a fixed query count.<br>Lighthouse mobile `/it/` with a live banner: Perf ≥ 90 (today 94), CLS 0, A11y not lower.<br>No sideways scroll at 360/390/768/1280. Taps ≥ 44 px. No console or CSP errors. |

| Derived status | Edit | Publish | End now | Unpublish | Duplicate | Delete |
|---|---|---|---|---|---|---|
| Draft | yes | yes | – | – | yes | yes |
| Scheduled (published, start > now) | yes | – | – | yes (→ Draft) | yes | – |
| Live (in window, the slot's winner) | yes (saving changes the site) | – | yes | – | yes | – |
| Waiting (in window, a newer one wins) | yes | – | yes | – | yes | – |
| Ended (end ≤ now) | read-only | – | – | – | yes | yes |

Edits on a published banner:
- `starts_at` is locked once the banner has started (409 if changed).
- A new `ends_at` must be later than now (otherwise use End now; 422).
- On a banner that has not started yet, a start set in the past is stored as now.

## Approach (and rejected alternatives)
- **`apps/content`** (it already exists: `ContactMessage`, `apps/content/models.py:1-45`) owns the data, rules, services, reads and the presenter. Slice B Pages reuse it.
  - It may import `core`, `audit` and `accounts` only (`.importlinter:9-24`; content sits below catalogue, stock and marketing).
  - It reverses storefront URL *names* (`storefront:shop`, `:about`, `:contact`; `apps/storefront/urls.py:29-34`). That is not an import.
  - The storefront calls `content.selectors` + `content.presenter`. The portal calls `content.services` and `content.presenter`, plus `catalogue.public_selectors.public_terms` (`apps/catalogue/public_selectors.py:157`) for the term choices.
- **Presenter = one path for live, default and preview.**
  - `presenter.view_of(banner_or_unsaved_instance, lang, known_categories)` and `default_view(slot, lang, gift_box_slug)` both return a frozen `BannerView`. The partials read only `BannerView`.
  - The default uses `gettext` with today's exact msgids, moved from `home.html:13-18, 56, 60`, so the IT translations still apply. It uses today's static images: `hero.webp` 1600×900, `hero-sm.webp`, `promo-*.webp` 1000×640.
  - The portal preview builds an unsaved `Banner(**cleaned)` and calls the same `view_of`.
- **Templates.**
  - `templates/storefront/home/_hero.html` holds the whole `<section class="hero">`. `_promos.html` holds the section + 2× `_promo.html`. `home.html` and the portal frame include the same files.
  - Contract:
    - `_hero.html`: `b` (BannerView) + optional `offer` (HeroOffer); it reads `sf.free_shipping_threshold`.
    - `_promos.html`: `a`, `b`.
  - The hero moves from a CSS background (`pages.css:32-35`) to markup:
    - `<picture class="hero-media" aria-hidden="true">` with `<source media="(max-width: 640px)">` and `<img alt="" fetchpriority="high">`, absolutely positioned behind;
    - the veil is `.hero-in::before` (`isolation: isolate`); the text and the offer card sit above it.
  - Classes:
    - `bn-tone-light|dark`, `bn-pos-left|center|right`;
    - `bn-f-{tl,tc,tr,ml,mc,mr,bl,bc,br}`, which set `object-position` to 0/50/100 %;
    - `bn-fm` centres the uploaded phone image at ≤ 640 px.
  - Tones and buttons:
    - Light tone = today's brand-red veil (the same gradient stops).
    - Dark tone = a cream veil, ink text and a red accent.
    - Buttons: `btn-light`/`btn-ghost` for the light tone, `btn-red`/`btn-line` for the dark tone.
  - Position:
    - `.has-offer` forces the text left from 961 px.
    - On phones, position only sets the text alignment.
- **Preview iframe.**
  - The editor posts the form (without files) to `/portal/banners/preview/`. It returns the warnings + `<iframe class="bn-frame" sandbox="allow-same-origin" srcdoc="{{ doc }}">`.
  - `doc` = `portal/banners/_frame.html`: a full storefront document (fonts, cards, style, utilities, pages and banners CSS) with `<body inert>` and the partials inside `{% language %}`. Media queries run at the iframe width, so Desktop and Mobile are exact, and storefront CSS never touches portal CSS.
  - `static/portal/banners.js` (sets up on `htmx:load`):
    - reads chosen files with `FileReader` into data URLs (CSP allows `img-src data:`, not `blob:`);
    - after each frame load, puts them into `[data-bn-src=main|phone]`;
    - sets the hidden `pending_image=1` / `pending_image_size=WxH` (and the mobile pair), so the server's size rule speaks and the readability check says "checked when you save";
    - scales the iframe and sets its height via CSSOM (allowed under `style-src 'self'`).
  - Without JS: an unscaled 390 px frame that scrolls.
- **Images.**
  - New `core.imaging.normalize_banner(file, *, max_side, small_side, max_pixels)`. It is like `normalize_image` (`apps/core/imaging.py:62`), plus:
    - alpha flattened on white; RGB WebP q82;
    - an optional small copy;
    - the source width/height;
    - `luma` = `img.convert("L").resize((3, 3), BOX)` → 9 ints.
  - Files are processed before the transaction. New files are tracked and dropped on rollback; old files are deleted on commit (`apps/core/files.py:12`). This mirrors offers (`services/offers.py:355-399`).
- **Readability** (one rule: `banner_rules.readability`).
  - The zone is the image column under the text: left c0, centre c1, right c2.
    - hero, desktop image: all 3 rows of that column;
    - promo: rows 1–2;
    - phone image (or the desktop image on phones): all 9 cells.
  - Warn when the zone mean is > `LIGHT_TEXT_MAX=170` with light text, or < `DARK_TEXT_MIN=90` with dark text.
  - It is computed at render from the stored luma + the current tone/position.
- **Rejected:**
  - An inline preview div. Media queries follow the portal window, so Desktop/Mobile would be fake, and storefront `.btn`/`h1` CSS would clash with the portal.
  - Container queries: a large storefront CSS rewrite.
  - Upload-to-draft for previews: a live banner's image would change before Save.
  - Client-side brightness: a second measurer.
  - `blob:` URLs: CSP blocks them.
  - A `priority` field or a per-slot exclusion constraint: the owner wants overlaps with fallback.
  - `focus_x/focus_y` percentages: they need inline styles.
  - External link targets: phishing risk, no need.
  - Re-authentication: this is content, not money.
  - Stock `Msg` / marketing `require_owner`: layer violations. Content gets its own `services/_common.py`, and the portal is English (D0012).

## Work packages (non-overlapping files)
Order:
1. WP-A.
2. WP-B and WP-C in parallel (the partial contract above is fixed; C's `_frame.html` includes B's partials).
3. WP-D.

| WP | Files (new unless *edit*) | Content |
|---|---|---|
| **A Content core** | `apps/content/banner_models.py`, `banner_rules.py`, `presenter.py`, `services/_common.py`, `services/banners.py`, `migrations/0002_banners.py`<br>*edit:* `apps/content/models.py` (re-export), `selectors.py`, `errors.py`, `apps/core/imaging.py` (+`normalize_banner`, `BannerProcessed`), `pyproject.toml` (mypy `files` += the banner modules)<br>tests: `apps/content/tests/{banner_helpers,test_banner_models,test_banner_rules,test_banner_services,test_banner_selectors,test_banner_presenter}.py`, `apps/core/tests/test_imaging_banner.py` | Model + constraints.<br>Rules: status, window `Q`, live pick, links, image specs, readability.<br>Services.<br>Selectors:<br>• `live_banners(now) -> dict[slot, Banner]`: 1 query, `DISTINCT ON (slot)` ordered by slot, -starts_at, -id;<br>• `banner_list(q, status, slot, now)`;<br>• `banner_counts(q, slot, now, live_ids)`: 1 aggregate;<br>• `get_banner(id)`.<br>Presenter: `BannerView`, `Cta`, `Picture`, `HomeBanners`, `href_for`, `default_view`, `view_of`, `home_views`. |
| **B Storefront** | `templates/storefront/home/_hero.html`, `_promos.html`, `_promo.html`, `static/storefront/css/banners.css`, `apps/storefront/tests/test_home_banners.py`<br>*edit:* `apps/storefront/selectors/home.py` (+`home_banners(lang, sections, now=None)`: the gift-box slug and public category slugs come from `sections.categories`, 0 extra queries, + `live_banners`), `apps/storefront/views/home.py` (context `banners`), `templates/storefront/home.html` (preload from `banners.hero.picture`; includes replace lines 9-28 and 52-63), `static/storefront/css/pages.css` (delete lines 32-35; the line 8 gradient stays as the fallback), `apps/storefront/tests/test_home.py` (query budget 15→16), `apps/storefront/tests/test_offers_cards.py` (21→22) | Partials, CSS, view context. `HomeSections` is unchanged. `banners.css` is loaded after `pages.css`, on home only. |
| **C Portal** | `apps/portal/content/{__init__,urls,forms_banners,views_banners,views_banner_actions,views_banner_preview}.py`<br>`templates/portal/banners/{list,_rows,_live_now,slot_pick,form,_focus,_link,_preview,_frame,confirm}.html`<br>`static/portal/banners.css`, `static/portal/banners.js`<br>tests: `apps/portal/tests/{test_banner_pages,test_banner_preview,test_banner_activity}.py`<br>*edit:* `apps/portal/urls.py` (splice before line 32), `apps/portal/menu.py:122` (path), `apps/portal/activity/labels.py` (7 labels; `content.banner` in `object_refs`/`_ref`, 1 query, link to `banner_edit`), `templates/portal/base.html` (+ the `portal/banners.js` script line only) | Thin views. Forms check shapes, term slugs (`public_terms`) and the path.<br>The editor loads `portal/marketing.css` (`.cp-cols/.cp-side`) + `banners.css`.<br>The active-offer note uses `marketing.offer_selectors.active_offers(now)`. |
| **D E2E + docs** | `tests/e2e/banner_seed.py`, `tests/e2e/test_banner_ui.py`<br>*edit:* `docs/architecture/data-model.md:176`, `docs/ROADMAP.md`, `docs/plan-009/plan.md` (build notes), `.x/` | Seed and clean up by the name prefix `ZZ e2e`. |

**Service signatures (WP-A).**
- Every call does `require_owner` (a fresh DB read) inside `transaction.atomic`.
- Writes lock the one row with `select_for_update`.

```python
BannerInput(slot, name, eyebrow_it/en, headline_it/en, accent_it/en, text_it/en, cta_text_it/en, cta_kind, cta_ref,
            cta2_text_it/en, cta2_kind, cta2_ref, position, tone, focus, starts_at, ends_at,
            image: IO|None, image_mobile: IO|None, remove_image_mobile: bool)
create_banner(*, actor, data) -> Banner                                   # always Draft; 422 BannerInvalid(errors)
update_banner(banner_id, *, actor, loaded_at, data) -> Banner             # 409 StaleBanner / BannerStateError(ended, started start)
publish_banner(banner_id, *, actor, loaded_at) -> Banner                  # 409 not Draft / stale; 422 missing fields, end <= now
end_banner(banner_id, *, actor) -> Banner                                 # Live/Waiting -> ends_at = now
unpublish_banner(banner_id, *, actor) -> Banner                           # Scheduled -> Draft
duplicate_banner(banner_id, *, actor) -> Banner                           # files copied to new names, dates cleared, "Copy of …"
delete_banner(banner_id, *, actor) -> None                                # Draft / Ended only
banner_rules.display_status(b, now, live_ids) -> "draft"|"scheduled"|"live"|"waiting"|"ended"
banner_rules.clean_link(kind, ref, *, site_host) -> str                   # raises ValueError(message)
banner_rules.image_problems(slot, which, w, h) -> (errors, warnings); banner_rules.readability(...) -> list[str]
```

Errors (`apps/content/errors.py`), as class and HTTP status:

| Error | Status |
|---|---|
| `BannerError(status)` | the base class; carries the status |
| `BannerNotFound` | 404 |
| `NotOwner` | 403 |
| `StaleBanner` | 409 |
| `BannerStateError` | 409 |
| `BannerInvalid(errors: dict[field, list[str]])` | 422 |

## Data / migrations
```text
content.Banner  (apps/content/banner_models.py, re-exported by models.py)
  slot char(8) hero|promo_a|promo_b · name char(80) (portal only) · status char(9) draft|published (default draft)
  starts_at, ends_at timestamptz NULL · published_at timestamptz NULL (first publish, info)
  eyebrow_it/en char(40)* · headline_it/en char(70) · accent_it/en char(50)* · text_it/en char(180)
  cta_text_it/en char(28) · cta_kind char(10) · cta_ref char(200)
  cta2_text_it/en char(28)* · cta2_kind char(10)* · cta2_ref char(200)*          (* hero only)
  position char(6) left|center|right (left) · tone char(5) light|dark (light) · focus char(2) tl..br (mc)
  image, image_small, image_mobile ImageField NULL (upload_to banners/<uuid4hex>.webp, max_length 200)
  image_w, image_h, mobile_w, mobile_h int NULL (source size) · image_luma, mobile_luma JSON list (9 ints, service-only)
  created_by FK user PROTECT NULL · created_at · updated_at (stamp set by services; stale guard; no auto_now)
CHECKs (content_banner_*):
  slot_ok, status_ok, position_ok, tone_ok, focus_ok, cta_kind_ok (in kinds or ''), cta2_kind_ok
  window_ok: ends_at IS NULL OR starts_at IS NULL OR ends_at > starts_at
  published_has_start: status='draft' OR starts_at IS NOT NULL
  published_complete: status='draft' OR (image<>'' AND headline_it<>'' AND cta_text_it<>'' AND cta_kind<>'')
  cta2_complete: status='draft' OR cta2_kind='' OR cta2_text_it<>''
  hero_only: slot='hero' OR (eyebrow_*='' AND accent_*='' AND cta2_kind='' AND cta2_text_*='')
  name_not_blank: name ~ '\S'
Index content_banner_live (slot, starts_at) WHERE status='published'
```

Image specs (`banner_rules.IMAGE_SPECS`). Bytes ≤ `PRODUCT_IMAGE_MAX_BYTES`; pixels ≤ `IMAGE_MAX_PIXELS` (`config/settings/base.py:284-285`).

| Image | Hard min | Recommended | Ratio warning outside | Stored max side / small |
|---|---|---|---|---|
| hero desktop | 1200×400 | 1920×800 | 1.6–3.2 | 1920 / 960 |
| hero phone | 600×600 | 1080×1350 | 0.6–1.25 | 1080 / – |
| promo desktop | 800×480 | 1200×760 | 1.3–2.0 | 1200 / 720 |
| promo phone | 600×400 | 900×700 | 0.9–1.6 | 900 / – |

Migration `0002_banners` (depends on `content.0001_initial` + `AUTH_USER_MODEL`):
- It is additive: no backfill, nothing destroyed. Reverse drops the table; the files stay in `MEDIA_ROOT/public/banners/`.
- Run it on the dev DB first. **Ask the owner before migrating the VPS DB.**
- No admin.

## URLs / endpoints
- All are `@require_role(Role.OWNER)`. No re-auth.
- Every write answers 303 (`see_other`).
- Pages use `protect()`.
- No JSON API.

| Method & path (name) | Request | Response |
|---|---|---|
| `GET /portal/banners/` (`banners`) | `q`, `status=live\|scheduled\|draft\|ended`, `slot`, `page` | list; live search swaps `#p-list` |
| `GET /portal/banners/new/` (`banner_new`) | `slot` optional | slot picker (no or invalid slot), or the form with the name prefilled "Hero – 26 Dec" |
| `POST /portal/banners/new/` | form + files, `intent=save\|publish` | 303 → editor (or → the publish page)<br>422: values kept; the alert says "choose the image again" if one was sent |
| `GET, POST /portal/banners/<id>/` (`banner_edit`) | form + `loaded_at` | 200 · 303 · 422 · 404<br>409 stale: banner + "Reload"<br>Ended: read-only GET; POST → 409 message + 303 |
| `GET, POST /portal/banners/<id>/publish/` (`banner_publish`) | `loaded_at` | GET: confirm page (summary, warnings, preview, "replaces X")<br>POST: 303 · 409 · 422 (the missing fields are listed, with a link back to the editor) |
| `GET, POST /portal/banners/<id>/end/` · `/unpublish/` · `/delete/` | – | GET: `confirm.html`<br>POST: 303 · 409 wrong state (message + 303) |
| `POST /portal/banners/<id>/duplicate/` (`banner_duplicate`) | – | 303 → the new draft |
| `POST /portal/banners/preview/` (`banner_preview`) | form fields without files, `banner` (id), `pv_lang`, `pending_image(_size)`, `pending_mobile(_size)` | **200** always: `_preview.html` (warnings + iframe). Writes nothing. |
| `GET /<lang>/` (home) | – | unchanged URL; hero and promos come from the live banners or the default |

## UI (pages, states, phone layout)
These rules apply to every page:
- Phone first. The portal is in English; the storefront is IT/EN.
- Inputs ≥ 16 px; taps ≥ 44 px.
- No `style=` and no inline script; page JS sets itself up on `htmx:load`.
- `#p-results` / `#bn-preview` carry `hx-disinherit`.

**List `/portal/banners/`**
- At 360 px:
  - `.p-head`: "Home & banners" + `.p-count` + `btn-primary` "New banner".
  - **On the home page now** (`_live_now.html`): 3 cards (Hero / Promo left / Promo right) in a horizontal scroll. Each card shows:
    - a 16:9 thumb (`image_small` or the static default);
    - the name, or "Built-in default";
    - "until 26 Dec 23:59" or "no end";
    - tap → editor.
  - `nav.s-stats` cards: All (`image`), Live (`check`), Scheduled (`clock`), Drafts (`pencil`), Ended (`history`). The counts come from one aggregate; Live = `pk__in=live_ids`.
  - Search + slot select.
  - Rows `li.s-row > a.s-link`: a 96×54 thumb, the name, slot · status pill, and a line with the dates. Waiting rows show "a newer banner is shown".
- From 768 px: `.s-thead` with Banner · Slot · Status · Dates.
- Pager: `numbered_pager`.
- States:
  - empty: "No banners yet. The home page shows the built-in hero and promos." + New;
  - no results: "Nothing matches" + Clear.

**Slot picker `/new/`:** 3 tap cards, each ≥ 88 px: a thumb of what is live now, the label, and "Now: <name> / Built-in". 3 columns from 768 px.

**Editor (new / edit)**
- At 360 px, top to bottom:
  - head: back, title, status pill;
  - alert area: 422 / 409 / read-only ("This banner has ended. Duplicate it to use it again.").
- **Preview** `<details open>` sits on top:
  - Desktop/Mobile segmented switch + IT/EN switch;
  - warnings with `role="status"`;
  - the scaled iframe;
  - when an offer is running, a note: "An offer is running: on desktop its card takes the right side".
- Sections:
  - **Basics:** name, slot (read-only).
  - **Image:**
    - desktop upload + thumb;
    - focus: a 3×3 radio grid (44 px cells) over the thumb;
    - phone upload + Remove;
    - a help line with the recommended size.
  - **Texts – Italian** and **Texts – English** ("Empty: Italian is shown"). Hero-only fields are shown for the hero only.
  - **Link(s):** `cta_kind` select + the matching control (term select or path input). Hide the others with CSS `:has()`; the server uses only the matching one.
  - **Look:** position (3 radio cards), tone (2 radio cards with swatches).
  - **When:** start (empty = when published) and an optional end, as `datetime-local` in Europe/Rome.
- Sticky save bar:
  - Draft: [Save draft] [Publish…];
  - Published: [Save changes] + the note "Live: changes show on the home page when you save".
  - Per the status table: Duplicate / End now / Unpublish / Delete in a "More" row, each ≥ 44 px.
- From 1024 px: two columns, form | sticky preview (`.cp-cols`).
- Preview states:
  - the first render comes from the server on GET;
  - while refreshing: `aria-busy`;
  - on an error, the last preview stays.

**Confirm pages:** one card with a `<dl>` summary, the warnings and (for publish) the preview; a full-width primary button + Back.

**Storefront home**
- At 360 px:
  - the text sits over the image, with the veil;
  - the CTAs sit side by side (the rules in `pages.css:59-69` are kept);
  - the trust line is in 2 columns;
  - the offer card sits under the text;
  - the promos are stacked, each ≥ 220 px.
- From 961 px: the text is left, centre or right, and the veil follows that direction. With an offer, the text is on the left and the card on the right.
- 1280 px: as today.

## Risks
| Risk | Mitigation |
|---|---|
| `srcdoc` iframe under the CSP | **Spike S1 done 2026-12-26 (orchestrator): passes in Chromium** under the exact portal CSP (`frame-ancestors 'none'` too).<br>Storefront CSS loads inside; media queries follow the frame width (390 → phone gradient, 1280 → desktop); the parent can write `data:` URLs into the frame; no console errors.<br>Fallback (not needed): a named iframe + form `formtarget`, with `frame-ancestors 'self'` through `apps/portal/reports/http.py:67-70`. |
| LCP regression | `<img fetchpriority=high>`.<br>The preload equals the source URL and media (`(max-width: 640px)` / `(min-width: 641px)`).<br>WebP images ≤ 1920 / 960 px.<br>Absolute positioning, so no CLS.<br>Lighthouse before and after. |
| CSP / XSS | Texts are autoescaped and contain no HTML.<br>Links come from a whitelist or a checked path, and are checked again at render.<br>`srcdoc` is escaped. The frame has `sandbox="allow-same-origin"` and `<body inert>`. |
| Upload abuse | Magic-byte sniff, a pixel limit before decode, re-encode to WebP, random names, owner only. |
| A live banner's image goes missing | Old files are deleted only after commit.<br>Delete is refused while Live/Scheduled/Waiting.<br>The `.hero-in` brand gradient stays as the background fallback. |
| Media on the VPS | `/media/*` is already served (`docker/app.caddy:35-40`).<br>Random file names, so no stale cache.<br>Check that the media backup covers `banners/`. |
| Migration on the VPS | It is additive. Ask the owner before deploying. |
| Query-count tests | A deliberate +1: `test_home.py:152-164` (15→16) and `test_offers_cards.py:257-269` (21→22). |
| Overlaps confuse the owner | The "Waiting" status + hint.<br>The publish page names the banner it replaces.<br>The live-now strip. |

## Verification (exact commands, UI checks)
```bash
.venv/Scripts/ruff check . && .venv/Scripts/ruff format --check apps tests
.venv/Scripts/python -m mypy
.venv/Scripts/lint-imports
.venv/Scripts/python manage.py makemigrations --check --dry-run
.venv/Scripts/python manage.py check
TEST_DB_NAME=test_nrgift_banners .venv/Scripts/python -m pytest apps/content apps/core apps/storefront apps/portal -q -p no:randomly
# e2e, one file at a time, against a server on :8001 (.x/.memory/facts.md):
E2E_BASE_URL=http://127.0.0.1:8001 PYTHONIOENCODING=utf-8 E2E_OWNER_PASSWORD="$(tr -d '\r\n' < .x/.tmp/e2e_pw.txt)" .venv/Scripts/python -m pytest tests/e2e/test_banner_ui.py -p no:randomly -q
# then test_offer_storefront_ui.py and test_spa_nav.py the same way
```

What each test file proves:
- **test_banner_rules:**
  - the status table at its edges (start = now, end = now);
  - live pick:
    - overlap → the latest start wins; a tie → the higher id;
    - the winner ends → the older one shows;
    - none → the default;
  - links: every kind, plus path cases:
    - `/it/x` is accepted;
    - refused: `//evil`, `https://evil.com`, `javascript:`, `/\x`, `/portal/`, spaces, 201 chars;
    - `https://<site>/en/x` → `/en/x`;
  - the image specs;
  - the readability table.
- **test_banner_models:** every CHECK raises `IntegrityError`.
- **test_banner_services:**
  - create = draft; files go under `banners/`; the luma is stored;
  - update:
    - stale → 409; ended → 409; a started start → 409;
    - a replaced image deletes the old file on commit;
    - a rollback removes the new files;
  - publish rules;
  - the states for end, unpublish and delete;
  - duplicate copies the files;
  - a staff actor → 403;
  - audit rows contain no PII.
- **test_banner_selectors:**
  - `live_banners` costs 1 query and returns at most one banner per slot;
  - the counts come from 1 aggregate;
  - the filters work.
- **test_banner_presenter:**
  - the default views equal today's texts, links and images (with and without `box-regalo`);
  - EN falls back to IT per field;
  - `href_for` for each kind × language;
  - a bad path or an unknown category → the shop.
- **test_imaging_banner:**
  - the luma of white, black and split images;
  - alpha is flattened;
  - the small copy and the source size;
  - a bad file is refused.
- **test_home_banners:**
  - with no banners: today's hero and promos (IT + EN), and the preload is static;
  - a live hero:
    - shows its h1, em, eyebrow and CTAs;
    - `img[fetchpriority=high]` src == the preload href;
    - the phone `<source>` is there;
  - draft, scheduled and ended banners are not shown; the fallback chain works;
  - EN falls back to IT;
  - offer + banner → `has-offer`, the card and the trust line;
  - no `style=` and no inline script;
  - the query budget.
- **test_banner_pages:**
  - every route: anonymous → 302 to login; staff → 403; customer → 403;
  - the menu path is set, and the page is not the placeholder;
  - the list counts and a fixed query count;
  - new / edit: 200, 303, 422 and 409;
  - an ended banner is read-only;
  - every action, with its state errors;
  - duplicate.
- **test_banner_preview:**
  - returns 200 and writes nothing (no rows, no files);
  - the iframe `srcdoc` holds the escaped headline;
  - the IT/EN switch;
  - the readability warning for a saved bright image + light text, and its suppression with `pending_image=1`;
  - the size hint from `pending_image_size`;
  - bad values never give a 500.
- **test_banner_activity:**
  - the labels, the banner name and the link;
  - a deleted banner shows "Banner #id" without a link.
- **Existing tests:**
  - `test_home.py`: the texts and the `cat=box-regalo` links;
  - `has-offer` / `data-countdown` in `test_home.py` and `test_offers_cards.py`;
  - `apps/portal/tests/test_portal.py:14` (`SECTION_ITEMS` drops `banners` by itself) and `:221-232` (no inline style or script in portal templates);
  - e2e `test_offer_storefront_ui` (the `.hero-offer` markup is unchanged).

**UI check (360 / 390 / 768 / 1280):** no sideways scroll, taps ≥ 44 px, no console or CSP errors.
1. `/portal/` → sidebar "Home & banners". `window.__spa` is kept, and the list shows 3 "Built-in default" cards.
2. New → Hero → name, IT + EN headline, button text, link "Shop" → choose a generated 1920×800 dark JPG.
   - The preview shows it within about 1 s.
   - Mobile switch → a 390 px frame. EN switch → the EN headline.
3. Save draft → status Draft and no warning. Tone Dark → the readability warning appears. Back to Light.
4. Publish… → the page says it replaces "Built-in default" → Publish → Live; the live-now card shows the banner.
5. `/it/` and `/en/` at 360 and 1280:
   - the h1 has the headline;
   - the `img` src is under `/media/banners/`;
   - no sideways scroll;
   - with an active offer: text on the left and the card on the right at 1280.
6. End now → the default ("chosen in Florence.") is back. Duplicate → a new draft with the image. Delete it.
7. Lighthouse mobile:
   - `/it/` default and with a live banner: Perf ≥ 90, CLS 0;
   - `/portal/banners/`: Perf ≥ 85, A11y ≥ 90.

## Assumptions checked / to check
**Checked:**
- the catch-all + `find_item` (`apps/portal/views.py:62-74`, `menu.py:250-255`);
- the layers (`.importlinter:8-24`);
- `apps/content` exists;
- `core/files.delete_files_on_commit` (`apps/core/files.py:12`);
- `object_type = label_lower` (`apps/audit/services.py:33`);
- `sf` is a global context processor, so the trust line works in the frame (`config/settings/base.py:74-81`);
- there is no page cache;
- the CSP (`base.py:216-226`);
- the hero image is 1600×900;
- the e2e suite has no hero/promo selectors;
- **S1** (see Risks).

**To check while building:**
1. htmx swaps an iframe with a large `srcdoc`, and `hx-params="not image,image_mobile"` drops the files.
2. `distinct("slot")` with `order_by("slot", "-starts_at", "-id")` works on PG17 (a test covers it).
3. The moved msgids keep their IT msgstr (see A5).
4. The cream veil + ink text reaches ≥ 4.5:1 contrast.
5. The readability constants (170/90) hold against 3 real photos.
6. A boosted multipart POST works (it does for offers: `templates/portal/offers/form.html:23`).

## Owner questions (the defaults are used; the owner can change them later)
| # | Question | Default |
|---|---|---|
| Q1 | Re-enter the password before saving or publishing? | **No**: owner-only + audit log (content, not money). |
| Q2 | A custom path link is used for both languages. | **Yes**: the list choices follow the visitor's language. |
| Q3 | Light text uses today's brand-red veil. | **Yes**: today's look. |
| Q4 | On overlaps, the one that started last shows; the other returns when it ends. | **Yes**. |
| Q5 | Ended banners are kept for re-use (Duplicate) until deleted. | **Yes**. |

## Amendments v1.1 (orchestrator, 2026-12-26; these override everything above)
- **A1 No rows-per-page menu.** The banner list uses a fixed `PAGE_SIZE = 50` with `numbered_pager(page, link, key="", per_page=PAGE_SIZE, next_url=…)`, like the Users list. Do not add `banners.per_page` to `apps/portal/selectors.py` or a per-page route: a year of banners is a handful of rows.
- **A2 Files another tab is changing right now.** These have uncommitted changes from parallel PayPal work. Touch them only as stated:
  - `templates/portal/base.html`: add exactly one line, `<script src="{% static 'portal/banners.js' %}" defer></script>`, after the `portal/js/returns.js` line. Nothing else.
  - `tests/e2e/test_mobile_layout.py`: **do not edit.** `test_banner_ui.py` checks the 4 widths for the banner pages itself.
  - `locale/*`: **do not run `makemessages`/`compilemessages`** and do not edit `.po`/`.mo` (see A5).
  - `docs/ROADMAP.md`: the orchestrator edits it at the end.
- **A3 Parallel builders.** WP-B and WP-C each run pytest with their own `TEST_DB_NAME` (`test_nrgift_wpb`, `test_nrgift_wpc`). Run e2e files one at a time.
- **A4 Owner questions Q1–Q5:** the defaults are taken.
- **A5 Storefront strings.**
  - The built-in default must reuse today's exact msgids (from `home.html`), so the existing IT translations keep working without touching the `.po`.
  - Add **no new storefront-visible strings**. Image `alt` stays empty, as it is today, because the images are decorative.
  - Portal strings are English (D0012) and need no translation.

## Build notes (2026-12-26, home PC)
- **Order:** WP-A (content core) → WP-B (storefront) ∥ WP-C (portal) → reviewer + security-auditor → fix round 1 → WP-D (e2e). Spike S1 passed before WP-C.
- **Reviews:** no Critical / Major / High / Medium. Fix round 1 handled 10 reviewer findings and 3 security findings; finding 7 was accepted as planned. Four of them had failing-first tests:
  - the locked start after a 422 / 409;
  - the 422 preview from the posted values;
  - a duplicate without its files;
  - the banner pixel cap.
  - The others are listed below:
    - a ResizeObserver leak;
    - one live region for the warnings (`#bn-warns`, OOB);
    - the rules moved into `apps/content` (`banner_rules.image_warnings`, `presenter.preview_views`, `GIFT_BOX_SLUG` in `banner_rules`);
    - `forced_left` when an offer runs;
    - the thumb is restored when a file is cleared;
    - small lazy thumbs;
    - the End wording for a Waiting banner;
    - MemoryError / struct.error → 422;
    - the editor reads only JPEG/PNG/WebP/GIF ≤ the byte limit.
- **Changes after the reviews (orchestrator):**
  - **Pixel cap (overrides AC4):** a banner PNG / WebP / GIF is limited to 16 MP (`BANNER_MAX_PIXELS`), because it is decoded in full. A JPEG keeps `IMAGE_MAX_PIXELS` (40 MP), because it shrinks while it decodes: a 24–50 MP phone photo stays accepted. Covered by `test_a_big_jpeg_phone_photo_is_kept`.
  - **Readability is veil-aware:**
    - The 3×3 luma is blended with the veil the visitor sees (`banner_rules.VEILS`: the weakest alpha under the text and the veil's luma per hero/promo × tone × desktop/phone). Measured on today's photos, the bare-photo rule warned on the default `promo-new.webp` with light text, although the dark veil keeps it readable.
    - With today's veils no photo makes the text hard to read, so the warning only fires if a veil is made lighter in the CSS (and copied into `VEILS`).
    - The plumbing tests run on a thin veil.
  - **Activity log:** a new area "Site content" (`content.*`) in the area filter.
  - **`tests/e2e/test_spa_nav.py`:** Products now loads `stock.css` (the list pattern, 2026-12-26), so the "dropped sheet" check uses `customers.css`.
  - **`tests/e2e/test_banner_ui.py`:** image checks wait with `img.decode()` instead of reading `complete` at once.
- **Checks (real):**

  | Check | Result |
  |---|---|
  | `ruff` / `format` | clean |
  | `mypy` | 228 files clean |
  | `lint-imports` | 7 kept |
  | `makemigrations --check` | clean |
  | unit: content + core + storefront + portal | 3076 passed, 1 skipped (final) |
  | e2e `test_banner_ui.py` | 7/7, four runs in a row (server on :8015 with the e2e settings; :8001 belonged to another session) |
  | e2e `test_spa_nav` | 12/12 after the test update |
  | e2e `test_offer_storefront_ui` | 9 passed, 3 failed: the seed offer `zz-spring` ("starts in 3 days") was seeded 3 days ago and is active now; this is a pre-existing e2e DB state, not caused by the banners |

- **Not run:**
  - Lighthouse (portal banners, `/it/` with a live banner);
  - the full unit suite (only the 4 touched apps);
  - the e2e suite beyond the 3 files above.
- **Migration:** `content.0002_banners` is applied on the dev DB and the e2e DB. The VPS is not touched: ask the owner before the deploy.
