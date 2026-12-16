# plan-007 follow-ups (not done in plan-007)

Found by the plan-007 security audit / review (2026-12-16). Each is a residual risk or a
small improvement the owner should decide on.

## For plan-008 (portal customers)
- **Owner override for blocked erasure (security L6, low).** A third party can block a
  customer's GDPR erasure for 180 days by paying a cheap guest PayPal order with the victim's
  email (the `paypal_claim_window` blocker counts unlinked guest orders with that email).
  Give the owner an "erase anyway / exclude this guest order" path in the portal customer page.
  Effort: small (portal action + service flag), after plan-008's customer list.
- **Unlink Google (review R8).** Today the owner removes a stale `SocialAccount` in the Django
  admin (`docs/ops/google-oauth.md`). A portal button is friendlier.
- **Owner Verified grant/revoke UI + mail.** Owner grants send no "You are now Verified" mail
  yet (accounts cannot import notify); plan-008 adds it from the portal side (plan §2.18, R21).
- **Owner revoke of Verified (fix round 2 residual, medium).** Since fix round 2 a refused
  delivery or a chargeback revokes Verified, except on a *linked guest* order of a customer who
  also completed a paid order of their own (logged in, or at the counter): then Verified stays,
  the order is flagged and the owners get a "Check a Verified customer" alert
  (`apps/orders/services/review.py`). Today the owner has no tool to revoke Verified by hand
  (`accounts.services.revoke_verified(actor=)` has no portal or admin caller), so until
  plan-008 that customer keeps option C. Add a portal "Revoke Verified" action on the customer
  page and on the flagged order. Option if the risk is judged too high: refuse option C while
  any order of the customer has `needs_review` (rules + quote + checkout reason text).
- **FAILED PayPal webhook blocks erasure for good (fix round 2 review, minor).** A webhook in
  `FAILED` is terminal (only a PayPal redelivery resets it) and is an erasure blocker
  (`apps/payments/privacy.py`), so one exhausted webhook keeps that customer from being erased.
  Add an owner "resolved" action for FAILED webhooks (plan-008 money screens).

## Residual design risks (accepted for now)
- **Fresh authentication for Google-only customers (security M3, medium → residual).** Google
  documents only `prompt=none|consent|select_account` (no `prompt=login`), does not document
  `max_age`, and sends `auth_time` only when requested via `claims` and "enabled in settings".
  Fix round 1: the confirm form sends `max_age=0`; a plain Google login never counts as fresh;
  freshness comes only from the reauthenticate round trip (same account, consent screen), and
  is enforced strictly by `auth_time` if Google ever sends it; customers get a mail when a
  password is added or changed. Residual: someone at an unlocked device where the customer is
  signed in to both the shop and Google can still confirm. Options: request `auth_time` with
  the `claims` parameter (test with real keys), or offer an emailed one-time confirmation link.
  Fix round 2 review: `max_age=0` and `action=reauthenticate` (consent) come from the browser's
  query string and allauth keeps neither in the OAuth state, so the server cannot check that
  they were used. Server-side option: a Google provider subclass that always adds
  `prompt=consent` and `max_age=0` for a signed-in user, plus requiring `auth_time`.
  **Manual check M3 with real keys:** if Google answers the confirm with an error because of
  `max_age`, remove `auth_params` from `templates/storefront/account/confirm.html`.
- **Google email change is not re-checked (fix round 2 audit, low).** A Google account that
  changes its email keeps logging in through the stored `SocialAccount`; linking still matches
  the old `User.email`. If the old (non-Gmail) address is later given to someone else, that
  person's guest orders link to the old account. Option: in `pre_social_login`, when the
  verified Google email differs from `user.email`, mark the account email unverified (linking
  stops) and log a code-only event.
- **Reset timing with inline SMTP (fix round 2 review, minor).** The reset mail is sent inline,
  so the floor was raised to 2.0 s (`apps/accounts/forms.py` `RESET_MIN_SECONDS`) and a failed
  send no longer answers 500. A very slow SMTP send (> 2 s) can still be told apart. A fully
  constant answer needs the mail sent in the background (the notify outbox would then hold the
  reset link: redact it after sending).
- **Recycled / shared mailbox (security L3, low).** Whoever gains Google-verified control of an
  address within 24 months sees that address's guest orders (names, addresses) and can become
  Verified at once from a delivered, paid guest order (owner Q6 = yes). Fix round 1 hides the
  pickup PIN of linked guest orders. Option: grant Verified at link time only for deliveries
  from the last few months. Owner decision.
- **Link-time grant can be blocked by a third party.** A refused/charged-back guest order with
  the customer's email blocks the *link-time* Verified grant (R2 condition 1). The customer still
  becomes Verified through a normal delivery of an order they place while logged in.

## Plan contract drift (accepted, plan amended)
- Deleting the last address answers 303 + message (plan said 409); an invalid language POST
  answers 303 + message (plan said 422). No user-visible problem.
