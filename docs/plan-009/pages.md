# Plan 009 slice B: Content pages
Status: **built 2026-12-27, committed 2026-12-27** · v1.1 (adversarial review folded in, see "Amendments v1.1" at the end; they override the sections above) · Created 2026-12-26 · Requirement: BRD 10, BRD 04 §3 (Pages), §6.2, §6 ("Save draft · Preview · Publish", scheduling) · Decisions: D0001, D0006, D0008, D0009, D0011, D0012 · Builds on slice A ([plan.md](plan.md), with Amendments v1.1 and Build notes)

**Owner decisions (2026-12-26, binding)**
1. The editor is a toolbar rich-text editor: headings, bold, italic, bullet and numbered lists, link, image. Text pasted from Word is cleaned automatically. The server keeps only safe tags.
2. Legal versions start now. Each publish of Terms or Privacy creates a new version number. Checkout, the contact form and Google sign-up store the version the customer actually saw or accepted. No money rule changes.
3. Live fields: the owner types tokens such as `[pay_later_limit]`, and they render from the current shop settings. The Seller box on legal pages stays automatic.
4. Owner only. "Staff may edit the FAQ" is Out.
5. Pages only (banners are done).

> **Money:** this slice touches checkout, because orders store the legal version. Under CLAUDE.md §6 it therefore needs an **independent adversarial review (architect)** before it is called final. Nothing confirms, prices, reserves or records money differently. `apps/orders/*` is **not edited**: the fields `Order.terms_version` / `privacy_version` already exist. After the build, reviewer and security-auditor also run, because of the stored HTML, the uploads and the iframe.

## Scope
**In**
- 8 **system pages**: privacy, cookie, terms, returns, shipping, faq, about, corporate. A data migration seeds them. They can never be deleted.
- **Custom pages**: "New page", one slug used for both languages, a "Show in the footer" switch, and delete.
- **Draft, then Publish**, with an "Effective from" date (empty means now, a future date means scheduled). Every publish makes a new **immutable** version. **History** lets the owner view a version, copy it into the draft, or withdraw a scheduled one.
- **Built-in fallback**: about, privacy and terms keep rendering today's templates until their first version is in force. The other 5 system pages and all custom pages answer 404, and their links stay hidden, until then.
- **Starting drafts** come from repo files that are copies of today's texts, with tokens. Legal starters begin with a DRAFT note.
- **Legal codes**: terms and privacy codes are carried in hidden fields at checkout. The checkout refuses with "please accept again" when a code changed, and stamps the server's current codes. The contact form and Google sign-up store the privacy code that was shown. ConsentRecords store the privacy code in force.
- **Live fields** (tokens), a **stdlib sanitiser**, the **editor JS**, an **image upload** endpoint and a daily orphan-image purge.
- A **preview** in an iframe built from the storefront's own partial: IT/EN and Desktop/Mobile.
- Storefront URLs (IT/EN), hreflang and the language switch, the footer "Information" column, the cookie-bar link, the FAQ link on the contact page, `.prose` styles, and `<title>` / meta description.
- Audit rows and Activity labels for `content.page.*`.

**Out**
- Staff editing (the FAQ too).
- Per-language slugs for custom pages.
- Shipping and Returns links on the product, cart or order pages.
- FAQ JSON-LD and a sitemap.
- Tables, colours, alignment, embeds and files.
- Pasting or dragging images into the editor (the Image button is the only way).
- Autosave.
- Asking for acceptance again when cookie or returns change. Asking for a fresh tick on the contact form.
- Showing the built-in v0 text inside History.
- Editing the About "What we believe in" cards and the visit block.
- Unpublishing a system page.

## Acceptance criteria (each has a test)
| # | Criterion |
|---|---|
| AC1 | **Owner only.** Every `/portal/pages/...` route sends an anonymous visitor to the login page and answers 403 to staff and customers. The image upload answers 403 to staff.<br>`MenuItem("pages")` gets `path="/portal/pages/"` (`apps/portal/menu.py:129`) and resolves to a real view, not the catch-all.<br>Opening it from the sidebar keeps `window.__spa`. |
| AC2 | **System pages.** After migrate, exactly 8 `Page` rows with `kind=system` exist, in the fixed order. `delete_custom_page` on one → 409. In SQL, `DELETE` of a system page or of a system page's version → `IntegrityError` (trigger). |
| AC3 | **Draft.** Saving is lenient. The bodies and FAQ answers are sanitised. Titles and meta are plain text.<br>A stale `loaded_at` → 409. "Draft changes" shows only when `draft_digest != published_digest`.<br>A refused save (422) shows the **sanitised** posted text, never the raw text. |
| AC4 | **Sanitiser** (`page_html.sanitize`).<br>• The output holds only the allowed tags and attributes (table in §3).<br>• An XSS corpus of ≥ 40 vectors gives no `<script>`, no `on*=`, no `style=`, and no `javascript:`/`data:`/`vbscript:` URL.<br>• `sanitize(sanitize(x)) == sanitize(x)` (hypothesis).<br>• A Word sample keeps its text, headings, bold, italic and links, and loses `mso-*`, `o:p`, comments and empty paragraphs.<br>• A removed link or image is reported in `problems`. |
| AC5 | **Live fields.**<br>• The tokens listed in §3 render from the current `ShopSettings`. Money uses `format_eur`. `[email]` and `[phone]` render as `mailto:` / `tel:` links. Every value is escaped.<br>• Tokens are replaced in text only, never inside attributes.<br>• An unknown `[word]` stays as typed and causes an editor warning.<br>• A settings change shows on the live page without a new publish. |
| AC6 | **Publish.** Publishing needs `title_it` and Italian content (a body, or for the FAQ ≥ 1 item with an Italian question and answer). A custom page also needs a valid slug.<br>• Same digest as the latest version → 409 "Nothing changed since version N".<br>• `effective_from`: empty or past means now; more than 365 days ahead → 422.<br>• `number` = max + 1 per page, and is never reused. The code is `<key>-v<n>` (custom pages: `p<id>-v<n>`), at most 20 characters.<br>• A version cannot be changed (SQL `UPDATE` → `IntegrityError`, except `withdrawn_at` NULL → a value). |
| AC7 | **Live pick.** The live version of a page is the non-withdrawn one with `effective_from ≤ now` and the latest `effective_from`; on a tie, the higher number wins. A scheduled version becomes live at its time without any write. Withdraw works only while `effective_from > now` (409 otherwise). |
| AC8 | **Storefront pages.**<br>• The URLs in the §3 table answer 200 when live. About, privacy and terms with no version show today's template exactly (the existing `apps/storefront/tests/test_pages.py` passes unchanged). The other pages answer 404.<br>• Each EN field falls back to IT, and the fallback block carries `lang="it"`.<br>• Legal pages show "Version N · in force from <date>" and the automatic Seller box.<br>• `<title>` is "<title> — NR Gift Shop Firenze". The meta description comes from the page, or the site default.<br>• No `style=`, no inline script.<br>• hreflang and the language switch point to the translated path. |
| AC9 | **Links.**<br>• The footer "Information" column lists FAQ, Shipping and Returns (only when live), then custom pages with `in_footer`. At most 5 links. The column is hidden when empty.<br>• The legal bar gets "Cookie" when that page is live. The cookie bar links the cookie policy when live.<br>• "Corporate gifts" points to contact until its page is live.<br>• The contact page links the FAQ when live.<br>• Cost: **one** extra query per storefront page (`sf.pages`, lazy, shared by footer, cookie bar and contact). |
| AC10 | **Checkout legal codes.**<br>• The page carries hidden `terms_version` / `privacy_version` set to the live codes (the built-in value is `settings.LEGAL_VERSION`).<br>• POST with codes that differ from the live codes, or are missing → **409**: no order, no stock reserved, the checkout key unused, the notice shown, the box unticked, fresh codes.<br>• POST with the current codes → the order stores exactly those codes.<br>• The same untick and notice apply on every re-render path (422, 409, 429) whenever the posted codes are not the live ones.<br>• `git diff --stat -- apps/orders` is empty. The existing checkout and orders tests pass. |
| AC11 | **Other stamps.**<br>• The contact form posts the privacy code it showed. `ContactMessage.privacy_version` stores it when it is a known privacy code (built-in, or a version that was in force), else the live code.<br>• Google sign-up stores, in `ConsentRecord(kind=privacy_ack)`, the code the login page put in the session, else the live code.<br>• Newsletter and erasure consent records store the live privacy code.<br>• `accounts` imports nothing from `content` (`lint-imports`). |
| AC12 | **Preview.** `POST /portal/pages/preview/` always answers 200 and writes nothing (no rows, no files). It renders `storefront/pages/_page.html` inside `<iframe sandbox="allow-same-origin" srcdoc>` with the posted text **sanitised**. It follows the IT/EN switch and has Desktop 1280 / Mobile 390. Unknown-token and removed-link warnings show in `#pg-warns`. |
| AC13 | **Editor.**<br>• Toolbar: block (Paragraph / Heading / Subheading / Quote), Bold, Italic, Bullets, Numbers, Link, Image (body only), Live field, Undo, Redo. The buttons show `aria-pressed` for the current selection.<br>• The link popover has no `window.prompt`.<br>• Pasted HTML is cleaned before it is inserted.<br>• IT/EN tabs. A roving-tabindex toolbar. Ctrl/Cmd+K opens the link popover.<br>• At 360 px the toolbar scrolls in one row and every button is ≥ 44 px.<br>• With unsaved changes, leaving the page through a boosted link or a reload asks for confirmation. |
| AC14 | **Images.** `POST /portal/pages/images/` checks the image with `validate_image_upload` and the pixel caps, re-encodes it to WebP (long side ≤ 1600), stores it as `pages/<uuid>.webp` and answers 201 `{id,url,width,height}` (422 `{error}` when refused).<br>The body accepts an `<img>` only when its src is a known `PageImage` URL; width and height come from the database.<br>The purge task deletes images older than 2 days that no draft and no version uses. It never deletes an image a version uses. |
| AC15 | **History.** It lists the versions (vN, code, Live / Scheduled / Past / Withdrawn, effective from, published by and when), plus a "Built-in (legal-2026-12-v0)" row for privacy and terms.<br>The version view renders the version in the frame.<br>"Copy into draft" fills the draft (409 when stale). "Withdraw" removes a scheduled version. |
| AC16 | **Custom pages.**<br>• Create, then edit, then publish → `/it/pagine/<slug>/` and `/en/pages/<slug>/`.<br>• The slug is unique, `^[a-z0-9]+(-[a-z0-9]+)*$`, at most 60 characters, and is locked after the first publish (422).<br>• Delete (at any time) removes the page and its versions → 404.<br>• `in_footer` changes the footer at once. |
| AC17 | **Audit.** `content.page.{created,updated,starter_loaded,published,withdrawn,restored,deleted}` hold ids, key, number, code and field names, never texts. The Activity log shows the page label linked to the editor; a deleted page shows "Page #id" without a link. |
| AC18 | **Phone and performance.**<br>• 360 / 390 / 768 / 1280: no sideways scroll, taps ≥ 44 px, no console or CSP errors (storefront page, portal list, editor, publish, history).<br>• The portal list has a fixed query count. Storefront page budgets are locked.<br>• Lighthouse mobile ≥ 85 Performance and ≥ 90 Accessibility for `/it/condizioni-di-vendita/` (live) and `/portal/pages/`. |

---

## 1. Approach
- **Same layering as slice A.**
  - `apps/content` owns the models, the pure rules, the sanitiser, live fields, selectors, the presenter and services.
  - The storefront reads through `content.page_selectors` + `content.page_presenter`.
  - The portal writes through `content.services.pages`.
  - `accounts` (below content) gets the privacy code through a **hook** in `apps/accounts/legal_hooks.py`, which content registers in `ContentConfig.ready()`. This is the pattern of `accounts/hooks.py` and `privacy.register_section`.
- **Versions are immutable rows** (`PageVersion`). The draft lives on `Page`.
  - Live pick = the banner rule: `DISTINCT ON (page_id) ORDER BY page_id, effective_from DESC, number DESC`, filtered by `effective_from ≤ now AND withdrawn_at IS NULL`.
  - PostgreSQL triggers freeze versions and forbid deleting system pages and their versions. This is the orders precedent (`apps/orders/migrations/0002_db_guards.py`).
- **One render path.** `page_presenter.view_of(PageContent, …)` builds a frozen `PageView` from a version, from the draft, or from posted (sanitised) text. One partial, `templates/storefront/pages/_page.html`, renders it for the storefront and for the portal frame, so the preview cannot drift.
- **The sanitiser is a stdlib allowlist rebuilder** (`html.parser`). It emits only the elements and attributes it allows and escapes every text and attribute itself. Anything unknown is unwrapped or dropped, and an unclosed raw-text element drops the rest of the input (fail closed).
  - It runs on every save and preview.
  - It runs again at render, cached per immutable version (`functools.lru_cache`), as defence in depth.
  - The CSP (`script-src 'self'`, `style-src 'self'`) stays the backstop.
- **The editor is our own** `contenteditable` + `document.execCommand` in `static/portal/pages.js`. The toolbar and popovers are server-rendered markup; JS only toggles them. The server is the only gate, so the editor's markup quirks do not matter.
- **The checkout check lives in the storefront view, not in orders.**
  - Before `submit_checkout`, the view compares the posted codes with `page_selectors.live_codes(now)`.
  - A mismatch is a 409 re-render with nothing placed.
  - On success it stamps the **server's** codes, which equal the posted ones.
  - The placement service and `apps/orders/*` stay untouched.
- **Rejected:**

| Alternative | Why not |
|---|---|
| `nh3` (ammonia) | A new dependency, a lockfile change and a VPS image rebuild, for an allowlist we must post-process anyway (tag renames, Word cleanup, image lookup, width/height, `rel`). The rebuild design is safe by construction and is pinned by corpus and property tests. If the reviewers want it, `nh3` can be added later as an extra final pass inside `page_html.sanitize` without changing the API. |
| A vendored editor (Trix, Quill, ProseMirror) | Trix injects a `<style>` element (blocked by CSP). Quill 2 writes odd list markup and inline styles. ProseMirror needs a bundler, and the project has none. |
| Checking the codes inside `orders.services.placement` | It touches the money service and another session's files. It is not needed, because placement only stores the strings it is given. |
| Number-wins live pick | It differs from banners, and a scheduled future text could never take over. The confirm page warns about a pending schedule instead. |
| An FAQ built from headings | The BRD asks for a reorderable Q/A list; plan-016 (AI chat) needs structured Q/A; a list is easy to render as accordions. |
| Images referenced by URL only, with no table | No existence check, no width/height (CLS), no safe orphan purge. |
| `accounts` importing `content` | It breaks the layer contract. The hook plus a session key (the `LANGUAGE_SESSION_KEY` precedent in `apps/storefront/views/account_auth.py:32`) solves it. |

## 2. Changes (work packages; file lists do not overlap)
**Order:**
1. WP-A.
2. **WP-B ∥ WP-L ∥ WP-C**. The contract is fixed below: B ships `templates/storefront/pages/_page.html` and the `pages.css` additions first, because C's `_frame.html` includes them.
3. Reviewer + security-auditor + the adversarial architect (for L).
4. Fix round.
5. WP-D.

Each WP runs pytest with its own `TEST_DB_NAME` (`test_nrgift_wpa|wpb|wpl|wpc`).

**Files another session is changing.**
- Run `git status` before editing.
- In `apps/storefront/views/checkout.py`, our hunks must not touch `unfinished_sale` (~line 83) or its use (~line 632).
- `templates/portal/base.html`: add **one** line only.
- Do not touch `docs/ROADMAP.md` (the orchestrator edits it).
- `locale/*/django.po`:
  - grep each msgid first, then hand-append only the new ones at the end of `locale/it/LC_MESSAGES/django.po`. A duplicate msgid breaks `msgfmt`;
  - never run `makemessages`;
  - `compilemessages -l it` is allowed.
- If a test file whose query budget we raise is already modified, change only the number line.

### WP-A Content core (+ the hook, + the shell property)
| File | Change |
|---|---|
| `apps/content/page_models.py` (new) | `PageKind`, `SystemKey` (8), `PageImage`, `Page`, `PageVersion` (§3 Data); `page_image_path` → `pages/<uuid4hex>.webp` |
| `apps/content/models.py` (edit) | re-export `Page`, `PageVersion`, `PageImage` (like `Banner`) |
| `apps/content/page_rules.py` (new, pure) | • `SYSTEM_PAGES`: ordered spec per key (label, shape `legal\|plain\|faq\|about`, `builtin_template`, `legal`, `stamped`, `url_name`, starter title IT/EN)<br>• `digest(content)`, `code_for(page, n)`<br>• `effective_from(requested, now)` (ValueError when > 365 d), `clean_slug()`, `missing_for_publish(page, content) -> dict[field, list[str]]`<br>• `display(page, live, scheduled) -> PageStatus`, `version_status(v, live_id, now)`, `pick_live(versions, now)` (Python mirror of the SQL)<br>• `has_draft_marker(text)` ("DRAFT –" / "BOZZA –") |
| `apps/content/page_html.py` (new) | `FULL`/`MINI` profiles, `sanitize(raw, *, profile, images) -> Cleaned(html, problems, image_urls)`, `image_srcs(raw)`, `text_of(html)`. `images=None` is the render-time mode: it keeps a pattern-valid `img` with its own integer width/height. |
| `apps/content/live_fields.py` (new) | `TOKENS` (name, label, kind), `values_for(shop, lang) -> dict[str, str]` (escaped snippets), `render(html, values) -> SafeString` (text segments only), `unknown(html) -> list[str]` |
| `apps/content/legal.py` (new, pure) | `LegalCodes(terms, privacy)`, `builtin_codes()` (= `settings.LEGAL_VERSION` twice), `accepted_current(posted_terms, posted_privacy, live) -> bool` (exact match; empty → False) |
| `apps/content/page_selectors.py` (new) | `live_codes(now)` (1 query), `resolve_privacy_code(posted, now)` (≤ 2), `live_system_page(key, now)`, `live_custom_page(slug, now)` (1 each, `select_related(page, lead_image)`), `page_links(now)` (1, bodies deferred), `system_pages()`, `custom_pages(q)`, `version_summary(page_ids, now) -> {id: (live, scheduled)}` (2), `get_page`, `versions_of`, `get_version`, `images_by_url(urls)` (0 queries when empty) |
| `apps/content/page_presenter.py` (new) | `PageContent`, `FaqItem`, `LeadImage`, `VersionMeta`, `PageView`, `FaqView`, `FooterLink`, `PageLinks`; `content_of_page`, `content_of_version`, `view_of(content, *, key, kind, lang, shop, version)`, `links_for(rows, lang)`, `page_url(kind, key_or_slug, lang)` |
| `apps/content/services/pages.py` (new) | signatures below |
| `apps/content/services/contact.py` (edit) | before the transaction: `privacy_version = page_selectors.resolve_privacy_code(privacy_version, timezone.now())`; update the docstring |
| `apps/content/errors.py` (edit) | `PageError(status, message)` base; `PageNotFound` 404, `StalePage` 409, `PageStateError` 409, `PageInvalid(errors)` 422. `NotOwner` stays as it is. |
| `apps/content/tasks.py` (edit) | `purge_page_images()` (daily, `max_age` 3 d) |
| `apps/content/apps.py` (edit) | `legal_hooks.register_privacy_code(lambda: page_selectors.live_codes(timezone.now()).privacy)` + register the purge task |
| `apps/content/migrations/0003_pages.py` (new) | §3 Data |
| `apps/content/starters/{privacy,cookie,terms,returns,shipping,faq,about,corporate}.{it,en}.html` + `faq.json` (new) | • Privacy, terms and about are written from today's templates: EN from the msgids, IT from the existing `.po` msgstr. Template values become tokens.<br>• Cookie, returns, shipping, FAQ and corporate get short placeholder texts with tokens (`[return_window_days]`, `[free_shipping_threshold]`).<br>• Legal starters open with `<blockquote><p>DRAFT – check this text with your consultant or lawyer, then delete this note.</p></blockquote>` (IT: "BOZZA – …"). |
| `apps/accounts/legal_hooks.py` (new) | `PRIVACY_SHOWN_KEY = "nr_privacy_shown"`, `CODE_RE = [a-z0-9][a-z0-9-]{0,19}`, `register_privacy_code(fn)` (idempotent, last wins), `current_privacy_code()` (provider, else `settings.LEGAL_VERSION`), `shown_privacy_code(session)` (a valid session value, else current), `registered()/restore()` for tests |
| `apps/storefront/context_processors.py` (edit) | `@cached_property pages -> PageLinks` = `links_for(page_links(now), lang)`; lazy, one query |
| `pyproject.toml` (edit) | mypy `files` += `apps/content/{page_models,page_rules,page_html,live_fields,legal,page_selectors,page_presenter}.py`, `apps/accounts/legal_hooks.py` |
| tests (new) | `apps/content/tests/{page_helpers,test_page_models,test_page_triggers,test_page_rules,test_page_html,test_page_html_props,test_live_fields,test_page_services,test_page_selectors,test_page_presenter,test_legal_codes,test_page_tasks,test_contact_privacy_code}.py`, `apps/accounts/tests/test_legal_hooks.py`, `apps/storefront/tests/test_shell_pages.py` (lazy: 0 queries until touched, then 1) |

**Service signatures (WP-A).**
- Every write does `require_owner` (a fresh DB read) inside `transaction.atomic`.
- Writes lock the `Page` row with `select_for_update`.
- Uploads are processed before the transaction; new files are dropped on rollback and old ones deleted on commit (the slice A pattern).

```python
FaqInput(q_it, q_en, a_it, a_en)                      # raw strings
PageInput(title_it, title_en, meta_it, meta_en, body_it, body_en,
          faq: tuple[FaqInput, ...] = (), lead_image_id: int | None = None,
          slug: str = "", in_footer: bool = False)
CleanedInput(content: PageContent, warnings: tuple[str, ...], errors: dict[str, list[str]])
clean_input(data, *, kind, key) -> CleanedInput                 # no writes; used by save AND preview
create_custom_page(*, actor, data) -> Saved(page, warnings)     # 422 PageInvalid
save_draft(page_id, *, actor, loaded_at, data) -> Saved         # 409 StalePage; 422
load_starter(page_id, *, actor, loaded_at) -> Page              # 409 stale / draft not empty / no starter
publish_page(page_id, *, actor, loaded_at, effective_from: datetime | None) -> PageVersion
                                                                # 409 stale / nothing changed; 422 missing / date
withdraw_version(page_id, number, *, actor) -> PageVersion      # 409 unless effective_from > now and not withdrawn
restore_version(page_id, number, *, actor, loaded_at) -> Page   # 409 stale
delete_custom_page(page_id, *, actor) -> None                   # 409 system; deletes the versions, then the page
upload_page_image(*, actor, file) -> PageImage                  # 422; core.imaging.normalize_banner(max_side=1600, small_side=None, ...)
```

**Publish steps:**
1. Lock the page; check the stamp.
2. Run `missing_for_publish`.
3. Refuse when the digest equals `published_digest`.
4. `n = Max(number) + 1` (withdrawn versions count).
5. Create the version as a copy of the draft.
6. Set `page.published_digest = digest`, `first_published_at` (only when it is empty), and `updated_at = now`.
7. Audit with `{page_id, key, number, code, effective_from, scheduled}`.

A withdraw recomputes `published_digest` from the latest non-withdrawn version (`""` when there is none).

### WP-B Storefront pages
| File | Change |
|---|---|
| `apps/storefront/urls.py` (edit) | new paths: `_("cookie-policy/")` (`cookie_policy`), `_("returns/")` (`returns_policy`), `_("shipping/")` (`shipping_info`), `"faq/"` (`faq`), `_("corporate-gifts/")` (`corporate_gifts`), `_("pages/<slug:slug>/")` (`custom_page`) |
| `apps/storefront/views/pages.py` (edit) | • `_system(request, key)`: live version → `storefront/page.html`; no version and a `builtin_template` → that template (today's context); else 404.<br>• `about`, `privacy`, `terms` call it; new `system_page(request, key)` and `custom_page(request, slug)`.<br>• All are `@require_safe`. Values come from `shell_for(request).shop`, so there is no second settings query. |
| `templates/storefront/page.html` (new) | extends base: title, `meta_description`, `pages.css`, `page_key`; includes `_page.html` with `pg` |
| `templates/storefront/pages/_page.html` (new; **contract**: context `pg: PageView` + `sf`) | crumbs, h1, picks `_legal_head.html` / `_body.html` / `_faq.html` / `_about.html` by `pg.shape`; the corporate page ends with a "Write to us" button to contact |
| `templates/storefront/pages/{_legal_head,_seller,_body,_faq,_about,_about_values,_about_visit}.html` (new) | • The version line and the Seller box (the same markup as the terms Seller box today).<br>• The FAQ as `<details class="faq-item"><summary><span class="faq-q">…</span></summary><div class="prose faq-a">…</div></details>`.<br>• About: the intro with the title, the body and the lead image (else the logo), then the values and visit blocks **moved out of** `about.html`. |
| `templates/storefront/about.html` (edit) | include `_about_values.html` / `_about_visit.html` instead of inline markup (identical output). `terms.html` / `privacy.html` are **not touched**: they are version `legal-2026-12-v0`. |
| `templates/storefront/partials/footer.html` (edit) | • Help: the Corporate gifts link → `sf.pages.corporate`.<br>• New column "Information", shown when `sf.pages.info` is not empty: `sf.pages.info\|slice:":5"`.<br>• Legal bar: `· Cookie` when `sf.pages.cookie` is set. |
| `templates/storefront/partials/cookie_bar.html` (edit) | a "Cookie policy" link when `sf.pages.cookie` is set |
| `static/storefront/css/pages.css` (edit) | `.prose h3, ul, ol, li, blockquote, img, strong`; `.pg-version`; `.pg-seller`; `.faq-list`, `.faq-item summary` (min-height 44 px, focus ring); `.pg-lead img` |
| `locale/it/LC_MESSAGES/django.po` (append) + `.mo` (compile) | the strings in §5 (B **and** L strings) |
| tests (new / edit) | **New:**<br>• `apps/storefront/tests/test_content_pages.py`: routes, fallback, 404, EN fallback with `lang`, version line, seller box, tokens, title/meta, hreflang and language switch, no inline code, budgets;<br>• `test_footer_pages.py`: links, column limit, cookie bar, corporate.<br>**Edit:** +1 only where it fails — `test_home.py:156,162` (16→17), `test_product_views.py:195` (16→17), `test_offers_cards.py:176` and `:260-266`, `test_offers_shop.py:214` (20→21). |

### WP-L Legal codes wiring (money-adjacent; adversarial review)
| File | Change |
|---|---|
| `apps/storefront/forms_checkout.py` (edit) | `terms_version = CharField(max_length=20, required=False)`, `privacy_version = …` (shape only) |
| `apps/storefront/views/checkout.py` (edit, 3 hunks) | (1) `_render_page(…, legal: LegalCodes \| None = None)`. It computes `legal = legal or live_codes(now)` and `legal_changed = form.is_bound and not accepted_current(form.data.get("terms_version",""), form.data.get("privacy_version",""), legal)`. When changed, it prepends the notice. The context gets `legal` and `legal_changed` in place of the dead `legal_version` key (`:375`).<br>(2) `_place`: right after `form.is_valid()`, compute `legal` and `if not accepted_current(...): return _render_page(request, cart, form, key=key, outcome=_Outcome(409), legal=legal)` (**before** the re-quote and `submit_checkout`).<br>(3) `_input(..., legal)` sets `terms_version=legal.terms, privacy_version=legal.privacy` (`:436-437`). Nothing else changes. |
| `templates/storefront/checkout/checkout.html` (edit) | 2 hidden inputs after `checkout_key`; the box becomes `{% if form.accept_terms.value and not legal_changed %} checked{% endif %}` |
| `apps/storefront/forms_contact.py`, `views/contact.py`, `templates/storefront/contact.html` (edit) | • A hidden `privacy_version` (max 20) with the live code; the view passes the posted value to `submit_contact_message`.<br>• The page links the FAQ when `sf.pages.faq` is set.<br>• Keep the `CONTACT_PRIVACY_VERSION` setting untouched (now unused; suggestion note in `.x/.ai-suggest-me/`). |
| `apps/storefront/views/account_auth.py` (edit) | on GET/HEAD: `request.session[legal_hooks.PRIVACY_SHOWN_KEY] = live_codes(now).privacy` |
| `apps/accounts/social.py` (edit) | `on_google_signup(saved, privacy_version=legal_hooks.shown_privacy_code(request.session))` |
| `apps/accounts/customer_services.py` (edit) | `on_google_signup(user, *, privacy_version: str = "")` ("" → `current_privacy_code()`); `set_newsletter` uses `current_privacy_code()` |
| `apps/accounts/privacy_section.py` (edit) | `:120` → `current_privacy_code()` |
| tests (new) | `apps/storefront/tests/test_checkout_legal.py`, `test_contact_privacy_version.py`, `apps/accounts/tests/test_google_privacy_version.py` |

`test_checkout_legal.py` covers these cases:
- the GET has the hidden built-in codes;
- after a version is published, the GET has `terms-v1`;
- a stale POST → 409, `Order.objects.count()` unchanged, stock unchanged, no `checked`, the notice shown, fresh codes;
- a missing field → 409;
- a 422 with stale codes → unticked plus the notice;
- a matching POST → the order has `terms-v1` / `privacy-v1`;
- a scheduled version that becomes due between GET and POST → 409;
- tampered codes are never stored.

### WP-C Portal
| File | Change |
|---|---|
| `apps/portal/content/urls.py` (edit) | routes in §4 |
| `apps/portal/content/forms_pages.py` (new) | `PageForm`: shapes only.<br>• Raw body ≤ 400 000 characters; the 4 `faq_*` lists of equal length ≤ 60.<br>• Slug is lowercase; `lead_image` is an integer.<br>• `to_input()`, `put_errors()`, `initial_of(page)`.<br>• `PublishForm(effective_from: datetime-local, loaded_at)`. |
| `apps/portal/content/views_pages.py` (new) | list, new, edit, starter (thin; the shared `fail()` maps `PageError`/`NotOwner`) |
| `apps/portal/content/views_page_actions.py` (new) | publish (GET confirm / POST), history, version view, restore, withdraw (GET confirm / POST), delete (GET confirm / POST) |
| `apps/portal/content/views_page_preview.py` (new) | `page_preview` (POST, always 200) + `frame_doc(request, view)` |
| `apps/portal/content/views_page_images.py` (new) | `page_image_upload` (POST, JSON) |
| `templates/portal/pages/{list,_rows,form,_editor,_toolbar,_linkpop,_imgpop,_fields,_faq,_faq_item,_preview,_warns,_frame,confirm,history,version}.html` (new) | §5 |
| `static/portal/pages.css`, `static/portal/pages.js` (new) | §5 (own `pg-` classes; no reuse of `bn-` classes or of banners.js) |
| `apps/portal/menu.py:129` (edit) | `path="/portal/pages/"` |
| `apps/portal/activity/labels.py` (edit) | 7 labels; `content.page` in `object_refs` (1 query, skipped when no ids) and `_ref` → `ObjectRef(label, _url("page_edit", page_id=n))`, else "Page #id" |
| `templates/portal/base.html` (edit) | one line after `portal/banners.js`: `<script src="{% static 'portal/pages.js' %}" defer></script>` |
| tests (new) | `apps/portal/tests/{test_page_pages,test_page_actions,test_page_preview,test_page_images,test_page_activity}.py` |

### WP-D E2E + docs
| File | Change |
|---|---|
| `tests/e2e/page_seed.py` (new) | The slice A subprocess pattern.<br>• Cleans "zz-e2e-*" custom pages (deletable).<br>• Publishes a terms version from the starter with a stamp (system versions build up in the e2e DB: accepted).<br>• Reads an order's codes. |
| `tests/e2e/test_pages_ui.py` (new) | the portal flow plus the storefront render at 4 widths (§7) |
| `tests/e2e/test_legal_reaccept_ui.py` (new) | checkout with the cart seeded like `test_checkout_ui.py`, a new terms version published mid-checkout, the notice and the unticked box, then tick → placed with the new code |
| `docs/architecture/data-model.md`, `docs/plan-009/pages.md` (build notes), `.x/` (edit) | – |

## 3. Data
**System pages**

| key | Portal label | IT / EN path | Shape | Built-in fallback | Version line + Seller box | Code stamped by |
|---|---|---|---|---|---|---|
| privacy | Privacy policy | `/it/privacy/` · `/en/privacy/` | legal | `storefront/privacy.html` | yes | orders, contact, Google sign-up, consents |
| cookie | Cookie policy | `/it/cookie/` · `/en/cookie-policy/` | legal | – (404) | yes | – |
| terms | Terms of sale | `/it/condizioni-di-vendita/` · `/en/terms-of-sale/` (kept; BRD said `/termini`) | legal | `storefront/terms.html` | yes | orders |
| returns | Returns & refunds | `/it/resi/` · `/en/returns/` | legal | – | yes | – |
| shipping | Shipping | `/it/spedizioni/` · `/en/shipping/` | plain | – | – | – |
| faq | FAQ | `/it/faq/` · `/en/faq/` | faq (intro + Q/A) | – | – | – |
| about | About us | `/it/chi-siamo/` · `/en/about/` | about (title + body + lead image; values and visit blocks automatic) | `storefront/about.html` | – | – |
| corporate | Corporate gifts | `/it/regali-aziendali/` · `/en/corporate-gifts/` | plain + "Write to us" | – (footer → contact) | – | – |
| custom | (title) | `/it/pagine/<slug>/` · `/en/pages/<slug>/` | plain | – | – | – |

**Models** (`apps/content/page_models.py`, migration `content.0003_pages`; depends on `content.0002_banners` + `AUTH_USER_MODEL`)
```text
PageImage   file ImageField(upload_to pages/<uuid4hex>.webp, max_length 200) · width, height int (stored size)
            created_by FK user PROTECT NULL · created_at (index content_pimg_created)
Page        kind char(6) system|custom · key char(10) ('' for custom) · slug char(60) ('' for system)
            in_footer bool (False) · title_it/en char(120) · meta_it/en char(160) · body_it/en text
            faq jsonb [] (list of {q_it,q_en,a_it,a_en}) · lead_image FK PageImage PROTECT NULL
            draft_digest char(64) · published_digest char(64) ('' = never) · first_published_at NULL
            created_by FK PROTECT NULL · created_at · updated_at (stamp set by services; stale guard)
PageVersion page FK Page PROTECT (related_name versions) · number int · code char(20) UNIQUE
            title_it/en · meta_it/en · body_it/en · faq jsonb · lead_image FK PageImage PROTECT NULL
            digest char(64) · effective_from timestamptz · published_at timestamptz · published_by FK PROTECT NULL
            withdrawn_at timestamptz NULL
```

**CHECKs (`content_page_*` / `content_pv_*`):**
- `kind_ok`;
- `shape`: (`kind='system'` AND key ∈ the 8 AND `slug=''` AND `in_footer=false`) OR (`kind='custom'` AND `key=''` AND slug ~ `^[a-z0-9]+(-[a-z0-9]+)*$`);
- `faq_array` (`jsonb_typeof='array'`, the ShopSettings precedent); `faq_only_faq` (`key='faq'` OR `faq='[]'`); `lead_only_about`;
- body lengths ≤ 100 000;
- pv: `number ≥ 1`; `title_it` not blank; `withdrawn_at IS NULL OR withdrawn_at < effective_from`; `faq_array`.

**Unique and indexes:**
- `content_page_system_key` (key) WHERE `kind='system'`; `content_page_custom_slug` (slug) WHERE `kind='custom'`; `content_pv_number` (page, number);
- index `content_pv_live` (page, `-effective_from`, `-number`) WHERE `withdrawn_at IS NULL`.

**The migration** runs CreateModel ×3, then `RunPython(seed_8_system_pages, noop)` (empty drafts; `draft_digest = digest(empty)`), then `RunSQL(triggers, reverse=drop)`:
- `content_pageversion_guard` BEFORE UPDATE OR DELETE:
  - DELETE when the page's kind is `'system'` → raise;
  - UPDATE when `(to_jsonb(NEW) - 'withdrawn_at') IS DISTINCT FROM (to_jsonb(OLD) - 'withdrawn_at')` OR `OLD.withdrawn_at IS NOT NULL` → raise.
- `content_page_guard`: DELETE of `kind='system'` → raise; UPDATE changing kind or key → raise.
- `ERRCODE 'integrity_constraint_violation'`.
- In reverse, the triggers are dropped first, then the tables.

**Destructive / backfill:** neither.
- The migration only adds tables, seed rows and triggers. Existing orders keep `legal-2026-12-v0`, which is still the built-in code.
- Run it on the dev and e2e DBs. **Ask the owner before migrating the VPS DB.** No new dependency.

**Sanitiser allowlist** (`page_html`)

| Profile | Tags kept | Mapped | Unwrapped (text kept) | Dropped with their content |
|---|---|---|---|---|
| FULL (bodies) | p, h2, h3, strong, em, ul, ol, li, blockquote, br, a, img | b→strong, i→em, h1→h2, h4–h6→h3, div→p | span, font, u, o:p, section, article, table/tr/td/th (cell → p), every other unknown tag | script, style, template, iframe, object, embed, noscript, svg, math, head, title, xml, meta, link, form, input, button, select, textarea, xmp, noembed, noframes; comments, doctype, PIs, `unknown_decl` |
| MINI (FAQ answers) | p, strong, em, ul, ol, li, br, a | h1–h6/blockquote → p | as FULL | as FULL + img |

**Attributes**
- `a href` is kept only for:
  - `https://…` (no whitespace or controls; at most 500 characters);
  - `mailto:<email>`;
  - `tel:[0-9 +()-]`;
  - a same-site path that passes `banner_rules.is_safe_path`;
  - a full URL on the `SITE_URL` host, which is cut to its path.

  Every other href unwraps the link and adds a problem. Each kept link gets `rel="noopener noreferrer"` only on https links, and never `target`.
- `img`: `src` must fullmatch `^/media/pages/[0-9a-f]{32}\.webp$` and be in `images`. `alt` is text, at most 200 characters. We add `width`/`height` (from the DB), `loading="lazy"` and `decoding="async"`.
- Everything else is dropped: `style`, `class`, `id`, `on*`, `data-*`.

**Structure rules**
- Inline content at top level is wrapped in `p`. A block closes an open `p`/`h2`/`h3`.
- Inside `li` only inline content and nested lists are kept (lists at most 3 deep). Inside `ul`/`ol` only `li` is kept.
- Empty blocks (only whitespace or nbsp) are removed. At most 2 `br` in a row; a trailing `br` is dropped. Whitespace runs collapse.
- `a` inside `a` is unwrapped. A `span` with `mso-list:ignore` is dropped with its content (Word bullets).
- Output is canonical: lowercase tags, `"`-quoted attributes escaped with `html.escape(quote=True)`, one block per line.

**Live fields** (`[token]`, in bodies and FAQ answers only)

| Token | Value |
|---|---|
| `shop_name` | `shop_name` |
| `legal_name` | falls back to `shop_name` |
| `vat_number` | – |
| `address` | street, CAP city (prov), on one line |
| `email` | mailto link |
| `phone` | tel link |
| `opening_hours` | per language, with line breaks → `<br>` |
| `pay_later_limit`, `deposit_min`, `deposit_full_below`, `free_shipping_threshold` | `format_eur`; the threshold is empty when it is null |
| `deposit_pct` | "30%" |
| `ab_expiry_minutes`, `c_expiry_hours`, `return_window_days` | integer |

`render()` splits the canonical HTML on `(<[^>]*>)` and replaces tokens only in the text parts.

## 4. API contract
All portal routes:
- are `@require_role(Role.OWNER)`, and the services check the owner again;
- answer every write with 303 (`see_other`);
- wrap pages in `protect()`;
- add no new JSON API except the image upload.

| Method & path (name) | Request | Response |
|---|---|---|
| `GET /portal/pages/` (`pages`) | `q`, `page` | list (system section + custom section); the live search swaps `#p-list` |
| `GET, POST /portal/pages/new/` (`page_new`) | `PageForm` + `intent=save\|publish` | 200 form · 303 → editor (or → publish) · 422 |
| `GET, POST /portal/pages/<id>/` (`page_edit`) | `PageForm` + `loaded_at` | 200 · 303 (with a warnings message) · 422 · 404<br>409 when stale: the page + "Reload the latest version" |
| `POST /portal/pages/<id>/starter/` (`page_starter`) | `loaded_at` | 303 → editor · 409 (not empty / stale; message + 303) |
| `GET, POST /portal/pages/<id>/publish/` (`page_publish`) | `loaded_at`, `effective_from` (`YYYY-MM-DDTHH:MM`, Europe/Rome, optional) | GET: confirm (summary, warnings, preview)<br>POST: 303 → editor ("Version 3 is live" / "Version 3 goes live on …")<br>409 stale / nothing changed · 422 missing fields (listed, with a link back) or a bad date |
| `GET /portal/pages/<id>/history/` (`page_history`) | – | the version list |
| `GET /portal/pages/<id>/versions/<n>/` (`page_version`) | `lang=it\|en` | the version in the frame |
| `POST /portal/pages/<id>/versions/<n>/restore/` (`page_version_restore`) | `loaded_at` | 303 → editor ("Version n copied into the draft") · 409 |
| `GET, POST /portal/pages/<id>/versions/<n>/withdraw/` (`page_version_withdraw`) | – | GET confirm · POST 303 → history · 409 not scheduled |
| `GET, POST /portal/pages/<id>/delete/` (`page_delete`) | – | custom pages only (a system page → 409 message + 303)<br>GET confirm · POST 303 → list |
| `POST /portal/pages/preview/` (`page_preview`) | `PageForm` fields, `page` (id, optional), `kind` + `key` for a new page, `pv_lang` | **200 always**: `_preview.html` (iframe) + OOB `#pg-warns`. Writes nothing. |
| `POST /portal/pages/images/` (`page_image_upload`) | multipart `image`; header `X-CSRFToken` | **201** `{"id": 7, "url": "/media/pages/<hex>.webp", "width": 1200, "height": 800}`<br>**422** `{"error": "…"}` · 403 · 405 |

Storefront:
- `GET` the paths in §3: 200 live / built-in, 404 otherwise.
- Checkout `POST /<lang>/checkout/` adds `terms_version`, `privacy_version`: 409 on a mismatch (above); all other codes as today.
- Contact `POST` adds `privacy_version`; the status codes do not change.

## 5. UI
**Rules for every page.** Phone first. The portal is English; the storefront is IT/EN. Inputs ≥ 16 px and taps ≥ 44 px. No `style=` and no inline script. `pages.js` sets itself up on `htmx:load`. `#p-results` and `#pg-preview` carry `hx-disinherit`. A storefront "Open on the site" link has `hx-boost="false" target="_blank" rel="noopener"`.

**Portal list `/portal/pages/`**
- At 360 px:
  - `.p-head`: "Pages" + count + `btn-primary` "New page".
  - **Shop pages** (h2): 8 `li.s-row > a.s-link` rows.
    - Line 1: label + status pill: `Live v3` (ok), `Scheduled v4` (warn), `Built-in` (off), `Draft` (off), `Empty` (off).
    - Line 2: chips "Draft changes" (warn), "v4 from 10 Jan 09:00" (clock), "Legal" (privacy / cookie / terms / returns).
  - **Your pages** (h2): search (live, `#p-list`) + rows (title, `/it/pagine/slug/`, pill, "In footer").
  - Pager: `numbered_pager`, `PAGE_SIZE = 50` (A1 of slice A).
- From 768 px: a `.s-thead` with Page · Status · Changes · Address.
- States:
  - custom empty: "No pages of your own yet." + New page;
  - no results: "Nothing matches" + Clear;
  - footer note when more than 5 footer links would show: "The footer shows the first 5 links."
- Fixed query count: page count, pages, live, scheduled.

**Editor (new / edit)**
- At 360 px, top to bottom:
  - head: back, title, pill;
  - alerts: 422 / 409 / message warnings ("2 links were removed …", "Unknown live field: [pay_later]");
  - legal pages: the note "This text is your legal responsibility: have it checked by your consultant or lawyer before you publish.";
  - empty system draft with a starter: the card "Start from the suggested text" [Load suggested text].
- **Preview** `<details id="pg-preview-box">`, closed by default; `pages.js` opens it at ≥ 1024 px. Inside:
  - Desktop/Mobile + IT/EN segmented switches;
  - `#pg-warns` (`role="status"`);
  - a stage with `max-height: 75vh` and `overflow: auto`, holding the iframe scaled to width.
- **Page settings** (custom pages only): Address (slug, with the `/it/pagine/` prefix shown; read-only after the first publish) and "Show in the footer".
- **IT | EN tabs** (`role="tablist"`). Each panel has:
  - Title;
  - Meta description ("Shown in search results", at most 160 characters);
  - the body editor:
    - sticky toolbar: one row, scrolls sideways, 44 × 44 buttons;
    - `div[contenteditable][role=textbox][aria-multiline=true]`, at least 240 px high, 16 px text;
    - the hidden synced `textarea` (visible without JS);
  - FAQ (FAQ page): item cards with the question and the answer (mini editor) of the active language, plus Up / Down / Delete (44 px). "Add question" clones a `<template>`. The fields are `faq_q_it`, `faq_q_en`, `faq_a_it`, `faq_a_en`, repeated in DOM order;
  - About: a lead image thumb + "Choose image" (the same upload) + "Remove" (hidden `lead_image` id).
- **Live fields** `<details>`: each token with its current value.
- Sticky save bar: [Save draft] [Publish…] as halves; [Preview] as an icon button that opens the preview and scrolls to it. Below it, a "More" row: History · Delete (custom pages).
- From 1024 px: two columns, form | sticky preview (`.cp-cols`, `portal/marketing.css`).
- Preview states: the server's first render; `aria-busy` while refreshing; on an error the last preview stays.

**`static/portal/pages.js`, one file**

| Part | What it does |
|---|---|
| frame | fit the frame to 1280 / 390, the height from `#main` |
| toolbar | `execCommand` (`styleWithCSS` false, `defaultParagraphSeparator` `p`); state on `selectionchange` (`queryCommandState`, closest block); roving tabindex |
| sync | the editor's `innerHTML` → textarea on `input`; dispatch `change` on the form; set dirty |
| paste | `text/html` → `DOMParser` → allowlist rebuild like the server (Word: drop `mso-list:Ignore`, `o:p`, comments; consecutive `MsoListParagraph` → `ul>li`) → `insertHTML`; images are skipped with a status note |
| link popover | the server-rendered `_linkpop.html`: URL input + "Page on this site" select (`data-path-it` / `data-path-en`) + Apply / Remove / Cancel; the selection range is saved and restored; Esc closes; the same client check as the server |
| image | the hidden file input → `fetch` POST with `X-CSRFToken` (from `meta[name=csrf-token]`) → alt popover → `insertHTML <img>`; clicking an image edits its alt or removes it |
| live field | a menu that inserts `[token]` with `insertText` |
| FAQ | add / move / delete cards; each card's mini editor gets the same toolbar wiring |
| tabs | switch panels; set `pv_lang`; refresh the preview |
| guard | `beforeunload` when dirty; on boosted navigation while dirty → `confirm("Leave without saving? …")`, else cancel the request; dirty is cleared on submit |

**Publish confirm** (one card, phone first)
- A `<dl>`: page, "Version N (code)", Effective from (`datetime-local`, help "Empty: now, Italian time").
- Warnings:
  - the DRAFT note is still in the text;
  - English is empty, so IT is shown;
  - unknown live fields;
  - a scheduled vM, worded by the real start order: it shows until this one starts, or it replaces this one on its date (withdraw it in History; fix round 1, R7).
- Terms / privacy: "From then on, customers must accept version N at checkout. Anyone who is on the checkout page at that moment is asked to tick the box again."
- The preview in a closed `<details>`.
- [Publish] / [Schedule] full width, + Back.

**History:** a list of rows (vN · code · pill · effective · by, when) → the version view. Scheduled rows get [Withdraw]. Privacy and terms end with "Built-in text · legal-2026-12-v0" (no viewer).

**Version view:** back to History; a `<dl>`; IT/EN links (`?lang=`); Desktop/Mobile; the frame; [Copy into draft] (POST with the page's `loaded_at`).

**Storefront page** (normal page loads)
- At 360 px:
  - crumbs, h1 (clamp);
  - legal pages: `.pg-version` (muted, 14 px), then the Seller box card;
  - `.prose` at 16 px with lists, quotes and responsive images;
  - FAQ: accordions with summaries ≥ 44 px;
  - About: as today, with the edited intro.
- From 961 px: the same, with `.prose` at most 760 px wide.

**New storefront strings** (WP-B appends the IT ones after a grep):
- paths: `cookie-policy/` → `cookie/`, `returns/` → `resi/`, `shipping/` → `spedizioni/`, `corporate-gifts/` → `regali-aziendali/`, `pages/<slug:slug>/` → `pagine/<slug:slug>/`;
- "Information" → "Informazioni";
- "Shipping" → "Spedizioni";
- "Returns and refunds" → "Resi e rimborsi";
- "Cookie policy" → "Informativa sui cookie";
- "Write to us" → "Scrivici";
- "Version %(number)s · in force from %(date)s" → "Versione %(number)s · in vigore dal %(date)s";
- "Have a question? Read the <a href=\"%(url)s\">frequently asked questions</a>." → "Hai una domanda? Leggi le <a href=\"%(url)s\">domande frequenti</a>.";
- the L notice: "The terms of sale or the privacy notice have changed. Please read them and tick the box again." → "Le condizioni di vendita o l'informativa sulla privacy sono cambiate. Leggile e spunta di nuovo la casella."

## 6. Risks
| Risk | Mitigation |
|---|---|
| XSS through stored HTML | • An allowlist rebuild, never a pass-through; fail closed; every text and attribute escaped by us.<br>• Run again at render (cached per immutable version).<br>• A refused save re-shows the sanitised text.<br>• The portal sets `innerHTML` only from sanitised textarea values.<br>• CSP `script-src 'self'` stays as the backstop.<br>• XSS corpus + hypothesis idempotence tests. |
| A parser that differs from the browser (Python 3.13 `html.parser`, raw-text elements) | Every raw-text and foreign element is dropped with its content, and an unclosed one drops the rest. Tests pin the behaviour. Not checked with context7: the recent CPython `html.parser` changes. |
| `srcdoc` | `force_escape`, `sandbox="allow-same-origin"` (no scripts), `<body inert>`, the posted text sanitised before it is framed (the S1 spike passed in slice A). |
| Image URLs | The pattern + a DB lookup; width/height from the DB; random names; owner-only upload; a magic-byte sniff; the pixel caps; WebP re-encode (EXIF dropped). |
| Tokens inside attributes | Never replaced. `href="[email]"` is refused by the href rule. Values are escaped; email and phone links are built with `format_html`. |
| A version race at checkout | The check and the stamp use the same `live` object. A version that becomes effective in the milliseconds between the check and the INSERT is accepted: the stamp is the version the customer accepted and that was in force when it was checked. A browser string never reaches the order. |
| Customers in the middle of a checkout during a deploy or a publish | A one-time 409 "tick again"; the publish confirm says so. |
| A replayed submit after a version changed | It shows the 409 notice instead of the replay redirect. The order already exists and its mail went out. Accepted; noted for the adversarial review. |
| Query budget | A deliberate +1 on every storefront page (`sf.pages`, lazy), and +1 on page views (the live version). The budget tests are updated by exactly +1. |
| `execCommand` is deprecated | It is still supported by every current browser; it is isolated in `pages.js`, and the server is the gate. Not checked with context7: the exact htmx 2 event detail for boosted requests (`htmx:beforeRequest` `detail.boosted`); verify while building. |
| Word paste fidelity | Best effort; the server cleans again; the preview shows the result before saving. |
| A scheduled version replaces a newer one | Warnings on the confirm page and History statuses; the owner can withdraw. |
| Legal content | Owner's responsibility (BRD 10 §4): editor note, DRAFT marker warning. The built-in `terms.html` and `privacy.html` are frozen as `legal-2026-12-v0`: add a comment "do not edit: version legal-2026-12-v0". |
| Losing a long text | The dirty guard; a 422 keeps the (sanitised) text. |
| Orphan purge deletes a needed image | References come from every draft **and** every version, with a 2-day grace. An image a version uses is never purged. |
| The e2e DB keeps terms versions forever | Accepted: it is a throwaway DB; the e2e uses custom pages wherever it can. |
| Migration on the VPS | Additive with triggers; reverse drops; ask the owner. |
| Files of another session | Separate hunks, `git status` first, the one base.html line, `.po` appends only. |

## 7. Verification
```bash
.venv/Scripts/ruff check . && .venv/Scripts/ruff format --check apps tests
.venv/Scripts/python -m mypy
.venv/Scripts/lint-imports
.venv/Scripts/python manage.py makemigrations --check --dry-run
.venv/Scripts/python manage.py check
.venv/Scripts/python manage.py compilemessages -l it      # needs msgfmt; if missing, say so (never fake the .mo)
git diff --stat -- apps/orders                             # must print nothing
TEST_DB_NAME=test_nrgift_wpa .venv/Scripts/python -m pytest apps/content apps/accounts apps/storefront/tests/test_shell_pages.py -q -p no:randomly
TEST_DB_NAME=test_nrgift_wpb .venv/Scripts/python -m pytest apps/storefront -q -p no:randomly
TEST_DB_NAME=test_nrgift_wpl .venv/Scripts/python -m pytest apps/storefront/tests/test_checkout_legal.py apps/storefront/tests/test_checkout_views.py apps/storefront/tests/test_contact_views.py apps/storefront/tests/test_contact_privacy_version.py apps/accounts apps/orders -q -p no:randomly
TEST_DB_NAME=test_nrgift_wpc .venv/Scripts/python -m pytest apps/portal -q -p no:randomly
# final, one run:
TEST_DB_NAME=test_nrgift_pages .venv/Scripts/python -m pytest apps/content apps/core apps/accounts apps/storefront apps/portal apps/orders apps/payments -q -p no:randomly
# e2e, one file at a time, server with the e2e settings (.x/.memory/facts.md; use a free port):
E2E_BASE_URL=http://127.0.0.1:8015 PYTHONIOENCODING=utf-8 E2E_OWNER_PASSWORD="$(tr -d '\r\n' < .x/.tmp/e2e_pw.txt)" .venv/Scripts/python -m pytest tests/e2e/test_pages_ui.py -p no:randomly -q
# then tests/e2e/test_legal_reaccept_ui.py, test_spa_nav.py, test_checkout_ui.py, test_banner_ui.py the same way
```

**What each test file proves (beyond the AC table)**
- **test_page_triggers:** UPDATE of a body / code / effective date → `IntegrityError`; withdrawn_at NULL → a value passes once; deleting a system page or its version fails; a custom page's version can be deleted; changing a page's kind fails.
- **test_page_html:**
  - corpus: `<script>`, `<img onerror>`, `javascript:`, `java&#x09;script:`, `data:`, `<svg onload>`, `<math>`, `<style>`, `<noscript><img …>`, `<a href=//evil>`, `<iframe>`, unclosed `<script`, `<!--[if]-->`, `<base>`, `<form>`, `formaction`, `srcset`, `style=expression()`;
  - Word sample; the structure rules; https / mailto / tel / path / own-host link cases; unknown images dropped;
  - MINI drops images and headings.
- **test_page_html_props** (hypothesis):
  - idempotent;
  - the output parses to only the allowed tags and attributes;
  - no `<` in text nodes.
- **test_live_fields:** each token × IT/EN; escaping (`legal_name = "<b>&"`); tokens left in attributes; unknown tokens; null threshold.
- **test_page_rules:** the live pick table (tie, scheduled, withdrawn); the effective-date rules; the publish requirements per shape; codes ≤ 20; digests stable; the status table.
- **test_page_services:**
  - owner check (a staff actor → 403); stale → 409; nothing to publish → 409;
  - numbers never reused after a withdraw; `published_digest` recomputed;
  - restore; the starter refuses a non-empty draft; delete for custom pages only;
  - upload: WebP and size, rollback removes the file;
  - audit rows hold no text.
- **test_page_selectors:** `live_codes` is 1 query; built-in → `LEGAL_VERSION`; `page_links` is 1 query; `resolve_privacy_code` cases; `images_by_url([])` is 0 queries.
- **test_page_tasks:** a purge keeps an image used by a draft, by a past version, or younger than 2 days, and deletes the rest.
- **test_content_pages / test_footer_pages / test_checkout_legal / test_contact_privacy_version / test_google_privacy_version:** see WP-B and WP-L.
- **test_page_pages / test_page_actions:**
  - every route × anonymous / staff / customer;
  - the menu path; the list's fixed query count; the states;
  - every action and its state errors; the 422 re-shows sanitised text; no `style=` and no inline script in the rendered portal HTML.
- **test_page_preview:**
  - 200 and writes nothing (row counts and the media dir unchanged);
  - `srcdoc` holds the escaped, sanitised text;
  - IT/EN; tokens rendered; junk input never gives a 500.
- **test_page_images:** 201 JSON; 422 for SVG, a too-big file, too many pixels; 403 for staff; 405 for GET.
- **test_page_activity:** labels, the link, a deleted page.

**UI checks for ui-verifier** (360 / 390 / 768 / 1280: no sideways scroll, taps ≥ 44 px, no console or CSP errors)
1. `/portal/` → sidebar "Pages": `window.__spa` is kept. 8 shop pages show; Privacy, Terms and About are "Built-in", the others "Empty".
2. Open **Shipping**:
   - "Load suggested text" → the draft fills and the preview shows it within about 1 s.
   - In the toolbar: H2, Bold, Bullets, Link (popover; "Page on this site" → Contact), Live field `[free_shipping_threshold]`. The preview shows "€60.00".
   - At 360 the toolbar scrolls in one row.
3. Paste a Word-style HTML snippet (fixture in `tests/e2e/fixtures/word.html`): no `mso` and no `style` in the textarea value; the text is kept.
4. Image button → upload a 1200×800 JPEG → the alt popover → the image shows in the editor and the preview (`/media/pages/…webp`).
5. Type, then click a sidebar link → the leave-confirm dialog → cancel → still on the editor.
6. Save draft → "Draft". Publish… → Publish → "Live v1". `/it/spedizioni/` and `/en/shipping/` show it. The footer "Information" column has "Shipping"; hreflang and the language switch work.
7. New page "ZZ e2e News", in the footer → publish → `/it/pagine/zz-e2e-news/` → the footer link is there → Delete → 404 and the link is gone.
8. FAQ: add 2 questions, move the second up, publish → `/en/faq/` shows the accordions in the new order (EN falls back to IT with `lang="it"`).
9. Checkout re-acceptance (`test_legal_reaccept_ui.py`):
   - fill the checkout;
   - publish a new terms version through the seed;
   - press Confirm → the notice shows and the box is unticked;
   - tick → the order is placed;
   - the seed reads `terms_version == "terms-vN"`.
10. Lighthouse mobile: `/it/condizioni-di-vendita/` (live) and `/portal/pages/`: Performance ≥ 85, Accessibility ≥ 90, CLS 0.

## Assumptions to check while building
1. `html.parser` on the installed Python 3.13 (`convert_charrefs`, the script/style CDATA handling). A test pins it.
2. `DISTINCT ON (page_id)` with the partial index works on PG17. A test covers it.
3. `set_language` translates `/it/resi/` → `/en/returns/` (`translate_url`), as it does for products (`test_product_views.py:137`).
4. The htmx 2 detail for boosted requests, used by the dirty guard.
5. `execCommand("insertHTML")` keeps undo in Chromium, Firefox and Safari.
6. `normalize_banner(small_side=None)` returns the source size; the stored size is computed in the service.
7. Which of the budget tests really fail (bump only those, by exactly +1).

## Owner questions (defaults are used; the owner can change them later)
| # | Question | Default |
|---|---|---|
| Q1 | The Terms address stays `/it/condizioni-di-vendita/` (BRD said `/termini`) so that existing links keep working? | **Yes** |
| Q2 | Cookie policy at `/it/cookie/` and `/en/cookie-policy/`? | **Yes** |
| Q3 | Only Terms and Privacy changes make customers tick the box again at checkout (Cookie and Returns do not)? | **Yes** |
| Q4 | Contact form: if Privacy changes while the visitor types, store the version they saw, with no new tick? | **Yes** |
| Q5 | A scheduled version still replaces a newer one on its date (withdraw it in History otherwise)? | **Yes** |
| Q6 | About: only the title, the intro text and the image are editable; the 4 "What we believe in" cards and the visit block stay automatic? | **Yes** |
| Q7 | A new footer column "Information" (FAQ, Shipping, Returns and your footer pages, at most 5)? | **Yes** |
| Q8 | External links must be https and open in the same tab? | **Yes** |
| Q9 | Publishing legal text shows a "check with your lawyer" note but needs no extra tick? | **Yes** |
| Q10 | Legal pages show "Version N · in force from <date>" to customers? | **Yes** |

**Load-bearing paths:**
- **Mirrored:** `d:\Django Application\mosharaf-vai\nrgiftshop.it\docs\plan-009\plan.md`, `...\apps\content\{banner_models,banner_rules,presenter,selectors,errors}.py`, `...\apps\content\services\{_common,banners,contact}.py`, `...\apps\portal\content\{urls,views_banners,views_banner_preview,forms_banners}.py`, `...\templates\portal\banners\{_frame,_preview,form,list,confirm}.html`, `...\static\portal\banners.js`.
- **Checkout:** `...\apps\storefront\views\checkout.py` (`_render_page` ~350-383, `_input` ~409-442, `_place` ~453-521), `...\apps\storefront\forms_checkout.py:35-39`, `...\templates\storefront\checkout\checkout.html:18-21,124-127`.
- **Accounts and consent:** `...\apps\accounts\customer_services.py:316-360`, `...\apps\accounts\social.py:188-197`, `...\apps\accounts\privacy_section.py:116-123`, `...\apps\storefront\views\account_auth.py:27-33`, `...\apps\storefront\views\contact.py:146-155`.
- **Storefront shell and pages:** `...\apps\storefront\context_processors.py`, `...\apps\storefront\urls.py:32-39`, `...\templates\storefront\{about,privacy,terms}.html`, `...\templates\storefront\partials\{footer,cookie_bar,language_switch}.html`, `...\static\storefront\css\pages.css:103-112`.
- **Rules and precedents:** `...\.importlinter`, `...\apps\orders\migrations\0002_db_guards.py` (trigger precedent), `...\apps\accounts\hooks.py` (hook precedent), `...\apps\shop\models.py:39-98`, `...\apps\portal\menu.py:129`, `...\apps\portal\activity\labels.py:118-125,167-261`, `...\templates\portal\base.html:40`, `...\config\settings\base.py:216-226,303,313`.

---

## Amendments v1.1 (adversarial architect review, 2026-12-26; these override the sections above)
Verdict of the review: ready to build after these amendments. F1 was checked by the orchestrator in the code (`placement.py:218-234,341-343`: replay only inside `place_order`; the first POST clears the cart).

**Build order (F6).** One effort, two phases, the owner's decisions unchanged:
- **B1:** WP-A, WP-B, WP-L, and WP-C with the plain (no-JS) textareas, the preview, publish, history, withdraw, restore, delete. This alone completes the legal-codes path for review.
- **B2:** `pages.js` (toolbar, paste and drop cleaning, link popover, live-field menu, dirty guard), the FAQ card JS, the image upload + purge, the About lead image, the editor e2e. The B1 templates already hold the server-rendered toolbar/popover markup slots so B2 only adds JS and CSS.

**F1 (Blocker) — a replayed submit must never see the legal 409.** In `_place`, right after `form.is_valid()` and `d = form.cleaned_data`:
```python
legal = shell_for(request).pages.codes  # F12: same query as the footer
if not accepted_current(d["terms_version"], d["privacy_version"], legal) and not (
    posted_key and Order.objects.filter(checkout_key=posted_key).exists()
):
    return _render_page(
        request, cart, form, key=key, outcome=_Outcome(409, [LEGAL_NOTICE]), legal=legal
    )
```
A key that already has an order skips the legal check and goes to `submit_checkout`, whose `_replay` returns the first order (303) or raises `CheckoutKeyUsed`; the first order's codes are never touched. `_render_page` never adds the legal notice to the `_empty` page. Test: place with v1 → publish terms v2 → re-POST the identical body → 303 to the same `checkout_done`, `Order.objects.count() == 1`.

**F2 — empty codes.** `accepted_current(posted_terms, posted_privacy, live)`: both posted codes empty → accepted only while `live == builtin_codes()` (pages rendered before the deploy, and the existing tests that post no codes). Any other mismatch, or empty codes once a version is live → 409. No existing checkout test changes; the "missing field → 409" test runs after publishing terms v1.

**F3 — the money gate.** `apps/orders` already holds another session's uncommitted changes, so `git diff --stat -- apps/orders` is not empty. The gate is: `git diff -- apps/orders | sha256sum` equals `.x/.tmp/orders_before.sha` (saved before WP-A: `9183ecd4…ab90a7`). An orders test failure is ours only if it also fails on that snapshot.

**F4 — commit hygiene.** `apps/storefront/views/checkout.py`, `locale/*.po`, `locale/it/LC_MESSAGES/django.mo`, `templates/portal/base.html` and `docs/ROADMAP.md` hold another session's hunks: stage only our hunks (patch files / `git apply --cached`), list them in the commit body. The `.mo` is rebuilt from the whole `.po`: commit it only after the other session has committed, or tell the owner.

**F5 — image purge.** `Page.draft_image_ids` and `PageVersion.image_ids` (`ArrayField(BigIntegerField)`, default `[]`, filled from `Cleaned.image_urls`; the version trigger freezes it). The purge (daily) picks `created_at < now - 2 days`, not in any `draft_image_ids` / `image_ids` (`= ANY`), not any `lead_image`; it runs under `pg_advisory_xact_lock(hashtext('content:page-images'))`, which `save_draft`, `restore_version` and `publish_page` also take; deletes row by row, files on commit. 2 days everywhere. (B2.)

**F7 — checkout template and callers.**
- The hidden inputs render `value="{{ legal.terms }}"` / `value="{{ legal.privacy }}"`, never `form.*.value` (else one publish locks a customer into endless 409s). Test: the HTML after a 409 holds the fresh codes.
- `apps/storefront/views/coupon.py:114` (no-JS coupon page) is a fifth caller of `_render_page`; the default `legal=None` covers it; add a test.
- The 409 path uses one `co:ses` rate-limit hit like the other 409s (documented, accepted).

**F8 — contact form code.**
- The built-in privacy text has two codes: `legal-2026-12-v0` (orders, consents) and `contact-2026-12-v0` (`CONTACT_PRIVACY_VERSION`, `views/contact.py:154`); both mean the built-in text; the History built-in row lists both.
- No hidden field on the contact form: the shown code comes from the signed `ts` token (`forms_contact.py:23-60`): `page_selectors.privacy_code_at(issued_at)` (versions are immutable and never back-dated, so the live pick at a past time is reproducible); built-in at that time → `CONTACT_PRIVACY_VERSION` (unchanged for existing behaviour); a missing/invalid token → the live code.

**F9 — sanitiser: keep the stdlib rebuilder (nh3 not needed).**
- (a) Void elements (`meta`, `link`, `input`, `base`, `img` in MINI) are dropped as single tags and never open drop-with-content mode.
- (b) URL checks run on the decoded value after removing ASCII tab/LF/CR and leading C0/space, with a lowercased scheme; emit only the validated string, re-escaped.
- (c) Never emit `get_starttag_text()` or raw input.
- (d) A Playwright differential test (B2 e2e): load the outputs of the ≥ 40-vector corpus into Chromium and assert the DOM holds only allowed tags and attributes.
- (e) Render cache: `lru_cache(maxsize=64)` keyed on `(version_id, field)`, returning an immutable value.
- (f) `clean_input` → 422 when a sanitised body is over 100 000 characters; the raw form cap is 200 000 (under `DATA_UPLOAD_MAX_MEMORY_SIZE`).

**F10 — portal XSS hygiene (B2).** `drop` / `beforeinput` `insertFromDrop` go through the paste cleaner (or are blocked); `<img>` and links are built with `createElement` / `setAttribute`, never by putting alt or URL text into an `insertHTML` string; the upload JS treats any non-JSON answer as an error; a token inside `<a>` text renders as plain text (no nested anchors).

**F11 — triggers and seed.**
- The BEFORE UPDATE OR DELETE function returns `OLD` on DELETE (returning NEW = NULL silently skips the custom-page version deletes).
- `TRUNCATE` in `transaction=True` tests wipes the 8 seeded rows: selectors and the portal treat a missing system row as Empty; a test fixture `ensure_system_pages()` restores them (also usable by `migrate`-less code paths: the portal list creates nothing).
- The seed migration does not import `page_rules`; `digest(empty) == ""` so seeded pages show no "Draft changes".

**F12 — queries.** `page_links(now)` also returns `codes: LegalCodes` from the same DISTINCT ON query; checkout (`_render_page`, `_place`), the login GET and contact read `shell_for(request).pages.codes`, so AC9's "one extra query" stays true. Also bump `apps/storefront/tests/test_home_banners.py:245` if it fails (exactly +1).

**F13 — legal evidence.** With live fields the text of version N follows the settings; the evidence is "version code + the `shop.settings_changed` audit at the order time" (`apps/shop/services/_common.py:133-152`): write this in `docs/architecture/data-model.md`. Owner question Q11 (default used): publishing a legal page with the DRAFT / BOZZA note still in the text gives a **warning** on the confirm page, not a refusal.

**F14 — tests.** No freezegun/time-machine: the "becomes due between GET and POST" test inserts the version row directly with a past `effective_from` after the GET. Tamper test: post `terms-v1` while `terms-v2` is live → 409, nothing stored. Google sign-up with no session key → the live code.

## Review of the built B1 (2026-12-27)
Reviewer, security-auditor and an adversarial architect (WP-L code): **no Blocker, no Major**. Every finding and the chosen fix: `.x/.tmp/pages_b1_findings.md` (scratch); fix round 1 covers them. Accepted without a code change:
- **No-JS double click while a version goes live:** the legal check runs outside the `ck:` lock, so click 2 can get "tick again" while click 1 commits; re-ticking reuses the key and replays (no second order). `checkout.js` disables the button, so only no-JS users see it.
- **Contact token age:** after a 422 the page keeps a signed token up to 2 h old, so the stored privacy code can be the one in force when the form was first shown (not forgeable). Whole-second token time: a version starting in the same second can be missed.
- **Deploy order:** every storefront page reads `content_pageversion` (footer, checkout). Run `migrate content` (0003) on the VPS BEFORE the new code serves requests; ask the owner first.

## Review of the built B2 and fix round 2 (2026-12-27)
Reviewer: no Blocker, 4 Majors, all in the editor JS. Security-auditor: nothing exploitable, 3 Info. Every finding and the chosen fix: `.x/.tmp/pages_b2_findings.md` (scratch). Fix round 2 (the last allowed round) fixed all of them:
- **Editor (`static/portal/pages.js`):**
  - Links inside the edited text are never boosted (`hx-boost="false"` on the editable).
  - Back/Forward goes through the dirty guard (`htmx:historyCacheMiss` can be cancelled in htmx 2.0.8; the editor URL is pushed again).
  - Only the editor that holds `#pg-form` is guarded, so the confirm and version pages no longer ask "Leave without saving?".
  - Edits that span two blocks are joined in JS. Bold inside headings is ignored, and an observer strips `style`. Together these mean the browser never writes `<span style>`, so no CSP errors.
  - Dirty is cleared only on a successful save answer.
  - The first no-op action no longer marks the page dirty.
  - Dialogs do not stack.
  - The pending typing style is kept (the strict xfail is removed).
  - `setBlock` reads the live selection.
  - An expired session during an upload says "Your session ended".
  - Path links decode only ASCII escapes. Attributes are read through the DOM.
- **Server:**
  - A demoted owner gets 403 on an upload, not 500.
  - A purged lead image empties the hidden field and says so; Remove stays usable.
  - Every image-referencing write and the purge are tested for the `IMAGE_LOCK` advisory lock.
  - "Draft changes" shows only against a published version or the built-in text of a legal page.
  - The purge of a never-saved upload older than 2 days is pinned by tests: a body image gives a warning, a lead image refuses the save.
- **Accepted:** cross-block joins made in JS are not on the browser's native undo stack (Ctrl+Z does not undo a join).

## Build notes (2026-12-27)
- **Built:**
  - content models, rules, sanitiser, live fields, services and selectors, migration `content.0003_pages`;
  - storefront pages (8 system pages + custom pages), the footer "Information" column, cookie bar link;
  - the legal codes in checkout, the contact form and Google sign-up;
  - the portal list, editor, preview, confirm, history and version pages, and the image upload;
  - activity labels.
- **Migrations:** `content.0003_pages` is applied on the dev DB and the e2e DB, not on the VPS. Deploy order: migrate BEFORE the new code serves (see B1 review).
- **Checks (2026-12-27):**
  - ruff, ruff format (1119 files), mypy (237 files), lint-imports (7 kept), makemigrations clean, `node --check`;
  - the `apps/orders` diff is unchanged, so no money code was touched;
  - e2e (mobile, port 8016): `test_pages_ui` 7 (twice), `test_legal_reaccept_ui` 1, `test_page_html_browser` 2, `test_spa_nav` 12, and for `back.js`: `test_banner_ui` 7, `test_supplier_pay_ui` 43, `test_purchase_returns_ui` 33 passed. `test_offer_portal_ui`: 4 passed, 1 failed; the failure is on the list load (the ended seed offer `zz-autumn` is not listed), before any back click. It is e2e data or the list redesign, not this slice.
- **UI check (ui-verifier, 360 / 390 / 768 / 1280):**
  - Storefront pages, footer, portal list, confirm and history pages: no horizontal scroll, no console or CSP errors, `window.__spa` kept.
  - Two defects found and fixed. (1) The editor toolbar scrolled at every width and hid Undo / Redo at 1280; it now wraps from 768 px up, and on phones it keeps the one scrolling row of AC13 with an edge shadow. (2) The confirm page's Back put the confirm page on the back trail, so the editor's ← went back to it. It is now marked `data-back-step`, a new rule in `static/portal/back.js`: the page left is not kept, and an opener on top of the trail is taken off. The e2e test `test_wide_toolbar_wraps_and_back_from_publish_returns_to_the_list` covers both.
  - Left as they are (existing, not this slice): footer links 28–36 px high, desktop portal inputs 30 px (compact desktop sizes), Lighthouse `heading-order` on the footer `<summary><h5>`.
- **Lighthouse mobile:** `/it/condizioni-di-vendita/` Perf 99, A11y 98 (two other runs had a `NO_NAVSTART` trace error, no Perf score); `/portal/pages/` Perf 89, A11y 100. Both meet AC18 (≥ 85 / ≥ 90).
- **Dev DB leftover:** the throwaway user `zz-b2js-owner@example.invalid` is inactive with an unusable password. It cannot be deleted because `ActivityLog.actor` is PROTECT.
- **Starter notes:** an empty free-shipping threshold leaves a blank amount in the starter text, and an empty P.IVA leaves a bare "P.IVA". The owner fills the shop settings or edits the text.
