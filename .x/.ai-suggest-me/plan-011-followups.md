# plan-011 Coupons: follow-ups (2026-12-18)

Noticed during the build and the reviews, not done. Each needs an owner / user decision.

## UX
- **Checkout re-quote closes an open coupon box.** A delivery / CAP change re-renders `#co-summary`; an opened "Have a discount code?" box closes and a typed but not applied code is lost (an applied code stays, it lives in the session). Fix idea: move the box out of the swapped region and update it with an OOB swap from the coupon endpoints. Effort: small–medium.
- **Empty cart hides the coupon box**, so the "too many attempts" message has nowhere to show there. Rare. Effort: small.
- **Email amounts.** Coupon lines in the order emails print `-€{{ coupon_discount }}`; the older email lines still print `€ {{ total }}`, not the `format_eur` style (`€8.00`). One pass over all notify templates. Effort: small.

## Security (accepted by the spec, could be tightened)
- **Account-recipient personal coupons** can be redeemed as a guest with the recipient's email (K11). Staff now see personal codes masked, but anyone who has the code and the email can still use it. Stronger: when a `CouponRecipient` has a `user_id`, require `order.user_id` to match at reserve. Effort: small (behaviour change, owner decision).
- **Placement oracle (R1):** a guest's 409 "already used" tells whether a typed email used a per-customer code. Rate-limited by `co:*`. Accepted.
- **Counter live preview** has no `cpn:*` limit (staff only; they see every code anyway). Accepted.

## Tests
- ui-verifier flow 3 "deposit B recomputed on the final total" is not in the e2e (a guest cannot pick option B); covered by unit tests only.
- The "same email" race test (CT07) passes even without the Coupon lock because the `mail:` advisory lock serialises it; CT07b and CT07 with different variants do prove the lock.
- The last e2e regression run had 5 skipped tests; their skip reasons were not checked.

## Later plans
- Birthday coupon (plan-007 Q3) and review / newsletter coupons (plan-013) call `create_personal_coupon`.
- R20 coupon report (plan-014).
- plan-010 offers must set `QuoteLine.on_offer` on every split offer line (K31) and must never write `coupon_discount`.

## Scratch
- `.x/.tmp/fixbak/` holds backup copies made during fix round 1; safe to delete.
