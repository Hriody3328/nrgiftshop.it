---
name: feedback-portal-shop-apart
description: the staff portal and the storefront must act like two separate projects, with no link or redirect between them
metadata:
  type: feedback
---

Owner (2027-01-01): no linkup between storefront and portal, portal logout goes to the portal login, the portal will live on `portal.nrgiftshop.it`.

**How to apply:** never add a link, button or redirect from one site to the other (no "View in shop"). Only the customer's pay link / QR code and customer mails name the shop (`shop_url()`); staff links and mails use `portal_url()`. A new top-level URL group is classified in `apps/core/host_paths.py`. See `docs/ops/domains.md`.
