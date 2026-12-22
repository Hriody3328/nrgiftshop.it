# Purchase return: confirm a typed credit total far above the lines (owner decision)

**From:** plan-021 adversarial review (2026-12-22), finding 4.

## What
Today (owner decision Q5) a typed credit total above 1.25 × (Σ qty × rate) is allowed. The return form shows a warning before Save (JS), and the page shows a toast after Save. The server never asks again.

Suggestion: when the typed total is above 1.25 ×, the first Save answers 422 with "Credit €x is much more than the goods (€y). Save again to confirm." and a hidden `confirm_total` field. The second Save goes through. The service gets `confirm_high_total=True` from the view.

## Why
A typo (4200 instead of 42.00) creates a €4,200 supplier credit. That credit is placed automatically on the supplier's next purchases, which then look paid. It can also be taken as a refund. A void of the return undoes it, but only if someone notices.

Related: the default total is Σ qty × lot rate and ignores a purchase-level discount (`bill_total`), so after a discount the default credit is a little higher than what was paid.

## Effort
About 1 hour: the service flag, the view and form round trip, 3 page tests and 1 e2e step.
