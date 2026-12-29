"""plan-025 change 1: the packing slip and the receipt open in the report modal. The links carry the
report's URLs, the portal base holds one dialog, and the viewer pages stay for a new tab."""

# ruff: noqa: F403, F405

import re
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.orders.tests.factories import make_order, make_payment

from .orders_fixtures import *

pytestmark = pytest.mark.django_db


def _links(html: str) -> dict[str, str]:
    """Each modal link's tag by the report it opens (its data-kind)."""
    tags = re.findall(r"<a\b[^>]*\bdata-report-modal\b[^>]*>", html)
    return {re.search(r'data-kind="([^"]*)"', tag).group(1): tag for tag in tags}


def _expect_link(tag: str, number: str, name: str) -> None:
    kwargs = {"number": number}
    assert f'href="{reverse(f"portal:{name}", kwargs=kwargs)}"' in tag
    for tail, attr in (("_doc", "data-doc"), ("_pdf", "data-pdf"), ("_xlsx", "data-xlsx")):
        assert f'{attr}="{reverse(f"portal:{name}{tail}", kwargs=kwargs)}"' in tag, attr
    assert f'data-ref="{number}"' in tag and 'aria-haspopup="dialog"' in tag


def test_the_order_page_opens_both_reports_in_the_modal(staff_client, stocked):
    order = new_c(stocked)
    html = staff_client.get(url_of("order_detail", order)).content.decode()
    links = _links(html)
    assert set(links) == {"Packing slip", "Receipt", "Ticket"}  # Ticket: test_order_ticket.py
    _expect_link(links["Packing slip"], order.number, "order_slip")
    _expect_link(links["Receipt"], order.number, "order_receipt")
    assert 'aria-label="Packing slip"' in links["Packing slip"]  # its text is hidden on phones


def test_the_counter_done_page_opens_the_receipt_in_the_modal(staff_client):
    order = make_order(
        number="NR-2001-000777",
        channel="store",
        status="delivered",
        email=None,
        delivery_method=None,
        payment_option=None,
        subtotal=Decimal("20.00"),
        shipping_fee=Decimal("0.00"),
        delivered_at=timezone.now(),
    )
    make_payment(order, amount=order.total)
    html = staff_client.get(reverse("portal:counter_done", kwargs={"number": order.number}))
    links = _links(html.content.decode())
    assert set(links) == {"Receipt", "Ticket"}  # Ticket: test_order_ticket.py
    _expect_link(links["Receipt"], order.number, "order_receipt")


def test_the_base_holds_one_dialog_that_runs_nothing_inline(staff_client, client):
    html = staff_client.get("/portal/").content.decode()
    assert html.count('<dialog class="rm" id="report-modal"') == 1
    dialog = re.search(r"<dialog\b.*?</dialog>", html, re.S).group(0)
    assert "<iframe" not in dialog  # made on open, so nothing loads in the background
    assert (
        "<script" not in dialog
        and " style=" not in dialog
        and " on" not in re.sub(r'"[^"]*"', '""', dialog)
    )
    for attr in ("data-rm-pdf", "data-rm-xlsx", "data-rm-page"):
        (tag,) = re.findall(rf"<a\b[^>]*\b{attr}\b[^>]*>", dialog)
        assert 'hx-boost="false"' in tag, attr
    assert "report-modal.js" in html and "reports.css" in html
    assert "report-modal" not in client.get("/portal/login/").content.decode()  # no nav, no modal


def test_the_viewer_page_is_still_there_for_a_new_tab(staff_client, stocked):
    order = new_c(stocked)
    html = staff_client.get(url_of("order_receipt", order)).content.decode()
    assert re.search(r'<iframe id="r-frame"[^>]*src="[^"]*/receipt/doc/"', html)
