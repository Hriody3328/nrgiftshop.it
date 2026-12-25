"""Return routes (plan-012 "URL contract"), spliced into portal.urls above the slug catch-all."""

from django.urls import URLPattern, URLResolver, path

from .. import converters  # noqa: F401  (registers the path converters)
from . import views, views_new, views_refund, views_steps

ONE = "returns/<return_number:number>/"

urlpatterns: list[URLPattern | URLResolver] = [
    path("returns/", views.return_list, name="return_list"),
    path("returns/new/", views_new.return_new, name="return_new"),
    path("returns/new/lines/", views_new.return_order_lines, name="return_order_lines"),
    path(ONE, views.return_detail, name="return_detail"),
    path(f"{ONE}approve/", views_steps.return_approve, name="return_approve"),
    path(f"{ONE}reject/", views_steps.return_reject, name="return_reject"),
    path(f"{ONE}receive/", views_steps.return_receive, name="return_receive"),
    path(f"{ONE}close/", views_steps.return_close, name="return_close"),
    path(f"{ONE}refund/", views_refund.return_refund, name="return_refund"),
    path(
        f"{ONE}parts/<int:part_id>/retry/",
        views_refund.return_part_retry,
        name="return_part_retry",
    ),
    path(
        f"{ONE}parts/<int:part_id>/drop/",
        views_refund.return_part_drop,
        name="return_part_drop",
    ),
]
