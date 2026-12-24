# ruff: noqa: F401, F811, RUF001  (imported fixtures; the multiplication sign in the cart rows)
"""plan-010 OF-C: offer lines in the cart drawer, cart page and checkout summary (F4, F5, F6)."""

from decimal import Decimal

import pytest
from django.test import Client

from apps.marketing.tests.offer_helpers import line, make_offer
from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.orders.tests.svc import stock_up
from apps.storefront.tests.test_checkout_views import _env, cart_for, u

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]

HX = {"HX-Request": "true"}
D = Decimal


@pytest.fixture
def stocked(owner, make_product):
    item = make_product("Rosa").variants.get()  # 25.00
    stock_up(owner, item, 20)
    return item


def list_html(html: str) -> str:
    return html.split('class="cl-list"')[1].split("</ul>\n")[0] if "cl-list" in html else html


def test_unsplit_offer_line_shows_the_struck_price_and_the_offer_tag(client, owner, stocked):
    make_offer(owner, line(stocked, qty=5, value="20"))
    cart_for(client, stocked, qty=2)
    html = client.get(u("cart")).text
    assert '<s>€25.00</s> <b>€20.00</b> <em class="otag">Offer</em>' in html
    assert "cl-parts" not in html and "cl-note" not in html
    assert "€40.00" in html  # line total


def test_split_line_shows_both_parts_and_the_left_note(client, owner, stocked):
    make_offer(owner, line(stocked, qty=2, value="20"))
    cart_for(client, stocked, qty=3)
    html = client.get(u("cart")).text
    assert '<ul class="cl-parts">' in html
    assert '2 × <s>€25.00</s> <b>€20.00</b> <em class="otag">Offer</em>' in html
    assert "1 × <b>€25.00</b>" in html
    assert "Offer price applies to 2 units (all that are left)." in html
    assert "3 × €20.00" not in html and "3 × <b>€20.00" not in html
    assert "€65.00" in html  # 2 x 20 + 1 x 25


def test_split_by_the_per_order_maximum_has_its_own_note(client, owner, stocked):
    make_offer(owner, line(stocked, qty=10, value="20"), max_qty_per_order=1)
    cart_for(client, stocked, qty=3)
    html = client.get(u("cart")).text
    assert "Offer price applies to the first 1 unit per order." in html
    assert "1 × <s>€25.00</s> <b>€20.00</b>" in html and "2 × <b>€25.00</b>" in html


def test_drawer_fragment_shows_the_parts(client, owner, stocked):
    make_offer(owner, line(stocked, qty=2))
    cart_for(client, stocked, qty=3)
    html = client.get(u("cart"), headers=HX).text
    assert "<html" not in html and "cl-parts" in html and "Offer price applies" in html


def test_italian_cart_shows_the_parts(client, owner, stocked):
    make_offer(owner, line(stocked, qty=2))
    cart_for(client, stocked, qty=3)
    html = client.get(u("cart", lang="it")).text
    assert '<ul class="cl-parts">' in html and "2 × <s>€25.00</s>" in html


def test_summary_counts_the_offer_savings(client, owner, stocked):
    make_offer(owner, line(stocked, qty=2, value="20"))
    cart_for(client, stocked, qty=3)
    html = client.get(u("cart")).text
    assert "You save" in html and "€10.00" in html  # 2 x (25 - 20)


def test_checkout_summary_shows_both_parts_and_the_note(client, owner, stocked):
    make_offer(owner, line(stocked, qty=2, value="20"))
    cart_for(client, stocked, qty=3)
    html = client.get(u("checkout")).text
    box = html.split('class="co-lines"')[1].split("</ul>")[0]
    assert "2 × <s>€25.00</s> <b>€20.00</b>" in box and "1 × <b>€25.00</b>" in box
    assert "Offer price applies to 2 units (all that are left)." in box
    assert "<ul" not in box.split("<li", 1)[1]  # inline elements only inside the row
    assert "3 × €20.00" not in box
    assert "€65.00" in box


def test_checkout_unsplit_offer_line(client, owner, stocked):
    make_offer(owner, line(stocked, qty=5, value="20"))
    cart_for(client, stocked, qty=2)
    box = client.get(u("checkout")).text.split('class="co-lines"')[1].split("</ul>")[0]
    assert '2 × <s>€25.00</s> €20.00 <em class="otag">Offer</em>' in box


def test_offer_that_ended_gives_normal_rows(client, owner, stocked):
    offer = make_offer(owner, line(stocked, qty=2))
    cart_for(client, stocked, qty=3)
    from apps.marketing.models import OfferLine

    OfferLine.objects.filter(offer=offer).update(sold_qty=2)
    html = client.get(u("cart")).text
    assert "cl-parts" not in html and "otag" not in html and "3 ×" not in html
    assert "<b>€25.00</b>" in html


def test_cart_page_costs_few_more_queries_with_an_offer(client, owner, stocked):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    cart_for(client, stocked, qty=3)
    client.get(u("cart"))  # warm
    with CaptureQueriesContext(connection) as plain:
        assert client.get(u("cart")).status_code == 200
    make_offer(owner, line(stocked, qty=2))
    with CaptureQueriesContext(connection) as offered:
        assert client.get(u("cart")).status_code == 200
    # the active-offers read for the menu dot, plus the offer facts of the quote
    assert len(offered) - len(plain) <= 2
