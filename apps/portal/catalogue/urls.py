"""Catalogue portal routes (plan-002). Included above the `<slug:slug>/` catch-all in portal.urls.

Specific routes come before `products/<int:product_id>/` so they are never read as an id.
"""

from django.urls import URLPattern, URLResolver, path

from .views import bulk, parts, price_report, products, taxonomy

P = "products/<int:product_id>/"

urlpatterns: list[URLPattern | URLResolver] = [
    path("products/", products.product_list, name="product_list"),
    path("products/view/", products.product_view_pref, name="product_view_pref"),
    path("products/per-page/", products.product_per_page_pref, name="product_per_page_pref"),
    path("products/export.xlsx", products.product_export, name="product_export"),
    path("products/bulk/", bulk.product_bulk, name="product_bulk"),
    path("products/bulk/price/", bulk.product_bulk_price, name="product_bulk_price"),
    path("products/new/", products.product_new, name="product_new"),
    path("products/new/preview/", products.product_new_preview, name="product_new_preview"),
    path(P + "preview/", products.product_preview, name="product_preview"),
    path(P, products.product_edit, name="product_edit"),
    path(P + "active/", products.product_active, name="product_active"),
    path(P + "duplicate/", products.product_duplicate, name="product_duplicate"),
    path(P + "delete/", products.product_delete, name="product_delete"),
    path(P + "history/", products.product_history, name="product_history"),
    path(P + "prices/", price_report.product_prices, name="product_prices"),
    path("reports/price-changes/", price_report.price_changes, name="price_changes"),
    path("reports/price-changes/doc/", price_report.price_changes_doc, name="price_changes_doc"),
    path("reports/price-changes.pdf", price_report.price_changes_pdf, name="price_changes_pdf"),
    path("reports/price-changes.xlsx", price_report.price_changes_xlsx, name="price_changes_xlsx"),
    path(P + "images/", parts.product_image_add, name="product_image_add"),
    path(P + "images/<int:image_id>/", parts.product_image_edit, name="product_image_edit"),
    path(
        P + "images/<int:image_id>/delete/", parts.product_image_delete, name="product_image_delete"
    ),
    path(P + "options/", parts.product_option_add, name="product_option_add"),
    path(P + "options/<int:option_id>/", parts.product_option_edit, name="product_option_edit"),
    path(
        P + "options/<int:option_id>/delete/",
        parts.product_option_delete,
        name="product_option_delete",
    ),
    path(
        P + "options/<int:option_id>/values/<int:value_id>/delete/",
        parts.product_value_delete,
        name="product_value_delete",
    ),
    path(
        P + "variants/generate/", parts.product_variants_generate, name="product_variants_generate"
    ),
    path(P + "variants/new/", parts.product_variant_new, name="product_variant_new"),
    path(P + "variants/<int:variant_id>/", parts.product_variant_edit, name="product_variant_edit"),
    path(
        P + "variants/<int:variant_id>/default/",
        parts.product_variant_default,
        name="product_variant_default",
    ),
    path(
        P + "variants/<int:variant_id>/delete/",
        parts.product_variant_delete,
        name="product_variant_delete",
    ),
    path("categories/", taxonomy.taxonomy_list, name="taxonomy_list"),
    path("categories/<str:kind>/new/", taxonomy.taxonomy_new, name="taxonomy_new"),
    path("categories/<str:kind>/<int:term_id>/", taxonomy.taxonomy_edit, name="taxonomy_edit"),
    path("categories/<str:kind>/<int:term_id>/move/", taxonomy.taxonomy_move, name="taxonomy_move"),
    path(
        "categories/<str:kind>/<int:term_id>/delete/",
        taxonomy.taxonomy_delete,
        name="taxonomy_delete",
    ),
]
