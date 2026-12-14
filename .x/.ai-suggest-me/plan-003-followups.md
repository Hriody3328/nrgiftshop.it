# plan-003 follow-ups (not asked for; from the 2026-12-14 review round)

- **Duplicate wishlist form:** `apps/storefront/forms.py` `WishlistIdsForm` repeats `forms_wishlist.WishlistQueryForm` and only a test uses it. Keep one and move its tests.
- **Contact token replay (security L1):** the signed `ts` can be reused for 2 h. Bind it to the CSRF value or a one-time nonce if spam shows up.
- **Search rate limit (security L2):** `/search/suggest/` and the shop `?q=` have no rate limit or cache. Add a per-IP limit if logs show scraping.
- **Shop email change alert:** tell the other owners when the shop email in settings changes (contact messages go there).
- **Reply-To on contact notifications (plan-008):** set Reply-To to the visitor's address so the owner can just press Reply.
- **Suggest ranking:** "starts with" ranks on `name_<lang>` only; an English visitor gets no boost when `name_en` is blank. Rank on the Coalesce of `name_en` and `name_it`.
- **Contact prefill:** `views/contact.py` uses `find_public_product` (3 prefetches) only to read the product name; a `values()` lookup is enough.
- **Home page:** runs `public_terms("category")` twice (header `sf.categories` and `home_sections`). Reuse one.
- **Language switch on the product page:** drops `?v=`. `alternate_paths` could carry the query string.
- **Wishlist heart label:** `aria-pressed` toggles, but the label stays "Add to wishlist". Consider "Remove from wishlist" when pressed.
- **Shop URL:** empty parameters (`price=&min=&max=`) are kept in the URL. Strip blanks before pushing the URL.
- **Header heart SVG:** the path is copied into `partials/header.html`; reuse one partial.
