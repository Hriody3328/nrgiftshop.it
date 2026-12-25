"""plan-025: the packing slip and the receipt as viewer, document, PDF and Excel."""

# ruff: noqa: F403, F405, F811

import io
import re
from datetime import datetime

import pytest
from openpyxl import load_workbook

from apps.core.money import format_eur
from apps.marketing.selectors import mask_code
from apps.marketing.tests.conftest import make_coupon  # noqa: F401  (fixture)
from apps.orders.models import Order, OrderLine
from apps.orders.tests.factories import make_order, make_payment
from integrations.pdf.fake import FakePdfRenderer

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
REPORTS = ("order_slip", "order_receipt")
PREFIX = {"order_slip": "packing-slip", "order_receipt": "receipt"}
TAILS = ("", "_doc", "_pdf", "_xlsx")


@pytest.fixture
def gifted(stocked):
    order = new_c(stocked, qty=2)
    OrderLine.objects.filter(order=order).update(gift_wrap=True, gift_note="For Nonna, with love")
    return Order.objects.get(pk=order.pk)


def cells(response) -> list:
    book = load_workbook(io.BytesIO(response.content))
    return [c for row in book.active.iter_rows() for c in row if c.value is not None]


def values(response) -> list:
    return [c.value for c in cells(response)]


@pytest.mark.parametrize("name", [r + t for r in REPORTS for t in TAILS])
def test_roles_on_every_endpoint(name, client, customer, staff, owner, gifted):
    path = url_of(name, gifted)
    assert client.get(path).status_code == 302
    for user, status in ((customer, 403), (staff, 200), (owner, 200)):
        client.force_login(user)
        response = client.get(path)
        assert response.status_code == status
    assert {"no-store", "private"} <= set(response["Cache-Control"].split(", "))
    assert client.post(path).status_code == 405
    assert client.get(path.replace(gifted.number, "NR-2000-999999")).status_code == 404


@pytest.mark.parametrize("name", REPORTS)
def test_viewer_frames_the_document_and_downloads_are_not_boosted(name, staff_client, gifted):
    html = staff_client.get(url_of(name, gifted)).content.decode()
    assert f'src="{url_of(name + "_doc", gifted)}"' in html
    for tail in ("_pdf", "_xlsx"):
        target = url_of(name + tail, gifted)
        tag = next(p for p in html.split("<a ") if f'href="{target}"' in p).split(">")[0]
        assert 'hx-boost="false"' in tag and " download" not in tag
    assert "data-print-frame" in html and "print.js" in html
    assert f'href="{url_of("order_detail", gifted)}"' in html


@pytest.mark.parametrize("name", REPORTS)
def test_doc_is_frameable_and_has_no_script_style_or_link(name, staff_client, gifted):
    response = staff_client.get(url_of(name + "_doc", gifted))
    assert response["X-Frame-Options"] == "SAMEORIGIN"
    csp = response["Content-Security-Policy"]
    assert "frame-ancestors 'self'" in csp and "script-src 'none'" in csp
    html = response.content.decode()
    assert not re.search(r"<script|<style| style=| onclick=|<a ", html)
    assert "report-doc" in html and f"{gifted.number}</title>" in html


@pytest.mark.parametrize("name", REPORTS)
def test_pdf_renders_the_same_html_as_the_document(name, staff_client, gifted):
    html = staff_client.get(url_of(name + "_doc", gifted)).content.decode()
    FakePdfRenderer.reset()
    response = staff_client.get(url_of(name + "_pdf", gifted))
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == (
        f'attachment; filename="{PREFIX[name]}-{gifted.number}.pdf"'
    )
    assert FakePdfRenderer.rendered == [html]


def test_slip_has_no_prices_and_boxes_the_gift_note(staff_client, gifted):
    html = staff_client.get(url_of("order_slip_doc", gifted)).content.decode()
    assert "For Nonna, with love" in html and 'class="r-box"' in html and "Gift wrap" in html
    for line in OrderLine.objects.filter(order=gifted):
        assert f"{line.unit_price}" not in html.replace(" ", "")
    assert "€" not in html


def test_slip_xlsx_has_the_order_block_and_no_money(staff_client, gifted):
    response = staff_client.get(url_of("order_slip_xlsx", gifted))
    assert f"packing-slip-{gifted.number}.xlsx" in response["Content-Disposition"]
    found = cells(response)
    texts = [c.value for c in found]
    assert gifted.number in texts and "For Nonna, with love" in texts and "Qty" in texts
    assert any(isinstance(v, datetime) for v in texts)
    assert not any("€" in c.number_format for c in found)
    assert load_workbook(io.BytesIO(response.content)).active.freeze_panes is None


def test_receipt_totals_and_non_fiscal(staff_client, gifted):
    html = staff_client.get(url_of("order_receipt_doc", gifted)).content.decode()
    assert "Non-fiscal document" in html
    assert "For Nonna" not in html  # no gift notes on a receipt
    assert format_eur(gifted.total) in html


def test_receipt_xlsx_money_is_a_euro_number(staff_client, gifted):
    make_payment(gifted, amount=gifted.total)
    response = staff_client.get(url_of("order_receipt_xlsx", gifted))
    found = cells(response)
    texts = [c.value for c in found]
    assert {"Item", "Price", "Total", "Amount", "Non-fiscal document"} <= set(texts)
    assert "For Nonna, with love" not in texts
    money = [c for c in found if "€" in c.number_format]
    assert money and all(c.data_type == "n" for c in money)
    assert float(gifted.total) in [c.value for c in money]


def test_receipt_of_a_counter_sale(owner_client):
    order = make_order(number="NR-2000-000555", channel="store", status="delivered")
    for tail in TAILS:
        assert owner_client.get(url_of("order_receipt" + tail, order)).status_code == 200


@pytest.mark.parametrize("personal", [True, False])
def test_coupon_code_by_role_in_html_pdf_and_excel(
    personal, staff_client, owner_client, make_coupon
):
    code = "ZXQW7788KP" if personal else "NATALE10"
    own = {"personal": True, "recipients": ("anna@example.test",), "max_uses": 1}
    make_coupon(code, **(own if personal else {}))
    order = make_order(number="NR-2000-000556", coupon_code=code)  # frozen once placed
    for client, shown in (
        (owner_client, code),
        (staff_client, mask_code(code) if personal else code),
    ):
        html = client.get(url_of("order_receipt_doc", order)).content.decode()
        FakePdfRenderer.reset()
        client.get(url_of("order_receipt_pdf", order))
        sheet = values(client.get(url_of("order_receipt_xlsx", order)))
        assert shown in html and FakePdfRenderer.rendered == [html] and shown in sheet
        if shown != code:
            assert code not in html and code not in sheet
