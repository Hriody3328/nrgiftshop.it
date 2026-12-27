"""plan-024 WP2: the phone that opened the counter QR pays a held store sale, through the REAL
gate and completion with the fake PayPal client; "Check payment" (`reconcile.check_order`)."""

import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.db.models import F
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone, translation

from apps.core.models import RateBucket
from apps.core.privacy import ERASED_DOMAIN
from apps.notify.models import NotificationOutbox
from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.paypal_events import PAYPAL_PAYMENT, PAYPAL_REFUND
from apps.orders.services import counter_paypal, lifecycle
from apps.orders.services.counter import CounterContact
from apps.orders.services.expiry import expire_due
from apps.orders.tests.counter_paypal_helpers import capture as capture_money
from apps.orders.tests.counter_paypal_helpers import hold, payments
from apps.orders.tests.svc import assert_stock_ok
from apps.payments import emails, selectors, views
from apps.payments.models import AttemptStatus, PaymentAttempt, RefundStatus
from apps.payments.services import attempts, reconcile, refunds, webhooks
from apps.payments.services.reconcile import CheckResult
from apps.payments.tests.helpers import approved_order, capture_json, script_paid, start
from apps.payments.tests.wp4_helpers import deliver, script_refund
from apps.stock.models import VariantStock
from integrations.paypal import Declined, Timeout
from integrations.paypal.fake import (
    FakePayPalClient,
    completed_order,
    declined_capture,
    order_json,
    pending_capture,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
CREATE = reverse("payments:create_attempt")


class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the limiter refuses."""

    in_atomic_block = False

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _limiter(monkeypatch):
    from django.core.cache import cache

    from apps.core import ratelimit

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    cache.clear()
    RateBucket.objects.all().delete()


# --- helpers -----------------------------------------------------------------------------------
def page_url(order: Order, language: str = "it") -> str:
    with translation.override(language):
        return reverse("storefront:order_pay", args=[order.number])


def scan(order: Order, staff, client: Client | None = None) -> Client:
    """A new QR, opened on a phone: the session now holds the pay grant."""
    client = client or Client()
    raw = counter_paypal.renew_hold(order, actor=staff)
    assert client.get(f"{page_url(order)}?p={raw}").status_code == 302
    return client


def create(client: Client, order: Order, purpose: str = "full"):
    body = {"order_number": order.number, "purpose": purpose}
    return client.post(CREATE, json.dumps(body), content_type="application/json")


def capture(client: Client, att: PaymentAttempt):
    url = reverse("payments:capture_attempt", args=[att.paypal_order_id])
    return client.post(url, "{}", content_type="application/json")


def phone_attempt(client: Client, order: Order) -> PaymentAttempt:
    r = create(client, order)
    assert r.status_code == 201, r.content
    return PaymentAttempt.objects.get(paypal_order_id=r.json()["paypal_order_id"])


def fresh(order: Order) -> Order:
    return Order.objects.get(pk=order.pk)


def stock(variant) -> tuple[int, int]:
    row = VariantStock.objects.get(variant=variant)
    return row.on_hand, row.reserved


def done_events(order: Order) -> int:
    return OrderEvent.objects.filter(order=order, type="counter_paypal_done").count()


def alerted() -> bool:
    return NotificationOutbox.objects.exists()


class Clock:
    def __init__(self, monkeypatch) -> None:
        self.t = 1000.0
        monkeypatch.setattr(attempts, "_monotonic", self)

    def __call__(self) -> float:
        return self.t

    def takes(self, seconds: float, answer):
        def call(**_kw):
            self.t += seconds
            return answer

        return call


@pytest.fixture
def sale(stocked, staff) -> Order:
    return hold(staff, (stocked, 2))


def assert_completed(order: Order, variant) -> None:
    row = fresh(order)
    assert row.status == "delivered" and not row.needs_review
    assert payments(row) == [("payment", "paypal")]
    assert stock(variant) == (38, 0) and done_events(row) == 1
    assert_stock_ok()


# --- the pay grant -----------------------------------------------------------------------------
def test_a_grant_pays_the_full_amount_of_a_held_sale_and_nothing_else(sale, staff, stocked):
    phone = scan(sale, staff)
    r = create(phone, sale, "deposit")
    assert r.status_code == 404
    r = create(phone, sale, "balance")  # the balance rule is unchanged: New is not payable
    assert r.status_code == 409 and r.json()["code"] == "not_payable"
    att = phone_attempt(phone, sale)
    assert att.via_pay_token and att.amount == sale.total and att.purpose == "full"
    assert att.expires_at <= sale.__class__.objects.get(pk=sale.pk).expires_at
    script_paid(att)
    c = capture(phone, att)
    assert c.status_code == 200 and c.json()["result"] == "paid"
    assert_completed(sale, stocked)
    assert create(phone, sale).status_code == 404  # the token is spent


def test_full_stays_refused_for_an_online_order_under_a_pay_grant(stocked, staff, owner):
    from apps.payments.tests.helpers import balance_order

    order = balance_order(owner, staff, stocked, ready=True)
    from apps.orders.services import pay_token

    raw = pay_token.issue_pay_token(order, actor=staff)
    phone = Client()
    phone.get(f"{page_url(order)}?p={raw}")
    assert create(phone, order, "full").status_code == 404
    assert create(phone, order, "balance").status_code == 201


def test_without_a_scan_there_is_no_access(sale):
    assert create(Client(), sale).status_code == 404


# --- the phone page ----------------------------------------------------------------------------
@pytest.mark.parametrize(("header", "language"), [("en-GB,en", "en"), ("it-IT,it", "it")])
def test_the_page_follows_the_language_of_the_phone(sale, staff, header, language):
    raw = counter_paypal.renew_hold(sale, actor=staff)
    other = "it" if language == "en" else "en"  # the link carries the till's language
    phone = Client()
    r = phone.get(f"{page_url(sale, other)}?p={raw}", HTTP_ACCEPT_LANGUAGE=header)
    assert r.status_code == 302 and r["Location"] == page_url(sale, language)
    assert r["Referrer-Policy"] == "no-referrer"
    page = phone.get(r["Location"], HTTP_ACCEPT_LANGUAGE=header)
    assert page.status_code == 200 and f'<html lang="{language}"' in page.text


def test_the_page_shows_number_and_amount_only(sale, staff, stocked):
    page = scan(sale, staff).get(page_url(sale))
    assert page.status_code == 200
    assert sale.number in page.text and 'data-purpose="full"' in page.text
    assert f"{sale.total:,.2f}".replace(".", ",") in page.text or f"{sale.total:,.2f}" in page.text
    assert stocked.product.name_it not in page.text and staff.email not in page.text
    assert (
        'data-reload=""' in page.text and "Pagato. Mostra questa schermata in negozio." in page.text
    )
    assert "paypal.com/sdk/js" in page.text


def test_no_buttons_in_the_last_two_minutes(sale, staff):
    phone = scan(sale, staff)
    soon = timezone.now() + timedelta(seconds=100)
    Order.objects.filter(pk=sale.pk).update(expires_at=soon, pay_token_expires_at=soon)
    session = phone.session
    from apps.orders.services import pay_token

    row = fresh(sale)
    pay_token.set_pay_grant(session, row.pk, row.pay_token_hash, soon)
    session.save()
    page = phone.get(page_url(sale))
    assert page.status_code == 200 and "Questo QR non è più valido. Chiedi in negozio." in page.text
    assert "paypal.com/sdk/js" not in page.text


def test_a_dead_qr_is_the_same_404_for_any_number(sale, staff):
    raw = counter_paypal.renew_hold(sale, actor=staff)
    counter_paypal.renew_hold(sale, actor=staff)  # the old QR is dead
    unknown = page_url(sale).replace(sale.number, "NR-2099-999999")
    for url in (page_url(sale), unknown):
        r = Client().get(f"{url}?p={raw}")
        assert r.status_code == 404 and "Questo QR non è più valido. Chiedi in negozio." in r.text
        assert raw not in r.text and r["Cache-Control"] == "no-store"
        assert "paypal" not in r["Content-Security-Policy"]
    assert Client().get(page_url(sale)).status_code == 404  # no token, no grant: as before


def test_a_reload_after_paying_is_a_dead_qr(sale, staff):
    phone = scan(sale, staff)
    att = phone_attempt(phone, sale)
    script_paid(att)
    assert capture(phone, att).status_code == 200
    r = phone.get(page_url(sale))
    assert r.status_code == 404 and "Chiedi in negozio." in r.text


def test_paypal_ready_and_no_account_buttons(sale, rf):
    assert selectors.paypal_ready()
    with override_settings(PAYPAL_MERCHANT_ID=""):
        assert not selectors.paypal_ready()
    assert selectors.pay_slot(sale, rf.get("/")) is None


# --- the money ---------------------------------------------------------------------------------
def test_browser_webhook_check_and_tick_make_one_sale(sale, staff, stocked):
    phone = scan(sale, staff)
    att = phone_attempt(phone, sale)
    script_paid(att)
    assert capture(phone, att).status_code == 200
    FakePayPalClient.script_always("get_capture", capture_json(att, "CAP1"))
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAP1"})
    assert webhooks.process_due_events() == 1
    assert reconcile.check_order(sale.pk) == CheckResult.PAID
    reconcile.run_reconcile()
    assert_completed(sale, stocked)
    assert Payment.objects.filter(order=sale).count() == 1


def test_a_wrong_amount_is_recorded_flagged_and_not_delivered(sale, staff, stocked):
    phone = scan(sale, staff)
    att = phone_attempt(phone, sale)
    script_paid(att, amount="1.00")
    assert capture(phone, att).json()["result"] == "review"
    row = fresh(sale)
    assert row.status == "new" and row.needs_review and done_events(row) == 0
    assert Payment.objects.get(order=row).amount == Decimal("1.00")
    assert stock(stocked) == (40, 2) and alerted()


@pytest.mark.parametrize("issue", ["INSTRUMENT_DECLINED", "PAYER_CANNOT_PAY"])
def test_a_declined_payment_can_be_tried_again(sale, staff, stocked, issue):
    phone = scan(sale, staff)
    first = phone_attempt(phone, sale)
    FakePayPalClient.script("capture_order", Declined(issue=issue))
    assert capture(phone, first).status_code == 402
    assert fresh(sale).status == "new" and not payments(sale)
    again = phone_attempt(phone, sale)
    script_paid(again)
    assert capture(phone, again).json()["result"] == "paid"
    assert_completed(sale, stocked)


def pending(sale, staff) -> tuple[Client, PaymentAttempt]:
    phone = scan(sale, staff)
    att = phone_attempt(phone, sale)
    FakePayPalClient.script(
        "capture_order",
        completed_order(order_id=att.paypal_order_id, capture_id="CAP1", amount=f"{att.amount}"),
    )
    FakePayPalClient.script("get_capture", pending_json(att))
    assert capture(phone, att).json()["result"] == "pending"
    att.refresh_from_db()
    assert att.status == AttemptStatus.PENDING and not payments(sale)
    assert fresh(sale).status == "new"
    return phone, att


def pending_json(att: PaymentAttempt) -> dict:
    return pending_capture(
        id="CAP1",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        invoice_id=att.invoice_id,
        order_id=att.paypal_order_id,
    )


def test_pending_then_completed_inside_the_grace(sale, staff, stocked):
    _, att = pending(sale, staff)
    Order.objects.filter(pk=sale.pk).update(expires_at=timezone.now() - timedelta(minutes=9))
    assert expire_due() and fresh(sale).status == "new"  # in flight: held
    FakePayPalClient.script("get_capture", pending_json(att))
    assert reconcile.check_order(sale.pk) == CheckResult.IN_PROCESS
    FakePayPalClient.script("get_capture", capture_json(att, "CAP1"))
    assert reconcile.check_order(sale.pk) == CheckResult.PAID
    assert_completed(sale, stocked)


def test_pending_then_completed_after_the_grace_waits_for_the_owner(sale, staff, stocked):
    _, att = pending(sale, staff)
    Order.objects.filter(pk=sale.pk).update(expires_at=timezone.now() - timedelta(minutes=11))
    FakePayPalClient.script("get_capture", capture_json(att, "CAP1"))
    assert reconcile.check_order(sale.pk) == CheckResult.PAID
    row = fresh(sale)
    assert row.status == "new" and row.review_reason == "store_paid_late"
    assert payments(row) == [("payment", "paypal")] and stock(stocked) == (40, 2) and alerted()


def test_pending_then_denied_frees_the_sale(sale, staff, stocked):
    _, att = pending(sale, staff)
    denied = declined_capture(
        id="CAP1",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        order_id=att.paypal_order_id,
    )
    FakePayPalClient.script("get_capture", denied)
    assert reconcile.check_order(sale.pk) == CheckResult.WAITING
    att.refresh_from_db()
    assert att.status == AttemptStatus.DECLINED and not payments(sale)
    expire_due(now=timezone.now() + timedelta(minutes=16))
    assert fresh(sale).status == "expired" and stock(stocked) == (40, 0)
    assert_stock_ok()


@pytest.mark.parametrize("end", ["expired", "cancelled"])
def test_money_after_the_end_is_recorded_flagged_and_refundable(sale, staff, owner, stocked, end):
    phone = scan(sale, staff)
    att = phone_attempt(phone, sale)
    if end == "expired":
        expire_due(now=timezone.now() + timedelta(minutes=16))
    else:
        counter_paypal.cancel_held(fresh(sale), actor=staff)
    assert fresh(sale).status == end
    FakePayPalClient.script("get_capture", capture_json(att, "CAPL"))
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPL"})
    webhooks.process_due_events()
    row = fresh(sale)
    assert row.status == end and row.needs_review and done_events(row) == 0
    assert payments(row) == [("payment", "paypal")] and stock(stocked) == (40, 0) and alerted()
    paid = Payment.objects.get(order=row)
    script_refund(paid, row.total)
    attempt = refunds.start_refund(row, paid, row.total, "late", actor=owner)
    assert attempt.status == RefundStatus.COMPLETED
    assert_stock_ok()


def test_an_attempt_of_the_old_qr_is_refused(sale, staff):
    phone = scan(sale, staff)
    old = phone_attempt(phone, sale)
    counter_paypal.renew_hold(fresh(sale), actor=staff)
    assert capture(phone, old).status_code == 404  # the old grant is gone
    phone = scan(sale, staff, phone)
    r = capture(phone, old)
    assert r.status_code == 409 and r.json()["code"] == "attempt_closed"
    assert not FakePayPalClient.calls_to("capture_order") and not payments(sale)


def test_after_a_switch_to_cash_the_phone_cannot_pay(sale, staff, stocked):
    phone = scan(sale, staff)
    att = phone_attempt(phone, sale)
    counter_paypal.switch_payment(fresh(sale), method="cash", actor=staff)
    att.refresh_from_db()
    assert att.status == AttemptStatus.VOIDED
    assert create(phone, sale).status_code == 404
    assert capture(phone, att).status_code == 404
    assert reconcile.check_order(sale.pk) == CheckResult.WAITING
    assert not FakePayPalClient.calls_to("capture_order")
    assert payments(sale) == [("payment", "cash")] and stock(stocked) == (38, 0)


# --- check_order -------------------------------------------------------------------------------
def approved(sale, staff) -> PaymentAttempt:
    return phone_attempt(scan(sale, staff), sale)  # young: no SETTLE wait for check_order


def test_check_captures_an_approved_payment_at_once(sale, staff, stocked):
    att = approved(sale, staff)
    FakePayPalClient.script("get_order", approved_order(att))
    script_paid(att)
    assert reconcile.check_order(sale.pk) == CheckResult.PAID
    (got,) = FakePayPalClient.calls_to("get_order")
    assert got.kwargs["timeout"] == reconcile.CHECK_GET_TIMEOUT
    assert_completed(sale, stocked)


def test_check_without_an_attempt_or_approval_is_waiting(sale, staff):
    assert reconcile.check_order(sale.pk) == CheckResult.WAITING
    att = approved(sale, staff)
    FakePayPalClient.script("get_order", order_json(id=att.paypal_order_id, status="CREATED"))
    assert reconcile.check_order(sale.pk) == CheckResult.WAITING
    FakePayPalClient.script("get_order", Timeout("slow"))
    assert reconcile.check_order(sale.pk) == CheckResult.UNAVAILABLE


def test_check_reports_a_decline(sale, staff):
    att = approved(sale, staff)
    FakePayPalClient.script("get_order", approved_order(att))
    FakePayPalClient.script("capture_order", Declined(issue="PAYER_CANNOT_PAY"))
    assert reconcile.check_order(sale.pk) == CheckResult.DECLINED


def test_check_leaves_a_running_capture_alone(sale, staff):
    att = approved(sale, staff)
    PaymentAttempt.objects.filter(pk=att.pk).update(
        status=AttemptStatus.CAPTURING, capture_started_at=timezone.now()
    )
    assert reconcile.check_order(sale.pk) == CheckResult.IN_PROCESS
    assert not FakePayPalClient.calls_to("get_order")


def test_check_does_not_start_a_capture_without_time_for_it(sale, staff, monkeypatch):
    clock = Clock(monkeypatch)
    att = approved(sale, staff)
    late = reconcile.CHECK_BUDGET - reconcile.CHECK_CAPTURE_NEEDS + 1
    FakePayPalClient.script("get_order", clock.takes(late, approved_order(att)))
    assert reconcile.check_order(sale.pk) == CheckResult.IN_PROCESS
    assert not FakePayPalClient.calls_to("capture_order")
    att.refresh_from_db()
    assert att.status == AttemptStatus.CREATED  # the tick can still do it


def test_check_gives_the_capture_get_only_the_time_left(sale, staff, monkeypatch):
    clock = Clock(monkeypatch)
    att = approved(sale, staff)
    script_paid(att)
    paid = FakePayPalClient._queues["capture_order"].popleft()
    FakePayPalClient.script("get_order", clock.takes(5, approved_order(att)))
    FakePayPalClient.script("capture_order", clock.takes(11, paid))
    assert reconcile.check_order(sale.pk) == CheckResult.PAID
    (got,) = FakePayPalClient.calls_to("get_capture")
    assert got.kwargs["timeout"] == pytest.approx(reconcile.CHECK_BUDGET - 16)
    assert reconcile.CHECK_BUDGET < 30


def test_check_keeps_money_it_cannot_verify_in_process(sale, staff, monkeypatch):
    clock = Clock(monkeypatch)
    att = approved(sale, staff)
    done = completed_order(order_id=att.paypal_order_id, amount=f"{att.amount}")
    FakePayPalClient.script("get_order", clock.takes(reconcile.CHECK_BUDGET - 1, done))
    assert reconcile.check_order(sale.pk) == CheckResult.IN_PROCESS
    assert not FakePayPalClient.calls_to("get_capture") and not payments(sale)


# --- the deferred stock trigger, through the gate ------------------------------------------------
@pytest.mark.django_db(transaction=True)
def test_stock_drift_keeps_the_payment_and_flags_the_sale(stocked, staff):
    order = hold(staff, (stocked, 2))
    att = start(order, "full")
    script_paid(att)
    real = lifecycle.record_costs

    def drift(o, taken):
        real(o, taken)
        VariantStock.objects.filter(variant=stocked).update(reserved=F("reserved") + 1)

    with mock.patch.object(lifecycle, "record_costs", side_effect=drift):
        result = attempts.capture_attempt(att.paypal_order_id, access=attempts.Access.VIEW)
    assert result.result == "review"
    row = fresh(order)  # committed
    assert row.status == "new" and row.review_reason == "store_completion_failed"
    assert payments(row) == [("payment", "paypal")] and stock(stocked) == (40, 2) and alerted()
    assert_stock_ok()


def test_the_phone_texts_of_a_counter_sale(sale, staff):
    """A store sale never says "we will write to you", and a 404 has its own text."""
    html = scan(sale, staff).get(page_url(sale)).text
    assert "we will write to you" not in html and "scriveremo" not in html
    assert 'data-msg-pending="' in html and 'data-msg-gone="' in html
    assert 'data-msg-check="' in html


# --- fix round 1 -------------------------------------------------------------------------------
def test_an_account_view_is_not_enough_to_pay_a_held_sale(stocked, staff, owner, customer):
    order = hold(owner, (stocked, 1), customer=customer)
    client = Client()
    client.force_login(customer)
    assert create(client, order).status_code == 404
    assert not PaymentAttempt.objects.exists()
    scan(order, staff, client)
    assert create(client, order).status_code == 201


def test_a_new_qr_gets_a_clean_create_bucket(sale, staff):
    client = scan(sale, staff)
    for _ in range(views.ORDER_LIMIT):
        assert create(client, sale).status_code == 201
    assert create(client, sale).status_code == 429
    scan(sale, staff, client)
    assert create(client, sale).status_code == 201


@pytest.mark.parametrize("kind", [PAYPAL_PAYMENT, PAYPAL_REFUND])
def test_a_counter_sale_gets_no_payment_mail(stocked, staff, kind):
    contact = CounterContact(email="buyer@example.com")
    order = hold(staff, (stocked, 1), contact=contact)
    row = money(order)
    mails = NotificationOutbox.objects.filter(to_address="buyer@example.com")
    before = mails.count()
    emails.on_event(order, event(order, kind, row))
    assert mails.count() == before


@pytest.mark.parametrize("channel", ["store", "online"])
def test_no_payment_mail_to_an_erased_address(stocked, staff, channel):
    order = hold(staff, (stocked, 1))
    row = money(order)
    order.channel, order.email = channel, f"erased-{order.pk}{ERASED_DOMAIN}"
    emails.on_event(order, event(order, PAYPAL_REFUND, row))
    assert not NotificationOutbox.objects.filter(to_address=order.email).exists()


def money(order: Order) -> Payment:
    capture_money(order)
    return Payment.objects.filter(order=order).first()


def event(order: Order, kind: str, row: Payment) -> OrderEvent:
    return OrderEvent.objects.create(
        order=order, type=kind, data={"payment_id": row.pk, "purpose": "balance"}
    )
