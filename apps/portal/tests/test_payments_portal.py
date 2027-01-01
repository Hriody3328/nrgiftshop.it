"""Portal money screens (plan-006 WP7): review list, order money panel, refunds, QR collect.
T25 (view part), T42, re-auth, collect rules."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import re
import time
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.orders.models import Order, OrderCredit, Payment
from apps.orders.selectors import balance
from apps.orders.services import lifecycle
from apps.orders.services.review import flag_review
from apps.orders.tests.svc import paypal_in, place
from apps.payments.models import RefundAttempt, RefundStatus
from apps.payments.services import gate, refunds
from apps.payments.tests.conftest import (  # noqa: F401  (fixtures shared with the payments tests)
    category,
    customer,
    fake_paypal,
    make_product,
    owner,
    shop_ready,
    staff,
    stocked,
    variant,
    variant2,
)
from apps.payments.tests.helpers import balance_order
from apps.payments.tests.wp4_helpers import paid_a_order, refund_answer, script_refund
from apps.portal import menu

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture(autouse=True)
def english(owner, staff):
    for user in (owner, staff):
        user.language = "en"
        user.save(update_fields=["language"])


def reauth(client) -> None:
    session = client.session
    session["account_authentication_methods_user"] = session["_auth_user_id"]
    session["account_authentication_methods"] = [
        {"method": "password", "at": time.time(), "reauthenticated": True}
    ]
    session.save()


def post_money(client, order, data, **kwargs):
    """POST a money-panel form with a fresh signed `issued` field, as the page would send."""
    from apps.portal.orders import formage

    return client.post(
        money_url(order), {"issued": formage.issue("money", order.number), **data}, **kwargs
    )


def money_url(order) -> str:
    return reverse("portal:payments_order", kwargs={"number": order.number})


def collect_url(order) -> str:
    return reverse("portal:payments_collect", kwargs={"number": order.number})


def status_url(order) -> str:
    return reverse("portal:payments_collect_status", kwargs={"number": order.number})


def cancelling(stocked, owner):
    order, capture, _att = paid_a_order(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    order.refresh_from_db()
    return order, capture


def refund_guards(capture) -> dict:
    """The hidden money-panel guards a fresh GET of the page would render (plan-008 R1)."""
    live = balance(Order.objects.get(pk=capture.order_id))
    return {
        "expected_balance": str(live.balance),
        "expected_paid": str(live.paid),
        "expected_row_left": str(refunds.refundable(capture)),
        "form_key": str(uuid4()),
    }


def refund_post(capture, amount="10.00", reason="cancel", note="", **extra):
    return {
        "action": "refund",
        "capture": str(capture.pk),
        "amount": amount,
        "reason": reason,
        "note": note,
        **refund_guards(capture),
        **extra,
    }


def messages_of(response) -> list[str]:
    return [str(m) for m in response.context["messages"]]


# --- roles (T42) -------------------------------------------------------------------------------
def test_anonymous_goes_to_login(client, stocked):
    order, _c, _a = paid_a_order(stocked)
    for url in (money_url(order), reverse("portal:payments_review"), collect_url(order)):
        response = client.get(url)
        assert response.status_code == 302 and "/accounts/login/" in response["Location"]


def test_staff_cannot_open_or_post_the_money_panel(client, staff, stocked, owner, fake_paypal):
    order, capture = cancelling(stocked, owner)
    client.force_login(staff)
    assert client.get(money_url(order)).status_code == 403
    reauth(client)
    assert post_money(client, order, refund_post(capture)).status_code == 403
    assert post_money(client, order, {"action": "clear", "reason": "x"}).status_code == 403
    assert (
        client.post(
            money_url(order), {"action": "classify", "payment": "1", "reason": "x"}
        ).status_code
        == 403
    )
    assert not RefundAttempt.objects.exists()
    assert not fake_paypal.calls_to("refund_capture")


def test_review_list_is_owner_only(client, owner, staff, stocked):
    order, _c, _a = paid_a_order(stocked)
    flag_review(order, "paypal_amount_differs")
    client.force_login(staff)
    assert client.get(reverse("portal:payments_review")).status_code == 403
    client.force_login(owner)
    response = client.get(reverse("portal:payments_review"))
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    html = response.content.decode()
    assert order.number in html and "paypal_amount_differs" in html and money_url(order) in html


def test_review_list_empty_and_paged(client, owner):
    client.force_login(owner)
    assert "Nothing to review" in client.get(reverse("portal:payments_review")).content.decode()
    assert client.get(reverse("portal:payments_review") + "?page=junk").status_code == 200


def test_menu_entry_for_owner_only():
    keys = lambda role: {i.key for g in menu.groups_for(role) for i in g.items}  # noqa: E731
    assert "payments-review" in keys("owner")
    assert "payments-review" not in keys("staff")


def test_unknown_order_is_404(client, owner):
    client.force_login(owner)
    reauth(client)
    assert client.get("/portal/payments/orders/NR-0000-000000/").status_code == 404


# --- money panel and refunds -------------------------------------------------------------------
def test_panel_shows_ledger_capture_and_refund_form(client, owner, stocked):
    order, capture = cancelling(stocked, owner)
    client.force_login(owner)
    reauth(client)
    html = client.get(money_url(order)).content.decode()
    assert capture.paypal_capture_id in html
    assert "€55.90" in html
    assert 'name="action" value="refund"' in html
    assert "Order cancelled" in html and "Correction" not in html
    assert 'value="return"' not in html


def test_refund_needs_recent_login(client, owner, stocked, fake_paypal):
    order, capture = cancelling(stocked, owner)
    client.force_login(owner)
    response = post_money(client, order, refund_post(capture))
    assert response.status_code == 302 and "reauthenticate" in response["Location"]
    assert not RefundAttempt.objects.exists()
    assert not fake_paypal.calls_to("refund_capture")


def test_owner_refund_completes(client, owner, stocked):
    order, capture = cancelling(stocked, owner)
    script_refund(capture, D("55.90"))
    client.force_login(owner)
    reauth(client)
    response = post_money(client, order, refund_post(capture, "55.90"), follow=True)
    assert response.redirect_chain[-1][0] == money_url(order)
    assert "The refund was completed." in messages_of(response)
    attempt = RefundAttempt.objects.get()
    assert attempt.status == RefundStatus.COMPLETED and attempt.payment_id
    assert Payment.objects.filter(order=order, kind="refund").count() == 1
    assert "Refund" in response.content.decode()


def test_refund_above_refundable_shows_error_and_no_call(client, owner, stocked, fake_paypal):
    order, capture = cancelling(stocked, owner)
    client.force_login(owner)
    reauth(client)
    response = post_money(client, order, refund_post(capture, "99.00"), follow=True)
    assert "The amount is more than can be refunded." in messages_of(response)
    assert not RefundAttempt.objects.exists()
    assert not fake_paypal.calls_to("refund_capture")


def test_refund_bad_input_shows_error(client, owner, stocked):
    order, capture = cancelling(stocked, owner)
    client.force_login(owner)
    reauth(client)
    response = post_money(client, order, refund_post(capture, "abc", "return"), follow=True)
    assert messages_of(response)
    assert not RefundAttempt.objects.exists()


def test_refund_reason_that_does_not_fit_is_refused(client, owner, stocked, fake_paypal):
    order, capture, _a = paid_a_order(stocked)  # Confirmed: "cancel" does not fit
    client.force_login(owner)
    reauth(client)
    response = post_money(client, order, refund_post(capture, "5.00", "cancel"), follow=True)
    assert "This refund reason does not fit the order now." in messages_of(response)
    assert not fake_paypal.calls_to("refund_capture")


# --- review flag -------------------------------------------------------------------------------
def test_owner_clears_the_flag_without_a_ledger_row(client, owner, stocked):
    order, _c, _a = paid_a_order(stocked)
    flag_review(order, "something")
    rows = Payment.objects.filter(order=order).count()
    client.force_login(owner)
    reauth(client)
    page = client.get(money_url(order)).content.decode()
    assert "This order needs review" in page
    from apps.portal.tests.test_money_panel_manual import form_fields

    data = {**form_fields(page, "clear"), "reason": "checked"}
    response = post_money(client, order, data, follow=True)
    assert "The review flag was cleared." in messages_of(response)
    assert not Order.objects.get(pk=order.pk).needs_review
    assert Payment.objects.filter(order=order).count() == rows
    assert not OrderCredit.objects.filter(order=order).exists()


def test_clear_needs_a_reason(client, owner, stocked):
    order, _c, _a = paid_a_order(stocked)
    flag_review(order, "something")
    client.force_login(owner)
    reauth(client)
    post_money(client, order, {"action": "clear", "reason": "  "}, follow=True)
    assert Order.objects.get(pk=order.pk).needs_review


# --- dashboard refunds -------------------------------------------------------------------------
def dashboard_refund(capture, amount="20.00", rid="REFD"):
    """A refund made in the PayPal dashboard: the fake client answers the GET, the gate records."""
    answer = refund_answer(capture, D(amount), rid=rid)
    fake = refunds.get_paypal_client()
    fake.script("get_refund", answer)
    return gate.record_dashboard_refund(capture, fake.get_refund(rid))


def test_staff_cannot_classify_and_owner_can(client, owner, staff, stocked):
    order, capture, _a = paid_a_order(stocked)
    out = dashboard_refund(capture)
    data = {"action": "classify", "payment": str(out.payment.pk), "reason": "it was a return"}
    client.force_login(staff)
    assert post_money(client, order, data).status_code == 403
    assert not OrderCredit.objects.filter(order=order).exists()
    client.force_login(owner)
    reauth(client)
    page = client.get(money_url(order)).content.decode()
    assert 'name="action" value="classify"' in page
    response = post_money(client, order, data, follow=True)
    assert "The PayPal refund was classified." in messages_of(response)
    assert OrderCredit.objects.filter(order=order).count() == 1
    # classifying credits the money but no longer clears the flag: the owner uses Clear
    assert Order.objects.get(pk=order.pk).needs_review
    assert 'name="action" value="classify"' not in response.content.decode()
    assert 'name="action" value="clear"' in response.content.decode()


def test_classify_of_another_orders_row_is_404(client, owner, stocked):
    order, _c, _a = paid_a_order(stocked)
    client.force_login(owner)
    reauth(client)
    data = {"action": "classify", "payment": "999999", "reason": "x"}
    assert post_money(client, order, data).status_code == 404


# --- QR collect --------------------------------------------------------------------------------
def test_get_does_not_issue_a_token(client, staff, owner, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    client.force_login(staff)
    response = client.get(collect_url(order))
    assert response.status_code == 200
    assert 'class="segno"' not in response.content.decode()
    assert "Show QR" in response.content.decode()
    assert Order.objects.get(pk=order.pk).pay_token_hash == ""


def test_staff_issues_the_qr_on_post(client, staff, owner, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    client.force_login(staff)
    response = client.post(collect_url(order))
    assert response.status_code == 200
    html = response.content.decode()
    assert 'id="pay-qr"' in html and 'class="segno"' in html
    assert "€50.00" in html
    assert 'hx-trigger="every 3s"' in html and status_url(order) in html
    assert "no-store" in response["Cache-Control"]
    # not `no-referrer`: browsers would then post the forms with `Origin: null` (CSRF 403)
    assert response["Referrer-Policy"] == "same-origin"
    assert 'content="no-referrer"' not in html
    token = re.search(r"\?p=([A-Za-z0-9_-]+)", html).group(1)
    assert html.count(token) == 1  # the raw token appears once (the visible link)
    fresh = Order.objects.get(pk=order.pk)
    assert fresh.pay_token_hash and token not in fresh.pay_token_hash
    assert "style=" not in html.split('id="pay-qr"', 1)[1].split("</div>", 1)[0]


def test_owner_may_collect_too(client, staff, owner, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    client.force_login(owner)
    assert client.post(collect_url(order)).status_code == 200


def test_customer_cannot_collect(client, customer, staff, owner, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    client.force_login(customer)
    assert client.post(collect_url(order)).status_code == 403
    assert Order.objects.get(pk=order.pk).pay_token_hash == ""


def test_confirmed_order_is_refused(client, staff, owner, stocked):
    order = balance_order(owner, staff, stocked)  # Confirmed, not Ready
    client.force_login(staff)
    assert client.get(collect_url(order)).status_code == 409
    response = client.post(collect_url(order))
    assert response.status_code == 409
    assert Order.objects.get(pk=order.pk).pay_token_hash == ""


def test_status_partial_waiting_then_paid(client, staff, owner, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    client.force_login(staff)
    client.post(collect_url(order))
    waiting = client.get(status_url(order))
    assert waiting.status_code == 200
    assert "Waiting for payment" in waiting.content.decode()
    assert "hx-trigger" in waiting.content.decode()
    assert "hx-swap-oob" not in waiting.content.decode()
    assert "no-store" in waiting["Cache-Control"]
    paypal_in(order, "50.00")
    paid = client.get(status_url(order)).content.decode()
    assert "Paid" in paid and "hx-trigger" not in paid  # polling stops
    assert 'id="pay-qr" hx-swap-oob="true"' in paid


def test_expired_token_offers_a_new_qr(client, staff, owner, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    client.force_login(staff)
    client.post(collect_url(order))
    Order.objects.filter(pk=order.pk).update(
        pay_token_expires_at=timezone.now() - timedelta(minutes=1)
    )
    html = client.get(status_url(order)).content.decode()
    assert "QR expired" in html and "hx-trigger" not in html and "New QR" in html
    again = client.post(collect_url(order))
    assert again.status_code == 200 and 'class="segno"' in again.content.decode()


def test_nothing_due_is_not_issued(client, staff, owner, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    paypal_in(order, "50.00")
    client.force_login(staff)
    response = client.post(collect_url(order))
    assert Order.objects.get(pk=order.pk).pay_token_hash == ""
    assert response.status_code in (200, 409)
    assert 'class="segno"' not in response.content.decode()


# --- fix round 1: reasons in words, unknown refunds, the note, the review list ------------
def _unknown_refund(order, capture) -> RefundAttempt:
    return RefundAttempt.objects.create(
        order=order,
        capture=capture,
        amount=D("10.00"),
        reason="cancel",
        status=RefundStatus.UNKNOWN,
        initiated_by=order.user,
    )


def test_the_flag_reason_is_shown_in_words_with_every_extra_reason(client, owner, stocked):
    from apps.orders.paypal_events import PAYPAL_REVIEW_REASON
    from apps.orders.services._common import SYSTEM, add_event

    order, _c, _a = paid_a_order(stocked)
    flag_review(order, "paypal_capture: amount_differs, attempt_voided")
    add_event(order, PAYPAL_REVIEW_REASON, actor=SYSTEM, reason="dispute")
    client.force_login(owner)
    reauth(client)
    html = client.get(money_url(order)).content.decode()
    assert "PayPal payment does not fit the order: amount differs, attempt is voided" in html
    assert "PayPal opened a dispute" in html
    assert "paypal_capture:" not in html


def test_an_unknown_code_is_shown_as_it_is():
    from django.utils import translation

    from apps.portal.payments import selectors

    with translation.override("en"):
        assert selectors.reason_text("something_new") == "something_new"
        assert (
            selectors.reason_text("dashboard_refund") == "A refund was made in the PayPal dashboard"
        )


def test_the_review_list_shows_reasons_in_words(client, owner, stocked):
    order, _c, _a = paid_a_order(stocked)
    flag_review(order, "refund_pending_long")
    client.force_login(owner)
    html = client.get(reverse("portal:payments_review")).content.decode()
    assert "A PayPal refund has been pending too long" in html


def test_the_review_list_query_count_does_not_grow_with_the_page(
    client, owner, stocked, django_assert_max_num_queries
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    order, _c, _a = paid_a_order(stocked)
    flag_review(order, "dispute")
    client.force_login(owner)
    url = reverse("portal:payments_review")
    client.get(url)  # warm up (session, content types)
    with CaptureQueriesContext(connection) as one:
        client.get(url)
    for n in range(4):
        other = place(
            (stocked, 1), ip=f"ip-{n}", session=f"s-{n}", email=f"b{n}@example.test"
        ).order
        flag_review(other, f"dispute{n}")
    with CaptureQueriesContext(connection) as five:
        response = client.get(url)
    assert len(response.context["rows"]) == 5
    assert len(five) == len(one)


def test_the_refund_note_reaches_the_service(client, owner, stocked, monkeypatch):
    order, capture = cancelling(stocked, owner)
    seen: dict = {}

    def fake_start(*args, **kwargs):
        seen.update(kwargs)
        return _unknown_refund(order, capture)

    monkeypatch.setattr(refunds, "start_refund", fake_start)
    client.force_login(owner)
    reauth(client)
    post_money(client, order, refund_post(capture, note="customer phoned"))
    assert seen["note"] == "customer phoned"


def test_an_unknown_refund_is_shown_prominently_with_a_release_button(client, owner, stocked):
    order, capture = cancelling(stocked, owner)
    attempt = _unknown_refund(order, capture)
    client.force_login(owner)
    reauth(client)
    html = client.get(money_url(order)).content.decode()
    assert "A refund may or may not have happened" in html
    assert "Check the PayPal dashboard first" in html
    assert 'name="action" value="release_unknown"' in html
    assert f'name="refund_attempt" value="{attempt.pk}"' in html
    assert "Refund did not happen" in html


def test_no_release_button_without_an_unknown_refund(client, owner, stocked):
    order, _capture = cancelling(stocked, owner)
    client.force_login(owner)
    reauth(client)
    assert "release_unknown" not in client.get(money_url(order)).content.decode()


def test_release_unknown_is_owner_only_and_needs_recent_login(
    client, owner, staff, stocked, monkeypatch
):
    order, capture = cancelling(stocked, owner)
    attempt = _unknown_refund(order, capture)
    calls: list = []
    monkeypatch.setattr(
        refunds, "release_unknown_refund", lambda *a, **k: calls.append((a, k)), raising=False
    )
    data = {"action": "release_unknown", "refund_attempt": str(attempt.pk)}
    client.force_login(staff)
    assert post_money(client, order, data).status_code == 403
    client.force_login(owner)
    response = post_money(client, order, data)
    assert response.status_code == 302 and "reauthenticate" in response["Location"]
    assert not calls
    reauth(client)
    response = post_money(client, order, data, follow=True)
    assert "The refund was marked as not made." in messages_of(response)
    assert calls[0][0] == (attempt.pk,) and calls[0][1]["actor"] == owner


def test_release_unknown_of_another_orders_attempt_is_404(client, owner, stocked, monkeypatch):
    order, capture = cancelling(stocked, owner)
    other = place((stocked, 1), ip="ip-9", session="s-9", email="b9@example.test").order
    foreign = _unknown_refund(other, capture)
    monkeypatch.setattr(refunds, "release_unknown_refund", lambda *a, **k: None, raising=False)
    client.force_login(owner)
    reauth(client)
    data = {"action": "release_unknown", "refund_attempt": str(foreign.pk)}
    assert post_money(client, order, data).status_code == 404


def test_pay_url_uses_the_storefront_route_in_the_order_language(staff, rf, stocked, owner):
    from apps.portal.payments import views

    order, _c, _a = paid_a_order(stocked)
    order.language = "it"
    url = views.pay_url(rf.get("/"), order, "tok")
    assert url.endswith(f"/ordine/{order.number}/paga/?p=tok") and "/it/" in url


def test_collect_state_lives_in_the_selector(client, staff, owner, stocked):
    from apps.portal.payments import selectors

    order, _c, _a = paid_a_order(stocked)
    assert selectors.collect_state(order) == "paid"


GATE_CODES = [
    "paypal_invalid_amount",
    "paypal_capture_unlocated",
    "paypal_capture_refunded",
    "paypal_capture_partially_refunded",
    "paypal_refund_currency",
    "paypal_refund_amount",
    "paypal_refund_capture_differs",
    "paypal_capture: attempt_needs_owner",
    "paypal_refund: refund_after_failed, amount_differs",
    "paypal_refund: above_paid, refund_written_twice",
    "paypal_capture: custom_id_differs, overpaid",
]


@pytest.mark.parametrize("code", GATE_CODES)
def test_every_gate_reason_has_a_label_in_english(code):
    from django.utils import translation

    from apps.portal.payments import selectors

    with translation.override("en"):
        text = selectors.reason_text(code)
    assert text != code
    assert "needs_owner" not in text and "refund_after_failed" not in text
    assert "_" not in text


@pytest.mark.parametrize("code", GATE_CODES)
def test_every_gate_reason_has_a_label_in_italian(code):
    from django.utils import translation

    from apps.portal.payments import selectors

    with translation.override("en"):
        english = selectors.reason_text(code)
    with translation.override("it"):
        italian = selectors.reason_text(code)
    assert italian != english and "_" not in italian


# --- the password in the review list's dialog (owner 2027-01-01) ---------------------------------
def test_the_review_list_asks_the_password_in_the_dialog_then_opens_the_page(
    client, owner, staff, stocked
):
    order, _capture = cancelling(stocked, owner)
    path = reverse("portal:payments_order_open", kwargs={"number": order.number})
    dialog = {"HTTP_HX_REQUEST": "true"}
    client.force_login(staff)
    assert client.get(f"{path}?modal=1", **dialog).status_code == 403
    client.force_login(owner)
    asked = client.get(f"{path}?modal=1", **dialog)
    html = asked.content.decode()
    assert asked.status_code == 200 and 'name="password_step"' in html and "<html" not in html
    assert order.number not in html.split("<form", 1)[1].split(">", 1)[1]  # no money, only the form
    wrong = client.post(f"{path}?modal=1", {"password_step": "1", "password": "no"}, **dialog)
    assert wrong.status_code == 422 and "HX-Redirect" not in wrong
    reauth(client)
    opened = client.get(f"{path}?modal=1", **dialog)
    assert opened.status_code == 204 and opened["HX-Redirect"] == money_url(order)
    assert client.get(path)["Location"] == money_url(order)  # without scripts
    unknown = reverse("portal:payments_order_open", kwargs={"number": "NR-0000-000000"})
    assert client.get(f"{unknown}?modal=1", **dialog).status_code == 404


def test_the_right_password_in_the_dialog_leads_to_the_money_page(client, owner, staff, stocked):
    order, _capture = cancelling(stocked, owner)
    password = "Money-Dialog-Pass-91"
    owner.set_password(password)
    owner.save(update_fields=["password"])
    client.force_login(owner)
    url = reverse("portal:payments_order_open", kwargs={"number": order.number}) + "?modal=1"
    right = client.post(url, {"password_step": "1", "password": password}, HTTP_HX_REQUEST="true")
    assert right.status_code == 303 and right["Location"] == url
    opened = client.get(url, HTTP_HX_REQUEST="true")
    assert opened.status_code == 204 and opened["HX-Redirect"] == money_url(order)
    assert client.get(money_url(order)).status_code == 200
