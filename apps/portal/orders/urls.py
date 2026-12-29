"""Order routes (plan-008 section 7), spliced into portal.urls above the slug catch-all."""

from django.urls import URLPattern, URLResolver, path

from .. import converters  # noqa: F401  (registers the path converters)
from . import (
    views,
    views_actions,
    views_details,
    views_labels,
    views_owner,
    views_reports,
    views_tax_free,
)

urlpatterns: list[URLPattern | URLResolver] = [
    path("orders/", views.orders_list, name="orders"),
    path("orders/online-badge/", views.orders_online_badge, name="orders_online_badge"),
    path("orders/per-page/", views.orders_per_page_pref, name="orders_per_page_pref"),
    path("orders/tax-free/", views_tax_free.tax_free_report, name="tax_free_report"),
    path("orders/tax-free/doc/", views_tax_free.tax_free_doc, name="tax_free_doc"),
    path("orders/tax-free.pdf", views_tax_free.tax_free_pdf, name="tax_free_pdf"),
    path("orders/tax-free.xlsx", views_tax_free.tax_free_xlsx, name="tax_free_xlsx"),
    path("orders/<order_number:number>/", views.order_detail, name="order_detail"),
    path(
        "orders/<order_number:number>/tax-free/",
        views_tax_free.order_tax_free_add,
        name="order_tax_free_add",
    ),
    path(
        "orders/<order_number:number>/tax-free/state/",
        views_tax_free.order_tax_free_state,
        name="order_tax_free_state",
    ),
    path(
        "orders/<order_number:number>/details/",
        views_details.order_details,
        name="order_details",
    ),
    path("orders/<order_number:number>/act/", views_actions.order_act, name="order_act"),
    path(
        "orders/<order_number:number>/owner/<owner_action:action>/",
        views_owner.order_owner_action,
        name="order_owner_action",
    ),
    path("orders/<order_number:number>/label/", views_labels.order_label, name="order_label"),
    path(
        "orders/<order_number:number>/label/void/",
        views_labels.order_label_void,
        name="order_label_void",
    ),
    path(
        "orders/<order_number:number>/label/lookup/",
        views_labels.order_label_lookup,
        name="order_label_lookup",
    ),
    path(
        "orders/<order_number:number>/label.pdf",
        views_labels.order_label_pdf,
        name="order_label_pdf",
    ),
    path("orders/<order_number:number>/slip/", views_reports.order_slip, name="order_slip"),
    path(
        "orders/<order_number:number>/slip/doc/",
        views_reports.order_slip_doc,
        name="order_slip_doc",
    ),
    path(
        "orders/<order_number:number>/slip.pdf",
        views_reports.order_slip_pdf,
        name="order_slip_pdf",
    ),
    path(
        "orders/<order_number:number>/slip.xlsx",
        views_reports.order_slip_xlsx,
        name="order_slip_xlsx",
    ),
    path("orders/<order_number:number>/ticket/", views_reports.order_ticket, name="order_ticket"),
    path(
        "orders/<order_number:number>/ticket/doc/",
        views_reports.order_ticket_doc,
        name="order_ticket_doc",
    ),
    path(
        "orders/<order_number:number>/ticket/pdf/",
        views_reports.order_ticket_pdf,
        name="order_ticket_pdf",
    ),
    path(
        "orders/<order_number:number>/receipt/", views_reports.order_receipt, name="order_receipt"
    ),
    path(
        "orders/<order_number:number>/receipt/doc/",
        views_reports.order_receipt_doc,
        name="order_receipt_doc",
    ),
    path(
        "orders/<order_number:number>/receipt.pdf",
        views_reports.order_receipt_pdf,
        name="order_receipt_pdf",
    ),
    path(
        "orders/<order_number:number>/receipt.xlsx",
        views_reports.order_receipt_xlsx,
        name="order_receipt_xlsx",
    ),
]
