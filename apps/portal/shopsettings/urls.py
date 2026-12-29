"""Settings routes (plan-017). Included above the `<slug:slug>/` catch-all in portal.urls."""

from django.urls import URLPattern, URLResolver, path

from . import views

urlpatterns: list[URLPattern | URLResolver] = [
    path("settings-shop/", views.settings_shop, name="settings_shop"),
    path("settings-shipping/", views.settings_shipping, name="settings_shipping"),
    path("settings-payments/", views.settings_payments, name="settings_payments"),
    path("settings-<str:section>/history/", views.settings_history, name="settings_history"),
    path("settings-<str:section>/help/", views.settings_help, name="settings_help"),
]
