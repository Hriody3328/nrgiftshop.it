# 0005 — Customer auth: Google first, optional password, Verified status

_Status: **accepted** · 2026-12-09_

## Context
Customers should sign in with little friction. Cash-on-delivery and pay-later orders need some trust in who the customer is. Staff log in to the portal separately.

## Decision
- Customer login is **Google OAuth first**. The account is created on the first Google login, and the email comes from Google and is immutable.
- An optional local password can be set later from Settings. Then email + password login also works for that account.
- Use a maintained auth library with Google provider support (likely django-allauth). The exact setup is checked against current docs in the accounts plan.
- A custom `User` model with email as the identifier, created in plan-001 before the first migration.
- Account level is **derived**: `registered` = profile complete (name + mobile + ≥1 address). `verified` = registered + at least one order Delivered and fully paid. It is set by the `deliver()` service. An order marked *Delivery refused* clears it. The owner can set or clear it by hand with a reason (logged).
- Staff and owner accounts use the same User model with a staff role. Portal login is email + password (+ optional 2FA), not Google.
- Guest orders are linked to an account by matching the verified email on first login.

## Consequences
- No sign-up form, no email-verification emails to send for Google users.
- Depends on a Google Cloud OAuth client (owner's Google account). Needs a consent screen and privacy policy URL.
- The custom User model must exist from the very first migration.

## Update 2026-12-16 (plan-007)
Built in [plan-007](../plan-007/plan.md). Changes to the points above:
- **Guest orders are linked on every login**, not only the first: the link is idempotent, so a guest order placed later with the same email is picked up at the next login. Only **online** orders from the last **24 months** whose email equals the account's **verified Google email** are linked. An order never moves from one account to another (database trigger).
- **Verified at link time** only when a linked order is delivered with real money paid **and** no order of the customer was refused, charged back or is under review **and** Verified was never taken away. Otherwise nothing changes, and the owner can grant it by hand. Linking never revokes Verified.
- **Google login into an owner or staff email is refused.** There is no auto-connect by email (`SOCIALACCOUNT_EMAIL_AUTHENTICATION` stays off). Only an existing active **customer** with that email is connected explicitly, and a Google account can never be linked to a non-customer.
- **Local sign-up stays closed.** New accounts come only through Google (and can be paused with `CUSTOMER_SIGNUP_OPEN`).
- A customer may **add a password** later (after fresh authentication, 300 s) and then log in on the shop login page with email + password. A customer who only has Google gets a "use Continue with Google" mail on forgot password.
- GDPR erasure anonymises the account; orders and money rows stay (see `docs/architecture/data-model.md`).
