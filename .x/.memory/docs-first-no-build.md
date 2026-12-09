---
name: docs-first-no-build
description: nr-gift-shop — finish all documentation/plans first; never start building code until the user explicitly says so
metadata:
  node_type: memory
  type: feedback
  originSessionId: b65b8fb2-7fbd-42d2-a337-a7b5323e157c
  modified: 2026-12-09T07:16:25.222Z
---

In nr-gift-shop, the user wants all documentation (BRD, decisions, every plan-<id>) completed before any implementation. Do not run /orchestrate, scaffold Django, or write app code until the user explicitly says "build" (said 2026-12-09).

**Why:** user wants to review the whole design first and decide the build start themselves.
**How to apply:** when a plan is approved, write the next plan doc instead of offering to build; at the end of docs, ask/await their go-ahead. Related: [[nr-gift-shop-payment-security]]
