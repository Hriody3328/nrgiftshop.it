# Google sign-in runbook

_Written 2026-12-16 (plan-007 build) for the owner and the next developer. Plan: [plan-007](../plan-007/plan.md) · decision: [D0005](../decisions/0005-customer-auth-google-first.md) · manual test list: [plan-007/manual-test.md](../plan-007/manual-test.md)._

Google's console changes its menus now and then. Menu names below are the ones known when this was written; if one has moved, look for the same word in the search box of the console.

## 1. What it does

Customers log in with "Continue with Google" on the shop login page (`/it/accedi/`, `/en/login/`). The first login creates a **customer** account (name and email from Google, email verified by Google). Staff and the owner never use Google: they log in at `/accounts/login/` with email + password, and a Google login that arrives with a staff or owner email is **refused**. Only the email, its verified flag and the name are used; Google's photo is not stored and no Google token is kept.

The keys are read from `.env`, not from the database. The Google client id and secret are in settings (`SOCIALACCOUNT_PROVIDERS`), so allauth finds the app without a `SocialApp` row.

## 2. Create the Google client

1. Open console.cloud.google.com with the shop's Google account and create a **project** (for example "NR Gift Shop").
2. **APIs & Services → OAuth consent screen** (newer consoles call it **Google Auth Platform → Branding / Audience / Data access**).
   - User type: **External**.
   - App name: `NR Gift Shop`. User support email: the shop's address. Developer contact email: the owner's address.
   - App domain: privacy policy link `https://nrgiftshop.it/it/privacy/`.
   - **Authorized domains:** `nrgiftshop.it`.
   - Scopes: `openid`, `email`, `profile` (the default ones; nothing sensitive, so no Google review is needed for these scopes).
   - Publishing status: while it is **Testing**, only the **test users** you list can log in (add the Google accounts you will use for the manual test list). Before launch, press **Publish app** (In production), otherwise real customers are refused. Google may show an "unverified app" warning for a while; with only the three basic scopes it normally goes away without a review (check in the console).
3. **APIs & Services → Credentials → Create credentials → OAuth client ID.**
   - Application type: **Web application** (not Desktop, not Android).
   - Name: `NR Gift Shop web`.
   - **Authorized JavaScript origins:** not needed (the login is a server redirect, not Google One Tap).
   - **Authorized redirect URIs** (exactly, including the trailing slash; no wildcard):
     - `http://localhost:8000/accounts/google/login/callback/`
     - `https://nrgiftshop.it/accounts/google/login/callback/`
     - Use `localhost`, not `127.0.0.1`: they are different addresses for Google, and the dev server must be opened at the same one. If the shop is also reachable at `https://www.nrgiftshop.it`, add its callback too.
   - Press **Create** and copy the **Client ID** and the **Client secret**.

The callback path comes from allauth (`allauth/socialaccount/providers/google/urls.py` mounted under `accounts/` in `config/urls.py`).

## 3. Settings (`.env`)

Claude cannot edit `.env` or `.env.example`. The owner adds these four keys to both files (the example file with empty values, `.env` with the real ones), then restarts the server.

| Key | Default | What it does |
|---|---|---|
| `GOOGLE_OAUTH_CLIENT_ID` | empty | The Client ID from step 2. |
| `GOOGLE_OAUTH_CLIENT_SECRET` | empty | The Client secret. Server only; never in git, never in a chat. |
| `CUSTOMER_ACCOUNTS_ENABLED` | `False` (base and prod); dev settings force `True` | Master switch for the shop login, My account, My orders, the wishlist sync and the header entry. `False` hides all of it and the account URLs answer 404. Keep it `False` in production until Google is tested. |
| `CUSTOMER_SIGNUP_OPEN` | `True` | `False` pauses **new** Google sign-ups ("New accounts are paused"); existing customers can still log in. |

Google login is on only when **both** keys are set and `CUSTOMER_ACCOUNTS_ENABLED` is true.

Production (`config/settings/prod.py`) also sets `ACCOUNT_DEFAULT_HTTP_PROTOCOL = "https"`. allauth builds the redirect URI sent to Google with this scheme: behind a reverse proxy without it the URI would start with `http://` and Google would reject it. You do not set it in `.env`.

Run `python manage.py check` after changing the keys. Two warnings come from this feature:

| Check | Meaning |
|---|---|
| `accounts.W001` | Customer accounts are enabled but one of the Google keys is missing: Google sign-in is off. |
| `accounts.W002` | `DEBUG` is off and `ACCOUNT_DEFAULT_HTTP_PROTOCOL` is not `https` (a production misconfiguration). |

## 4. When the keys are missing

The shop keeps working; only Google is off.
- The "Continue with Google" button is not shown on the shop login page.
- `/accounts/google/` and everything under it answer **404** (so no 500 from a missing app).
- Email + password login on the shop login page still works (for a customer who set a password, and for the dev demo customer).
- Staff login (`/accounts/login/`) is not affected.
- `manage.py check` shows `accounts.W001` when `CUSTOMER_ACCOUNTS_ENABLED` is true.

## 5. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Google page says `Error 400: redirect_uri_mismatch` | The URI in the console does not match the one the site sent. Compare character by character: scheme (`https` in production, see `accounts.W002`), host (`localhost` vs `127.0.0.1`, `www`), port (`:8000`), path `/accounts/google/login/callback/` and the trailing slash. The exact URI is shown in Google's error details. Changes in the console can take a few minutes. |
| `Error 403: access_denied` or "app is being tested" | The consent screen is in Testing and this Google account is not a test user, or the app is not yet published. Add the user or publish. |
| Back on the shop login page with "We could not sign you in with Google. Please try again or contact the shop." | The login was **refused**. The reason is in the activity log as `customer.login_refused` with a code: `staff_email`, `not_customer`, `inactive`, `other_google`, `email_unverified`, `switch_refused`, `process_refused`, `disabled`. No email is logged. |
| Page "Login cancelled" | The person pressed Cancel at Google. Nothing was changed. |
| Page "Login failed" | Google or the network failed (state lost, timeout). The code is in the log as `customer.google_error`. Try again. |
| "New accounts are paused" | `CUSTOMER_SIGNUP_OPEN=False`. |
| Customer says Google does not work but is not refused | Check `CUSTOMER_ACCOUNTS_ENABLED`, both keys, then `manage.py check` (`accounts.W001`). |

## 6. Remove a stale Google link in the admin

Some customers end up unable to log in with Google: the refusal code is `other_google` (the customer's email is already linked to a different Google account, for example after they changed their Google account). In the Django admin (`/<ADMIN_URL>/`, default `/nr-control/`):

1. Open **Social accounts** (the `SocialAccount` list; it stays in the admin on purpose).
2. Find the row by the customer's user (search by the customer's email) and check that it is the right person.
3. Delete that one `SocialAccount` row. The customer account, orders and addresses are untouched.
4. The customer logs in with Google again. Because their email matches the existing customer, the new Google account is connected to the same customer account (only when that email is verified by Google).

Never do this for owner or staff users (they have no Google link). A planned plan-008 button will do this from the portal.

## 7. Do not create a Social application in the admin

The admin entries **Social applications** and **Social tokens** are unregistered. Never create a `SocialApp` row any other way (shell, fixture): with a row in the database **and** the keys in settings, allauth sees two apps and every Google login fails with `MultipleObjectsReturned`. The only source of the Google client is `.env`.

## 8. Rotating the secret

Create a new secret in the console (Credentials → the client → **Add secret**), put it in `.env`, restart, test one login, then disable the old secret in the console. No customer is logged out (sessions are ours, not Google's).
