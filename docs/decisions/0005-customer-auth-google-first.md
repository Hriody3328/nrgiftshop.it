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
