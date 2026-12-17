"""Customers routes (plan-008 section 7), spliced into portal.urls above the slug catch-all."""

from django.urls import URLPattern, URLResolver, path, re_path

from . import views

urlpatterns: list[URLPattern | URLResolver] = [
    path("customers/", views.customers_list, name="customers"),
    path("customers/<int:user_id>/", views.customer_detail, name="customer_detail"),
    re_path(
        r"^customers/(?P<user_id>\d+)/verified/(?P<action>grant|revoke)/$",
        views.customer_verified,
        name="customer_verified",
    ),
]
