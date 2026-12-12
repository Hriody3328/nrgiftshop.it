"""Stock, purchases and suppliers routes (plan-004 Build A). Included above the `<slug:slug>/`
catch-all in portal.urls."""

from django.urls import URLPattern, URLResolver, path

from . import views_purchases, views_stock, views_suppliers

urlpatterns: list[URLPattern | URLResolver] = [
    path("stock/", views_stock.stock_list, name="stock_list"),
    path("stock/per-page/", views_stock.stock_per_page_pref, name="stock_per_page_pref"),
    path("stock/v/<int:variant_id>/", views_stock.stock_card, name="stock_card"),
    path("stock/v/<int:variant_id>/movements/", views_stock.stock_moves, name="stock_moves"),
    path("purchases/", views_purchases.purchase_list, name="purchase_list"),
    path("purchases/new/", views_purchases.purchase_new, name="purchase_new"),
    path("purchases/find/", views_purchases.purchase_find, name="purchase_find"),
    path("purchases/line/", views_purchases.purchase_line, name="purchase_line"),
    path("purchases/<int:purchase_id>/", views_purchases.purchase_detail, name="purchase_detail"),
    path("purchases/<int:purchase_id>/edit/", views_purchases.purchase_edit, name="purchase_edit"),
    path("purchases/<int:purchase_id>/void/", views_purchases.purchase_void, name="purchase_void"),
    path("suppliers/", views_suppliers.supplier_list, name="supplier_list"),
    path("suppliers/new/", views_suppliers.supplier_new, name="supplier_new"),
    path("suppliers/quick/", views_suppliers.supplier_quick, name="supplier_quick"),
    path("suppliers/<int:supplier_id>/", views_suppliers.supplier_edit, name="supplier_edit"),
    path(
        "suppliers/<int:supplier_id>/active/",
        views_suppliers.supplier_active,
        name="supplier_active",
    ),
]
