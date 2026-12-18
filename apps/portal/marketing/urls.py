"""Coupons routes (plan-011), spliced into portal.urls above the slug catch-all. The literal
paths come before the `<int:coupon_id>` ones."""

from django.urls import URLPattern, URLResolver, path

from .. import converters  # noqa: F401  (registers the path converters)
from . import views, views_preview, views_sorry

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
]
