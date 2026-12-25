# ruff: noqa: F811  (payments fixtures are imported, then used as test arguments)
"""plan-012 A5b: the owner's money pages of a return (refund, send again, drop) and what the money
panel shows of them. PayPal is the fake client; a part is done only by what the gate booked
(D0006). Transactional: the refund services refuse to run inside a transaction."""

import re
import uuid
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.orders.models import CustomerReturn, MoneyFormKey, Order, Payment
from apps.orders.selectors import balance
from apps.orders.services import ledger, lifecycle, returns_refund
from apps.orders.tests.return_helpers import delivered_online, make_return, received_return
from apps.orders.tests.svc import confirmed_c_express, stock_up
from apps.payments.models import RefundAttempt
from apps.payments.services import refunds as refunds_service
from apps.payments.tests.helpers import FakePayPalClient
from apps.payments.tests.test_return_refunds import (
    mixed,  # noqa: F401  (fixture)
    paid,  # noqa: F401  (fixture)
    refusal,
    webhook,
)
from apps.payments.tests.wp4_helpers import refund_answer, script_refund

from .orders_fixtures import *  # noqa: F403
from .orders_fixtures import PASSWORD, reauth, stale

pytestmark = pytest.mark.django_db(transaction=True)

D = Decimal
BASE = "/portal/returns/"


@pytest.fixture(autouse=True)
def fake_paypal():
    FakePayPalClient.reset()
    yield FakePayPalClient
    FakePayPalClient.reset()


@pytest.fixture
def client_of_owner(owner_client):
    reauth(owner_client)
    return owner_client


@pytest.fixture
def cash_sale(owner, staff, variant):
    """A delivered online pickup order, 3 x 25.00, paid in cash."""
    return delivered_online(owner, staff, variant, qty=3)


def url(ret, step: str = "") -> str:
    return f"{BASE}{ret.number}/{step}{'/' if step else ''}"


def part_url(ret, part, step: str) -> str:
    return f"{BASE}{ret.number}/parts/{part.pk}/{step}/"


def body(response) -> str:
    return response.content.decode().split('<main id="main"', 1)[1].split("</main>", 1)[0]


def toasts(response) -> str:
    found = re.findall(r'<span class="p-toast-text">(.*?)</span>', response.content.decode(), re.S)
    return " | ".join(found)


def value_of(html: str, name: str) -> str:
    tag = re.search(rf'<input[^>]*name="{name}"[^>]*>', html).group(0)
    return re.search(r'value="([^"]*)"', tag).group(1)


def form_data(client, ret, **over) -> dict[str, str]:
    """What the page posts when nothing is changed."""
    response = client.get(url(ret, "refund"))
    assert response.status_code == 200
    html = response.content.decode()
    data = {
        name: value_of(html, name)
        for name in ("issued", "form_key", "expected_paid", "expected_goods_value", "total")
    }
    for name in re.findall(r'name="(alloc_\d+)"', html):
        data[name] = value_of(html, name)
    if re.search(r'name="shipping"[^>]*checked', html):
        data["shipping"] = "on"
    return data | over


def refunds_of(order: Order) -> list[tuple[str, Decimal]]:
    rows = Payment.objects.filter(order=order, kind="refund").order_by("id")
    return [(p.method, p.amount) for p in rows]


def status_of(ret) -> str:
    ret.refresh_from_db()
    return ret.status


def paypal_part(ret):
    return ret.refund_parts.get(kind="paypal")


def send_again(client, ret, part):
    """Open the confirm page and post what it holds."""
    retry = part_url(ret, part, "retry")
    page = client.get(retry)
    assert page.status_code == 200
    html = page.content.decode()
    assert 'data-shell="portal-plain"' in html and 'hx-boost="true"' not in html
    return client.post(retry, {"issued": value_of(html, "issued")})


# --- who may use them -----------------------------------------------------------------------------
def test_only_the_owner_behind_the_password_gets_these_pages(
    client, customer_client, staff_client, owner_client, owner, cash_sale
):
    ret = received_return(cash_sale, owner)
    refund = url(ret, "refund")
    retry, drop = f"{BASE}{ret.number}/parts/1/retry/", f"{BASE}{ret.number}/parts/1/drop/"
    for who, expected in ((client, 302), (customer_client, 403), (staff_client, 403)):
        reauth(who) if who is not client else None
        for response in (
            who.get(refund),
            who.post(refund),
            who.post(retry),
            who.get(drop),
            who.post(drop),
        ):
            assert response.status_code == expected
    stale(owner_client)
    for response in (owner_client.get(refund), owner_client.post(retry), owner_client.get(drop)):
        assert response.status_code == 302 and "reauthenticate" in response["Location"]
    assert status_of(ret) == "received" and not ret.refund_parts.exists()


def test_a_part_of_no_such_return_is_404(client_of_owner, owner, cash_sale):
    ret = received_return(cash_sale, owner)
    assert client_of_owner.post(f"{BASE}{ret.number}/parts/999999/retry/").status_code == 404
    assert client_of_owner.get(f"{BASE}{ret.number}/parts/999999/drop/").status_code == 404
    assert client_of_owner.get(f"{BASE}RES-2000-999999/refund/").status_code == 404


# --- the page -------------------------------------------------------------------------------------
def test_the_page_shows_the_suggestion_and_the_proposed_split(client_of_owner, mixed, owner):
    order, capture, cash = mixed
    ret = received_return(order, owner, qty=2)
    response = client_of_owner.get(url(ret, "refund"))
    html = response.content.decode()
    assert 'data-shell="portal-plain"' in html and 'hx-boost="true"' not in html
    assert response["Referrer-Policy"] == "same-origin" and "no-store" in response["Cache-Control"]
    page = body(response)
    assert "Goods value (2 pcs)" in page and "Paid €50.00" in page and "Still due €0.00" in page
    assert value_of(page, "total") == "50.00"
    assert value_of(page, f"alloc_{capture.pk}") == f"{capture.amount:.2f}"
    assert value_of(page, f"alloc_{cash.pk}") == f"{D('50.00') - capture.amount:.2f}"
    assert page.index(f"alloc_{capture.pk}") < page.index(f"alloc_{cash.pk}")
    assert f"can refund €{capture.amount}" in page and "pay the customer by hand" in page
    assert 'name="shipping"' not in page and ' style="' not in page
    assert page.count("No personal data here.") == 2  # the reason and the PayPal note
    first, second = (
        value_of(page, "form_key"),
        value_of(form_page(client_of_owner, ret), "form_key"),
    )
    assert first != second  # one fresh key per page


def form_page(client, ret) -> str:
    return body(client.get(url(ret, "refund")))


def test_shipping_is_offered_and_checked_for_a_shop_fault_that_returns_everything(
    client_of_owner, owner, staff, variant
):
    stock_up(owner, variant, 10)
    order = confirmed_c_express(owner, staff, variant)
    ledger.record_staff_payment(order, method="cash", amount=order.total, actor=staff)
    lifecycle.ship(order, actor=staff)
    lifecycle.deliver(order, actor=staff)
    order.refresh_from_db()
    ret = received_return(order, owner, qty=2, reason="damaged")
    page = form_page(client_of_owner, ret)
    fee = f"{order.shipping_fee:.2f}"
    assert f"Refund shipping €{fee}" in page and f'data-r-fee="{fee}"' in page
    assert re.search(r'name="shipping"[^>]*checked', page)
    assert value_of(page, "total") == f"{D('50.00') + order.shipping_fee:.2f}"
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    assert status_of(ret) == "refunded" and ret.shipping_refund == order.shipping_fee


def test_the_refund_page_of_a_return_not_received_goes_back(client_of_owner, owner, cash_sale):
    ret, _ = make_return(cash_sale, owner)
    response = client_of_owner.get(url(ret, "refund"))
    assert response.status_code == 303 and response["Location"] == url(ret)


# --- cash -----------------------------------------------------------------------------------------
def test_cash_refund_then_the_rest(client_of_owner, owner, cash_sale):
    ret = received_return(cash_sale, owner, qty=1)
    data = form_data(client_of_owner, ret)
    response = client_of_owner.post(url(ret, "refund"), data)
    assert response.status_code == 303 and response["Location"] == url(ret)
    detail = client_of_owner.get(url(ret))
    assert "pay the customer by hand" in toasts(detail) and "1 pc ·" in body(detail)
    assert status_of(ret) == "refunded" and ret.refund_total == D("25.00")
    cash_sale.refresh_from_db()
    assert cash_sale.status == "partially_returned" and balance(cash_sale).balance == 0
    assert refunds_of(cash_sale) == [("cash", D("25.00"))]
    assert MoneyFormKey.objects.get(key=data["form_key"]).action == "return_refund"

    rest = received_return(cash_sale, owner, qty=2)
    client_of_owner.post(url(rest, "refund"), form_data(client_of_owner, rest))
    assert status_of(rest) == "refunded"
    cash_sale.refresh_from_db()
    assert cash_sale.status == "returned" and balance(cash_sale).paid == 0


def test_a_replayed_form_refunds_once(client_of_owner, owner, cash_sale):
    ret = received_return(cash_sale, owner, qty=1)
    data = form_data(client_of_owner, ret)
    assert client_of_owner.post(url(ret, "refund"), data).status_code == 303
    again = client_of_owner.post(url(ret, "refund"), data)
    assert again.status_code == 409 and "This was already done." in body(again)
    assert refunds_of(cash_sale) == [("cash", D("25.00"))]


def test_a_form_from_before_the_password_is_refused(client_of_owner, owner, cash_sale):
    ret = received_return(cash_sale, owner, qty=1)
    data = form_data(client_of_owner, ret)
    reauth(client_of_owner)  # a newer password: what allauth replays is older than it
    response = client_of_owner.post(url(ret, "refund"), data)
    assert response.status_code == 303
    assert "too old" in toasts(client_of_owner.get(url(ret)))
    assert status_of(ret) == "received" and not refunds_of(cash_sale)


def test_stale_expected_amounts_are_409(client_of_owner, owner, cash_sale):
    ret = received_return(cash_sale, owner, qty=1)
    data = form_data(client_of_owner, ret, expected_paid="10.00")
    response = client_of_owner.post(url(ret, "refund"), data)
    assert response.status_code == 409 and "changed" in body(response)
    assert status_of(ret) == "received" and not refunds_of(cash_sale)


def test_a_changed_total_needs_a_reason_and_keeps_what_was_typed(client_of_owner, owner, cash_sale):
    ret = received_return(cash_sale, owner, qty=1)
    alloc = f"alloc_{Payment.objects.get(order=cash_sale, kind='payment').pk}"
    data = form_data(client_of_owner, ret, total="20,00", **{alloc: "20,00"})
    response = client_of_owner.post(url(ret, "refund"), data)
    page = body(response)
    assert response.status_code == 422 and "Give the reason for changing the amount." in page
    assert value_of(page, "total") == "20,00" and value_of(page, alloc) == "20,00"
    assert status_of(ret) == "received"
    again = form_data(
        client_of_owner, ret, total="20.00", adjust_reason="Box missing", **{alloc: "20.00"}
    )
    assert client_of_owner.post(url(ret, "refund"), again).status_code == 303
    assert status_of(ret) == "refunded" and ret.refund_total == D("20.00")
    assert ret.adjust_reason == "Box missing"


@pytest.mark.parametrize(
    ("over", "text"),
    [
        ({"alloc": "10.00"}, "The amounts per payment must add up to the refund."),
        ({"alloc": ""}, "The amounts per payment must add up to the refund."),
        ({"alloc": "99.00"}, "more than what is left"),
        ({"alloc": "ten"}, "Enter a valid amount"),
        ({"total": "abc"}, "Enter a valid amount"),
        ({"total": ""}, "This field is required."),
        ({"total": "-5"}, "amount"),
    ],
)
def test_bad_amounts_are_422_and_nothing_is_written(client_of_owner, owner, cash_sale, over, text):
    ret = received_return(cash_sale, owner, qty=1)
    alloc = f"alloc_{Payment.objects.get(order=cash_sale, kind='payment').pk}"
    changes = {alloc if k == "alloc" else k: v for k, v in over.items()}
    response = client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret, **changes))
    assert response.status_code == 422 and text in body(response)
    assert status_of(ret) == "received" and not refunds_of(cash_sale)
    assert not MoneyFormKey.objects.filter(action="return_refund").exists()


def test_a_missing_guard_field_never_reaches_the_service(client_of_owner, owner, cash_sale):
    ret = received_return(cash_sale, owner, qty=1)
    data = form_data(client_of_owner, ret)
    del data["form_key"]
    response = client_of_owner.post(url(ret, "refund"), data)
    assert response.status_code == 422 and "The form is incomplete." in body(response)
    assert status_of(ret) == "received"


def test_credit_only(client_of_owner, owner, cash_sale):
    cash = Payment.objects.get(order=cash_sale, kind="payment")
    ledger.reverse_staff_payment(
        cash.pk,
        amount=cash.amount,
        reason="counted wrong",
        actor=owner,
        expected_balance=balance(cash_sale).balance,
        expected_paid=balance(cash_sale).paid,
        expected_row_left=cash.amount,
        form_key=uuid.uuid4(),
    )
    ret = received_return(cash_sale, owner, qty=1)
    assert "only written off" in form_page(client_of_owner, ret)
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    assert status_of(ret) == "refunded" and not refunds_of(cash_sale)
    assert "no money goes back" in toasts(client_of_owner.get(url(ret)))
    assert [p.kind for p in ret.refund_parts.all()] == ["credit"]


# --- PayPal ---------------------------------------------------------------------------------------
def test_mixed_refund_waits_for_the_gate(client_of_owner, mixed, owner):
    order, capture, _cash = mixed
    ret = received_return(order, owner, qty=2)
    script_refund(capture, capture.amount, status="PENDING")
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret, note="Thanks"))
    assert status_of(ret) == "refunding" and paypal_part(ret).status == "pending"
    assert ret.refund_parts.get(kind="manual").status == "completed"
    assert refunds_of(order) == [("cash", D("50.00") - capture.amount)]
    detail = client_of_owner.get(url(ret))
    assert "not confirmed yet" in toasts(detail) and "pay the customer by hand" in toasts(detail)
    assert "A PayPal refund is still open." in body(detail)
    webhook("REF1", capture, capture.amount)
    assert status_of(ret) == "refunded" and paypal_part(ret).status == "completed"


def test_refused_then_send_again(client_of_owner, paid, owner):
    order, capture = paid
    ret = received_return(order, owner, qty=1)
    FakePayPalClient.script("refund_capture", refusal())
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    part = paypal_part(ret)
    assert status_of(ret) == "refunding" and paypal_part(ret).status == "failed"
    detail = client_of_owner.get(url(ret))
    assert "Use Send again or Drop." in toasts(detail)
    assert part_url(ret, part, "retry") in body(detail)

    retry = part_url(ret, part, "retry")
    token = value_of(client_of_owner.get(retry).content.decode(), "issued")
    no_token = client_of_owner.post(retry)
    assert no_token.status_code == 303 and RefundAttempt.objects.count() == 1
    script_refund(capture, D("25.00"), rid="REF2")
    response = client_of_owner.post(retry, {"issued": token})
    assert response.status_code == 303 and response["Location"] == url(ret)
    assert status_of(ret) == "refunded" and RefundAttempt.objects.count() == 2
    again = client_of_owner.post(retry, {"issued": token})  # the token of an older attempt
    assert again.status_code == 303 and "too old" in toasts(client_of_owner.get(url(ret)))
    gone = client_of_owner.get(retry)
    assert gone.status_code == 303
    assert len(FakePayPalClient.calls_to("refund_capture")) == 2


def test_a_part_that_never_reached_paypal_can_be_sent_again(
    client_of_owner, paid, owner, monkeypatch
):
    """A crash after the refund plan committed but before the PayPal call leaves a pending part
    with no attempt: the owner must still get "Send again" (review 1 M1), never a stuck page.
    A pending part WITH a live attempt shows no button."""
    order, capture = paid
    ret = received_return(order, owner, qty=1)
    real_start = refunds_service.start_refund

    def crash(*args, **kwargs):
        raise ConnectionError("process died before the PayPal call")

    monkeypatch.setattr(refunds_service, "start_refund", crash)
    with pytest.raises(ConnectionError):
        client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    part = paypal_part(ret)
    assert status_of(ret) == "refunding" and part.status == "pending"
    assert not RefundAttempt.objects.filter(return_part=part).exists()
    detail = body(client_of_owner.get(url(ret)))
    assert part_url(ret, part, "retry") in detail and "Not sent to PayPal yet." in detail
    assert part_url(ret, part, "drop") not in detail  # Drop needs a failed part

    monkeypatch.setattr(refunds_service, "start_refund", real_start)
    script_refund(capture, D("25.00"), rid="REF9", status="PENDING")
    response = send_again(client_of_owner, ret, part)
    assert response.status_code == 303 and paypal_part(ret).status == "pending"
    waiting = body(client_of_owner.get(url(ret)))
    assert part_url(ret, part, "retry") not in waiting  # a live attempt: no second send
    assert "Not sent to PayPal yet." not in waiting


def test_an_abandoned_send_again_replayed_after_the_password_sends_nothing(
    client_of_owner, paid, owner
):
    order, capture = paid
    ret = received_return(order, owner, qty=1)
    FakePayPalClient.script("refund_capture", refusal())
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    part = paypal_part(ret)
    retry = part_url(ret, part, "retry")
    token = value_of(client_of_owner.get(retry).content.decode(), "issued")
    stale(client_of_owner)
    asked = client_of_owner.post(retry, {"issued": token})
    assert asked.status_code == 302 and "reauthenticate" in asked["Location"]
    done = client_of_owner.post(asked["Location"], {"password": PASSWORD})
    assert done.status_code == 303 and done["Location"] == url(ret)
    assert "too old" in toasts(client_of_owner.get(url(ret)))
    assert RefundAttempt.objects.count() == 1 and paypal_part(ret).status == "failed"

    script_refund(capture, D("25.00"), rid="REF2")
    send_again(client_of_owner, ret, part)  # from a fresh page it goes
    assert status_of(ret) == "refunded"


def test_a_refund_waiting_to_be_matched_offers_no_second_send(
    client_of_owner, paid, owner, monkeypatch
):
    order, capture = paid
    ret = received_return(order, owner, qty=1)

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(returns_refund, "settle_paypal_part", broken)
    script_refund(capture, D("25.00"))
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    part = paypal_part(ret)
    page = body(client_of_owner.get(url(ret)))
    assert part.status == "pending" and "Being matched" in page
    assert part_url(ret, part, "retry") not in page and part_url(ret, part, "drop") not in page
    assert client_of_owner.get(part_url(ret, part, "retry")).status_code == 303


def test_a_stranded_part_can_be_dropped_from_the_page(client_of_owner, paid, owner):
    order, capture = paid
    ret = received_return(order, owner, qty=1)
    script_refund(capture, D("25.00"), status="PENDING")
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    FakePayPalClient.script("get_refund", refund_answer(capture, D("25.00"), currency="USD"))
    refunds_service.finish_refund(RefundAttempt.objects.get().pk)
    part = paypal_part(ret)
    page = body(client_of_owner.get(url(ret)))
    drop = part_url(ret, part, "drop")
    assert drop in page and part_url(ret, part, "retry") not in page
    html = client_of_owner.get(drop).content.decode()
    assert value_of(html, "expected_status") == "pending"
    data = {"issued": value_of(html, "issued"), "expected_status": "pending", "reason": "Seen"}
    assert client_of_owner.post(drop, data).status_code == 303
    assert status_of(ret) == "closed" and paypal_part(ret).status == "dropped"


def test_drop_a_refused_part(client_of_owner, mixed, owner):
    order = mixed[0]
    ret = received_return(order, owner, qty=2)
    FakePayPalClient.script("refund_capture", refusal())
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    drop = part_url(ret, paypal_part(ret), "drop")
    page = client_of_owner.get(drop)
    html = page.content.decode()
    assert 'data-shell="portal-plain"' in html and 'hx-boost="true"' not in html
    data = {"issued": value_of(html, "issued"), "expected_status": "failed", "reason": " "}
    empty = client_of_owner.post(drop, data)
    assert empty.status_code == 422 and "Give a reason." in body(empty)
    stale_form = client_of_owner.post(drop, data | {"reason": "x", "expected_status": "pending"})
    assert stale_form.status_code == 409
    no_token = client_of_owner.post(drop, {"reason": "x", "expected_status": "failed"})
    assert no_token.status_code == 303 and paypal_part(ret).status == "failed"
    ok = client_of_owner.post(drop, data | {"reason": "Dispute"})
    assert ok.status_code == 303 and ok["Location"] == url(ret)
    assert status_of(ret) == "refunded" and paypal_part(ret).status == "dropped"
    assert paypal_part(ret).drop_reason == "Dispute"
    gone = client_of_owner.get(drop)
    assert gone.status_code == 303


# --- the money panel ------------------------------------------------------------------------------
def test_the_money_panel_shows_return_and_never_offers_it(client_of_owner, owner, cash_sale):
    ret = received_return(cash_sale, owner, qty=1)
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    panel = reverse("portal:payments_order", kwargs={"number": cash_sale.number})
    response = client_of_owner.get(panel)
    page = body(response)
    assert 'value="return"' not in page
    assert re.search(r'<span class="s-paymethod">Return</span>', page)
    row = Payment.objects.get(order=cash_sale, kind="payment")
    client_of_owner.post(
        panel,
        {
            "issued": value_of(response.content.decode(), "issued"),
            "action": "manual_refund",
            "payment": str(row.pk),
            "amount": "1.00",
            "reason_code": "return",
            "reason": "x",
            "expected_balance": f"{balance(cash_sale).balance:.2f}",
            "expected_paid": f"{balance(cash_sale).paid:.2f}",
            "expected_row_left": "50.00",
            "form_key": str(uuid.uuid4()),
        },
    )
    assert refunds_of(cash_sale) == [("cash", D("25.00"))]
    assert CustomerReturn.objects.count() == 1


# --- what really went back (fix round 2) ----------------------------------------------------------
def test_the_owner_sees_what_paypal_really_paid_back(client_of_owner, staff_client, paid, owner):
    order, capture = paid
    ret = received_return(order, owner, qty=1)
    script_refund(capture, D("20.00"))  # less than the 25.00 asked
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    page = body(client_of_owner.get(url(ret)))
    assert "Paid back €20.00" in page and "data-r-paidback>€20.00<" in page
    listed = body(client_of_owner.get(f"{BASE}?status=all"))
    assert "Paid back</small>€20.00" in listed
    for path in (url(ret), f"{BASE}?status=all"):
        assert "Paid back" not in body(staff_client.get(path))


def test_the_planned_amount_paid_in_full_is_not_repeated(client_of_owner, owner, cash_sale):
    ret = received_return(cash_sale, owner, qty=1)
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    assert "Paid back" not in body(client_of_owner.get(url(ret)))
    assert "Paid back" not in body(client_of_owner.get(f"{BASE}?status=all"))


def test_a_closed_return_shows_a_refund_that_completed_late(
    client_of_owner, staff_client, paid, owner
):
    order, capture = paid
    ret = received_return(order, owner, qty=1)
    FakePayPalClient.script("refund_capture", refusal())
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    returns_refund.drop_paypal_part(paypal_part(ret).pk, actor=owner, reason="refused")
    assert status_of(ret) == "closed"
    assert "Paid back" not in body(client_of_owner.get(url(ret)))
    first = RefundAttempt.objects.get()
    webhook("REF1", capture, D("25.00"), custom_id=str(first.request_id))
    assert status_of(ret) == "closed" and paypal_part(ret).status == "completed"
    page = body(client_of_owner.get(url(ret)))
    assert "Paid back €25.00" in page and "data-r-paidback>€25.00<" in page
    assert "Paid back</small>€25.00" in body(client_of_owner.get(f"{BASE}?status=all"))
    assert "Paid back" not in body(staff_client.get(url(ret)))


def test_an_older_send_again_page_is_stale_after_a_new_attempt(client_of_owner, paid, owner):
    order, _capture = paid
    ret = received_return(order, owner, qty=1)
    FakePayPalClient.script("refund_capture", refusal())
    client_of_owner.post(url(ret, "refund"), form_data(client_of_owner, ret))
    retry = part_url(ret, paypal_part(ret), "retry")
    old = value_of(client_of_owner.get(retry).content.decode(), "issued")
    FakePayPalClient.script("refund_capture", refusal())
    send_again(client_of_owner, ret, paypal_part(ret))  # another tab: refused again
    assert RefundAttempt.objects.count() == 2 and paypal_part(ret).status == "failed"
    response = client_of_owner.post(retry, {"issued": old})
    assert response.status_code == 303 and "too old" in toasts(client_of_owner.get(url(ret)))
    assert RefundAttempt.objects.count() == 2
    assert len(FakePayPalClient.calls_to("refund_capture")) == 2
