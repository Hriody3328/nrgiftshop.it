# Plan 007 — Customer accounts
Status: in-progress · v1.1 (independent adversarial review done 2026-12-16, R1–R26 folded in, see "Review amendments"). **Approved by the owner 2026-12-16 with every default Q1–Q7.** The owner creates the Google OAuth client and adds the keys after the build; the Google login is then tested by hand (M1–M5). · Created: 2026-12-16 · Requirement: [BRD 07](../BRD/07-customer-accounts.md) (+ [BRD 09](../BRD/09-returns.md) return window, [BRD 01](../BRD/01-storefront.md) header) · Decisions: [0005](../decisions/0005-customer-auth-google-first.md), [0006](../decisions/0006-paypal-verification-gate.md), [0008](../decisions/0008-solid-coding-principles.md), [0009](../decisions/0009-mobile-first.md) · Builds on: plan-001 (P5, P6, F5), plan-003 (wishlist), plan-005 (O6, O15, P4, V20, V25), plan-006 (pay link)

> **Library facts:** context7 was not available in the planning session. Every allauth 65.23.1 and Django 6.1 behaviour quoted below was read in the installed sources (`.venv/Lib/site-packages/...`, paths cited). The builder re-checks with context7.
> **What this plan owns:** Google sign-in for customers, the shop login page, customer sessions, the optional password, profile and saved addresses, checkout prefill, My orders + order-page actions (reorder, request cancellation, printable receipt), linking of guest orders, server-side wishlist, settings, GDPR export and erasure, the header account entry.
> **Out of scope:** My reviews (plan-013); staff approval of a cancellation request (plan-008 `start_cancel`); the portal customer list (plan-008); the birthday coupon (follow-up after plan-011, see Q3); sending newsletters; returns (plan-012); Google One Tap, Apple, MFA for customers.

## 0. Already built (do not rebuild)
| What | Where |
|---|---|
| `User` (email Lower-unique, nullable username, role, language), `CustomerProfile` (phone, verified, verified_at, verified_source) | `apps/accounts/models.py`, migration `0004_customerprofile` |
| `customer_level` guest/registered/verified (no address check yet) | `apps/accounts/selectors.py:84-95` |
| `grant_verified` / `revoke_verified` (idempotent, profile lock step 7) | `apps/accounts/services.py:588-641` |
| Verified on delivery (paid > 0) and revoke on reversal | `apps/orders/services/handlers.py:10-26` |
| allauth account + mfa for staff, `ClosedAccountAdapter`, `LoginForm`, `ResetPasswordForm`, `/accounts/signup/` and `/accounts/email/` → 404 | `apps/accounts/adapters.py`, `forms.py`, `config/urls.py:13-16`, `config/settings/base.py:140-162` |
| `Order.user` FK, `cancel_requested_at` / `cancel_request_reason` (no writer yet), `placed_while_logged_in` | `apps/orders/models.py:125-126` |
| Owner branch of `can_view`, the tracking page, the pay link | `apps/orders/selectors.py:276`, `apps/storefront/views/tracking.py:65-101`, `apps/payments/selectors.py` |
| `PlaceOrderInput.user`, rules `NEEDS_ACCOUNT` / `NEEDS_VERIFIED` | `apps/orders/services/placement.py`, `apps/orders/rules.py` |
| Cart merge on `user_logged_in` | `apps/orders/apps.py`, `apps/orders/cart/signals.py` |
| Wishlist in localStorage `nr-wish` (max 100) | `static/storefront/js/wishlist.js` |
| Header account icon placeholder (`href="#"`, hidden) | `templates/storefront/partials/header.html:28`, `apps/storefront/context_processors.py:76-77` |

## 1. Goal and acceptance criteria
**Goal:** a shopper signs in with Google in one tap and completes a short profile (mobile + one address). They then check out with prefilled data, see their orders, and become Verified on the first paid delivery. Staff accounts stay on the portal login and can never be reached through Google.

**ROADMAP done-when:** "A new customer logs in with Google, completes the profile, orders, gets Verified on delivery" = F01 + F06 + F10 + F20, proved together by manual check M1 (§11).

### Functional (F)
| # | Criterion |
|---|---|
| F01 | "Continue with Google" on `/it/accedi/` (`/en/login/`) creates a **customer** account on first use. The email comes from Google (verified only) and cannot be changed. The name is prefilled. Language = the shop language the person was browsing. |
| F02 | Local sign-up stays closed. `/accounts/signup/`, `/accounts/email/`, `/accounts/3rdparty/`, `/accounts/3rdparty/signup/`, `/accounts/social/signup/`, `/accounts/social/connections/` and `/accounts/google/login/token/` (Google One Tap) answer 404. |
| F03 | After login: a customer goes to `next` (if safe) or `/<lang>/account/`. Staff go to `/portal/`. A new Google customer goes to the profile page with a welcome note (or `next`). |
| F04 | A customer may add a password (only after fresh authentication) and change it (old password needed). They can then log in by email + password on the shop login page. |
| F05 | "Forgot password" shows the same screen for every email. A password customer gets the reset link. A Google-only customer gets a mail saying "use Continue with Google". An unknown address gets nothing. |
| F06 | Profile: name*, email (read-only), mobile* (normalised to `+39…` or international `+…`), at least one address. A customer is **Registered** only with name + mobile + ≥1 address. A prompt shows what is missing. |
| F07 | Addresses: up to 10 per customer (label, recipient, street, CAP, city, province, phone, notes, default). Exactly one default. The last address cannot be deleted. |
| F08 | Checkout for a logged-in customer: email locked to the account email (the server ignores a posted email), name and phone prefilled, saved addresses as one-tap cards (default preselected), and an optional "Save this address to my account". |
| F09 | Checkout and tracking show "Log in" links (with `next`) when accounts are enabled. Option cards that need an account say "Log in…" to guests and "Complete your profile…" to incomplete customers. |
| F10 | My orders: the customer's orders, newest first, 10 per page. Each links to the existing order page `/<lang>/order/<number>/`. |
| F11 | The order page, for the owning account, adds the delivery address, the payments list (date, method, amount; no PayPal ids or notes), Reorder, Request cancellation, Receipt, and Contact us. The pay-balance button is unchanged (plan-006). |
| F12 | Request cancellation (status New or Confirmed only, optional reason ≤ 300 chars) records the request, alerts staff and mails the customer an acknowledgement. **The order status does not change** (approval is plan-008). |
| F13 | Reorder puts the order's items in the cart at **current** prices. Unavailable or short items are skipped with a notice. Gift notes are not copied. |
| F14 | Receipt: a printable HTML page "Riepilogo ordine – documento non fiscale" with shop data, lines, totals, payments and balance. Print / Save as PDF uses the browser (Q1). Owner or session grant only. |
| F15 | On every customer login, online guest orders whose email equals the account's Google-verified email are attached to the account. This is idempotent and audited. A linked delivered order with real money paid grants Verified (Q6). Linking never revokes Verified. |
| F16 | Wishlist: for a logged-in customer it is stored on the server. A guest list is merged once at first login, hearts sync across devices, and logging out clears the device copy. |
| F17 | Settings: login methods (Google ✓, password set/change), language (emails + default site language), newsletter opt-in (consent recorded, no sending yet), "Log out of all devices". |
| F18 | GDPR export: one JSON file of the customer's data, after fresh authentication, at most 3 per day. |
| F19 | GDPR delete = anonymise (§2.17). Refused while any order is open, money is due or held, a payment/refund is in flight, or less than 30 days have passed since the last delivery. All sessions end. A confirmation mail goes to the old address. |
| F20 | The account home shows the level. When Verified it shows "Sei un cliente verificato ✔ — ora puoi ordinare senza anticipo e pagare alla consegna", and a one-time "You are now Verified" mail is sent when Verified is granted. |
| F21 | Header: guest → "Log in", customer → "My account", staff → "Staff portal". The mobile menu has the same entries plus My orders / Log out. Everything is hidden when accounts are disabled. |
| F22 | Customer sessions last 7 days idle ("Keep me signed in", on by default; off = until the browser closes). Staff stay at 12 h idle. |

### Security (S)
| # | Criterion |
|---|---|
| S01 | A Google login whose verified email belongs to an owner/staff user is refused before any login or account creation, and logged without PII. |
| S02 | A SocialAccount can only ever be linked to an active, non-erased customer. A login through a SocialAccount of a non-customer is refused. |
| S03 | Unverified Google emails are refused. Tokens are not stored. `extra_data` is trimmed to `{"email","email_verified"}`. PKCE is on. Login starts by POST only (CSRF). |
| S04 | A Google login while logged in must be the same account (reauthentication). Otherwise it is refused and the current session is kept. |
| S05 | Setting a password, export and delete need fresh authentication (≤ 300 s, same user): password re-entry or Google `action=reauthenticate`. |
| S06 | Every account object (address, order, wishlist item) is looked up by `user_id=request.user.pk`. A foreign id answers the same as a missing id (404, or the same 422 field error at checkout). |
| S07 | Guest-order linking needs a verified `EmailAddress` equal to `User.email`, matches online orders only, and never moves an order between accounts (DB trigger). |
| S08 | Wishlist JSON: POST needs the `X-CSRFToken` header, is customer-only, rate limited and `no-store`. |
| S09 | Account pages, receipt and export: `Cache-Control: no-store`, `X-Robots-Tag: noindex`, `Referrer-Policy: same-origin` (the existing `harden()`). |
| S10 | ActivityLog and app logs hold ids, codes and counts only — never emails, names, phones or addresses. |
| S11 | The password-reset and Google-hint mails share one public response and a 60 s per-user mail cooldown (no enumeration, no mail bombing). |
| S12 | Erasure is one transaction. Money columns, lines, payments and events stay unchanged (sum check in tests). |

## 2. Approach

### 2.1 Google sign-in (customers only)
- Add `allauth.socialaccount` and `allauth.socialaccount.providers.google` to `INSTALLED_APPS`.
- `SOCIALACCOUNT_PROVIDERS = {"google": {"APP": {"client_id": env GOOGLE_OAUTH_CLIENT_ID, "secret": env GOOGLE_OAUTH_CLIENT_SECRET, "key": ""}, "SCOPE": ["profile", "email"], "AUTH_PARAMS": {"access_type": "online"}, "OAUTH_PKCE_ENABLED": True}}`. Add the `APP` entry only when both keys are set (`GOOGLE_OAUTH_CONFIGURED`).
- `SOCIALACCOUNT_STORE_TOKENS = False`, `SOCIALACCOUNT_LOGIN_ON_GET = False`, `SOCIALACCOUNT_EMAIL_AUTHENTICATION = False` (we connect explicitly, below), `SOCIALACCOUNT_ADAPTER = "apps.accounts.social.CustomerSocialAdapter"`.
- `CustomerSocialAdapter(DefaultSocialAccountAdapter)` in `apps/accounts/social.py`:
  - **`pre_social_login(request, sociallogin)`**. allauth calls it after `sociallogin.lookup()` and **before** `_authenticate` logs anyone out (`.venv/Lib/site-packages/allauth/socialaccount/internal/flows/login.py:35-40, 79-86`). **Step 1, before any rule (R7):** set `sociallogin.account.extra_data = {"email", "email_verified"}` and, when the account exists, `SocialAccount.objects.filter(pk=…).update(extra_data=…)` (`lookup()` already saved the full payload, `socialaccount/models.py:351-359`). It then refuses (raises `ImmediateHttpResponse` redirecting to `storefront:login` with a neutral message, and logs `customer.login_refused` with `{"reason": code}`) when:
    0. `sociallogin.state.get("process", "login") != "login"` → `process_refused` (the connect / redirect branches skip `_authenticate`, `login.py:49-56`; R6);
    0b. `not settings.CUSTOMER_ACCOUNTS_ENABLED` → `disabled` (R6);
    1. no verified email is present → `email_unverified`;
    2. `sociallogin.is_existing` and the linked user is not an active, non-erased customer → `not_customer`;
    3. not existing, and a `User` with that email (iexact) is owner/staff → `staff_email`, or is an inactive/erased customer → `inactive`;
    4. not existing, and the customer with that email already has a different Google SocialAccount → `other_google`;
    5. `request.user.is_authenticated` and `request.user.pk` differs from the **resolved target** — the SocialAccount's user, else the active customer matched by email (the connect candidate), else "new" — → `switch_refused` (S04, R6). A logged-in password customer confirming with their own Google account is therefore allowed.
  - If none of these apply and an active customer exists with that email but no SocialAccount, call `sociallogin.connect(request, user)`, then `EmailAddress.objects.update_or_create(user=user, email=google_email, defaults={"verified": True, "primary": True})` (allauth's `connect()` creates none, `models.py:236-241`; linking needs it). If the user had a usable password and **no** verified EmailAddress before, call `set_unusable_password()` + `save(update_fields=["password"])` (account pre-hijacking defence, the same idea as allauth's `wipe_password`). Log `customer.google_connected` (R7).
  - The `other_google` refusal page says "contact the shop"; `docs/ops/google-oauth.md` explains how the owner removes a stale SocialAccount in the admin; plan-008 gets the follow-up "unlink Google" (R8).
  - **`is_open_for_signup(request, sociallogin)`** → `settings.CUSTOMER_ACCOUNTS_ENABLED and settings.CUSTOMER_SIGNUP_OPEN and provider == "google"`. This must be overridden: the default delegates to `ClosedAccountAdapter`, which says False.
  - **`populate_user`** is a full override (no `super()`): email lower-cased, `full_name` = `sociallogin.account.extra_data.get("name")` read **before** the trim (Google's `extract_common_fields` has no `name`, `google/provider.py:83-88`; R18) or given + family name, stripped, ≤150, `username=""` (**not** `None`: allauth's `clean_username(None)` raises TypeError/AttributeError, not ValidationError, so every signup would 500 — `account/adapter.py:396-403`; with `""` it fails validation cleanly and keeps `""`; R1), `role=customer`, `is_staff=False`, `language` = `session["nr_lang"]` if valid, else `LANGUAGE_CODE`. No photo.
  - **`save_user`** runs in `transaction.atomic()`. It sets `user.username = None` again, because `process_signup` writes `""` when the username fails to clean (`.../socialaccount/internal/flows/signup.py:121-128`). Then `set_unusable_password()`, then `super().save_user(...)` (saves the user, SocialAccount and a verified primary `EmailAddress`), then `customer_services.on_google_signup(user)` (profile row, `ConsentRecord(kind="privacy_ack", version=LEGAL_VERSION, source="google_signup")`, log `customer.signed_up`).
  - **`on_authentication_error`**: log `customer.google_error` with the error code only. Pages: §2.3.

### 2.2 Login entry points and redirects
- **Shop login** `storefront:login` (`/it/accedi/`, `/en/login/`): `CustomerLoginView(allauth.account.views.LoginView)`, template `storefront/account/login.html`.
  - On GET it stores `session["nr_lang"] = get_language()`.
  - The Google button is a POST form to `{% provider_login_url "google" process="login" next=next %}` with `{% csrf_token %}`.
  - The email + password form sits inside `<details>` ("Log in with email and password"). `remember` is checked by default. A "Forgot password?" link goes to `account_reset_password`.
  - It inherits allauth's login rate limits and authenticated-user redirect. It answers 404 when accounts are disabled.
- **Staff login** `/accounts/login/` is unchanged. Add one link: "Are you a customer? Log in to the shop".
- **Redirects** (`ClosedAccountAdapter`, `apps/accounts/adapters.py`); `next` always wins (allauth `NextRedirectMixin` / sociallogin state):

| Method | Customer | Staff/owner |
|---|---|---|
| `get_login_redirect_url` | `reverse(settings.CUSTOMER_HOME_URL_NAME)` under the active language | `/portal/` |
| `get_signup_redirect_url` | profile page `?welcome=1` | n/a |
| `get_password_change_redirect_url` | `storefront:account_settings` | allauth default |
| `get_logout_redirect_url` | `/` (unchanged) | `/` |

- `LOGIN_REDIRECT_URL` stays `/portal/` as the fallback for staff.

### 2.3 allauth pages for customers
- `templates/allauth/layouts/base.html` becomes `{% extends auth_layout|default:"portal/base.html" %}`.
- The new context processor `apps.accounts.context_processors.auth_layout` returns:
  - `"portal/base.html"` for authenticated owner/staff, and for anonymous visitors on `/accounts/login/` and `/accounts/2fa/…`;
  - `"storefront/account/auth_base.html"` everywhere else (customers; anonymous on reset, cancel and error pages).
- `auth_base.html` extends `storefront/base.html`, loads `account.css` (styles allauth's `.fld`, `.btn-*`, `.help`, `.chk` elements) and hides the language switch (these URLs have no language prefix).
- Storefront-styled overrides:
  - `socialaccount/login.html` — the GET confirm of `/accounts/google/login/`; normally never seen because we POST;
  - `socialaccount/login_cancelled.html`, `socialaccount/authentication_error.html` — both with a "Back to log in" link;
  - `account/signup_closed.html` — "New accounts are paused; existing customers can log in".
- `PortalLanguageMiddleware`: anonymous requests on `/accounts/` use `session["nr_lang"]` when it is set (customers' reset, cancel and error pages show in their language).

### 2.4 Sessions (F22)
- New `SessionPolicyMiddleware` in `apps/accounts/middleware.py`, placed right after `PortalLanguageMiddleware`. For an authenticated **customer**: if `request.session.get_expire_at_browser_close()` is False and the stored expiry ≠ `CUSTOMER_SESSION_AGE` (7 d), call `request.session.set_expiry(CUSTOMER_SESSION_AGE)`.
- Staff keep `SESSION_COOKIE_AGE` = 12 h (`config/settings/base.py:133-135`). `SESSION_SAVE_EVERY_REQUEST=True` makes both idle timeouts.
- A middleware is needed, not a login signal: allauth sets the expiry **after** login (remember → `SESSION_COOKIE_AGE`, else 0).
- The middleware also sets `Cache-Control: private` on responses to authenticated customers when no Cache-Control is set (the header now varies per user).

### 2.5 Log out everywhere
- `User.session_epoch` (PositiveInteger, default 0). `User._get_session_auth_hash(self, secret=None)` returns `super()._get_session_auth_hash(secret=secret)` when `session_epoch == 0`. Otherwise it returns `salted_hmac("nr.session_epoch", base + str(epoch), secret=secret, algorithm="sha256").hexdigest()`.
- Epoch 0 keeps today's hash, so deploying does not log anyone out. The fallback-secret path keeps working, because Django calls the same method with `secret=fallback`.
- A test locks the private method name (Django `base_user.py:132-149`).
- `customer_services.sign_out_everywhere(user)` locks the user row, does `epoch += 1` and logs. The view then also logs out the current session.

### 2.6 Fresh authentication for sensitive actions (S05)
- `apps/accounts/reauth.py`:
  - `mark(request, user)` stores `session["nr_auth"] = {"uid": pk, "at": int(time())}`;
  - `is_fresh(request)` = same uid and ≤ `CUSTOMER_REAUTH_SECONDS` (300).
- The receiver on allauth's `authentication_step_completed` (sent by `record_authentication` for password, socialaccount, mfa and reauth: `.../account/internal/flows/login.py:39-84`) calls `mark` when `user.role == customer`.
- Confirm page `storefront:account_confirm?next=`:
  - "Confirm with Google" = POST to `{% provider_login_url "google" process="login" action="reauthenticate" next=next %}`. `action` must be in the query string (`.../oauth2/provider.py:100`); it makes Google show `prompt=select_account consent`.
  - "Confirm with your password" → `account_reauthenticate?next=` (only when `has_usable_password`).
- A Google reauth logs the same user out and back in (`login.py:79-86`). That is accepted (§10 R7). Rule 5 of §2.1 guarantees it is the same user.
- New `CustomerAuthGuardMiddleware` (after `SessionPolicyMiddleware`; implemented in `process_view`, matching `request.resolver_match.url_name` / namespace — `account_set_password`, `account_reauthenticate`, namespace `mfa` — never path strings; R24), for authenticated customers on allauth URLs:
  - `/accounts/password/set/` without a fresh stamp → 302 to confirm (allauth's own reauth is off and cannot reauthenticate Google-only users: `.../reauthentication.py:119-134`);
  - `/accounts/2fa/…` → 404;
  - `/accounts/reauthenticate/` without a usable password → 302 to confirm.
- `ACCOUNT_REAUTHENTICATION_REQUIRED` stays False (staff flows unchanged).

### 2.7 Optional password, forgot password
- Customers use allauth's own `/accounts/password/set/` and `/accounts/password/change/` views (storefront layout; success → settings, §2.2). That keeps `finalize_password_set/change`, session-hash update and signals.
- `ResetPasswordForm` (`apps/accounts/forms.py`): `clean_email` keeps the generic behaviour. `save()` splits `self.users`:
  - users with a usable password → allauth's reset link (unchanged for staff);
  - **customers** without a usable password → the mail `account/email/google_only` ("You log in with Google — use Continue with Google"), sent with the adapter's `send_mail`, skipped if one went to the same user in the last 60 s (cache key `pwreset:g:<pk>`);
  - anyone else → nothing.
- The on-screen answer stays identical.

### 2.8 Profile, addresses, levels
- **Shared validators** (new `apps/core/validators.py`, pure; usable by accounts, orders and storefront without breaking layers):
  - `normalize_cap` (^[0-9]{5}$);
  - `normalize_province` (upper, ^[A-Z]{2}$);
  - `normalize_mobile`: drop spaces, dots, dashes and brackets; `00` → `+`. Italian mobile `3\d{8,9}` (bare or `+39`) → `+393…`; other `+` numbers with 8–15 digits are accepted (Q5); everything else raises `ValidationError(code="mobile")`.
  - `clean_line(value, max_len)` (strip, collapse whitespace, reject control characters).
  - `apps/shop/validators.py` stays as is: it is above accounts and has other rules.
- **`Address`** (accounts) mirrors `Order.addr_*` sizes so a snapshot always fits (§6).
- **`accounts.customer_services`** (new). Every write takes the profile lock (`_locked_profile`, lock step 7) as the per-customer mutex:
  - `complete_profile(user, *, full_name, phone, first_address=None)`;
  - `add_address`: the first one is the default; the 11th raises `AddressLimit`;
  - `update_address`;
  - `delete_address`: the last one raises `LastAddress`; deleting the default promotes the newest;
  - `set_default_address`;
  - `save_checkout_address(user, address) -> bool` (never raises for limit or validation).
  - Logs carry field names only.
- **Levels:** `customer_level` adds `Address` existence (one `Exists` subquery, still ≤ 2 queries). Guest unless: active customer + profile + full_name + phone + ≥1 address. `profile_status(user)` returns `(level, missing: tuple["name"|"phone"|"address"], verified)`.
- Verified with an incomplete profile counts as guest for checkout options (the "complete profile" gate applies to everyone).

### 2.9 Checkout (F08, F09)
- `apps/storefront/views/checkout.py`:
  - `_prefill` (`:200-204`) adds phone and the saved-address list for customers;
  - `_input` uses `request.user.email` for customers (the posted email is ignored);
  - `saved_address` and `save_address` are passed through.
- `CheckoutForm` gets `saved_address` (choice of the user's address ids, built in `__init__`) and `save_address`. When `saved_address` is set and delivery ≠ pickup, the manual address fields are not required (and ignored). CAP and province use the core validators.
- `PlaceOrderInput.saved_address_id: int | None` is resolved **inside the placement transaction** (after the advisory locks) through `accounts.selectors.address_snapshot(user_id, address_id)`. A missing or foreign id raises the same field error `saved_address` → 422 (plan-005 O6 said 400/404; see §13 D8). The snapshot fills the existing placement `Address` dataclass. `_clean()` (which runs **before** `transaction.atomic()`, `placement.py:139-142, 258`) skips the street/city/CAP checks when `saved_address_id` is set; the same checks then run on the snapshot inside the transaction (R10).
- `_place` and `checkout_quote` take the CAP for `cart_view` from the same selector, filtered by `request.user.pk` (they quote with the posted `cap` today, `checkout.py:330-336`), so the fingerprint matches placement (R10).
- Under the `usr:` advisory lock `place_order` re-reads `User(is_active, erased_at)` and refuses with `LimitReached` when the account is inactive or erased (a placement racing an erasure; R11).
- `_clean` rejects emails ending in `@erased.invalid` (the placeholder domain is reserved; R15).
- After a successful placement the view calls `save_checkout_address` if asked, and adds a message when it was not saved.
- Option reasons: the view maps `NEEDS_ACCOUNT` to a login link (`?next=checkout`) for anonymous visitors, and maps both `NEEDS_ACCOUNT` and `NEEDS_VERIFIED` to "Complete your profile (mobile and an address)…" + profile link for customers with missing items (R17). `apps/orders/rules.py` stays pure.
- New partial `checkout/_address_pick.html`. A "Have an account? Log in" banner shows for anonymous visitors when `sf.account_enabled`.

### 2.10 My orders and the order page
- `apps/orders/customer_selectors.py` (new):
  - `customer_orders(user_id, page)` returns rows (number, created_at, status, total, item count, up to 3 thumbnails), 10 per page, a fixed query count, plus one aggregated `paid` annotation for the BRD 07 §4 payment badge (Unpaid / Deposit paid / Paid; no full balance maths) (R20);
  - `owner_extras(order, user_id)` returns `None` unless `order.user_id == user_id`; otherwise address snapshot, contact, customer-visible payments (`kind, method, amount, created_at` — never `reference`, `note`, PayPal ids), credit total, `can_request_cancel`, `cancel_requested_at`;
  - `receipt_view(order)`.
- The detail page **is the existing tracking page** `storefront:order` (`can_view` already admits the owner, `apps/orders/selectors.py:276-286`). `tracking.py` adds `owner_extras` and the actions when they exist. `EVENT_LABELS` and `CUSTOMER_EVENTS` gain `cancel_requested` ("Cancellation requested").

### 2.11 Request cancellation (F12)
`apps/orders/services/cancel_request.py`:
```python
def request_cancellation(*, order_id: int, customer: User, reason: str = "") -> CancelRequest:
    """No status change. Idempotent. Raises OrderNotFound (not owner / missing),
    CancelNotAllowed (status not new/confirmed)."""
```
Steps:
1. `transaction.atomic()` → `lock_order` (step 1).
2. Owner check against the fresh row → status check.
3. If already requested → return `already=True`.
4. Set `cancel_requested_at=now`, `cancel_request_reason=clean_line(reason, 300)`.
5. `add_event(order, "cancel_requested", actor=customer, data={"has_reason": bool(reason)})` (the free text stays on the order, never in the append-only table).
6. `log(...)`, then `alert_portal_users(f"cancel_req:{order.pk}", title, "Order NR-… — cancellation requested")` (no PII; `_common.py:177`).
7. The customer acknowledgement mail `order_cancel_requested` is queued by `emails.on_event` (LIFECYCLE_TEMPLATES). `cancel_requested` is handled **before** the `_told(order)` gate (`apps/orders/emails.py:140-147, 177-179`), because it is customer-initiated; otherwise an unpaid A/B order in New would get no mail (R12).

Rate limit: 5/h/user.

### 2.12 Receipt (F14)
`storefront:order_receipt` → `templates/storefront/orders/receipt.html`:
- shop name and address from ShopSettings, order number and date, lines (name, variant, qty, unit price, line total), subtotal, coupon, shipping, total, payments, balance, and the text "Documento non fiscale";
- `receipt.css` with `@media print`;
- `static/storefront/js/print.js`: `[data-print]` → `window.print()`; no inline script, CSP unchanged.

### 2.13 Reorder (F13)
`apps/orders/cart/reorder.py`: `reorder_into_cart(*, order, user) -> ReorderResult(added, skipped, capped)`. For each line it calls the existing `cart.services.add_item` with the variant, qty and gift_wrap. It catches `QuoteRefused` / `ShortStockError` (adds what fits, reports skipped) and stops at "cart full" (`ValidationFailed`). Owner only; needs `STOREFRONT_CART_ENABLED`.

### 2.14 Linking guest orders (F15, S07)
`apps/orders/services/linking.py`:
```python
def link_guest_orders(user: User) -> int:
    """Attach online guest orders with the account's verified email. Idempotent."""
```
1. `email = accounts.selectors.verified_login_email(user)`. It is None unless the user is an active, non-erased customer with a verified `EmailAddress` equal to `User.email`.
2. In `transaction.atomic()`: re-check `verified_login_email(user)` inside the transaction (an erasure may have committed meanwhile; R11), then `Order.objects.select_for_update().filter(user__isnull=True, channel="online", email=email, created_at__gte=now - ORDER_LINK_MAX_AGE).order_by("id")[:ORDER_LINK_BATCH]` (200; `ORDER_LINK_MAX_AGE` = 24 months, so a recycled address cannot reveal very old orders; R23). Placement stores emails lower-cased, so the plain `ord_email` index works.
3. Set `user_id`. `add_event(order, "account_linked")` (not customer-visible). `placed_while_logged_in` stays False (V20 counts are unaffected).
4. Log `customer.orders_linked {"count": n}`.
5. **Verified at link time (R2).** Linking never revokes. It grants (via `handlers.grant_for_delivered_order(order)`, the refactored body of `grant_verified_on_delivery`) **only when all hold**:
   1. none of the user's orders (own or just linked) has status `delivery_refused`, a `Payment` of kind `reversal`, or `needs_review = true`;
   2. the user has no `customer.verified_revoked` ActivityLog row;
   3. the candidate order is delivered and `balance(order).paid > 0` (real money only — PayPal money exists only after a verified capture, D0006).

   Otherwise nothing changes; the reason is logged as a code and the owner can grant by hand (plan-008). Reason: today a reversal or refusal on a **guest** order never revokes anyone (`handlers.py:20-26`, `lifecycle.py:317-320` need `user_id`), so a blind grant would reopen option C after a refusal or chargeback.

The receiver for `user_logged_in` (new `apps/orders/account_signals.py`, connected in `OrdersConfig.ready`) runs it for customers on **every** login (§13 D7), wrapped in try/except + log so a linking failure can never 500 a login (R23). If the user gets new orders, a message is added: "We added N earlier orders to your account".

DB guard (migration 0006): `user_id` may go NULL → X but never X → Y.

### 2.15 Wishlist sync (F16)
- **Model** `catalogue.WishlistItem` (user, product, added_at). It lives in catalogue because accounts must not reference catalogue (layers).
- `apps/catalogue/services/wishlist.py`: `merge(user, ids)`, `add(user, product_id)`, `remove(user, product_id)`. Only `public_products()` ids are kept; soft cap 100 (newest kept); `bulk_create(ignore_conflicts=True)`.
- `apps/catalogue/wishlist_selectors.py`: `ids_for(user_id)`, newest first, max 100.
- **JSON views** in `apps/storefront/views/wishlist.py` (§7).
- **JS** (`wishlist.js`) reads `<body data-wish-sync data-wish-items data-wish-owner data-csrf>`:
  - `data-wish-owner` = HMAC(SECRET_KEY, "wish:"+pk)[:16] from `{% wish_owner %}`, empty for guests;
  - `data-csrf` is rendered for customers only;
  - URLs come from `{% url … as %}`.
- Rules:
  - local owner "" + page owner X → POST the guest list once (merge), then mirror the server list and set owner X;
  - local owner ≠ page owner → clear the local list (logout or a different account on a shared device);
  - logged in → one GET per tab session (`sessionStorage`), plus always on the wishlist page;
  - toggles call `items` immediately (optimistic; rolled back on error).
- `privacy.html:30-31` is reworded: "stored in your browser; when you are logged in, also in your account so it follows you".

### 2.16 Settings (F17)
Settings page sections:
- **Login methods:** Google (connected, email shown); Password: "Set a password" (→ `/accounts/password/set/`, guarded) or "Change password".
- **Language:** `set_language(user, code)` → `User.language`, then redirect to the same page under the new prefix.
- **Newsletter:** `set_newsletter(user, on)` → `CustomerProfile.newsletter_opt_in` + `newsletter_changed_at` + `ConsentRecord(kind="newsletter", granted=on, version=LEGAL_VERSION, source="settings")`.
- **Log out of all devices** (§2.5).
- **Privacy:** export and delete links.

### 2.17 GDPR export and erasure (F18, F19, S12)
- **Registry** `apps/accounts/privacy.py`:
```python
@dataclass(frozen=True)
class Subject:
    user_id: int
    emails: frozenset[str]  # lower-case verified account email


class PrivacySection(Protocol):
    key: str  # "orders", "payments", "catalogue", "content", "notify", "accounts"
    rank: int  # lock + erase order, low first; accounts = 90 (last)

    def lock(self, s: Subject) -> None: ...
    def blockers(self, s: Subject) -> list[str]: ...  # codes, read-only
    def export(self, s: Subject) -> dict[str, Any]: ...
    def erase(self, s: Subject) -> dict[str, int]: ...  # row counts, no PII
```
  Sections register themselves with `accounts.privacy.register_section(section)` from each app's `AppConfig.ready()` — the same hook-registry pattern as `apps/accounts/hooks.py` (D0008; R26). Accounts never imports upper apps, so import-linter stays green. Registration rejects a duplicate key or rank.
- **Orchestration** `apps/accounts/privacy_services.py`:
  - `erasure_blockers(user)` (read-only preview);
  - `export_personal_data(user) -> dict` (format `"nrgiftshop-personal-data/1"`, `generated_at`, a section per key);
  - `erase_customer(user) -> ErasureResult`: one `transaction.atomic()` → every `lock()` in rank order → all `blockers()` (any code → return refusal, nothing written) → every `erase()` → `hooks.fire_user_deactivated(user.pk)` → log `customer.erased {"counts": …}` → `on_commit` the confirmation mail (direct `EmailMessage`, the accounts `_send_mail` pattern, **not** the outbox) to the captured old address in the user's language.
- **Lock order** follows V25: the orders section takes the placement advisory keys `usr:<id>` and `mail:<email>` (step 0; expose a public helper from `placement.py`), then Order rows by id (step 1). The accounts section takes the User row (new step **6b**, `select_for_update(no_key=True)`, so FK KEY SHARE locks from order inserts do not block it; documented in V25; R22), then the profile (step 7, last).
- **Subject orders** = `user_id = uid` OR (`user_id IS NULL`, channel online, `email IN subject.emails`).
- **Blockers** (codes):

| Code | Rule | Section |
|---|---|---|
| `open_order` | status not in `tokens.FINAL_STATUSES` ∪ {partially_returned} (`apps/orders/tokens.py:18-20`) | orders |
| `under_review` | `needs_review` | orders |
| `return_window` | any `delivered_at` within `ERASURE_WAIT_DAYS` (30, BRD 09) | orders |
| `payment_in_flight` | `hooks.fire_has_payment_in_flight(order)` (`apps/orders/hooks.py:61`; CAPTURING / PENDING attempts, PENDING refunds) | orders |
| `money_held` | `balance(order).balance < 0`; or status in {cancelled, expired, rejected} and `paid > 0`; or status `returned` and `paid > 0` (no return credit before plan-012); or status `delivery_refused` whose `delivery_refused` OrderEvent has `data.deposit = "refund"` and `paid > 0` (the credit closes the balance while the shop still owes the deposit, `lifecycle.py:314-316`) (R3) | orders |
| `money_due` | status delivered and `balance > 0` | orders |
| `paypal_claim_window` | any `Payment` with `method = paypal`, `kind = payment`, created less than `ERASURE_PAYPAL_HOLD_DAYS` (180) days ago — disputes / chargebacks need the delivery data (GDPR Art. 17(3)(e)); Q7 (R4) | orders |
| `payment_unresolved` | any `PaymentAttempt.status = needs_owner` (capture outcome unknown; money may have been taken) (R3) | payments |
| `refund_in_flight` | `RefundAttempt.status IN ('pending', 'unknown')` — **never** judged by `finished_at` (`release_refund_attempt` sets it for `unknown`, `apps/payments/hooks.py:52-59`) (R3) | payments |
| `webhook_pending` | a `PayPalWebhookEvent` with status `received` or `error` whose `resource_id` is one of the subject's capture, refund or PayPal-order ids (R3) | payments |

In `erase()`, under the order lock, the orders section calls `hooks.fire_void_open_attempts(order, "erased")` so no CREATED attempt can be captured later (R3).

- **What is erased / kept:**

| Table | Erased | Kept |
|---|---|---|
| `orders_order` | `name`, `phone`, `addr_recipient`, `addr_street`, `addr_city`, `addr_phone`, `addr_notes` → ""; `email` → `erased-<order_id>@erased.invalid` (online only; store orders keep NULL); `access_token_hash`, `token_expires_at`, `pay_token_*` cleared; `cancel_request_reason` → ""; `placed_ip_key`, `placed_session_hash` → "" | number, status, dates, `addr_cap` + `addr_province` (Q2, statistics), money columns, `user_id`, language |
| `orders_orderline` | `gift_note` → "" | product names, qty, prices (frozen columns untouched) |
| `orders_cart` + items | deleted | — |
| `orders_payment`, `orders_ordercredit`, `orders_orderevent` (append-only) | nothing | kept whole for the legal period (`note`, `reference`, `reason` may hold staff text — stated in the privacy notice) |
| `payments_paymentattempt` | `session_hash` → "" | everything else (money trail) |
| `payments_paypalwebhookevent` | `raw_body` and `headers` blanked on **processed** (`ok` / `ignored`) events whose `resource_id` is one of the subject's ids (they hold the payer's name / email / address; R14) | unprocessed events cannot exist (blocker `webhook_pending`); the rest are blanked after 90 days anyway |
| `catalogue_wishlistitem` | deleted | — |
| `content_contactmessage` | rows with `email` iexact in subject emails deleted (no user FK exists) | — |
| `notify_notificationoutbox` | rows `to_user_id = uid` or `to_address` iexact in emails deleted; on staff-alert rows whose `context.number` is one of the subject's order numbers, `context.name` blanked (`apps/orders/emails.py:120-137`; R14) | — |
| `django_session` | the subject's sessions end through the epoch bump; allauth may keep a typed login email in other sessions (`account/internal/flows/login.py:109-114`), so A2 registers a daily tick `accounts_clearsessions` (none exists today; R14) | — |
| `notify_telegramlink` | deleted | — |
| `accounts_user` | `email` → `erased-<user_id>@erased.invalid`, `username` NULL, `full_name` "", `last_login` NULL, `is_active` False, unusable password, `session_epoch` += 1, `erased_at` = now | row, role, date_joined (FK target for orders, events, logs) |
| `accounts_customerprofile` | `phone` "", verified fields cleared, `newsletter_opt_in` False | row |
| `accounts_address` | deleted | — |
| `accounts_consentrecord` | nothing (append-only proof) + a new newsletter withdrawal row if it was on | all |
| allauth `EmailAddress`, `SocialAccount` (+tokens), mfa `Authenticator` | deleted | — |
| `audit_activitylog` | nothing (pseudonymous by rule S10) | all |

- A later Google login with the same Google account creates a **new**, empty account (the old SocialAccount is gone; the old orders carry placeholder emails and are not re-linked).
- DB support: migration `orders/0006` lets `email` change **only** to the placeholder pattern on a finished order (§6). New User CHECK: `erased_at IS NULL OR is_active = false`.
- The placeholder domain `@erased.invalid` is reserved: placement rejects it (§2.9), and `orders.emails._email_of` and `notify()` skip it, so later refund / lifecycle mails never go there (R15). plan-011 note: a one-per-email coupon must not become reusable through erase-and-re-register.

### 2.18 Verified messages (F20)
- Account home always shows the level card. When Verified it shows the BRD 07 sentence.
- `handlers.grant_verified_on_delivery` / `grant_for_delivered_order` queue the notify mail `customer_verified` when `grant_verified` returns True (in the same transaction, via `notify()`, dedupe key `customer-verified-<uid>`). An owner grant by hand sends **no** mail in this plan (accounts cannot import notify; plan-008 adds it from the portal side) (R21).
- Revocation sends no mail; the card then says pay-on-delivery is not available and to contact the shop.
- Also: `grant_verified(source="owner")` now logs `actor`; `revoke_verified(..., actor=None)` gets an optional `actor` (§13 D13).

### 2.19 Header, menu, feature switch
- `StorefrontShell.account_enabled` = `settings.CUSTOMER_ACCOUNTS_ENABLED` (base default False, dev True, test True). The Google button is rendered only when `GOOGLE_OAUTH_CONFIGURED`; when it is not configured, `config/urls.py` routes `accounts/google/` to `signup_closed` (without an `APP`, `get_app` raises `SocialApp.DoesNotExist` → 500 on `/accounts/google/login/` and inside `{% provider_login_url %}`, `socialaccount/adapter.py:328-339`). So dev without Google keys still has the shop login with email + password for the demo customer, e2e and ui-verifier (R13).
- The `SocialApp` / `SocialToken` admin is unregistered: a DB `SocialApp` next to the settings `APP` makes `get_app` raise `MultipleObjectsReturned` (R26).
- `header.html:28`: anonymous → `storefront:login` ("Log in"); customer → `storefront:account` ("My account"); staff/owner → `/portal/` ("Staff portal"). No extra query (uses `request.user`).
- `mobile_menu.html`: the same entries, plus "My orders" and a "Log out" POST form for customers.
- Storefront account URLs answer 404 when disabled (decorator).
- `apps/accounts/checks.py`:
  - Warning `accounts.W001` when enabled but the Google keys are missing;
  - Warning `accounts.W002` when `DEBUG` is False and `ACCOUNT_DEFAULT_HTTP_PROTOCOL != "https"`. allauth forces the scheme only when this is "https" (`.venv/Lib/site-packages/allauth/utils.py:202-206`); prod sets it.

### 2.20 Avatar and CSP
No Google photo is stored or shown (Q4). An initials circle is drawn in CSS. `SECURE_CSP` `img-src` stays `'self' data:`.

## 3. Rejected alternatives
| Alternative | Why not |
|---|---|
| `SOCIALACCOUNT_EMAIL_AUTHENTICATION=True` (auto-connect by email) | It would also connect a Google account to a **staff** user with the same email. Explicit connect in `pre_social_login`, customers only, is narrower. |
| allauth `usersessions` for "log out everywhere" | Stores IP + user agent per session (more PII, another table to erase); the epoch in the auth hash needs one column. |
| `ACCOUNT_REAUTHENTICATION_REQUIRED=True` | allauth cannot reauthenticate Google-only users (`get_reauthentication_flows` offers password/mfa only), so they would be locked out; it would also change staff flows. |
| A second customer-only allauth login view at `/accounts/` | allauth is mounted once (plan-001 F5; the Google callback URI depends on it); a storefront view subclassing `LoginView` gives the shop URL and layout. |
| A separate "My order detail" page | It would duplicate the tracking page (timeline, ledger, pay slot); owner extras on the same page keep one source of truth. |
| `WishlistItem` in accounts (data-model.md) | accounts is below catalogue; a product FK would break the layers. |
| Server-side PDF (WeasyPrint/ReportLab) | Heavy native dependency, slow on 3 sync workers; the browser's Save as PDF gives the same result (Q1). |
| Hard-delete the customer | Orders, payments and events are legal records with PROTECT FKs and append-only triggers; P5 says anonymise. |
| Linking only on the **first** login (D0005 wording) | Misses guest orders placed later while logged out; every login is idempotent and cheap (indexed). |
| Saving checkout phone into the profile automatically | It silently changes profile data; the customer completes the profile explicitly. |

## 4. Owner questions (with the default the build uses)
| # | Question | Default |
|---|---|---|
| Q1 | The BRD asks for a PDF receipt and a JSON/PDF data export. OK to ship a printable HTML receipt (Print / Save as PDF) and a JSON-only export? | Yes |
| Q2 | Account deletion: wipe names, phones, emails, street/city and gift notes on orders, but keep items, money, dates, CAP and province (anonymous sales statistics). Allowed only when all orders are finished, nothing is due, held or in flight, and 30 days after the last delivery. | Yes |
| Q3 | Newsletter: store the opt-in now (no sending until a newsletter plan)? Date of birth: **not** collected until the birthday coupon exists (follow-up after plan-011)? | Yes / Yes |
| Q4 | Do not use the Google profile photo (initials instead)? | Yes |
| Q5 | Mobile: accept Italian mobiles and foreign numbers in `+` format, or Italian only? | Italian + foreign |
| Q6 | When an earlier guest order (delivered, paid) is attached at login, make the customer Verified at once — but only when none of their orders was refused, charged back or is under review, and Verified was never taken away (§2.14 step 5)? Orders older than 24 months are not attached. | Yes |
| Q7 | Keep orders paid by PayPal un-erasable for 180 days after the last PayPal payment (disputes / chargebacks need the delivery data)? And: does your accountant need the customer name kept on sales records (bookkeeping retention)? | Yes / ask the accountant (until then the name is wiped as in Q2) |

## 5. Work packages
No two packages own the same file (one stated exception: P1 appends the `register_section` line to `apps.py` files after A2 and O1 have finished). English msgids only; I1 owns every `.po`/`.mo`, `pyproject.toml` and the docs. Each package runs its tests with its own `TEST_DB_NAME` and **ends with the full `pytest -q` green** (R16).

| WP | Owns (create C / modify M) | Depends on |
|---|---|---|
| **A1 Accounts data + services** | C `apps/core/validators.py`, C `apps/core/tests/test_validators.py`; M `apps/accounts/models.py` (User.session_epoch, erased_at, `_get_session_auth_hash`, CHECK; CustomerProfile newsletter fields; `Address`; `ConsentRecord`); C `apps/accounts/migrations/0005_customer_accounts.py`; M `apps/accounts/selectors.py` (`customer_level` + address, `profile_status`, `addresses_of`, `address_of`, `address_snapshot`, `verified_login_email`, `customer_overview`); C `apps/accounts/customer_services.py`; M `apps/accounts/services.py` (actor fixes only); C `apps/accounts/management/commands/create_demo_customer.py` (DEBUG/test only: customer + password + profile + address, for e2e); M `apps/orders/tests/svc.py` (`make_customer` adds an Address — moved here from O1 so the 65 callers stay Registered the moment `customer_level` changes; R16); tests C `apps/accounts/tests/test_address_model.py`, `test_customer_services.py`, `test_session_epoch.py`, `test_consent_record.py`, M `test_customer_level.py` | — |
| **W1 Wishlist backend** | M `apps/catalogue/models.py` (`WishlistItem`); C `apps/catalogue/migrations/00NN_wishlistitem.py` (makemigrations); C `apps/catalogue/services/wishlist.py`; C `apps/catalogue/wishlist_selectors.py`; C `apps/catalogue/tests/test_wishlist_services.py` | — |
| **A2 Auth plumbing** | M `config/settings/base.py` (apps, socialaccount settings, middleware order, context processor, `CUSTOMER_*` / `ERASURE_WAIT_DAYS` / `ERASURE_PAYPAL_HOLD_DAYS` / `ORDER_LINK_BATCH` / `ORDER_LINK_MAX_AGE` constants, `ACCOUNT_USER_DISPLAY` → full name or email (R19)), M `config/settings/prod.py` (`ACCOUNT_DEFAULT_HTTP_PROTOCOL="https"`), M `dev.py` (`CUSTOMER_ACCOUNTS_ENABLED=True`), M `test.py` (enabled + fake Google keys); M `config/urls.py` (404 routes for `accounts/3rdparty/` exact, `accounts/3rdparty/signup/`, `accounts/social/signup/`, `accounts/social/connections/`, `accounts/google/login/token/` (One Tap, csrf_exempt; R6), and `accounts/google/` → `signup_closed` when Google is not configured (R13), placed before the allauth include); M `apps/accounts/admin.py` (unregister `SocialApp` / `SocialToken`; R26); C `apps/accounts/tests/urls_stub.py` (the `storefront` namespace names `login`, `account`, `account_profile`, `account_settings`, `account_confirm` under `i18n_patterns`, used with `@pytest.mark.urls` until S1 exists; R5); the daily tick `accounts_clearsessions` registered in `apps/accounts/apps.py` (R14); C `apps/accounts/social.py`; M `apps/accounts/adapters.py`; M `apps/accounts/forms.py`; C `apps/accounts/reauth.py`; M `apps/accounts/middleware.py` (anonymous `nr_lang`, `SessionPolicyMiddleware`, `CustomerAuthGuardMiddleware`); C `apps/accounts/signals.py`; M `apps/accounts/apps.py` (ready: signals, checks); C `apps/accounts/context_processors.py`; C `apps/accounts/checks.py`; C `templates/account/email/google_only_subject.txt`, `google_only_message.txt`; tests C `apps/accounts/tests/test_google_adapter.py`, `test_login_redirects.py`, `test_session_policy.py`, `test_reauth.py`, `test_password_reset_google_only.py`, `test_auth_routes_blocked.py`, `test_accounts_checks.py`, `test_auth_layout.py` | A1 |
| **O1 Orders seams** | M `apps/orders/services/placement.py` (`saved_address_id`, public advisory-lock helper); C `apps/orders/services/linking.py`; C `apps/orders/services/cancel_request.py`; M `apps/orders/services/handlers.py`; C `apps/orders/customer_selectors.py`; C `apps/orders/cart/reorder.py`; M `apps/orders/selectors.py` (`CUSTOMER_EVENTS` + `cancel_requested`); M `apps/orders/emails.py`; C `apps/orders/account_signals.py`; M `apps/orders/apps.py`; C `apps/orders/migrations/0006_customer_accounts.py`; C `templates/notify/order_cancel_requested/{email.html,email.txt,email_subject.txt,telegram.txt}`, `templates/notify/customer_verified/{…}`; tests C `apps/orders/tests/test_linking.py`, `test_cancel_request.py`, `test_customer_selectors.py`, `test_reorder.py`, `test_placement_saved_address.py`, `test_db_guards_accounts.py` | A1 |
| **S3 Wishlist UI** | M `apps/storefront/views/wishlist.py` (`wishlist_sync`, `wishlist_items` JSON views); M `apps/storefront/forms_wishlist.py`; C `apps/storefront/templatetags/wishlist_tags.py`; M `templates/storefront/base.html` (body data attributes); M `templates/storefront/wishlist.html`; M `static/storefront/js/wishlist.js`; M `templates/storefront/privacy.html`; C `apps/storefront/tests/test_wishlist_sync.py` (RequestFactory; routes come in S1) | W1 |
| **P1 Privacy** | C `apps/accounts/privacy.py`, C `apps/accounts/privacy_services.py`, C `apps/accounts/privacy_section.py`; C `apps/orders/privacy.py`, `apps/payments/privacy.py`, `apps/catalogue/privacy.py`, `apps/content/privacy.py`, `apps/notify/privacy.py`; M (one `register_section` line each in `ready()`) `apps/{accounts,orders,payments,catalogue,content,notify}/apps.py`; M `apps/notify/services.py` (`notify()` skips `@erased.invalid`; R15); C `templates/account/email/account_erased_subject.txt`, `account_erased_message.txt`; tests C `apps/accounts/tests/test_privacy_export.py`, `test_privacy_erase.py`, `apps/orders/tests/test_privacy_orders.py` | A1, A2, W1, O1 |
| **S2 Checkout** | M `apps/storefront/views/checkout.py` (keep `harden`, `client_ip`, `too_many` signatures), M `apps/storefront/forms_checkout.py`, M `templates/storefront/checkout/checkout.html`, M `_options.html`, C `_address_pick.html`, M `static/storefront/js/checkout.js`, M `static/storefront/css/checkout.css`; C `apps/storefront/tests/test_checkout_account.py` | A1, O1, **S1** (links to `storefront:login` / `account_profile`; R5) |
| **S1 Storefront account** | M `apps/storefront/urls.py` (all routes in §7 incl. wishlist JSON); C `apps/storefront/views/account_auth.py` (login, confirm), `account.py` (home, profile, addresses), `account_orders.py` (list, reorder, cancel request, receipt), `account_settings.py`, `account_privacy.py`; M `views/tracking.py`, M `views/contact.py` (prefill + `?order=`); C `apps/storefront/forms_account.py`; C `apps/storefront/decorators.py` (`accounts_enabled`, `customer_required`, `fresh_auth_required`); M `apps/storefront/context_processors.py`; M `templates/storefront/partials/header.html`, `mobile_menu.html`; M `templates/allauth/layouts/base.html`; M `templates/account/login.html` (shop link); C `templates/account/signup_closed.html`, `templates/socialaccount/{login,login_cancelled,authentication_error}.html`; C `templates/storefront/account/{auth_base,login,home,profile,addresses,address_form,orders,settings,confirm,privacy_export,privacy_delete,_nav,_level_card}.html`; M `templates/storefront/orders/tracking.html`, C `templates/storefront/orders/{_owner_extras,receipt}.html`; M `templates/storefront/contact.html` (if needed); C `static/storefront/css/account.css`, `receipt.css`, C `static/storefront/js/print.js`; tests C `apps/storefront/tests/test_account_login.py`, `test_account_pages.py`, `test_account_orders.py`, `test_account_settings.py`, `test_account_privacy.py`, `test_receipt.py`, M `test_shell.py` (line 93 changes together with `context_processors.py:76-77`, which S1 owns) | A1, A2, O1, S3, P1 |
| **I1 Integration** | M `locale/it/LC_MESSAGES/django.po/.mo`, `locale/en/…`; M `pyproject.toml` (mypy files: `apps/core/validators.py`, `apps/accounts/customer_services.py`, `privacy.py`, `privacy_services.py`, `social.py`, `reauth.py`, `apps/orders/customer_selectors.py`, `apps/catalogue/wishlist_selectors.py`; `apps/orders/cart` is already listed); M `apps/storefront/tests/test_i18n_urls.py`; M `tests/e2e/conftest.py` (customer page factory: `E2E_CUSTOMER_EMAIL` / `E2E_CUSTOMER_PASSWORD`, logs in through the shop password form like `make_page` at `tests/e2e/conftest.py:65-86`), M `tests/e2e/test_mobile_layout.py` (login page in `PUBLIC_PAGES`), C `tests/e2e/test_account_ui.py`; docs: M `docs/architecture/data-model.md`, M `docs/ROADMAP.md`, M `docs/plan-011/plan.md` (change-log note: migration 0007 + email/user rules), M `docs/decisions/0005-…md` (note: every login, refusal rules), C `docs/ops/google-oauth.md`, C `.x/.test/plan-007-manual.md` | all |

Order: A1 ∥ W1 → A2 ∥ O1 ∥ S3 → P1 → S1 → S2 → I1 (R5). I1 re-runs the A2 tests against `config.urls` (without the stub).

## 6. Data and migrations
All changes are **additive**. Nothing is destructive and no backfill is needed. Run every migration forward and back on a **copy** of the dev DB.

**accounts `0005_customer_accounts`**
| Model | Fields / constraints |
|---|---|
| `User` + | `session_epoch` PositiveInteger default 0; `erased_at` DateTime null; CHECK `acc_user_erased_inactive`: `erased_at IS NULL OR is_active = false` |
| `CustomerProfile` + | `newsletter_opt_in` bool default False; `newsletter_changed_at` DateTime null |
| `Address` (new) | `user` FK User CASCADE `related_name="addresses"`; `label` 40 blank; `recipient_name` 150; `street` 150; `cap` 5; `city` 80; `province` 2; `phone` 30 blank; `notes` 300 blank; `is_default` bool; `created_at`, `updated_at`. Constraints: partial unique `acc_addr_one_default` (user) WHERE is_default; CHECK `acc_addr_cap` `cap ~ '^[0-9]{5}$'`; CHECK `acc_addr_province` `province ~ '^[A-Z]{2}$'`; CHECK `acc_addr_required` recipient/street/city ≠ "". Ordering `-is_default, -updated_at`. |
| `ConsentRecord` (new) | `user` FK User PROTECT `related_name="consents"`; `kind` (privacy_ack / newsletter); `granted` bool; `version` 20 (LEGAL_VERSION string — the legal-page FK waits for plan-009); `source` 30; `created_at`; index (user, kind, -created_at). RunSQL append-only trigger (BEFORE UPDATE OR DELETE → raise), reverse drops it. |

**catalogue `00NN_wishlistitem`**: `WishlistItem(user FK User CASCADE related_name="wishlist_items", product FK Product CASCADE, added_at)`, UniqueConstraint (user, product) `cat_wish_unique`, Index (user, -added_at).

**orders `0006_customer_accounts`**
- `Index(fields=["user", "-created_at"], condition=Q(user__isnull=False), name="ord_user_created")` (My orders).
- `RunSQL`: CREATE OR REPLACE `orders_order_frozen()` = the 0003 body (`apps/orders/migrations/0003_more_guards.py:36-59`) with `email` taken out of the first IF and two new rules. Use a Python raw string so `\.` reaches SQL:
```sql
    IF NEW.email IS DISTINCT FROM OLD.email
       AND NOT (OLD.status IN ('delivered','cancelled','expired','rejected',
                               'delivery_refused','returned','partially_returned')
                AND NEW.status = OLD.status
                AND OLD.email IS NOT NULL
                AND NEW.email IS NOT NULL
                AND NEW.email ~ '^erased-[0-9]+@erased\.invalid$') THEN
        RAISE EXCEPTION 'orders_order: the contact email is frozen (GDPR erasure placeholder only)'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.user_id IS NOT NULL AND NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'orders_order: a linked order never moves to another account'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
```
  `reverse_sql` restores the exact 0003 body. **plan-011 must become `0007_coupon_guards` and start from this body** (§13 D5).
- The CHECK `ord_online_needs_contact` (`apps/orders/models.py:180-188`) needs a non-blank email, and the placeholder satisfies it. No CHECK covers name or address.

## 7. URLs and API contract
Storefront routes are under `i18n_patterns` (`/it/…`, `/en/…`). EN = msgid, IT = msgstr (I1). Every account page uses `harden()` (S09).

| Name | EN path | IT path | Methods | Access | Answers |
|---|---|---|---|---|---|
| `login` | `login/` | `accedi/` | GET, POST | anonymous (authenticated → 302 redirect URL) | 200; 200 + form errors; 404 when disabled; 429 (allauth) |
| `account` | `account/` | `account/` | GET | customer | 200; anon → 302 login?next; staff → 302 `/portal/` |
| `account_profile` | `account/profile/` | `account/profilo/` | GET, POST | customer | 200 / 303 / 422 |
| `account_addresses` | `account/addresses/` | `account/indirizzi/` | GET | customer | 200 |
| `account_address_new` | `account/addresses/new/` | `account/indirizzi/nuovo/` | GET, POST | customer | 200 / 303 / 422 / 409 limit (page + message) |
| `account_address_edit` | `account/addresses/<int:pk>/` | `account/indirizzi/<int:pk>/` | GET, POST | customer, own pk | 200 / 303 / 422 / 404 |
| `account_address_delete` | `account/addresses/<int:pk>/delete/` | `account/indirizzi/<int:pk>/elimina/` | POST | own pk | 303 / 404 / 409 last address |
| `account_address_default` | `account/addresses/<int:pk>/default/` | `account/indirizzi/<int:pk>/predefinito/` | POST | own pk | 303 / 404 |
| `account_orders` | `account/orders/` | `account/ordini/` | GET `?page=` | customer | 200 (404 for page out of range) |
| `account_settings` | `account/settings/` | `account/impostazioni/` | GET | customer | 200 |
| `account_language` | `account/settings/language/` | `account/impostazioni/lingua/` | POST | customer | 303 to new prefix / 422 |
| `account_newsletter` | `account/settings/newsletter/` | `account/impostazioni/newsletter/` | POST | customer | 303 |
| `account_signout_all` | `account/settings/sign-out-everywhere/` | `account/impostazioni/esci-ovunque/` | POST | customer | 303 to login |
| `account_confirm` | `account/confirm/` | `account/conferma/` | GET `?next=` (safe only) | customer | 200 |
| `account_export` | `account/privacy/export/` | `account/privacy/esporta/` | GET, POST | customer + fresh | GET 200 / POST 200 `application/json` attachment / 302 confirm / 429 |
| `account_delete` | `account/privacy/delete/` | `account/privacy/elimina/` | GET, POST | customer + fresh | 200 / 303 home / 409 blockers page / 422 / 302 confirm / 429 |
| `order_reorder` | `order/<str:number>/reorder/` | `ordine/<str:number>/riordina/` | POST | owner | 303 cart / 404 |
| `order_cancel_request` | `order/<str:number>/cancel-request/` | `ordine/<str:number>/richiesta-annullamento/` | POST `reason` | owner | 303 order page / 404 / 409 status / 429 |
| `order_receipt` | `order/<str:number>/receipt/` | `ordine/<str:number>/ricevuta/` | GET | `can_view` | 200 / 404 |
| `wishlist_sync` | `wishlist/sync/` | `preferiti/sincronizza/` | GET, POST | customer, JSON | below |
| `wishlist_items` | `wishlist/items/` | `preferiti/articoli/` | POST | customer, JSON | below |

allauth (no prefix, storefront layout for customers): `/accounts/google/login/` (POST), `/accounts/google/login/callback/`, `/accounts/3rdparty/login/cancelled/`, `/accounts/3rdparty/login/error/`, `/accounts/password/set/`, `/accounts/password/change/`, `/accounts/password/reset/…`, `/accounts/reauthenticate/`, `/accounts/logout/` (POST).

**Wishlist JSON** (both views: `Content-Type: application/json`, `Cache-Control: no-store`; POST needs the `X-CSRFToken` header; rate limits `wish:sync` 20/min/user, `wish:item` 60/min/user, checked before any transaction):
```
GET  /<lang>/wishlist/sync/                       -> 200 {"ids": [12, 7], "count": 2, "max": 100}
POST /<lang>/wishlist/sync/   {"ids": [3, 12]}    -> 200 {"ids": [3, 12, 7], "count": 3, "max": 100}   (merge; ≤100 positive ints)
POST /<lang>/wishlist/items/  {"product_id": 12, "on": true|false} -> 200 {"ids": [...], "count": n, "max": 100}
Errors: 400 {"code":"bad_request"} (bad JSON / types / >100 ids / wrong content type)
        401 {"code":"login_required"}   403 {"code":"not_customer"}   403 CSRF (Django page)
        404 {"code":"not_found"} (on=true, product not public)   409 {"code":"limit","max":100}
        405 (other methods)   429 {"code":"rate_limited"} + Retry-After
```
`ids` are product ids, newest first.

## 8. UI (mobile first, 360 px first; taps ≥ 44 px; no horizontal scroll)
| Page | States | 360 px layout |
|---|---|---|
| Shop login | default; error message from the adapter (refused / cancelled / Google error); signup paused note; "Log in with email" open with field errors; 429 text | One centred card (max 420 px). Logo + title, full-width Google button (48 px), privacy line + link, `<details>` summary row (48 px) → email, password, "Keep me signed in" (checked), primary button, "Forgot password?" link. |
| Account home | welcome (`?welcome=1`); incomplete prompt (lists missing items + button); Registered card; Verified card (BRD sentence); recent orders (≤3) or "No orders yet" + Shop CTA; linked-orders message | Greeting + initials circle; level card; prompt card; recent orders as stacked cards; nav list (Profile, Addresses, Orders, Wishlist, Settings) as 52 px rows with chevrons; full-width "Log out" (POST). |
| Profile | first visit (welcome) with the first-address fieldset; editing; 422 errors inline, values kept; saved message | Single column; email shown read-only with lock text; phone with hint "+39 …"; address fieldset with CAP + province side by side (2 columns), others full width; sticky-free primary button. |
| Addresses | list; empty (cannot happen after completion, but handled: "Add your first address"); limit reached (add button replaced by note); 409 last-address message | Cards: label + "Default" badge, recipient, street, CAP city (prov), phone; an action row with Edit, Make default (POST), Delete (POST) as 44 px buttons; full-width "Add address". |
| Address form | new / edit; 422 | As the profile address fieldset; label field first; "Make default" checkbox. |
| My orders | list; empty ("No orders yet" + Shop CTA); page out of range → 404 | Stacked cards: number, date, status pill, total, up to 3 thumbnails (lazy, sized); prev/next buttons 44 px. |
| Order page (owner extras) | owner: actions + address + payments; cancellation requested pill; cancel form errors (422: reason too long); not owner: unchanged tracking page | Existing tracking layout, plus an action stack (Pay balance primary when present, Reorder, Request cancellation as `<details>` with textarea + submit, Receipt, Contact us) full width; address block; payments as rows (date · method · amount). |
| Receipt | normal; print view | Single column; lines as rows (name/variant on line 1, qty × price = total on line 2); totals block; "Print / Save as PDF" button (hidden in print); header with shop data; "Documento non fiscale". |
| Settings | default; saved messages; password set/change links; sign-out confirm (`<details>`) | Section cards stacked: Login methods, Language (2 radio rows + Save), Newsletter (checkbox row + Save), Devices (danger-line button), Privacy (two link rows). |
| Confirm it's you | Google option; + password option when the user has one; error back from Google (message) | Card with an explanation line, full-width "Confirm with Google", secondary "Use my password", "Cancel" link. |
| Export | default; 429 text | Card: what is included, primary "Download my data" (POST). |
| Delete | blockers (list of plain reasons + what to do); ready form; 422 (checkbox missing) | Card: what is deleted / kept (two short lists), checkbox "I understand", full-width danger button. |
| Checkout (additions) | anonymous login banner; email locked; saved-address cards (default checked) + "Use a new address"; "Save this address" (hidden at limit); option reasons with links | Banner one line + link; email field read-only; radio cards full width (≥ 56 px); manual address fields hidden by JS when a saved card is selected (still rendered for no-JS). |
| allauth pages (password set/change/reset, reauthenticate, logout confirm, cancelled, error, signup closed) | allauth states | Storefront header/footer, one centred card, inputs full width, buttons full width. |
| Header / mobile menu | guest / customer / staff / disabled | Icon unchanged in place; the menu adds rows "Log in" or "My account", "My orders", "Log out". |

HTMX: only the existing checkout quote (now also triggered on a saved-address change). All other forms are plain POST + 303.

## 9. Security and privacy
| Threat | Mitigation |
|---|---|
| Staff account takeover through a Google account with the staff email | §2.1 rules 2–3 in `pre_social_login`, before `_authenticate`; no auto-connect setting; tests T16, T18. |
| A Google login while logged in switches account (CSRF login / shared device) | Rule 5 (S04); start by POST + CSRF; OAuth state + PKCE. |
| IDOR on addresses, orders, receipt, reorder, cancel, saved address at checkout | Every lookup filters by `user_id`; missing = foreign answer (404 / the same 422); placement re-resolves inside the transaction. |
| Linking abuse (orders under someone else's email) | Verified Google email only; online orders only; X → Y blocked in the DB; never revokes Verified; the owner can fix it by hand. |
| Account enumeration (login, reset, signup) | Generic messages; reset screen identical; the Google hint goes by mail only; 60 s cooldown. |
| CSRF on JSON | `X-CSRFToken` header, token only rendered for customers; POST only for writes. |
| Rate abuse | allauth login/reset limits; wishlist 20/60 per min; cancel 5/h; export 3/day; delete 5/h; profile/address writes 30/h. All use `apps/core/ratelimit.check_all` before any transaction. |
| Sensitive actions on an unattended session | Fresh authentication (300 s) for set password, export, delete; old password for change. |
| Session fixation / stale sessions | Django `login()` cycles the key; epoch logout; password change rotates the hash. |
| PII in logs / append-only tables | Codes and counts only (S10); the cancel reason stays on the order, not in `OrderEvent`. |
| Caching personal pages | `harden()` no-store on account pages; `Cache-Control: private` for customers elsewhere; `Vary: Cookie` from the session. |
| Tokens at rest | `STORE_TOKENS=False`; `extra_data` trimmed; no photo URL. |
| Data minimisation | No date of birth (Q3), no photo (Q4), JSON export lists exactly what we hold. |

## 10. Risks
| # | Risk | Handling |
|---|---|---|
| R1 | Google config / proxy scheme mismatch → `redirect_uri_mismatch` | `ACCOUNT_DEFAULT_HTTP_PROTOCOL="https"` in prod, check W002, `docs/ops/google-oauth.md`, manual M1 on staging. |
| R2 | allauth internals change on upgrade | Only public adapter hooks, signals, views and template tags; version pinned; tests cover each hook. `_get_session_auth_hash` is a private Django method, locked by T07. |
| R3 | Existing dev customers with a phone but no address drop from Registered | Prod has no customers; dev data: add an address. The `make_customer` test helper is updated (T38). |
| R4 | Erasure transaction size / lock time | Subjects have few orders; locks are ordered (V25); one transaction; runs on a user click (not bulk). |
| R5 | Trigger migration wrong in one direction | T34 runs 0006 → 0005 → 0006 and checks the 0003 behaviour; plan-011 note. |
| R6 | Wrong "money held" rule for some final status | Blockers are conservative; erasure never touches money rows. **Adversarial reviewer to confirm `money_held` / `money_due` against plan-006 ledger semantics.** |
| R7 | A Google reauth does logout + login: the audit shows an extra login/logout, linking and cart merge run again; the session is flushed, so the session `cart_id`, `order_grants` and `nr_lang` are lost and the CSRF token rotates (open tabs get one 403) | Linking and merge are idempotent; the account cart is kept; the fresh-auth stamp survives (written after the logout; `login()` only cycles the key); a different Google account is refused by rule 5. Documented (R25). |
| R8 | Shared device keeps the wishlist | The owner marker clears the local list on logout or account change. |
| R9 | Gunicorn sync workers blocked by the Google token call | allauth uses `requests` with its timeout; low volume; noted for plan-016 ops. |
| R10 | allauth element CSS looks off in the shop layout | `account.css` styles the 6 allauth element classes; ui-verifier checks every allauth page. |
| R11 | Lighthouse drop from the extra wishlist request | One GET per tab session, after `load`; no request for guests. |
| R12 | Order placed concurrently with erasure | The same advisory keys as placement (`usr:`, `mail:`) serialize them. |

## 11. Verification
### Tests (pytest; each WP its own `TEST_DB_NAME`)
**A1** — T01 `normalize_cap/province/mobile` accept/reject table (3xx → `+39…`, `0039…`, `+44…` ok; `055…` landline and letters rejected). T02 Address constraints (second default → IntegrityError; bad CAP/province rejected by the DB). T03 `add_address`: first is default; the 11th raises `AddressLimit`; another user's id → NotFound for update/delete/default. T04 delete default promotes newest; the last address cannot be deleted. T05 `customer_level`: anon/staff/no profile = guest; missing name/phone/address = guest; complete = registered; verified; ≤ 2 queries. T06 `complete_profile` one transaction, phone normalised, log data has field names only. T07 epoch 0 hash == Django default; bump invalidates an existing client session; the fallback-secret path works. T08 `sign_out_everywhere` logs out two clients; ActivityLog row. T09 `set_newsletter` writes profile + ConsentRecord; ConsentRecord UPDATE/DELETE raise. T10 `grant_verified(owner)` logs the actor; `revoke_verified(actor=…)` logs it. T11 User CHECK `erased_at` ⇒ inactive. T12 `create_demo_customer` refuses when `DEBUG=False`.

**W1** — T13 merge keeps public ids only, idempotent, caps at 100 newest. T14 add/remove (remove of an absent id ok; add of a non-public id → error).

**A2** — T15b (R1) end to end: `allauth.socialaccount.helpers.complete_social_login(request, provider.sociallogin_from_response(request, fake_id_token_payload))` for a new signup and for an existing login — no 500, `username` NULL in the DB, two new Google users can coexist. T15c (R6, R7) `process=connect` / `process=redirect` refused; accounts disabled → refused; a logged-in password customer confirming with their own (not yet connected) Google account → allowed and connected with a verified EmailAddress; `extra_data` trimmed even on a refusal; connect of a customer with a password but no verified EmailAddress wipes the password. T15 new Google user (adapter methods with a fake `SocialLogin`): role customer, `username` None, unusable password, language from `nr_lang`, profile + `privacy_ack` consent, verified primary EmailAddress, `extra_data` == `{"email","email_verified"}`. T16 Google email of an owner/staff → refused, no SocialAccount, staff session untouched, log reason `staff_email` with no email in data. T17 unverified email refused. T18 existing password customer without SocialAccount → connected + logged in; with a different Google sub already linked → `other_google`. T19 logged-in customer + other Google account → refused, session kept; same account → logged in again, fresh `nr_auth`. T20 inactive/erased customer refused. T21 `CUSTOMER_SIGNUP_OPEN=False` → new user sees signup closed, existing users log in. T22 the seven blocked routes → 404 (assert via `reverse` names where they exist). T23 redirects: customer → `/<lang>/account/`, staff → `/portal/`, safe `next` kept, external `next` ignored. T24 session: customer remember → 7 d, browser-close kept, staff 12 h, Google login 7 d. T25 customer `/accounts/password/set/` stale → 302 confirm, fresh → 200; `/accounts/2fa/` → 404 for customers; staff unchanged. T26 reset: password customer → reset mail; Google-only → hint mail, no key; unknown → none; identical response; second request < 60 s → no second mail. T27 anonymous `/accounts/password/reset/` with `nr_lang=en` renders EN; customer uses `User.language`. T28 checks W001/W002. T29 `auth_layout` matrix (anon login → portal; anon reset → storefront; customer → storefront; staff → portal).

**O1** — T30 placement with `saved_address_id`: addr_* = snapshot; foreign and missing ids → the same field error; pickup ignores it; anonymous with an id → error. T32 linking: same email (stored lower) linked; other emails, store orders and linked orders untouched; needs a verified EmailAddress; second login links 0; `account_linked` not in `CUSTOMER_EVENTS`; log data = count only; `placed_while_logged_in` unchanged. T33 a linked delivered paid order → Verified + `customer_verified` mail; a linked `delivery_refused` → no revoke. T33b (R2a) an account order was refused and Verified revoked → an older delivered paid guest order linked at the next login does **not** grant. T33c (R2b) a charged-back guest order + another delivered paid guest order → no grant. T33d (R2c) a delivered guest order with `needs_review` → no grant. T33e (R23) orders older than 24 months are not linked; an exception inside linking is logged and the login still succeeds. T33f (R11) erasure committed between the login and the linking transaction → nothing linked. T34 DB: user X → Y raises; NULL → X ok; email change raises except the placeholder on a final status; placeholder on New raises; `migrate orders 0005` then `0006` round trip restores and reapplies (the 0003 body behaves as before). T34b (R9) setting `email` to NULL or "" on a final order raises; a store order (NULL email) cannot get the placeholder; the unchanged `apps/orders/tests/test_db_guards.py` passes after 0006 (number, channel, money columns, `delivery_method`, payment_option A/B→C). T34c (R10, R11, R15) placement with a saved address skips the pre-transaction address checks and checks the snapshot inside; the quote uses the saved address CAP; placement for an erased/inactive user → `LimitReached`; an `@erased.invalid` email is rejected at checkout; `notify()` / `_email_of` skip that domain. T35 `request_cancellation`: sets fields, one event with `{"has_reason": …}` only, a staff alert without PII, the ack mail in the customer language (also for an unpaid A order in New, R12); a repeat is idempotent; another user → NotFound; Shipped → CancelNotAllowed; status unchanged. T36 `customer_orders` own only, newest first, 10 per page, query count fixed for 10 orders (`django_assert_num_queries`). T37 reorder: current prices; short/unavailable skipped with notices; gift notes not copied; cart full stops. T38 the full existing suite stays green with the new `make_customer`. T39 `customer_verified` is queued only when the grant changes the flag.

**P1** — T40 export has every section and none of these sentinels: password hash, token hashes, ip keys/hashes, session hashes, PayPal ids, `Payment.note/reference`, event reasons, cost fields. T41 export needs fresh auth; the 4th in a day → 429. T42 each blocker code blocks and nothing changes (open order, under review, delivered < 30 d, in-flight payment via hook, pending RefundAttempt, cancelled with paid > 0, balance < 0, delivered with balance > 0; and R3/R4: a `needs_owner` attempt, an `unknown` RefundAttempt with `finished_at` set, `returned` with paid > 0, `delivery_refused` with `deposit = "refund"` and paid > 0, a `received`/`error` webhook event for the subject's capture, a PayPal payment 179 days old → `paypal_claim_window`). T42b erase voids a CREATED attempt on a final order; processed webhook bodies for the subject's ids are blanked; staff-alert outbox `context.name` is blanked (R3, R14). T43 happy path, field by field per §2.17 table; the sums of `Order.total`, `Payment.amount` and `OrderCredit.amount`, and the line count, are unchanged. T44 all sessions end; a new Google login with the same sub creates a new empty account. T45 a failure injected in the notify section → full rollback. T46 unlinked guest orders with the same email are anonymised; others untouched. T47 every app registers its privacy section in `ready()`, keys and ranks are unique (a duplicate raises), accounts is last; the erased mail is sent after commit to the old address.

**S3** — T48 `GET sync`: anon 401 JSON, staff 403, customer 200, `no-store`. T49 `POST sync` CSRF enforced (`Client(enforce_csrf_checks=True)`), 400 cases, 429. T50 items on/off; 404 non-public; 409 at the limit. T51 `base.html`: guest has no `data-csrf` and an empty owner; the customer marker is stable per user and differs between users. T52 the privacy page has the new wishlist wording.

**S2** — T53 customer GET: email read-only = account email, name + phone prefilled, default address checked. T54 POST with a saved address → order addr_* = address; a posted different email ignored. T55 a foreign saved id → 422, the same as a missing id. T56 "save address" creates one after placement; at the limit the order is placed and a message is shown. T57 option reasons: guest → login link with `next`; incomplete → profile link; registered → options per rules. T58 quote with a saved address uses its CAP. T59 the anonymous checkout tests stay green; the login banner only shows when enabled.

**S1** — T60 login page IT/EN 200, sets `nr_lang`, the Google form posts to `/accounts/google/login/?process=login&next=…`; authenticated → redirect; disabled → 404. T61 password login on the shop form → account home; a wrong password gives the generic error. T62 `customer_required`: anon → login?next; staff → `/portal/`; all account pages no-store + noindex. T63 profile 422 keeps values; success removes the prompt. T64 address views: another user's pk → 404 on edit/delete/default; limit message. T65 orders list: own only, empty state, pagination. T66 order page: owner sees extras (no `reference`/`note` text), a session-grant guest does not; cancel POST → 303 + pill; a non-owner POST → 404. T67 receipt: owner/grant 200, others 404, "non fiscale" text, no cost/PayPal ids, no inline script. T68 reorder → 303 cart with messages. T69 settings: language → `User.language` + new prefix; newsletter → ConsentRecord; sign out everywhere → logged out. T70 confirm page: a Google-only user sees the Google form with `action=reauthenticate`; a password user also sees the password link; stale → export/delete redirect to confirm. T71 delete view: blockers listed (409); no checkbox → 422; success → logged out, home + message. T72 header/menu: guest / customer / staff / disabled. T73 contact prefill; `?order=` only when owned. T74 `cancel_requested` label on the timeline. T75 allauth pages render the storefront layout for customers; the staff login stays portal and shows the shop link.

**I1** — T76 every new route reverses in IT and EN with the slugs in §7; `compilemessages` is clean; new msgids are translated. T77 `lint-imports` and `tests/test_architecture.py` green. T78 e2e (`-m mobile`, 360/390/768/1280): login, account home, orders, order page, profile, addresses, settings, receipt — no horizontal scroll, taps ≥ 44 px, no console errors.

**Manual (owner's Google test user, `.x/.test/plan-007-manual.md`)** — M1 the done-when flow: Google signup → profile → order → staff delivers (paid) → Verified card + mail. M2 a staff email in Google → refused. M3 confirm with Google before export. M4 cancel at the Google consent screen → storefront "cancelled" page. M5 a guest order placed earlier with the same email appears after login.

### Commands (this PC: no `uv`)
```
.venv/Scripts/ruff check . && .venv/Scripts/ruff format --check .
.venv/Scripts/mypy
.venv/Scripts/lint-imports
.venv/Scripts/python manage.py check
.venv/Scripts/python manage.py makemigrations --check --dry-run
TEST_DB_NAME=test_plan007 .venv/Scripts/python -m pytest -q
.venv/Scripts/python manage.py compilemessages -l it -l en
# on a COPY of the dev DB (ask before touching the shared one):
.venv/Scripts/python manage.py migrate && .venv/Scripts/python manage.py migrate orders 0005 && .venv/Scripts/python manage.py migrate
# e2e: server running, demo customer created
.venv/Scripts/python manage.py create_demo_customer --email e2e-customer@example.it --password <pw>
E2E_CUSTOMER_EMAIL=… E2E_CUSTOMER_PASSWORD=… .venv/Scripts/python -m pytest tests/e2e -m mobile
```

### ui-verifier (360 / 390 / 768 / 1280; no horizontal scroll, taps ≥ 44 px, no console errors)
1. `/it/` → account icon → `/it/accedi/`: Google button visible; "Log in with email" expands; `/en/login/` in English.
2. Log in as the demo customer → `/it/account/`: level card, nav rows; remove the address in the DB copy → the prompt lists "address".
3. Profile → add an address → Addresses list: Default badge, Make default, Delete (last-address message).
4. `/it/cassa/` with a cart: email locked, saved address preselected, quote updates when switching cards, "Save this address" visible.
5. `/it/account/ordini/` → order page: owner actions; Request cancellation → pill "Cancellation requested"; Reorder → cart drawer/page has the items; Receipt → print button, layout fits 360.
6. Settings: switch to EN → lands on `/en/account/settings/`; newsletter toggle message; Log out of all devices → login page.
7. Wishlist: heart a product as a guest → log in → `/it/preferiti/` shows it; log out → heart count 0.
8. Privacy: Export → confirm page → password → JSON download; Delete with an open order → blockers list.
9. allauth pages as a customer: `/accounts/password/change/`, `/accounts/password/reset/` in the storefront layout; `/accounts/login/` still the portal layout.

**Lighthouse mobile** (perf ≥ 85, a11y ≥ 90): `/it/accedi/`, `/it/account/`, `/it/account/ordini/`, `/it/ordine/<n>/` (owner), `/it/account/profilo/`, `/it/account/impostazioni/`.

## 12. What the owner must provide
- **Google Cloud:** an OAuth 2.0 Web client, and an OAuth consent screen (app name, support email, privacy-policy URL `https://nrgiftshop.it/it/privacy/`, authorized domain `nrgiftshop.it`, scopes `openid email profile`). Authorized redirect URIs: `http://localhost:8000/accounts/google/login/callback/` and `https://nrgiftshop.it/accounts/google/login/callback/`. Test users while the app is in testing.
- **Env keys** (Claude cannot edit `.env.example`; please add them there and in `.env`):

| Key | Example / default |
|---|---|
| `GOOGLE_OAUTH_CLIENT_ID` | from Google (empty = Google login off) |
| `GOOGLE_OAUTH_CLIENT_SECRET` | from Google |
| `CUSTOMER_ACCOUNTS_ENABLED` | `False` in base/prod until Google is ready; dev settings force `True` |
| `CUSTOMER_SIGNUP_OPEN` | `True` (switch to pause new Google sign-ups) |

- Answers to Q1–Q7.

## 13. Doc drift found and how this plan resolves it
| # | Doc says | Code / decision | Resolution |
|---|---|---|---|
| D1 | `data-model.md` puts `WishlistItem` in accounts | Layer rule: accounts < catalogue | Model in catalogue; I1 updates `data-model.md`. |
| D2 | `data-model.md`: `ConsentRecord.page_version` FK, `CustomerProfile.mobile`, `date_of_birth`, `verified_note`, citext email, allauth tables "to be checked" | Legal pages are plan-009; the code has `phone`, `verified_source`, a Lower() unique constraint | Version string now; keep `phone`; no DOB (Q3); I1 updates the doc incl. `socialaccount_*` tables. |
| D3 | The scout reported a `ContactMessage.user` FK | `apps/content/models.py` has none | Erasure matches by email. |
| D4 | BRD 07: photo prefilled; PDF receipt; JSON/PDF export; ROADMAP plan-005 "non-fiscal PDF receipt" | — | Q4 no photo; Q1 HTML receipt + JSON export. |
| D5 | plan-011 plans `orders/0006_coupon_guards` replacing `orders_order_frozen()` | Conflicts with this plan's 0006 | plan-011 → `0007`, built on top of this body; note in plan-011 (I1). |
| D6 | plan-011: "birthday plan-007" | No coupons exist before plan-011 | Birthday coupon + DOB move to a follow-up after plan-011 (Q3). |
| D7 | D0005: guest orders linked "on first login" | — | Every login (idempotent); note added to D0005. |
| D8 | plan-005 O6/T10: a foreign saved address → 400/404 | Checkout answers with form errors (422) | The same 422 field error for missing and foreign ids (no oracle). |
| D9 | BRD 07 makes an address mandatory; `customer_level` ignores it (`selectors.py:84-95`) | — | Address required for Registered; `make_customer` helper updated. |
| D10 | `privacy.html:30-31`: wishlist "never on our servers" | Becomes false | Text updated (S3). |
| D11 | `base.py:130` `LOGIN_REDIRECT_URL="/portal/"`; `:133` comment "customers: 7 days, set in plan-007"; `:140` "plan-007 opens signup" | — | Role-based adapter redirect + `SessionPolicyMiddleware`; local signup stays closed, Google only. |
| D12 | plan-001 P5 "addresses wiped" | `Order.email` frozen by trigger (`0003_more_guards.py:47`) | 0006 allows the placeholder on finished orders only. |
| D13 | — | `grant_verified` logs `actor=None` even for owner grants (`services.py:616-621`) | Actor recorded. |
| D14 | BRD 07: a Google-only user "is told" on forgot password | On-screen telling enables enumeration | Told by email; the screen stays generic. |
| D15 | BRD 07 "My reviews" | — | plan-013. |

## Review amendments
Independent adversarial review (architect agent, 2026-12-16; read the installed allauth 65.23.1 and Django 6.1 sources; context7 not available to it). **Held up:** no path lets a Google login reach a staff account (`pre_social_login` runs on every path, OAuth state is server-side, PKCE); the session epoch works and epoch 0 equals today's hash; layering stays green; webhooks and refunds match by PayPal ids, never by email, so erasure does not break them. Verdict: final once R1–R5 are applied and R6–R16 applied or deferred — all are applied below. The main session checked R1 (`account/adapter.py:396-403`), R2 (`apps/orders/services/handlers.py:20-26`) and R3 (`apps/payments/hooks.py:18-25, 52-59`) in the code before folding them in.

| # | Sev. | Finding | Applied in |
|---|---|---|---|
| R1 | major | `username=None` → allauth `clean_username(None)` raises TypeError → every Google signup 500s | §2.1 `populate_user` (`""`, then `None` in `save_user`); T15b |
| R2 | major | Verified at link time reopens option C after a refusal / chargeback / open dispute on guest orders | §2.14 step 5 conditions; Q6; T33b–d |
| R3 | major | Erasure blockers miss `needs_owner`, refund `unknown`, refused-with-deposit-refund, `returned`, pending webhooks, CREATED attempts | §2.17 blocker table + void in `erase()`; T42, T42b |
| R4 | major | Erasure 30 days after delivery destroys PayPal dispute evidence | blocker `paypal_claim_window` (180 d); Q7 |
| R5 | major | A2 and S2 reverse route names only S1 creates | §5 order `… → P1 → S1 → S2 → I1`; `urls_stub.py` for A2 |
| R6 | minor | refusal rules: process ≠ login, accounts disabled, rule 5 vs connect target, One Tap token endpoint | §2.1 rules 0, 0b, 5; `config/urls.py` 404; T15c |
| R7 | minor | trim before refusals; connect creates no EmailAddress; password not wiped on connect | §2.1 step 1 + connect bullet; T15c |
| R8 | minor | `other_google` can lock a customer out for good | §2.1 note; ops doc; plan-008 follow-up |
| R9 | minor | trigger NULL hole lets a final order's email be blanked | §6 SQL; T34b |
| R10 | minor | saved address fails `_clean()` before the transaction; quote uses the posted CAP | §2.9; T34c |
| R11 | minor | stale `request.user` after erasure (placement / linking race) | §2.9, §2.14 step 2; T33f, T34c |
| R12 | minor | cancel-request ack mail blocked by the `_told` gate | §2.11 step 7; T35 |
| R13 | minor | Google not configured → 500s and no shop login in dev/e2e | §2.19 |
| R14 | minor | PII left in sessions, staff-alert outbox, processed webhook bodies | §2.17 table rows; daily `accounts_clearsessions` tick (A2); T42b |
| R15 | minor | `@erased.invalid` not reserved; later mails would go there | §2.9, §2.17; T34c; plan-011 note |
| R16 | minor | suite red between packages | `make_customer` moves to A1; each WP ends with full `pytest -q`. (The reviewer's `test_shell.py:93` move to A2 was **not** applied: that assertion changes only with `context_processors.py`, which S1 owns.) |
| R17 | nit | Verified + incomplete profile sees "opens after your first completed order" for C | S2: map `needs_account` and `needs_verified` to "Complete your profile…" for customers with missing items |
| R18 | nit | Google payload has no `name` in common fields | §2.1 `populate_user` reads `extra_data["name"]` |
| R19 | nit | login message "Successfully signed in as user#N" | A2: `ACCOUNT_USER_DISPLAY` |
| R20 | nit | BRD 07 §4 wants a payment badge on My orders | O1: one aggregated `paid` annotation in `customer_orders` (fixed query count kept) |
| R21 | nit | owner grants by hand send no mail | §2.18 note; dedupe key |
| R22 | nit | V25 has no User-row step | §2.17 step 6b |
| R23 | nit | linking failure could 500 a login; recycled emails expose old orders | §2.14 try/except + 24-month limit (in Q6); T33e |
| R24 | nit | guard middleware must match url names, not paths | §2.6 |
| R25 | nit | reauth flush side effects | §10 R7 |
| R26 | nit | settings-based `PRIVACY_SECTIONS` differs from the `ready()` hook pattern; second `SocialApp` breaks `get_app` | §2.17 `register_section`; A2 admin unregister |

Not checked by the reviewer: PayPal's current dispute window (180 days is general knowledge), Italian bookkeeping retention (Q7), Google `prompt=login` / `max_age` for a forced password re-entry.

## Change log
- 2026-12-16 v1.0 — first version (architect).
- 2026-12-16 v1.1 — independent adversarial review: R1–R26 folded in (R16 partly), Q7 added, WP order changed to A1 ∥ W1 → A2 ∥ O1 ∥ S3 → P1 → S1 → S2 → I1.
- 2026-12-16 build — approved with all defaults Q1–Q7; built A1 W1 → A2 O1 S3 → P1 S1 → S2 (+ F0 stabilise). Reviewer + security-auditor round 1 (no critical/high). Fix round 1 changes the contract in two places: (a) a refused delivery or a reversal revokes Verified automatically **only for orders placed while logged in**; on a linked guest order it sets `needs_review` and alerts the owners (security M1: a third party could otherwise strip a customer's Verified); (b) a Google confirmation counts as fresh authentication only with a recent id_token `auth_time` (security M3); a plain Google login no longer stamps freshness. Accepted drift: deleting the last address and an invalid language POST answer 303 + message (not 409 / 422). Residual risks and plan-008 follow-ups: `.x/.ai-suggest-me/plan-007-followups.md`.
- 2026-12-16 fix round 2 — reviewer + security-auditor on the round-1 fixes (no critical/high). (a) Verified rule replaces fix round 1 (a): a refusal or reversal revokes Verified when the account holder placed the order (logged in, **or a counter sale**: round 1 had wrongly treated counter sales as linked guest orders), and also on a linked guest order when the customer has no paid, delivered order of their own (closes self-dealing: a guest order with one's own email, then a chargeback). Only a linked guest order of a Verified customer with orders of their own keeps Verified: the order is flagged and the owners get a separate "Check a Verified customer" alert (the flag may already carry a PayPal risk reason). Staff accounts are never touched. (b) Correction to round 1 (b): without `auth_time`, the reauthentication round trip of the same signed-in customer also counts as fresh (else Google-only customers could never confirm); `max_age=0` / consent are asked for but not enforced server-side (residual). (c) Mobile numbers accept ASCII digits only. (d) Reset requests take at least 2.0 s and a failed mail send answers like an unknown email. (e) The erasure placeholder uses `ERASED_DOMAIN`. Residuals (owner revoke tool, FAILED webhook blocks erasure, Google email change, SMTP timing): `.x/.ai-suggest-me/plan-007-followups.md`.
