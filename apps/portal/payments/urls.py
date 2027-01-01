"""Money routes (plan-006 WP7). Included above the `<slug:slug>/` catch-all in portal.urls."""

from django.urls import URLPattern, URLResolver, path

from . import views

urlpatterns: list[URLPattern | URLResolver] = [
    path("payments/review/", views.review_list, name="payments_review"),
    path("payments/orders/<str:number>/", views.order_money, name="payments_order"),
    path("payments/orders/<str:number>/open/", views.order_money_open, name="payments_order_open"),
    path("payments/orders/<str:number>/collect/", views.collect, name="payments_collect"),
    path(
        "payments/orders/<str:number>/collect/status/",
        views.collect_status,
        name="payments_collect_status",
    ),
]
