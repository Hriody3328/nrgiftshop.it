"""The one-off copy of the approved catalogue into the fresh production database (plan-015 C5).

`export_copy` writes a folder on the shop's PC, `import_copy` reads it on the server. What is
copied is named in `spec.py`; everything else (orders, money, customers, stock, offers, coupons,
logs) stays behind because it is never read."""
