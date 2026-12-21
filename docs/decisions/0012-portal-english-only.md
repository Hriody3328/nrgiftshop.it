# 0012 — The staff portal is English only

_Status: **accepted** · 2026-12-21 · Owner request: "I do not need a language variant in the portal; the portal stays fully in English"_

## Context
The portal followed each user's `User.language` (Italian or English). The setting was changed with an IT / EN switch in the profile menu and the More sheet, and with a Language field on the Users form. Alerts and mails to owner and staff (Telegram, email, invite and reset links) also followed that setting. The owner wants a single language for the shop's back office.

## Decision
Owner and staff are always addressed in English:
- **Portal pages** (`/portal/`): English, whatever `User.language` holds.
- **Their auth pages** (`/accounts/`, signed in): English. Anonymous visitors to `/accounts/` follow the shop language they were browsing (`session["nr_lang"]`, the customers' reset and cancel pages), else English (the staff login page).
- **Alerts and mails to owner and staff**: English. This covers `notify()`, the payment-settings alert, invite, reset and reactivation mails, the email-changed notice, and the reset link sent from the public reset form.

There is one rule, in `apps/accounts/language.py`: `language_of(user)` returns `"en"` for owner and staff and `User.language` for a customer. Every place that chooses a staff user's language calls it.

Removed:
- the `portal:set_language` view and URL, and `portal.services.set_user_language`;
- the language buttons in the profile menu and the More sheet;
- the Language field on the Users form. New staff are created with `language="en"`, and editing a user keeps the stored value.

## Not changed
- The storefront stays Italian / English (D0002), and so do customers' account pages and mails.
- Order mails use the order's language.
- Previews of customer-facing text inside the portal stay in the shop language they show.
- `User.language` stays in the database. Customers still use it, and no migration is needed.

## Consequences
- Portal strings still go through `gettext`. Their Italian translations are kept but no longer shown to staff, so turning Italian back on later means changing only `language_of`.
- Product names in the portal show `name_en`, falling back to `name_it` when the English name is empty.
