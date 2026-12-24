"""Coupons routes (plan-011), spliced into portal.urls above the slug catch-all. The literal
paths come before the `<int:coupon_id>` ones."""

from django.urls import URLPattern, URLResolver, path

from .. import converters  # noqa: F401  (registers the path converters)
from . import views, views_offer_preview, views_offers, views_preview, views_sorry

urlpatterns: list[URLPattern | URLResolver] = [
    path("coupons/", views.coupons_list, name="coupons"),
    path("coupons/per-page/", views.coupons_per_page_pref, name="coupons_per_page_pref"),
    path("coupons/new/", views.coupon_new, name="coupon_new"),
    path("coupons/preview/", views_preview.coupon_preview, name="coupon_preview"),
    path("coupons/generate-code/", views_preview.coupon_generate_code, name="coupon_generate_code"),
    path("coupons/products/", views_preview.coupon_products, name="coupon_products"),
    path("coupons/sorry/<order_number:number>/", views_sorry.coupon_sorry, name="coupon_sorry"),
    path("coupons/<int:coupon_id>/", views.coupon_detail, name="coupon_detail"),
    path("coupons/<int:coupon_id>/edit/", views.coupon_edit, name="coupon_edit"),
    path("coupons/<int:coupon_id>/pause/", views.coupon_pause, name="coupon_pause"),
    path("coupons/<int:coupon_id>/resume/", views.coupon_resume, name="coupon_resume"),
    path("coupons/<int:coupon_id>/end/", views.coupon_end, name="coupon_end"),
    # offers (plan-010): the literal paths before the `<int:offer_id>` ones
    path("offers/", views_offers.offers_list, name="offers"),
    path("offers/per-page/", views_offers.offers_per_page_pref, name="offers_per_page_pref"),
    path("offers/new/", views_offers.offer_new, name="offer_new"),
    path("offers/preview/", views_offer_preview.offer_preview, name="offer_preview"),
    path("offers/products/", views_offer_preview.offer_products, name="offer_products"),
    path(
        "offers/lines/product/<int:product_id>/",
        views_offer_preview.offer_product_lines,
        name="offer_product_lines",
    ),
    path(
        "offers/lines/category/<int:category_id>/",
        views_offer_preview.offer_category_lines,
        name="offer_category_lines",
    ),
    path(
        "offers/lines/category/",
        views_offer_preview.offer_category_lines,
        name="offer_category_pick",
    ),
    path("offers/<int:offer_id>/", views_offers.offer_detail, name="offer_detail"),
    path("offers/<int:offer_id>/edit/", views_offers.offer_edit, name="offer_edit"),
    path("offers/<int:offer_id>/end/", views_offers.offer_end, name="offer_end"),
    path("offers/<int:offer_id>/delete/", views_offers.offer_delete, name="offer_delete"),
]
