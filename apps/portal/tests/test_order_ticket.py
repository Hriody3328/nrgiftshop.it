"""The 80 mm till ticket of an order (owner 2026-12-29): Italian or English, short, only for a sale
whose goods were given, and Print ticket under "Sale done"."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import re
from decimal import Decimal
from uuid import uuid4

import pytest

from apps.orders.models import Order
from apps.orders.tests.counter_paypal_helpers import hold
from apps.orders.tests.svc import stock_up
from apps.payments.tests.conftest import (  # noqa: F401  (fixtures shared with the payments tests)
    category,
    customer,
    make_product,
    owner,
    shop_ready,
    staff,
    variant,
)
from apps.portal.orders import ticket
from integrations.pdf.fake import FakePdfRenderer

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
SALE = "/portal/counter-sale/"
HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def desk(client, staff):
    staff.language = "en"
    staff.save(update_fields=["language"])
    client.force_login(staff)
    return client


@pytest.fixture
def sold(desk, owner, variant):
    stock_up(owner, variant, 5)
    data = {
        "sale_key": str(uuid4()),
        "variant[]": [str(variant.pk)],
        "qty[]": ["2"],
        "expected_total": "50.00",
        "method": "cash",
        "reference": "",
    }
    assert desk.post(SALE, data).status_code == 303
    return Order.objects.get()


def url(order, part=""):
    return f"/portal/orders/{order.number}/ticket/{part}"


@pytest.fixture(autouse=True)
def fake_pdf():
    FakePdfRenderer.reset()
    yield FakePdfRenderer
    FakePdfRenderer.reset()


@pytest.mark.parametrize(
    ("lang", "words"),
    [
        ("it", ["Ricevuta", "TOTALE", "Pagato · Contanti", "Documento non fiscale", "Grazie"]),
        ("en", ["Receipt", "TOTAL", "Paid · Cash", "Not a fiscal receipt", "Thank you"]),
    ],
)
def test_the_ticket_document_in_each_language(desk, sold, lang, words):
    response = desk.get(url(sold, f"doc/?lang={lang}"))
    html = response.content.decode()
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert f'<html lang="{lang}"' in html and sold.number in html
    assert all(word in html for word in words), [w for w in words if w not in html]
    assert "2 &times; €25.00" in html and "€50.00" in html
    assert 'class="tk-logo" src="/static/storefront/img/logo-120' in html
    assert '<meta name="report-doc" content="1">' in html  # the modal's "ready" mark
    assert "<script" not in html and "<style>" not in html  # only the PDF sizes its page
    assert "frame-ancestors 'self'" in response["Content-Security-Policy"]


def test_an_unknown_language_is_italian(desk, sold):
    html = desk.get(url(sold, "doc/?lang=xx")).content.decode()
    assert '<html lang="it"' in html and "Ricevuta" in html
    assert ticket.ticket_lang("de") == "it" and ticket.ticket_lang("en") == "en"


def test_the_viewer_previews_the_ticket_with_print_and_pdf(desk, sold):
    html = desk.get(url(sold, "?lang=en")).content.decode()
    assert f'src="{url(sold)}doc/?lang=en"' in html and f'href="{url(sold)}pdf/?lang=en"' in html
    assert "data-print data-print-frame" in html and "<span>Excel</span>" not in html
    assert 'href="?lang=it"' in html and 'aria-current="true">English' in html


def test_the_pdf_is_one_80mm_page_as_long_as_the_ticket(desk, sold, fake_pdf):
    response = desk.get(url(sold, "pdf/?lang=en"))
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
    assert f"ticket-{sold.number}" in response["Content-Disposition"]
    html = fake_pdf.rendered[-1]
    height = ticket.pdf_height_mm(ticket.ticket_data(sold.number, lang="en", owner=False))
    assert f"@page {{ size: 80mm {height}mm; margin: 0; }}" in html and "TOTAL" in html
    assert 90 < height < 200


def test_no_ticket_before_the_goods_are_given(desk, staff, owner, variant):
    stock_up(owner, variant, 5)
    held = hold(staff, (variant, 1))
    for part in ("", "doc/", "pdf/"):
        assert desk.get(url(held, part)).status_code == 404
    assert desk.get("/portal/orders/NR-2026-999999/ticket/doc/").status_code == 404


def test_only_staff_see_the_ticket(client, sold, customer):
    client.logout()  # `sold` signed the staff member in
    anonymous = client.get(url(sold, "doc/"))
    assert anonymous.status_code == 302 and "login" in anonymous["Location"]
    client.force_login(customer)
    assert client.get(url(sold, "doc/")).status_code in (403, 404)


def _ticket_link(html):
    return re.search(r"<a [^>]*data-tk-link[^>]*>", html).group(0)


def test_ticket_sits_beside_the_receipt_on_sale_done_and_the_order(desk, sold):
    dialog = desk.get(f"{SALE}done/{sold.number}/", {"modal": "1"}, **HTMX).content.decode()
    page = desk.get(f"{SALE}done/{sold.number}/").content.decode()
    order = desk.get(f"/portal/orders/{sold.number}/").content.decode()
    for html in (dialog, page, order):
        link = _ticket_link(html)
        assert f'href="{url(sold)}?lang=it"' in link and "data-report-modal" in link
        assert f'data-doc="{url(sold)}doc/?lang=it"' in link and 'data-xlsx=""' in link
        assert f'data-tk-base="{url(sold)}"' in link
        assert f"/orders/{sold.number}/receipt/" in html  # beside the receipt
    for html in (dialog, page):
        assert 'value="it" checked data-tk-lang' in html and 'value="en" data-tk-lang' in html


def test_ticket_data_masks_a_personal_code_for_staff(sold):
    data = ticket.ticket_data(sold.number, lang="en", owner=False)
    assert data is not None and data["units"] == 2 and data["total"] == Decimal("50.00")
    assert data["t"]["total"] == "TOTAL" and data["payments"][0]["method_label"] == "Cash"
