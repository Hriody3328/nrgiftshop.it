# plan-020: staff can learn a supplier's credit through their own purchase (owner decision)

Found by: security-auditor (Low) and the adversarial money review (m3), 2026-12-22. Not changed: the built behaviour follows the approved plan (AC10 + Review 2 item 6).

## What
- When a purchase with a supplier is saved, the supplier's credit is placed on it by itself (AC10), also when staff save it.
- The staff author sees their own purchase's Paid / Due for 24 h (D3 author rule) and the save toast "€x paid from supplier credit, €y still due".
- A staff member who saves a purchase with a very large total for supplier S therefore learns S's whole credit, and can void the purchase inside the 24 h window to give the credit back. Both steps show in the owner's activity log.
- This contradicts Review 2 item 6 ("Staff never see the supplier's remaining credit") only through deliberate misuse.

## Options
1. **Keep it** (current): logged, needs deliberate misuse.
2. Place credit only on purchases the **owner** saves; staff purchases stay due until the owner pays with Pay supplier. But today credit cannot be placed on an older purchase by Pay supplier, so credit would wait for the owner's next purchase of that supplier.
3. Place credit on staff purchases but hide from staff the credit-funded allocations and the Paid / Due they cause (their page would show "Due" while it is actually covered).

## Effort
Option 2: small (one rule in `receive_purchase` + tests). Option 3: medium (D3 rules in the purchase page, list and toasts).
