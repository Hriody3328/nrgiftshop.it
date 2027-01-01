# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-012 slice B: the customer's return page, the order page's card, and who may open them."""

import re
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.orders.models import CustomerReturn, Order
from apps.orders.services.returns import reject_return
from apps.orders.tests.conftest import category, make_product, owner, shop_ready, staff, variant
from apps.orders.tests.return_helpers import delivered_online, line_of, not_returnable
from apps.orders.tests.svc import make_customer
from apps.storefront.tests.account_helpers import INLINE_SCRIPT, STYLE_ATTR, _account_env, u

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def mine(owner, staff, variant):
    order = delivered_online(owner, staff, variant, qty=3)
    if order.user_id is None:
        Order.objects.filter(pk=order.pk).update(user=make_customer())
        order.refresh_from_db()
    return order


def fields(html):
    return dict(re.findall(r'name="(entry_key)" value="([^"]+)"', html))


def post(client, order, qty="1", reason="changed_mind", key=None, **kw):
    url = u("order_return_request", order.number)
    key = key or fields(client.get(url).text).get("entry_key", "")
    data = {"entry_key": key, f"qty_{line_of(order).pk}": qty, "reason": reason, **kw}
    return client.post(url, data)


def test_ask_from_the_order_page(client, mine):
    client.force_login(mine.user)
    page = client.get(u("order", mine.number)).text
    url = u("order_return_request", mine.number)
    assert url in page and "You can return items until" in page
    form = client.get(url)
    assert form.status_code == 200 and "no-store" in form["Cache-Control"]
    assert '<option value="1" selected>' in form.text  # one product: starts at 1 piece
    assert not INLINE_SCRIPT.search(form.text) and not STYLE_ATTR.search(form.text)
    done = post(client, mine, qty="2", note="too big")
    ret = CustomerReturn.objects.get()
    assert done.status_code == 303 and done["Location"] == u("order", mine.number)
    assert (ret.origin, ret.customer_note, ret.lines.get().qty) == ("customer", "too big", 2)
    after = client.get(u("order", mine.number)).text
    assert ret.number in after and "Request received" in after and url not in after
    # the page is closed now: it says so on the order page
    assert client.get(url)["Location"] == u("order", mine.number)


def test_a_double_tap_makes_one_return(client, mine):
    client.force_login(mine.user)
    key = fields(client.get(u("order_return_request", mine.number)).text)["entry_key"]
    assert post(client, mine, key=key).status_code == 303
    assert post(client, mine, key=key).status_code == 303
    assert CustomerReturn.objects.count() == 1


def test_mistakes_keep_what_was_typed(client, mine):
    client.force_login(mine.user)
    nothing = post(client, mine, qty="0", note="keep me")
    assert nothing.status_code == 422
    assert "Choose at least one item to return." in nothing.text and "keep me" in nothing.text
    assert post(client, mine, reason="").status_code == 422
    assert post(client, mine, qty="9").status_code == 422
    assert post(client, mine, qty="x").status_code == 422
    assert post(client, mine, key="x").status_code == 422
    assert not CustomerReturn.objects.exists()


def test_who_may_open_it(client, mine, staff):
    url = u("order_return_request", mine.number)
    assert u("login") in client.get(url)["Location"]
    client.force_login(make_customer())
    assert client.get(url).status_code == 404 and client.post(url, {}).status_code == 404
    client.force_login(staff)
    assert client.get(url).status_code == 302
    assert not CustomerReturn.objects.exists()


def test_closed_outside_the_window_and_for_perishables(client, mine):
    client.force_login(mine.user)
    url = u("order_return_request", mine.number)
    not_returnable(line_of(mine).variant)
    assert client.get(url).status_code == 303
    assert url not in client.get(u("order", mine.number)).text
    line_of(mine).variant.product.__class__.objects.update(returnable=True)
    Order.objects.filter(pk=mine.pk).update(delivered_at=timezone.now() - timedelta(days=90))
    assert client.get(url).status_code == 303


def test_a_refusal_is_shown_with_its_reason(client, mine, owner):
    client.force_login(mine.user)
    post(client, mine)
    ret = CustomerReturn.objects.get()
    reject_return(ret.pk, actor=owner, reason="It was <used>", expected_status="requested")
    page = client.get(u("order", mine.number)).text
    assert "Not accepted" in page and "It was &lt;used&gt;" in page
    assert u("order_return_request", mine.number) in page  # may ask again


def test_five_an_hour(client, mine):
    client.force_login(mine.user)
    for _ in range(7):  # mistakes are free
        assert post(client, mine, qty="0").status_code == 422
    key = str(uuid.uuid4())
    codes = [post(client, mine, qty="1", key=key).status_code for _ in range(6)]
    assert codes == [303] * 5 + [429]


def test_too_late_is_not_called_already_open(client, mine):
    client.force_login(mine.user)
    Order.objects.filter(pk=mine.pk).update(delivered_at=timezone.now() - timedelta(days=90))
    url = u("order_return_request", mine.number)
    page = client.post(url, {"entry_key": str(uuid.uuid4())}, follow=True).text
    assert "A return cannot be asked for this order here" in page
    assert "already open" not in page


def test_the_italian_page(client, mine):
    client.force_login(mine.user)
    url = u("order_return_request", mine.number, lang="it")
    assert url.endswith(f"/ordine/{mine.number}/reso/")
    html = client.get(url).text
    for text in ("Restituisci articoli", "Cosa vuoi restituire?", "Ho cambiato idea"):
        assert text in html
    for english in ("Return items", "What do you want", "I changed my mind", "Send the request"):
        assert english not in html
