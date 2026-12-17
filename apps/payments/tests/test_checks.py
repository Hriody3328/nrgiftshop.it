"""T43: system checks, `paypal_check`, and the go-live gaps (F11, S13, A17)."""

import hashlib
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from apps.core import tick_registry
from apps.orders import checks as order_checks
from apps.payments import checks
from apps.payments.models import PayPalCheck
from integrations.paypal import PayPalError
from integrations.paypal.fake import FakePayPalClient, order_json, webhook_json

pytestmark = pytest.mark.django_db
URL = "https://shop.example/payments/paypal/webhook/"


def _order(**kw):
    kw.setdefault("merchant_id", "MERCHANT123")
    return order_json(**kw)


def _hook(**kw):
    kw.setdefault("id", "TESTWEBHOOK01")
    kw.setdefault("url", URL)
    kw.setdefault("event_types", checks.REQUIRED_EVENT_TYPES)
    return webhook_json(**kw)


def _run():
    out = StringIO()
    call_command("paypal_check", stdout=out)
    return out.getvalue()


def _ids():
    return [e.id for e in checks.check_paypal_settings(None)]


def test_t43_settings_checks(settings):
    assert _ids() == []
    settings.PAYPAL_MODE = "prod"
    assert _ids() == ["payments.E001"]
    settings.PAYPAL_MODE = "live"
    settings.PAYPAL_CLIENT_SECRET = ""
    assert _ids() == ["payments.E002"]
    for name in checks.KEY_SETTINGS:
        setattr(settings, name, "")
    assert _ids() == []  # all empty is valid
    settings.PAYPAL_FAKE_ALLOWED = False
    assert _ids() == ["payments.E003"]
    settings.PAYPAL_CLIENT = "integrations.paypal.client.HttpPayPalClient"
    assert _ids() == []


def test_t43_paypal_check_writes_a_row():
    FakePayPalClient.script("get_webhook", _hook())
    assert "ok" in _run()
    row = PayPalCheck.objects.get()
    assert row.ok and row.mode == "sandbox" and row.webhook_id == "TESTWEBHOOK01"
    assert row.client_id_hash == hashlib.sha256(b"test-client-id").hexdigest()
    assert "test-client-secret" not in row.detail + row.client_id_hash
    assert row.merchant_id_hash == hashlib.sha256(b"MERCHANT123").hexdigest()
    [call] = FakePayPalClient.calls_to("create_order")  # one uncaptured EUR 1.00 order
    assert call.kwargs["amount"] == Decimal("1.00") and call.kwargs["currency"] == "EUR"
    assert call.kwargs["custom_id"].startswith("paypal-check-")
    assert not FakePayPalClient.calls_to("capture_order")


def test_t43_a_wrong_or_missing_merchant_id_fails_the_check():
    FakePayPalClient.script("get_webhook", _hook(), _hook(), _hook())
    FakePayPalClient.script("create_order", _order(merchant_id="OTHERMERCHANT"))
    with pytest.raises(CommandError, match="differs"):
        _run()
    no_payee = _order()
    del no_payee["purchase_units"][0]["payee"]
    FakePayPalClient.script("create_order", no_payee)
    with pytest.raises(CommandError, match="no payee"):
        _run()
    FakePayPalClient.script("create_order", PayPalError("boom"))
    with pytest.raises(CommandError, match="order call failed"):
        _run()
    assert not PayPalCheck.objects.filter(ok=True).exists()
    assert not checks.has_passing_check()


@pytest.mark.parametrize(
    "hook",
    [
        _hook(url="https://shop.example/other/"),
        _hook(event_types=("PAYMENT.CAPTURE.COMPLETED",)),
        _hook(id="OTHER"),
        PayPalError("boom"),
    ],
)
def test_t43_paypal_check_failures_exit_nonzero(hook):
    FakePayPalClient.script("get_webhook", hook)
    with pytest.raises(CommandError):
        _run()
    row = PayPalCheck.objects.get()
    assert not row.ok and row.detail


def test_t43_paypal_check_without_keys_fails_without_a_call(settings):
    for name in checks.KEY_SETTINGS:
        setattr(settings, name, "")
    with pytest.raises(CommandError):
        _run()
    assert FakePayPalClient.calls == []


def test_t43_go_live_gaps_follow_the_check(settings):
    assert any("paypal_check" in g for g in order_checks.go_live_gaps())
    FakePayPalClient.script("get_webhook", _hook())
    _run()
    gaps = order_checks.go_live_gaps()
    assert not any("paypal_check" in g or "PayPal keys" in g for g in gaps)
    assert "PayPal mode is not live" in gaps  # the test settings use sandbox
    settings.PAYPAL_MODE = "live"
    assert "PayPal mode is not live" not in order_checks.go_live_gaps()
    settings.PAYPAL_MODE = "sandbox"
    assert not any("staff_summary" in g for g in gaps)  # the tick is registered
    assert not any(
        "plan-008" in g and "fulfilment privacy" not in g for g in gaps
    )  # plan-008 Build A replaced the stubs (T13)
    settings.PAYPAL_CLIENT_ID = "another-id"  # any key change invalidates the check
    assert any("paypal_check" in g for g in order_checks.go_live_gaps())
    settings.PAYPAL_CLIENT_ID = "test-client-id"
    assert not any("paypal_check" in g for g in order_checks.go_live_gaps())
    settings.PAYPAL_WEBHOOK_ID = "CHANGED"
    assert any("paypal_check" in g for g in order_checks.go_live_gaps())


def test_t43_a_newer_failed_check_reopens_the_gap():
    FakePayPalClient.script("get_webhook", _hook(), _hook(url="https://x.example/nope/"))
    _run()
    assert checks.has_passing_check()
    with pytest.raises(CommandError):
        _run()
    assert not checks.has_passing_check()  # the newest run for these settings failed
    FakePayPalClient.script("get_webhook", _hook())
    _run()
    assert checks.has_passing_check()
    PayPalCheck.objects.filter(ok=True).update(webhook_id="OLD")
    assert not checks.has_passing_check()


def test_t43_a_changed_merchant_id_invalidates_the_check(settings):
    FakePayPalClient.script("get_webhook", _hook())
    _run()
    assert checks.has_passing_check()
    settings.PAYPAL_MERCHANT_ID = "ANOTHER"
    assert not checks.has_passing_check()


def test_t43_missing_keys_and_unregistered_summary(settings):
    settings.PAYPAL_WEBHOOK_ID = ""
    assert "PayPal keys are not set" in checks.go_live_gaps()
    task = tick_registry.get_task(checks.SUMMARY_TASK)
    assert task is not None
    tick_registry.unregister(checks.SUMMARY_TASK)
    try:
        assert any("staff_summary" in g for g in order_checks.go_live_gaps())
    finally:
        tick_registry.register(task.name, task.func, task.every, task.max_age, task.timeout)
