"""plan-024 §7 / §8: the PayPal QR pages of the portal: the counter sale POST, the sale's page,
QR, status poll, payment check, switch and cancel, and what the rest of the portal shows about an
unpaid sale."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import re
from datetime import timedelta
from decimal import Decimal
from unittest import mock
from uuid import uuid4

import pytest
from django.db.models import F
from django.utils import timezone

from apps.core import ratelimit
from apps.orders import portal_selectors
from apps.orders.models import Order, OrderStatus, Payment
from apps.orders.services import counter_paypal, lifecycle, pay_token
from apps.orders.tests.counter_paypal_helpers import PayPalHooks, capture, hold
from apps.orders.tests.svc import stock_up
from apps.payments.services import reconcile
from apps.payments.tests.conftest import (  # noqa: F401  (fixtures shared with the payments tests)
    category,
    customer,
    fake_paypal,
    make_product,
    owner,
    shop_ready,
    staff,
    variant,
    variant2,
)
from apps.portal.orders import formage
from apps.portal.sales import views_counter_paypal
from apps.portal.tests.test_money_panel_manual import form_fields
from apps.portal.tests.test_payments_portal import reauth
from apps.stock.models import VariantStock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal
SALE = "/portal/counter-sale/"
HTMX = {"HTTP_HX_REQUEST": "true"}


class _NotAtomic:
    """The limiter refuses to run in a transaction; a test is always inside one."""

    in_atomic_block = False

    def __init__(self, real):
        self.real = real

    def cursor(self):
        return self.real.cursor()


@pytest.fixture(autouse=True)
def limiter(monkeypatch):
    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))


@pytest.fixture(autouse=True)
def english(owner, staff):
    for user in (owner, staff):
        user.language = "en"
        user.save(update_fields=["language"])


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 5)
    return variant


@pytest.fixture
def desk(client, staff):
    client.force_login(staff)
    return client


@pytest.fixture
def boss(client, owner):
    client.force_login(owner)
    return client


@pytest.fixture
def busy():
    hooks = PayPalHooks()
    yield hooks
    hooks.close()


@pytest.fixture
def held(staff, stocked):
    return hold(staff, (stocked, 2))


def url(order, part=""):
    return f"{SALE}paypal/{order.number}/{part}"


def sale_post(variant, qty=2, **extra):
    data = {
        "sale_key": str(uuid4()),
        "variant[]": [str(variant.pk)],
        "qty[]": [str(qty)],
        "expected_total": f"{D('25.00') * qty:.2f}",
        "method": "paypal",
        "reference": "",
    }
    data.update(extra)
    return data


def paid_sale(order):
    capture(order)
    order.refresh_from_db()
    return order


def set_left(order, **delta):
    order.expires_at = timezone.now() + timedelta(**delta)
    order.save(update_fields=["expires_at"])


def shown(desk, order):
    """The first QR, as the page's `load` asks for it."""
    return desk.post(url(order, "qr/"), {"first": "1"}, **HTMX)


# --- the counter sale ----------------------------------------------------------------------------
def test_option_is_offered_only_when_paypal_is_ready(desk, settings):
    html = desk.get(SALE).content.decode()
    assert 'value="paypal"' in html and "Show PayPal QR" in html
    settings.PAYPAL_MERCHANT_ID = ""
    html = desk.get(SALE).content.decode()
    assert "paypal" not in html.lower()


def test_forged_post_without_configuration_creates_nothing(desk, stocked, settings):
    settings.PAYPAL_MERCHANT_ID = ""
    response = desk.post(SALE, sale_post(stocked))
    assert response.status_code == 422
    assert not Order.objects.exists()


def test_paypal_post_holds_and_opens_the_page(desk, stocked):
    data = sale_post(stocked)
    response = desk.post(SALE, data)
    order = Order.objects.get()
    assert response.status_code == 303 and response["Location"] == url(order)
    assert order.status == OrderStatus.NEW and order.delivered_at is None
    assert not Payment.objects.exists() and not order.pay_token_hash
    replay = desk.post(SALE, {**data, "method": "cash"})
    assert replay.status_code == 303 and replay["Location"] == url(order)
    assert Order.objects.count() == 1


def test_short_stock_and_price_change_keep_the_basket(desk, stocked):
    short = desk.post(SALE, sale_post(stocked, qty=6))
    assert short.status_code == 409 and 'name="qty[]" value="6"' in short.content.decode()
    price = desk.post(SALE, sale_post(stocked, expected_total="1.00"))
    assert price.status_code == 409 and 'name="qty[]" value="2"' in price.content.decode()
    assert not Order.objects.exists()


@pytest.mark.parametrize("method", ["cash", "card_terminal", "bank_transfer", "paypal"])
def test_a_waiting_sale_blocks_a_second_one(desk, held, stocked, method):
    html = desk.get(SALE).content.decode()
    assert "You have a sale waiting for PayPal" in html and url(held) in html
    assert url(held, "cancel/") in html
    post = sale_post(stocked, qty=1, method=method, reference=f"R-{method}")
    response = desk.post(SALE, post)
    assert response.status_code == 409 and held.number in response.content.decode()
    assert 'name="qty[]" value="1"' in response.content.decode()
    assert Order.objects.count() == 1
    again = desk.post(SALE, {**post, "other_customer": "1"})
    assert again.status_code == 303 and Order.objects.count() == 2


def test_strip_lists_waiting_and_recently_paid(desk, held):
    html = desk.get(SALE).content.decode()
    assert "PayPal sales" in html and "min left" in html and url(held) in html
    paid_sale(held)
    html = desk.get(SALE).content.decode()
    assert "Were the goods given?" in html and f"{SALE}done/{held.number}/" in html


def test_start_again_fills_the_basket_without_the_customer(desk, staff, stocked):
    order = hold(staff, (stocked, 2))
    assert 'name="qty[]"' not in desk.get(SALE, {"from": order.number}).content.decode()
    counter_paypal.cancel_held(order, actor=staff)
    html = desk.get(SALE, {"from": order.number}).content.decode()
    assert f'name="variant[]" value="{stocked.pk}"' in html and 'name="qty[]" value="2"' in html
    assert "€50.00" in html and 'name="customer"' not in html


# --- access --------------------------------------------------------------------------------------
ENDPOINTS = [("get", ""), ("post", "qr/"), ("get", "status/"), ("post", "check/")]
ENDPOINTS += [("post", "switch/"), ("post", "cancel/")]


@pytest.mark.parametrize(("verb", "part"), ENDPOINTS)
def test_roles_and_unknown_orders(client, customer, staff, held, verb, part):
    anonymous = getattr(client, verb)(url(held, part))
    assert anonymous.status_code == 302 and "login" in anonymous["Location"]
    client.force_login(customer)
    assert getattr(client, verb)(url(held, part)).status_code == 403
    client.force_login(staff)
    for number in ("NR-2000-999999", "nonsense"):
        assert getattr(client, verb)(f"{SALE}paypal/{number}/{part}").status_code == 404
    Order.objects.filter(pk=held.pk).update(payment_option=None)  # not a PayPal sale
    assert getattr(client, verb)(url(held, part)).status_code == 404


def test_poll_of_a_signed_out_browser_reloads_instead_of_swapping_the_login(client, held):
    response = client.get(url(held, "status/"), **HTMX)
    assert response.status_code == 286 and response["HX-Redirect"] == url(held)


# --- the page and the QR -------------------------------------------------------------------------
def test_page_asks_for_the_first_qr_and_holds_no_token(desk, held):
    response = desk.get(url(held))
    html = response.content.decode()
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "same-origin"
    assert "Preparing the QR" in html and 'hx-trigger="load, submit"' in html
    assert "?p=" not in html and "Do not give the goods yet." in html
    assert "<script>" not in html and 'style="' not in html
    held.refresh_from_db()
    assert not held.pay_token_hash


def test_qr_is_shown_once_and_a_refresh_never_replaces_it(desk, held):
    first = shown(desk, held)
    body = first.content.decode()
    assert first.status_code == 200 and "no-store" in first["Cache-Control"]
    assert 'class="segno"' in body and 'id="cp-status"' in body
    token = re.search(r"\?p=([\w-]+)", body).group(1)
    held.refresh_from_db()
    issued = held.pay_token_hash
    assert issued and token != issued

    html = desk.get(url(held)).content.decode()
    assert "QR already shown" in html and "The old QR stops working" in html
    assert token not in html and "load, submit" not in html
    again = shown(desk, held)
    assert again.status_code == 409 and "QR already shown" in again.content.decode()
    held.refresh_from_db()
    assert held.pay_token_hash == issued
    assert token not in str(dict(desk.session.items()))

    new = desk.post(url(held, "qr/"), **HTMX)
    assert new.status_code == 200 and token not in new.content.decode()
    held.refresh_from_db()
    assert held.pay_token_hash != issued


def test_qr_without_javascript_is_a_full_page(desk, held):
    response = desk.post(url(held, "qr/"), {"first": "1"})
    html = response.content.decode()
    assert response.status_code == 200 and "<title>" in html and 'class="segno"' in html


def test_qr_refusals(desk, held, settings, busy):
    shown(desk, held)
    busy.busy.add(held.pk)
    response = desk.post(url(held, "qr/"), **HTMX)
    assert response.status_code == 409 and response["HX-Retarget"] == "#cp-msg"
    assert "Do not take other money yet." in response.content.decode()
    busy.busy.clear()
    Order.objects.filter(pk=held.pk).update(created_at=timezone.now() - timedelta(minutes=57))
    old = desk.post(url(held, "qr/"), **HTMX)
    assert old.status_code == 409 and "too old for a new QR" in old.content.decode()
    set_left(held, minutes=-1)
    over = desk.post(url(held, "qr/"), {"first": "1"}, **HTMX)
    assert over.status_code == 409 and "has expired" in over.content.decode()
    settings.PAYPAL_MERCHANT_ID = ""
    off = desk.post(url(held, "qr/"), **HTMX)
    assert off.status_code == 409 and "PayPal is not available" in off.content.decode()
    assert "?p=" not in off.content.decode()


def test_no_new_qr_on_your_own_order(desk, staff, held):
    Order.objects.filter(pk=held.pk).update(user=staff)
    assert desk.post(url(held, "qr/"), **HTMX).status_code == 403


def test_under_two_minutes_the_page_offers_a_new_qr(desk, held):
    shown(desk, held)
    set_left(held, seconds=90)
    html = desk.get(url(held)).content.decode()
    assert "Less than 2 minutes left" in html and "New QR" in html


# --- the status poll -----------------------------------------------------------------------------
def test_status_is_quiet_until_something_changes(desk, held, fake_paypal):
    response = desk.get(url(held, "status/"), {"s": "waiting"}, **HTMX)
    assert response.status_code == 204 and "no-store" in response["Cache-Control"]
    set_left(held, seconds=60)
    body = desk.get(url(held, "status/"), {"s": "waiting"}, **HTMX).content.decode()
    assert "?s=closing" in body and "A new QR is needed" in body
    assert 'id="cp-actions" class="sa-pp-actions" hx-swap-oob="true"' in body


def test_status_query_count(desk, held, django_assert_num_queries):
    desk.get(url(held, "status/"), {"s": "waiting"}, **HTMX)
    # session, user, order, in flight (payment and refund attempts), balance (payments, credits)
    with django_assert_num_queries(7):
        assert desk.get(url(held, "status/"), {"s": "waiting"}, **HTMX).status_code == 204


def test_status_in_process(desk, held, busy):
    busy.busy.add(held.pk)
    body = desk.get(url(held, "status/"), {"s": "waiting"}, **HTMX).content.decode()
    assert "Do not take other money yet." in body and "?s=process" in body
    assert url(held, "cancel/") not in body and url(held, "switch/") not in body
    assert url(held, "check/") in body and 'id="cp-qr"' not in body
    html = desk.get(url(held)).content.decode()
    assert url(held, "switch/") not in html and url(held, "check/") in html


def test_status_when_paid_goes_to_the_done_page(desk, held):
    paid_sale(held)
    response = desk.get(url(held, "status/"), {"s": "waiting"}, **HTMX)
    assert response["HX-Location"] == f"{SALE}done/{held.number}/"
    page = desk.get(url(held))
    assert page.status_code == 303 and page["Location"] == response["HX-Location"]
    done = desk.get(response["HX-Location"]).content.decode()
    assert "Paid. Give the goods." in done and "Sale done" in done


@pytest.mark.parametrize("state", ["expired", "cancelled"])
def test_final_states_do_not_poll(desk, staff, held, state):
    if state == "cancelled":
        counter_paypal.cancel_held(held, actor=staff)
        text = "Sale cancelled. The items are back in stock."
    else:
        Order.objects.filter(pk=held.pk).update(status=OrderStatus.EXPIRED, expires_at=None)
        text = "Time is over. Nothing was paid."
    body = desk.get(url(held, "status/"), {"s": "waiting"}, **HTMX).content.decode()
    assert text in body and "every 3s" not in body
    html = desk.get(url(held)).content.decode()
    assert text in html and f"{SALE}?from={held.number}" in html and "every 3s" not in html


def test_flagged_sale_needs_the_owner(client, owner, staff, held):
    Order.objects.filter(pk=held.pk).update(needs_review=True, review_reason="store_paid_late")
    client.force_login(staff)
    html = client.get(url(held)).content.decode()
    assert "The owner must check this sale." in html and "every 3s" not in html
    assert "Open the order" not in html
    client.force_login(owner)
    html = client.get(url(held)).content.decode()
    assert "Open the order" in html and "Open the money panel" in html


# --- check payment -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("result", "text"),
    [
        (reconcile.CheckResult.WAITING, "Not paid yet."),
        (reconcile.CheckResult.DECLINED, "declined"),
        (reconcile.CheckResult.IN_PROCESS, "Do not take other money yet."),
        (reconcile.CheckResult.UNAVAILABLE, "PayPal is not reachable"),
    ],
)
def test_check_says_what_paypal_said(desk, held, monkeypatch, result, text):
    asked = []
    monkeypatch.setattr(reconcile, "check_order", lambda pk: asked.append(pk) or result)
    response = desk.post(url(held, "check/"), {"s": "waiting"}, **HTMX)
    assert response.status_code == 200 and text in response.content.decode()
    assert "cp-actions" not in response.content.decode() and asked == [held.pk]
    full = desk.post(url(held, "check/"))
    assert full.status_code == 200 and "<title>" in full.content.decode()


def test_check_that_finds_the_money_goes_to_done(desk, held, monkeypatch):
    def found(pk):
        capture(held)
        return reconcile.CheckResult.PAID

    monkeypatch.setattr(reconcile, "check_order", found)
    response = desk.post(url(held, "check/"), {"s": "waiting"}, **HTMX)
    assert response["HX-Location"] == f"{SALE}done/{held.number}/"


def test_check_is_rate_limited_per_order(desk, held, monkeypatch):
    calls = []
    monkeypatch.setattr(
        reconcile, "check_order", lambda pk: calls.append(pk) or reconcile.CheckResult.WAITING
    )
    for _ in range(6):
        assert desk.post(url(held, "check/"), {"s": "waiting"}, **HTMX).status_code == 200
    response = desk.post(url(held, "check/"), {"s": "waiting"}, **HTMX)
    assert response.status_code == 429 and response["Retry-After"]
    assert "Too many checks" in response.content.decode() and len(calls) == 6


def test_429_is_swapped_by_htmx(desk, held):
    html = desk.get(url(held)).content.decode()
    assert '{"code":"429","swap":true,"error":false}' in html


# --- switch and cancel ---------------------------------------------------------------------------
@pytest.mark.parametrize("method", ["cash", "card_terminal", "bank_transfer"])
def test_switch_completes_the_same_order(desk, held, method):
    response = desk.post(url(held, "switch/"), {"method": method, "reference": "REF-1"})
    assert response.status_code == 303 and response["Location"] == f"{SALE}done/{held.number}/"
    held.refresh_from_db()
    assert held.status == OrderStatus.DELIVERED
    assert list(Payment.objects.values_list("method", flat=True)) == [method]


def test_switch_refusals(desk, held, busy):
    assert desk.post(url(held, "switch/"), {"method": "paypal"}).status_code == 400
    busy.busy.add(held.pk)
    response = desk.post(url(held, "switch/"), {"method": "cash"})
    assert response.status_code == 409
    assert "Do not take other money yet." in response.content.decode()
    busy.busy.clear()
    set_left(held, minutes=-1)
    assert desk.post(url(held, "switch/"), {"method": "cash"}).status_code == 409
    set_left(held, minutes=5)
    Order.objects.filter(pk=held.pk).update(needs_review=True)
    assert desk.post(url(held, "switch/"), {"method": "cash"}).status_code == 409
    assert not Payment.objects.exists()


def test_cancel_frees_the_sale(desk, held):
    response = desk.post(url(held, "cancel/"))
    assert response.status_code == 303 and response["Location"] == url(held)
    held.refresh_from_db()
    assert held.status == OrderStatus.CANCELLED
    assert desk.post(url(held, "cancel/")).status_code == 409


def test_cancel_refused_in_process_or_paid(desk, held, busy):
    busy.busy.add(held.pk)
    assert desk.post(url(held, "cancel/")).status_code == 409
    busy.busy.clear()
    paid_sale(held)
    assert desk.post(url(held, "cancel/")).status_code == 409


# --- the rest of the portal ----------------------------------------------------------------------
def test_done_page_never_for_a_held_sale(desk, held):
    response = desk.get(f"{SALE}done/{held.number}/")
    assert response.status_code == 303 and response["Location"] == url(held)


def test_orders_list_and_detail_are_honest(desk, held):
    listed = desk.get("/portal/orders/?ch=store").content.decode()
    opens = f"{SALE}?paypal={held.number}"  # the counter page with the QR in its dialog
    assert "Waiting for PayPal" in listed and opens in listed
    assert "o-ppopen" in listed and "o-row-act" not in listed  # no extra line in the row
    cards = {c["key"]: c for c in desk.get("/portal/orders/?ch=store").context["counter_cards"]}
    assert cards["today"]["count"] == 0
    html = desk.get(f"/portal/orders/{held.number}/").content.decode()
    assert "Waiting for PayPal" in html and opens in html
    assert "already paid and delivered" not in html and "start a return" not in html
    assert f"/portal/orders/{held.number}/slip/" not in html
    assert f"/portal/orders/{held.number}/receipt/" not in html
    assert "Pay now" not in html and "PayPal QR sale started" in html


@pytest.mark.parametrize("report", ["slip", "receipt"])
def test_no_receipt_or_slip_before_delivery(desk, held, report):
    base = f"/portal/orders/{held.number}/{report}"
    for tail in ("/", "/doc/", ".pdf", ".xlsx"):
        assert desk.get(base + tail).status_code == 404, tail
    paid_sale(held)
    for tail in ("/", "/doc/", ".xlsx"):
        assert desk.get(base + tail).status_code == 200, tail


def test_owner_sees_the_refund_after_cancelling_a_paid_sale(boss, owner, held):
    # flagged (paid after the grace time), so the money is there and the goods are not given
    set_left(held, minutes=-30)
    paid_sale(held)
    assert held.status == OrderStatus.NEW and held.needs_review
    html = boss.get(f"/portal/orders/{held.number}/").content.decode()
    assert "after the counter sale" in html
    counter_paypal.cancel_held(held, actor=owner)
    held.refresh_from_db()
    assert held.status == OrderStatus.CANCELLING
    html = boss.get(f"/portal/orders/{held.number}/").content.decode()
    assert 'id="refund-due"' in html and f"/portal/payments/orders/{held.number}/" in html
    page = boss.get(url(held)).content.decode()
    assert "The owner must refund this money." in page and "Open the money panel" in page


def test_a_qr_made_on_another_till_replaces_the_dead_image(desk, staff, held):
    shown(desk, held)
    old = re.search(r"\?s=waiting&v=(\d+)", desk.get(url(held)).content.decode()).group(1)
    assert old != "0"
    counter_paypal.renew_hold(held, actor=staff)  # another tab or till
    body = desk.get(url(held, "status/"), {"s": "waiting", "v": old}, **HTMX).content.decode()
    new = re.search(r"\?s=waiting&v=(\d+)", body).group(1)
    assert int(new) > int(old)
    assert "QR already shown" in body and 'id="cp-qr"' in body and 'id="cp-actions"' not in body
    held.refresh_from_db()
    assert held.pay_token_hash not in body
    again = desk.get(url(held, "status/"), {"s": "waiting", "v": new}, **HTMX)
    assert again.status_code == 204


def test_a_cancelled_sale_with_money_stays_in_the_strip_for_the_owner(desk, staff, owner, held):
    capture(held, "10.00")
    counter_paypal.cancel_held(held, actor=owner)
    held.refresh_from_db()
    assert held.status == OrderStatus.CANCELLING and not held.needs_review
    rows = portal_selectors.waiting_counter_sales()
    assert [(r.number, r.state) for r in rows] == [(held.number, "review")]
    assert held.number in desk.get(SALE).content.decode()


# --- fix round 1 -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("state", "text"),
    [
        ("waiting", "use the buttons on this page"),
        ("expired", "Start a new sale."),
        ("cancelled", "Start a new sale."),
        ("review", "The owner must check this sale."),
    ],
)
@pytest.mark.parametrize("method", ["cash", "card_terminal", "bank_transfer"])
def test_a_replay_with_another_method_says_nothing_was_recorded(
    desk, staff, stocked, method, state, text
):
    data = sale_post(stocked)
    assert desk.post(SALE, data).status_code == 303
    order = Order.objects.get()
    if state == "expired":
        Order.objects.filter(pk=order.pk).update(status=OrderStatus.EXPIRED, expires_at=None)
    elif state == "cancelled":
        counter_paypal.cancel_held(order, actor=staff)
    elif state == "review":
        Order.objects.filter(pk=order.pk).update(needs_review=True)
    response = desk.post(SALE, {**data, "method": method, "reference": "R-1"}, follow=True)
    assert response.redirect_chain == [(url(order), 303)]
    shown_messages = " ".join(str(m) for m in response.context["messages"])
    assert "already started with PayPal" in shown_messages
    assert "No cash or card was recorded." in shown_messages and text in shown_messages
    assert not Payment.objects.exists() and Order.objects.count() == 1


def test_a_replay_of_the_paypal_choice_has_no_warning(desk, stocked):
    data = sale_post(stocked)
    desk.post(SALE, data)
    response = desk.post(SALE, data, follow=True)
    assert not list(response.context["messages"])


def drifting(variant):
    real = lifecycle.record_costs

    def drift(o, taken):
        real(o, taken)
        VariantStock.objects.filter(variant=variant).update(reserved=F("reserved") + 1)

    return mock.patch.object(lifecycle, "record_costs", side_effect=drift)


@pytest.mark.django_db(transaction=True)
def test_a_switch_on_broken_stock_is_a_message_not_an_error(desk, held, stocked):
    with drifting(stocked):
        response = desk.post(url(held, "switch/"), {"method": "cash"})
    assert response.status_code == 409
    assert "The sale could not be completed" in response.content.decode()
    held.refresh_from_db()
    assert held.status == OrderStatus.NEW and not Payment.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_clearing_on_broken_stock_is_a_message_not_an_error(boss, held, stocked):
    reauth(boss)
    money = f"/portal/payments/orders/{held.number}/"
    with drifting(stocked):
        capture(held)
        page = boss.get(money).content.decode()
        data = {**form_fields(page, "clear"), "reason": "goods given"}
        data["issued"] = formage.issue("money", held.number)
        response = boss.post(money, data, follow=True)
    assert response.status_code == 200
    assert "The sale could not be completed" in response.content.decode()
    held.refresh_from_db()
    assert held.status == OrderStatus.NEW and held.needs_review


def test_staff_cannot_cancel_a_flagged_sale(client, owner, staff, held):
    Order.objects.filter(pk=held.pk).update(needs_review=True)
    client.force_login(staff)
    assert url(held, "cancel/") not in client.get(url(held)).content.decode()
    assert client.post(url(held, "cancel/")).status_code == 403
    act = f"/portal/orders/{held.number}/act/"
    client.post(act, {"action": "cancel", "reason": "x"})
    held.refresh_from_db()
    assert held.status == OrderStatus.NEW
    client.force_login(owner)
    assert url(held, "cancel/") in client.get(url(held)).content.decode()
    assert client.post(url(held, "cancel/")).status_code == 303


def test_a_payment_landing_during_a_cancel_stops_it(boss, held, monkeypatch):
    capture(held, "10.00")
    stale = mock.Mock(paid=D("0"))  # what the view read before the money landed
    monkeypatch.setattr(views_counter_paypal, "balance", lambda order: stale)
    assert boss.post(url(held, "cancel/")).status_code == 409
    held.refresh_from_db()
    assert held.status == OrderStatus.NEW


def test_a_pending_refund_is_not_shown_as_a_payment_being_checked(boss, owner, held, busy):
    capture(held, "10.00")
    counter_paypal.cancel_held(held, actor=owner)
    busy.busy.add(held.pk)  # the refund is on its way
    held.refresh_from_db()
    assert held.status == OrderStatus.CANCELLING
    html = boss.get(url(held)).content.decode()
    assert "A refund is in progress." in html
    assert "PayPal is checking the payment" not in html
    assert "The owner must refund this money." not in html


# --- fix round 2 -------------------------------------------------------------------------------
def test_the_waiting_notice_of_a_flagged_sale_offers_cancel_to_the_owner_only(
    client, owner, staff, stocked
):
    for actor in (staff, owner):
        order = hold(actor, (stocked, 1))
        client.force_login(actor)
        assert url(order, "cancel/") in client.get(SALE).content.decode()
        Order.objects.filter(pk=order.pk).update(needs_review=True)
        html = client.get(SALE).content.decode()
        assert "You have a sale waiting for PayPal" in html
        notice = html.split("sa-pp-waiting", 1)[1].split("</section>", 1)[0]
        assert (url(order, "cancel/") in notice) is (actor == owner)
        assert ("The owner must check this sale." in notice) is (actor != owner)


def test_a_spent_qr_is_replaced_once_paypal_lets_go(desk, held, busy):
    shown(desk, held)
    page = desk.get(url(held)).content.decode()
    live = re.search(r"\?s=waiting&v=(\w+)", page).group(1)
    pay_token.mark_pay_token_used(held)  # a PENDING capture spends the token
    busy.busy.add(held.pk)
    body = desk.get(url(held, "status/"), {"s": "waiting", "v": live}, **HTMX).content.decode()
    spent = re.search(r"\?s=process&v=(\w+)", body).group(1)
    busy.busy.clear()  # DENIED: the sale waits again, with a token that is dead
    body = desk.get(url(held, "status/"), {"s": "process", "v": spent}, **HTMX).content.decode()
    assert 'id="cp-qr"' in body and "A new QR is needed." in body and "New QR" in body
    assert "QR already shown" not in body
    assert "A new QR is needed." in desk.get(url(held)).content.decode()
    again = desk.get(url(held, "status/"), {"s": "waiting", "v": spent}, **HTMX)
    assert again.status_code == 204


@pytest.mark.parametrize("left", [timedelta(seconds=-5), timedelta(minutes=5)])
def test_the_strip_says_when_the_time_is_over(desk, held, left):
    Order.objects.filter(pk=held.pk).update(expires_at=timezone.now() + left)
    html = desk.get(SALE).content.decode()
    strip = html.split("sa-pp-strip", 1)[1].split("</section>", 1)[0]
    over = left < timedelta(0)
    assert ("Time is over" in strip) is over and ("min left" in strip) is not over


def test_review_and_refund_keep_polling_slowly(boss, owner, held, busy):
    Order.objects.filter(pk=held.pk).update(needs_review=True)
    html = boss.get(url(held)).content.decode()
    assert "?s=review&v=" in html and 'hx-trigger="every 15s"' in html

    def poll(seen):
        return boss.get(url(held, "status/"), {"s": seen}, **HTMX)

    assert poll("review").status_code == 204
    capture(held, "10.00")  # money lands on the flagged sale
    body = poll("review").content.decode()
    assert "Money arrived" in body and "?s=review-money&v=" in body and "every 15s" in body
    assert poll("review-money").status_code == 204
    counter_paypal.cancel_held(held, actor=owner)
    body = poll("review-money").content.decode()
    assert "?s=refund&v=" in body and "every 15s" in body
    busy.busy.add(held.pk)  # the refund is on its way
    body = poll("refund").content.decode()
    assert "A refund is in progress." in body and "?s=refund-pending&v=" in body
    assert poll("refund-pending").status_code == 204


# --- in the counter page's dialog (owner 2026-12-29) ---------------------------------------------
MODAL = {"modal": "1"}
BOOSTED = {"HTTP_HX_REQUEST": "true", "HTTP_HX_BOOSTED": "true"}  # the sale form, with JavaScript


def modal_url(order, part=""):
    return url(order, part) + "?modal=1"


def test_with_javascript_the_sale_stays_on_the_counter_page(desk, stocked):
    response = desk.post(SALE, sale_post(stocked), **BOOSTED)
    order = Order.objects.get()
    assert response.status_code == 303 and response["Location"] == f"{SALE}?paypal={order.number}"
    html = desk.get(response["Location"]).content.decode()
    loader = f'hx-get="{url(order)}?modal=1" hx-trigger="load" hx-target="#pe-modal-body"'
    assert loader in html and f'hx-replace-url="{SALE}"' in html and 'id="pe-modal"' in html


def test_cash_with_javascript_opens_sale_done_in_the_dialog(desk, stocked):
    data = sale_post(stocked, method="cash")
    response = desk.post(SALE, data, **BOOSTED)
    order = Order.objects.get()
    assert response["Location"] == f"{SALE}?done={order.number}"
    html = desk.get(response["Location"]).content.decode()
    assert f'hx-get="{SALE}done/{order.number}/?modal=1"' in html
    replay = desk.post(SALE, data, **BOOSTED)
    assert replay["Location"] == f"{SALE}?done={order.number}&replay=1"
    dialog = desk.get(f"{SALE}done/{order.number}/", {**MODAL, "replay": "1"}, **HTMX)
    body = dialog.content.decode()
    assert "<title>" not in body and 'id="pe-modal-title">Sale done' in body
    assert "already completed" in body and "data-pe-close" in body


def test_an_odd_number_opens_nothing(desk):
    html = desk.get(SALE, {"paypal": "x/../y"}).content.decode()
    assert 'hx-trigger="load" hx-target="#pe-modal-body"' not in html


def test_the_qr_dialog_has_every_part_and_answers_into_itself(desk, held):
    body = desk.get(url(held), MODAL, **HTMX).content.decode()
    assert "<title>" not in body and "data-pe-refresh" in body and 'id="cp-qr"' in body
    assert f'hx-post="{url(held, "qr/")}?modal=1"' in body
    assert "?s=waiting&v=0&modal=1" in body
    assert f'hx-post="{url(held, "switch/")}?modal=1" hx-target="#pe-modal-body"' in body
    assert f'hx-post="{url(held, "cancel/")}?modal=1" hx-target="#pe-modal-body"' in body


def test_paid_in_the_dialog_moves_to_sale_done_in_the_dialog(desk, held):
    paid_sale(held)
    poll = desk.get(url(held, "status/"), {"s": "waiting", **MODAL}, **HTMX)
    assert poll["HX-Location"] == f"{SALE}?done={held.number}"
    opened = desk.get(url(held), MODAL, **HTMX)
    assert opened.status_code == 204 and f"?done={held.number}" in opened["HX-Location"]


def test_switch_in_the_dialog(desk, held):
    refused = desk.post(modal_url(held, "switch/"), {"method": "paypal"}, **HTMX)
    assert refused.status_code == 422
    assert 'id="pe-modal-title">PayPal QR' in refused.content.decode()
    done = desk.post(modal_url(held, "switch/"), {"method": "cash"}, **HTMX)
    assert done.status_code == 204 and f"?done={held.number}" in done["HX-Location"]
    held.refresh_from_db()
    assert held.status == OrderStatus.DELIVERED


def test_cancel_in_the_dialog_shows_start_again(desk, held):
    response = desk.post(modal_url(held, "cancel/"), **HTMX)
    body = response.content.decode()
    assert response.status_code == 200 and "Sale cancelled." in body
    assert f"{SALE}?from={held.number}" in body and "<title>" not in body


def test_a_held_sale_in_the_done_dialog_shows_its_qr(desk, held):
    response = desk.get(f"{SALE}done/{held.number}/", MODAL, **HTMX)
    assert response.status_code == 303 and response["Location"] == modal_url(held)


def test_counter_page_links_open_the_dialog(desk, held):
    html = desk.get(SALE).content.decode()
    wait = html.split("sa-pp-waiting", 1)[1].split("</section>", 1)[0]
    assert f'hx-get="{url(held)}?modal=1"' in wait
    assert f'hx-post="{url(held, "cancel/")}?modal=1"' in wait
    strip = html.split("sa-pp-strip", 1)[1].split("</section>", 1)[0]
    assert f'href="{url(held)}" hx-get="{url(held)}?modal=1"' in strip
