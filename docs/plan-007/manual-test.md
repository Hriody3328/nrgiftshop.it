# Plan 007 — manual test (Google login, M1–M5)

_Written 2026-12-16 (plan-007 build). For the owner, or Claude once real Google keys exist. Plan §11 "Manual". Setup of the keys: [ops/google-oauth.md](../ops/google-oauth.md). The automated tests fake Google; only this list proves the real round trip._

## 0. Before you start
1. Google client created, both redirect URIs added, the consent screen in **Testing** with your test Google accounts listed ([ops/google-oauth.md](../ops/google-oauth.md) §2).
2. `.env` has `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`. Dev settings already force `CUSTOMER_ACCOUNTS_ENABLED=True` and `ORDERS_CHECKOUT_DEV_PREVIEW=True`. Restart the dev server.
3. `python manage.py check` shows no `accounts.W001`.
4. Open the shop at **`http://localhost:8000`** (not `127.0.0.1`: the redirect URI is `localhost`).
5. Accounts you need:
   - **G1** — a Google account that is a test user, with an email that is **not** in the shop database (a fresh customer).
   - **G2** — only for M2: a Google account whose email equals an existing owner/staff user of the shop. If you have no spare Google account, change the email of a throw-away staff user in the admin to the email of a test Google account (and change it back).
   - M5 needs a guest order placed with the email of **G1** before G1 ever logs in (see M5; do it first).
6. PayPal sandbox keys from [ops/paypal.md](../ops/paypal.md) are needed for M1 (the order must have real, verified money; the PayPal gate allows nothing else).
7. Where to look afterwards:
   - **Activity log**: the audit rows (action `customer.*`). There is no portal screen for it yet; use the Django admin if the model is registered, or the shell:
     `python manage.py shell -c "from apps.audit.models import ActivityLog as A; [print(a.at, a.action, a.data) for a in A.objects.filter(action__startswith='customer.').order_by('-id')[:15]]"`
   - **Django admin** at `/nr-control/` (the default `ADMIN_URL`): users, social accounts, email addresses.
   - **Order changes by staff** (confirm, ship, deliver) have no portal screen until plan-008. Use the shell with the `SYSTEM` actor (see M1 step 12).

## M1 — The done-when flow: Google signup → profile → order → Verified
Goal: "A new customer logs in with Google, completes the profile, orders, gets Verified on delivery".

| # | Step | Expected result |
|---|---|---|
| 1 | Open `http://localhost:8000/en/login/` in a private window. | Login page with a full-width "Continue with Google" button, a privacy line, and a collapsed "Log in with email and password". |
| 2 | Press "Continue with Google". Pick **G1** and allow. | Google's consent screen shows `NR Gift Shop` and asks for name, email and profile (the consent screen is in Testing, so a warning may show). After allowing you land on the profile page `/en/account/profile/?welcome=1` with "Welcome! Add your mobile number and a delivery address…". |
| 3 | Look at the page: email field. | The email is read-only (the Google one). The name is prefilled. The page language is English (the language you were browsing). |
| 4 | Admin → Users. | A new user: role **customer**, email = G1, username empty, no usable password. Admin → Social accounts: one Google row for that user. Email addresses: one verified, primary row. |
| 5 | Activity log. | `customer.signed_up` for the new user (no email in the data). |
| 6 | On the profile page, submit with the mobile empty. | 422-style form error "mobile" inline, your input kept. |
| 7 | Enter a mobile (for example `345 1234567`) and a full address (street, CAP 5 digits, city, province 2 letters). Save. | Saved message. Mobile is stored as `+393451234567`. The "complete your profile" prompt on `/en/account/` is gone, and the level card says **Registered**. Activity log: `customer.profile_completed`. |
| 8 | Add a product to the cart and go to checkout (`/en/checkout/`). | Email is locked to the account email, name and phone are prefilled, your saved address is preselected as a card, and "Save this address" is offered for a new address. Options that need an account are available. |
| 9 | Choose payment option A (full payment), place the order, and pay in the PayPal sandbox with the personal sandbox buyer. | The order page shows the order as paid and Confirmed. `/en/account/orders/` lists it. |
| 10 | Open the order from My orders. | Owner extras: delivery address, payments list (date, method, amount; no PayPal ids), Reorder, Request cancellation, Receipt, Contact us. |
| 11 | Admin/shell: check the order has `user` = G1 and `payment` rows. | The order belongs to the new account. |
| 12 | Staff step (shell; replace `NR-2026-000001` with your order number; "paid" must be real PayPal money): `python manage.py shell` then `from apps.orders.models import Order; from apps.orders.services import lifecycle; from apps.accounts.actors import SYSTEM; o=Order.objects.get(number="NR-2026-000001"); lifecycle.ship(o, actor=SYSTEM); lifecycle.deliver(o, actor=SYSTEM)`. For a pickup order use `lifecycle.ready(...)` and give `pin=` to `deliver`. If the status is still New, confirm first (`confirm_b` / `confirm_c`) or finish the PayPal payment. If `SYSTEM` is refused, use the owner `User`. | The order is **Delivered**; the balance must be 0, otherwise `deliver` refuses (that is the rule, not a bug). |
| 13 | Reload `/en/account/` as G1. | The level card shows **Verified customer** with the sentence "You are a verified customer ✔ — you can now order without a deposit and pay on delivery". Admin: the profile has Verified, source `delivery`. Activity log: `customer.verified_granted`. |
| 14 | Open the mail outbox (mail console in dev, or the `NotificationOutbox` rows, template `customer_verified`). | One mail **"You are now Verified"** (Italian: "Sei un cliente verificato") for G1, queued once (running `deliver` again or logging in again sends no second mail). |
| 15 | New checkout as G1. | Pay-on-delivery / pay-later options are now offered by the payment-option rules (given the shop's settings). |

Fail signs: a 500 on the way back from Google; the user created with a staff role; two accounts for the same email; Verified shown before the order is delivered with paid money.

## M2 — A staff or owner email in Google is refused
| # | Step | Expected result |
|---|---|---|
| 1 | Log out. In a private window open `/en/login/` and continue with **G2** (the Google account whose email equals a staff/owner user). | You land back on `/en/login/` with the neutral message "We could not sign you in with Google. Please try again or contact the shop." You are **not** logged in. |
| 2 | Admin → Social accounts and Users. | No SocialAccount was created for the staff user and no new user appeared. The staff user's password and role are unchanged. |
| 3 | Activity log. | `customer.login_refused` with `{"reason": "staff_email"}` and **no email** in the data. |
| 4 | In the same window open `/accounts/login/` and log in as that staff user with the password. | Normal staff login to `/portal/`. |
| 5 | While logged in as staff, repeat step 1 (open `/en/login/`). | You are redirected away (already logged in); no Google switch happens. |

## M3 — "Confirm with Google" before the export
| # | Step | Expected result |
|---|---|---|
| 1 | Log in as **G1** (Continue with Google) and wait **more than 5 minutes** (the fresh-login window is 300 s), or log in in a window and come back later. | Still logged in. |
| 2 | Open `/en/account/privacy/export/`. | Redirected to the confirm page `/en/account/confirm/?next=…` with "Confirm with Google". "Use my password" appears **only** if G1 has set a password. |
| 3 | Press "Confirm with Google". | Google shows the account chooser (and consent) again. Pick **G1**. You return to the export page and it loads (200). Activity log may show a second login for the same user. |
| 4 | Press "Download my data". | A JSON file `nrgiftshop-personal-data/1` downloads, with sections for accounts, orders, payments and the wishlist. It holds **no** password hash, PayPal ids, token hashes or staff notes. |
| 5 | Repeat step 3 but pick a **different** Google account at the chooser. | Refused: back on the login page with the neutral error; you stay logged in as G1 (the session is kept). Activity log: `customer.login_refused` reason `switch_refused`. |
| 6 | Optional: download 4 times in one day. | The fourth is refused (429, at most 3 per day). |

## M4 — Cancel at the Google consent screen
| # | Step | Expected result |
|---|---|---|
| 1 | Log out, open `/en/login/`, press "Continue with Google". | Google's screen opens. |
| 2 | Press **Cancel** (or the back arrow) on the account chooser / consent page. | You return to the shop on a storefront-styled page **"Login cancelled"** — "You cancelled the login with Google. Nothing was changed." — with a "Back to log in" link. The shop header and footer are shown (not the portal layout). |
| 3 | Press "Back to log in". | `/en/login/` again, not logged in. No new user or social account in the admin. |
| 4 | Optional (error page): open `/accounts/3rdparty/login/error/`-style failures cannot be forced reliably; to see the "Login failed" page, tamper with the callback `state` in the URL. | Page "Login failed" with "Back to log in". Activity log: `customer.google_error` with a short code only. |

## M5 — An earlier guest order appears after login
Do the first two steps **before** G1 has an account (use a second Google account, **G3**, if G1 already exists).

| # | Step | Expected result |
|---|---|---|
| 1 | As a guest (private window, not logged in) place an **online** order at checkout with the email of the Google account (G3) typed in, and complete it. | The order is created as a guest order (`user` empty). Do **not** log in yet. |
| 2 | Optional: place a second guest order with a **different** email. | Used to check it is not linked. |
| 3 | Open `/en/login/` and continue with Google as **G3**. | New account created (`customer.signed_up`), then on the profile page a message **"We added 1 earlier orders to your account."** |
| 4 | Open `/en/account/orders/`. | The earlier order is listed. The order with the other email is not. |
| 5 | Activity log. | `customer.orders_linked` with `{"count": 1}` (no email). In the order's timeline (admin) an `account_linked` event exists; it is not shown to the customer. |
| 6 | Log out and in again with Google. | No new message; no new `customer.orders_linked` row for the same order (idempotent). |
| 7 | If that earlier order was already **delivered with paid money** and the customer has no refused or charged-back order: | The level card shows **Verified**; the "You are now Verified" mail is queued. If an order was refused or under review: no Verified, and the log has `customer.verified_link_skipped` with a reason code. |
| 8 | A guest order with the same email older than 24 months or a **store** (counter) order. | Not linked. |

## After the run
- Tell Claude which steps differed from "Expected result" (copy the Activity log lines without emails).
- Before going live: publish the Google app (In production), set `CUSTOMER_ACCOUNTS_ENABLED=True` in the server `.env`, check `accounts.W001` / `W002` are gone, and repeat M1 steps 1–5 once on `https://nrgiftshop.it`.
