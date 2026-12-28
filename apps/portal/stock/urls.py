"""Stock, purchases, suppliers, adjustments and damaged-stock routes (plan-004). Included above
the `<slug:slug>/` catch-all in portal.urls."""

from django.urls import URLPattern, URLResolver, path

from . import (
    views_adjust,
    views_damaged,
    views_payments,
    views_purchases,
    views_rates,
    views_refunds,
    views_returns,
    views_stock,
    views_stock_ledger,
    views_supplier_ledger,
    views_supplier_pay,
    views_suppliers,
)

urlpatterns: list[URLPattern | URLResolver] = [
    path("stock/", views_stock.stock_list, name="stock_list"),
    path("stock/per-page/", views_stock.stock_per_page_pref, name="stock_per_page_pref"),
    path("stock/v/<int:variant_id>/", views_stock.stock_card, name="stock_card"),
    path("stock/v/<int:variant_id>/movements/", views_stock.stock_moves, name="stock_moves"),
    path("stock/v/<int:variant_id>/price/", views_rates.stock_price, name="stock_price"),
    path("stock/pick/", views_adjust.stock_pick, name="stock_pick"),
    path("purchases/", views_purchases.purchase_list, name="purchase_list"),
    path("purchases/new/", views_purchases.purchase_new, name="purchase_new"),
    path("purchases/find/", views_purchases.purchase_find, name="purchase_find"),
    path("purchases/line/", views_purchases.purchase_line, name="purchase_line"),
    path(
        "purchases/suppliers/",
        views_purchases.purchase_supplier_options,
        name="purchase_supplier_options",
    ),
    path(
        "purchases/credit-hint/",
        views_purchases.purchase_credit_hint,
        name="purchase_credit_hint",
    ),
    path("purchases/<int:purchase_id>/", views_purchases.purchase_detail, name="purchase_detail"),
    path("purchases/<int:purchase_id>/edit/", views_purchases.purchase_edit, name="purchase_edit"),
    path("purchases/<int:purchase_id>/void/", views_purchases.purchase_void, name="purchase_void"),
    path(
        "purchases/<int:purchase_id>/confirm/",
        views_purchases.purchase_confirm,
        name="purchase_confirm",
    ),
    path("purchases/<int:purchase_id>/pay/", views_payments.purchase_pay, name="purchase_pay"),
    path(
        "purchases/<int:purchase_id>/payments/<int:payment_id>/void/",
        views_payments.payment_void,
        name="payment_void",
    ),
    path("suppliers/", views_suppliers.supplier_list, name="supplier_list"),
    path("suppliers/new/", views_suppliers.supplier_new, name="supplier_new"),
    path("suppliers/quick/", views_suppliers.supplier_quick, name="supplier_quick"),
    path("suppliers/<int:supplier_id>/", views_suppliers.supplier_edit, name="supplier_edit"),
    path(
        "suppliers/<int:supplier_id>/active/",
        views_suppliers.supplier_active,
        name="supplier_active",
    ),
    path(
        "suppliers/<int:supplier_id>/pay/",
        views_supplier_pay.supplier_pay,
        name="supplier_pay",
    ),
    path(
        "suppliers/<int:supplier_id>/payments/<int:payment_id>/void/",
        views_supplier_pay.supplier_payment_void,
        name="supplier_payment_void",
    ),
    path(
        "suppliers/<int:supplier_id>/refund/",
        views_refunds.supplier_refund,
        name="supplier_refund",
    ),
    path(
        "suppliers/<int:supplier_id>/refunds/<int:refund_id>/void/",
        views_refunds.supplier_refund_void,
        name="supplier_refund_void",
    ),
    path(
        "suppliers/<int:supplier_id>/ledger/",
        views_supplier_ledger.supplier_ledger,
        name="supplier_ledger",
    ),
    path(
        "suppliers/<int:supplier_id>/ledger/doc/",
        views_supplier_ledger.supplier_ledger_doc,
        name="supplier_ledger_doc",
    ),
    path(
        "suppliers/<int:supplier_id>/ledger.pdf",
        views_supplier_ledger.supplier_ledger_pdf,
        name="supplier_ledger_pdf",
    ),
    path(
        "suppliers/<int:supplier_id>/ledger.xlsx",
        views_supplier_ledger.supplier_ledger_xlsx,
        name="supplier_ledger_xlsx",
    ),
    path(
        "reports/supplier-ledger/",
        views_supplier_ledger.supplier_ledger_pick,
        name="supplier_ledger_pick",
    ),
    path("reports/stock-ledger/", views_stock_ledger.stock_ledger, name="stock_ledger"),
    path("reports/stock-ledger/doc/", views_stock_ledger.stock_ledger_doc, name="stock_ledger_doc"),
    path("reports/stock-ledger.pdf", views_stock_ledger.stock_ledger_pdf, name="stock_ledger_pdf"),
    path(
        "reports/stock-ledger.xlsx",
        views_stock_ledger.stock_ledger_xlsx,
        name="stock_ledger_xlsx",
    ),
    path(
        "reports/stock-ledger/products/",
        views_stock_ledger.stock_ledger_products,
        name="stock_ledger_products",
    ),
    path("purchase-returns/", views_returns.purchase_return_list, name="purchase_return_list"),
    path("purchase-returns/new/", views_returns.purchase_return_new, name="purchase_return_new"),
    path("purchase-returns/lots/", views_returns.purchase_return_lots, name="purchase_return_lots"),
    path("purchase-returns/line/", views_returns.purchase_return_line, name="purchase_return_line"),
    path(
        "purchase-returns/suppliers/",
        views_returns.purchase_return_supplier_options,
        name="purchase_return_supplier_options",
    ),
    path(
        "purchase-returns/<int:return_id>/",
        views_returns.purchase_return_detail,
        name="purchase_return_detail",
    ),
    path(
        "purchase-returns/<int:return_id>/void/",
        views_returns.purchase_return_void,
        name="purchase_return_void",
    ),
    path("adjustments/", views_adjust.adjustment_list, name="adjustment_list"),
    path("adjustments/new/", views_adjust.adjustment_new, name="adjustment_new"),
    path("damaged/", views_damaged.damaged_list, name="damaged_list"),
    path("damaged/new/", views_damaged.damaged_new, name="damaged_new"),
    path(
        "damaged/<int:lot_id>/<slug:action>/",
        views_damaged.damaged_action,
        name="damaged_action",
    ),
]
