"""Deliveries, record-payment and counter-sale routes (plan-008 A4). Every view needs owner or
staff; the customer search of the counter sale is owner only."""

from django.urls import URLPattern, URLResolver, path

from .. import converters  # noqa: F401  (registers the path converters)
from . import views_counter, views_counter_paypal, views_deliveries, views_record

urlpatterns: list[URLPattern | URLResolver] = [
    path("deliveries/", views_deliveries.deliveries_page, name="deliveries"),
    path("deliveries/out/", views_deliveries.deliveries_out, name="deliveries_out"),
    path("record-payment/", views_record.record_payment, name="record_payment"),
    path("counter-sale/", views_counter.counter_sale, name="counter_sale"),
    path("counter-sale/find/", views_counter.counter_find, name="counter_find"),
    path("counter-sale/quote/", views_counter.counter_quote_view, name="counter_quote"),
    path("counter-sale/customers/", views_counter.counter_customers, name="counter_customers"),
    path("counter-sale/extras/", views_counter.counter_extras, name="counter_extras"),
    path(
        "counter-sale/extras/link/",
        views_counter.counter_extras_link,
        name="counter_extras_link",
    ),
    path(
        "counter-sale/done/<order_number:number>/",
        views_counter.counter_done,
        name="counter_done",
    ),
    path(
        "counter-sale/paypal/<order_number:number>/",
        views_counter_paypal.paypal_page,
        name="counter_paypal",
    ),
    path(
        "counter-sale/paypal/<order_number:number>/qr/",
        views_counter_paypal.paypal_qr,
        name="counter_paypal_qr",
    ),
    path(
        "counter-sale/paypal/<order_number:number>/status/",
        views_counter_paypal.paypal_status,
        name="counter_paypal_status",
    ),
    path(
        "counter-sale/paypal/<order_number:number>/check/",
        views_counter_paypal.paypal_check,
        name="counter_paypal_check",
    ),
    path(
        "counter-sale/paypal/<order_number:number>/switch/",
        views_counter_paypal.paypal_switch,
        name="counter_paypal_switch",
    ),
    path(
        "counter-sale/paypal/<order_number:number>/cancel/",
        views_counter_paypal.paypal_cancel,
        name="counter_paypal_cancel",
    ),
]
