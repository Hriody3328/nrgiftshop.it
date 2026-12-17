"""Order routes (plan-008 section 7), spliced into portal.urls above the slug catch-all."""

from django.urls import URLPattern, URLResolver, path

from .. import converters  # noqa: F401  (registers the path converters)
from . import views, views_actions, views_owner

urlpatterns: list[URLPattern | URLResolver] = [
    path("orders/", views.orders_list, name="orders"),
    path("orders/per-page/", views.orders_per_page_pref, name="orders_per_page_pref"),
    path("orders/<order_number:number>/", views.order_detail, name="order_detail"),
    path("orders/<order_number:number>/act/", views_actions.order_act, name="order_act"),
    path(
        "orders/<order_number:number>/owner/<owner_action:action>/",
        views_owner.order_owner_action,
        name="order_owner_action",
    ),
    path("orders/<order_number:number>/slip/", views.order_slip, name="order_slip"),
    path("orders/<order_number:number>/receipt/", views.order_receipt, name="order_receipt"),
]
