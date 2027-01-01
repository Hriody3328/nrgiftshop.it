import uuid
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.core.hosts import shop_url, split_enabled
from apps.payments import checks
from apps.payments.models import PayPalCheck
from integrations.paypal import PayPalError, get_paypal_client


def evaluate() -> tuple[bool, str]:
    """Fetch the webhook record (this obtains an OAuth token first) and judge it. Runs outside
    any transaction. The detail never holds a secret."""
    mode = checks.value("PAYPAL_MODE")
    if mode not in checks.VALID_MODES or not checks.keys_set():
        return False, "PayPal keys are not set"
    webhook_id = checks.value("PAYPAL_WEBHOOK_ID")
    try:
        hook = get_paypal_client().get_webhook(webhook_id)
    except PayPalError as exc:
        return False, f"PayPal call failed: {type(exc).__name__}"
    problems: list[str] = []
    if hook.id != webhook_id:
        problems.append("webhook id differs")
    if not (hook.url or "").split("?")[0].endswith(checks.WEBHOOK_PATH):
        problems.append(f"webhook url does not end with {checks.WEBHOOK_PATH}")
    elif (
        getattr(settings, "IS_PRODUCTION", False)
        and split_enabled()
        and hook.url != shop_url(checks.WEBHOOK_PATH)
    ):  # the portal's address answers 404 there (plan-028)
        problems.append(f"webhook url must be {shop_url(checks.WEBHOOK_PATH)}")
    missing = [t for t in checks.REQUIRED_EVENT_TYPES if t not in hook.event_types]
    if missing:
        problems.append("missing event types: " + ", ".join(missing))
    if problems:
        return False, "; ".join(problems)
    return _check_merchant_id()


def _check_merchant_id() -> tuple[bool, str]:
    """Create one uncaptured EUR 1.00 order and compare its payee with PAYPAL_MERCHANT_ID. The
    order is never approved or captured and expires at PayPal."""
    stamp = timezone.now().strftime("%Y%m%d%H%M%S")
    try:
        order = get_paypal_client().create_order(
            amount=Decimal("1.00"),
            currency="EUR",
            custom_id=f"paypal-check-{stamp}",
            invoice_id=f"paypal-check-{stamp}",
            request_id=str(uuid.uuid4()),
            locale="en",
            description="paypal_check (never captured)",
        )
    except PayPalError as exc:
        return False, f"PayPal order call failed: {type(exc).__name__}"
    if not order.payee_merchant_id:
        return False, "PayPal returned no payee merchant id"
    if order.payee_merchant_id != checks.value("PAYPAL_MERCHANT_ID"):
        return False, "PAYPAL_MERCHANT_ID differs from the merchant id PayPal returned"
    return True, "token, webhook and merchant id ok"


class Command(BaseCommand):
    help = (
        "Check the PayPal settings against PayPal (token, webhook, merchant id via one "
        "uncaptured EUR 1.00 order) and record the result (go-live gate)."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        ok, detail = evaluate()
        PayPalCheck.objects.create(
            mode=checks.value("PAYPAL_MODE")[:7],
            client_id_hash=checks.client_id_hash(),
            webhook_id=checks.value("PAYPAL_WEBHOOK_ID")[:60],
            merchant_id_hash=checks.merchant_id_hash(),
            ok=ok,
            detail=detail[:300],
        )
        mode = getattr(settings, "PAYPAL_MODE", "") or "-"
        if not ok:
            raise CommandError(f"paypal_check FAILED ({mode}): {detail}")
        self.stdout.write(f"paypal_check ok ({mode}): {detail}")
