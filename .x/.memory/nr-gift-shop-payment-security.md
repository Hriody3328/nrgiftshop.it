---
name: nr-gift-shop-payment-security
description: "nr-gift-shop — payment bypass is the user's top concern; every payment-related plan must be security-first and adversarially reviewed"
metadata:
  node_type: memory
  type: project
  originSessionId: b65b8fb2-7fbd-42d2-a337-a7b5323e157c
  modified: 2026-12-09T07:16:26.331Z
---

User stressed (2026-12-09) that no path may confirm an order or update payment without real verified PayPal money. plan-006 (v2) and decision 0006 encode this: single verification gate, re-fetch from PayPal, append-only ledger, staff cannot record PayPal, QR at delivery.

**Why:** money/fraud risk is the owner's biggest worry.
**How to apply:** any plan touching orders, payments, refunds, coupons or delivery (plan-005, 008, 011, 012) must reference D0004/D0006 invariants and get an independent adversarial review before being called done. Related: [[docs-first-no-build]]
