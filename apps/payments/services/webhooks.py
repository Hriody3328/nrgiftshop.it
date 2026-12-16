"""PayPal webhooks (plan-006 S7, S19, S20, §Webhook, A1, A7, R6, R7).

Two halves. `receive_event` runs inside the request: cheap checks first (headers, time, size,
JSON shape; no outbound call until they pass), then PayPal's signature check on the RAW bytes,
then one INSERT. `process_due_events` is the tick: it re-fetches every resource by id from PayPal
(`get_capture`, `get_refund`) and hands THAT to the gate. A webhook payload is never money and
never an amount: at most it tells us which resource to fetch, or (disputes, unverifiable
reversals) which order to flag. Nothing here captures.

What is stored is the event with payer data removed (`integrations.paypal.redact`), not the raw
bytes: after the signature check we never need the exact bytes again. The five `PAYPAL-*` headers
are kept for audit; everything is blanked after 90 days (`summary.purge_webhook_bodies`).
"""

import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core import ratelimit
from apps.orders.models import Order, Payment, PaymentKind
from apps.orders.services._common import lock_order
from integrations.paypal import (
    NotFound,
    PayPalCapture,
    PayPalError,
    PayPalRefund,
    get_paypal_client,
)
from integrations.paypal.protocol import parse_up_capture_id, valid_id
from integrations.paypal.redact import redact

from ..errors import WebhookRejected, WebhookVerifyUnavailable
from ..models import (
    AttemptStatus,
    PaymentAttempt,
    PayPalWebhookEvent,
    RefundAttempt,
    RefundStatus,
    WebhookStatus,
)
from . import gate
from .alerts import alert as _alert
from .alerts import money_risk
from .gate import Verdict

logger = logging.getLogger(__name__)

MAX_BODY = 256 * 1024  # S7
MAX_SKEW = timedelta(minutes=5)
REQUIRED_HEADERS = (
    "PAYPAL-TRANSMISSION-ID",
    "PAYPAL-TRANSMISSION-TIME",
    "PAYPAL-TRANSMISSION-SIG",
    "PAYPAL-CERT-URL",
    "PAYPAL-AUTH-ALGO",
)
SIGFAIL_LIMIT = 5  # S19: more than this many bad signatures in an hour alerts once
SIGFAIL_WINDOW = 3600
IP_FAIL_LIMIT = 3  # failed signatures from one address in IP_FAIL_WINDOW: then no more verify calls
IP_FAIL_WINDOW = 600
VERIFY_CAP = 60  # verify calls to PayPal per minute, all callers together
VERIFY_CAP_WINDOW = 60
# 4xx answers that say something about OUR call (credentials, timeout, quota), not the signature
_NOT_A_REJECTION = frozenset({401, 403, 408, 429})
MAX_TRIES = 8
BACKOFF_MINUTES = (1, 5, 15, 60, 180)  # then 180 again
LEASE = timedelta(minutes=10)  # a claimed event is not claimed again until this has passed

_EVENT_ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,60}")
_EVENT_TYPE_RE = re.compile(r"[A-Z0-9_.]{1,80}")
_RESOURCE_TYPE_RE = re.compile(r"[A-Za-z_]{1,40}")
_CODE_RE = re.compile(r"[A-Za-z_]{1,40}")


# --- the request half (S7) ---------------------------------------------------------------------
def _reject(why: str) -> WebhookRejected:
    logger.info("paypal webhook rejected: %s", why)
    return WebhookRejected(why)


def _transmission_ok(value: str, now: datetime) -> bool:
    try:
        sent = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return False
    return sent.tzinfo is not None and abs(now - sent) <= MAX_SKEW


def _parse_body(raw_body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw_body)
    except (ValueError, RecursionError):
        raise _reject("body is not JSON") from None
    if not isinstance(data, dict):
        raise _reject("body is not an object")
    event_id, event_type = data.get("id"), data.get("event_type")
    if not isinstance(event_id, str) or _EVENT_ID_RE.fullmatch(event_id) is None:
        raise _reject("bad event id")
    if not isinstance(event_type, str) or _EVENT_TYPE_RE.fullmatch(event_type) is None:
        raise _reject("bad event type")
    return data


def _signature_failed() -> None:
    """Count a failed signature (S19). The first failure over the limit in an hour alerts once
    (the alert key is the hour, and `notify` dedupes on it)."""
    result = ratelimit.hit(
        "pay:hook:sigfail", "all", limit=SIGFAIL_LIMIT, window_seconds=SIGFAIL_WINDOW
    )
    if not result.allowed:
        hour = int(timezone.now().timestamp() // SIGFAIL_WINDOW)
        _alert(
            f"paypal-sigfail-{hour}",
            "PayPal webhook signature failures",
            f"More than {SIGFAIL_LIMIT} webhook calls failed the PayPal signature check in the "
            "last hour. Someone may be probing the endpoint.",
        )


def _fail_key(client_ip: str) -> str:
    return "pay:hook:ipfail:" + hashlib.sha256(client_ip.encode()).hexdigest()


def _ip_blocked(client_ip: str) -> bool:
    """Read only: this address already failed the signature check too often (S19)."""
    return int(cache.get(_fail_key(client_ip), 0)) >= IP_FAIL_LIMIT


def _count_ip_failure(client_ip: str) -> None:
    key = _fail_key(client_ip)
    cache.add(key, 0, IP_FAIL_WINDOW)
    try:
        cache.incr(key)
    except ValueError:  # expired between add and incr: start again
        cache.set(key, 1, IP_FAIL_WINDOW)


def _is_rejection(exc: PayPalError) -> bool:
    """PayPal answered 4xx to the verify call: the request itself was bad (a forged header, a
    malformed cert URL). Timeouts, 5xx and our own auth or quota problems are not the sender's
    fault."""
    code = exc.status_code
    return code is not None and 400 <= code < 500 and code not in _NOT_A_REJECTION


def receive_event(*, raw_body: bytes, headers: Mapping[str, str], client_ip: str) -> None:
    """The webhook request. Returns normally only when the event is verified and stored (or was
    already handled). Raises `WebhookRejected` (400) or `WebhookVerifyUnavailable` (500: nothing
    stored, PayPal retries). The per-IP request limit is the view's job. `client_ip` is the
    already-hashed address key: it only feeds the failure breaker and is never logged."""
    upper = {str(k).upper(): str(v) for k, v in headers.items()}
    if any(not upper.get(name) for name in REQUIRED_HEADERS):
        raise _reject("missing PAYPAL-* header")
    if not raw_body or len(raw_body) > MAX_BODY:
        raise _reject("body size")
    now = timezone.now()
    if not _transmission_ok(upper["PAYPAL-TRANSMISSION-TIME"], now):
        raise _reject("stale or unreadable transmission time")
    data = _parse_body(raw_body)  # all of the above happen before any outbound call (T16)
    if _ip_blocked(client_ip):
        raise _reject("too many failed signatures from this address")  # PayPal is not called
    webhook_id = getattr(settings, "PAYPAL_WEBHOOK_ID", "")
    if not webhook_id:
        raise WebhookVerifyUnavailable("webhook id not configured")
    cap = ratelimit.hit(
        "pay:hook:verify", "all", limit=VERIFY_CAP, window_seconds=VERIFY_CAP_WINDOW
    )
    if not cap.allowed:
        raise WebhookVerifyUnavailable("verify call cap reached")  # PayPal retries later
    try:
        ok = get_paypal_client().verify_webhook_signature(
            raw_body=raw_body, headers=upper, webhook_id=webhook_id
        )
    except PayPalError as exc:
        if _is_rejection(exc):
            _count_ip_failure(client_ip)
            _signature_failed()
            raise _reject("verify call refused") from exc
        logger.warning("paypal webhook verify failed: %s", type(exc).__name__)
        raise WebhookVerifyUnavailable(type(exc).__name__) from exc
    if not ok:
        _count_ip_failure(client_ip)
        _signature_failed()
        raise _reject("bad signature")
    _store(data, upper, now)


def _store(data: dict[str, Any], upper: Mapping[str, str], now: datetime) -> None:
    resource = data.get("resource")
    resource_id = resource.get("id") if isinstance(resource, dict) else None
    resource_type = data.get("resource_type")
    fields: dict[str, Any] = {
        "event_type": data["event_type"],
        "resource_type": resource_type
        if isinstance(resource_type, str) and _RESOURCE_TYPE_RE.fullmatch(resource_type)
        else "",
        "resource_id": resource_id
        if isinstance(resource_id, str) and valid_id(resource_id)
        else "",
        "raw_body": json.dumps(redact(data), separators=(",", ":")).encode(),
        "headers": redact({name: upper[name] for name in REQUIRED_HEADERS}),
    }
    try:
        with transaction.atomic():
            PayPalWebhookEvent.objects.create(
                event_id=data["id"], next_try_at=now, received_at=now, **fields
            )
        return
    except IntegrityError:
        pass  # a redelivery
    with transaction.atomic():
        event = PayPalWebhookEvent.objects.select_for_update().get(event_id=data["id"])
        if event.status in (WebhookStatus.OK, WebhookStatus.IGNORED):
            return  # handled: a no-op (T15)
        if event.status == WebhookStatus.FAILED:
            event.tries = 0  # PayPal sent it again: give it a fresh run of retries
        event.status = WebhookStatus.RECEIVED
        event.next_try_at = now
        event.raw_body = fields["raw_body"]
        event.headers = fields["headers"]
        event.save(update_fields=["status", "tries", "next_try_at", "raw_body", "headers"])


# --- the tick half -----------------------------------------------------------------------------
class _Retry(Exception):
    """This event cannot be settled yet: try again later (status `error`)."""


Result = tuple[str, str]  # (WebhookStatus.OK | IGNORED, a short note)
OK: Result = (WebhookStatus.OK, "")


def process_due_events(*, budget_seconds: int = 60, limit: int = 20) -> int:
    """Process `received` / `error` events that are due, oldest first, until the budget or the
    limit is reached. Returns how many events were worked on. The row lock is held only to claim
    an event (never across HTTP)."""
    deadline = time.monotonic() + budget_seconds
    worked = 0
    while worked < limit and time.monotonic() < deadline:
        event_id = _claim_next()
        if event_id is None:
            break
        _process(event_id)
        worked += 1
    return worked


def _claim_next() -> int | None:
    now = timezone.now()
    with transaction.atomic():
        event = (
            PayPalWebhookEvent.objects.select_for_update(skip_locked=True)
            .filter(status__in=[WebhookStatus.RECEIVED, WebhookStatus.ERROR], next_try_at__lte=now)
            .order_by("received_at", "id")
            .first()
        )
        if event is None:
            return None
        event.tries += 1
        event.next_try_at = now + LEASE  # crash safety: due again after the lease
        event.save(update_fields=["tries", "next_try_at"])
        return event.pk


def _process(event_id: int) -> None:
    event = PayPalWebhookEvent.objects.get(pk=event_id)
    try:
        status, note = _dispatch(event)
    except _Retry as exc:
        _retry(event, str(exc))
    except PayPalError as exc:
        _retry(event, f"{type(exc).__name__} {exc.issue or ''} {exc.debug_id or ''}".strip())
    except Exception as exc:  # a bug or a bad state must not lose the event
        logger.exception("paypal webhook %s failed", event.event_id)
        _retry(event, f"unexpected {type(exc).__name__}")
    else:
        PayPalWebhookEvent.objects.filter(pk=event.pk).update(
            status=status, processed_at=timezone.now(), error_text=note[:300]
        )


def _retry(event: PayPalWebhookEvent, text: str) -> None:
    """Backoff 1, 5, 15, 60, 180 min, then 180; after MAX_TRIES -> `failed` + owner alert (T20)."""
    if event.tries >= MAX_TRIES:
        PayPalWebhookEvent.objects.filter(pk=event.pk).update(
            status=WebhookStatus.FAILED, processed_at=timezone.now(), error_text=text[:300]
        )
        _alert(
            f"paypal-webhook-failed-{event.event_id}",
            "PayPal webhook event failed",
            f"Event {event.event_id} ({event.event_type}) failed after {MAX_TRIES} tries: "
            f"{text[:120]}. Check the PayPal dashboard.",
        )
        return
    delay = BACKOFF_MINUTES[min(max(event.tries, 1), len(BACKOFF_MINUTES)) - 1]
    PayPalWebhookEvent.objects.filter(pk=event.pk).update(
        status=WebhookStatus.ERROR,
        next_try_at=timezone.now() + timedelta(minutes=delay),
        error_text=text[:300],
    )


def _dispatch(event: PayPalWebhookEvent) -> Result:
    if event.raw_body is None:
        return (WebhookStatus.IGNORED, "body purged")
    payload = json.loads(bytes(event.raw_body))
    resource = payload.get("resource") if isinstance(payload, dict) else None
    handler = _HANDLERS.get(event.event_type)
    if handler is None:
        return (WebhookStatus.IGNORED, "event type not handled")
    return handler(resource if isinstance(resource, dict) else {})


def _resource_id(resource: Mapping[str, Any]) -> str:
    value = resource.get("id")
    if not isinstance(value, str) or not valid_id(value) or len(value) > 60:
        raise _Retry("bad resource id")  # retried, then failed + alert: never silently dropped
    return value


def _our_capture(capture_id: str | None) -> Payment | None:
    if not capture_id:
        return None
    return Payment.objects.filter(
        kind=PaymentKind.PAYMENT, method="paypal", paypal_capture_id=capture_id
    ).first()


# --- capture events (S3, S4 live in the gate) --------------------------------------------------
def _attempt_hint(capture: PayPalCapture) -> PaymentAttempt | None:
    query = Q(paypal_capture_id=capture.id)
    if capture.paypal_order_id:
        query |= Q(paypal_order_id=capture.paypal_order_id)
    return PaymentAttempt.objects.filter(query).order_by("id").first()


def _capture_event(resource: Mapping[str, Any], *, expect_pending: bool = False) -> Result:
    """COMPLETED / PENDING / DENIED: GET the capture and let the gate decide from THAT (T19)."""
    capture = get_paypal_client().get_capture(_resource_id(resource))
    hint = _attempt_hint(capture)
    waiting = hint is not None and hint.status in (
        AttemptStatus.CAPTURING,
        AttemptStatus.PENDING,
    )
    outcome = gate.record_capture(capture, attempt=hint)
    if outcome.verdict == Verdict.PENDING and not expect_pending:
        raise _Retry("capture not settled yet")
    if outcome.verdict == Verdict.DECLINED and waiting:
        _alert(
            f"paypal-denied-{capture.id}",
            "PayPal declined a payment",
            f"PayPal declined capture {capture.id}, which an order was waiting for.",
        )
    return OK


def _on_completed(resource: Mapping[str, Any]) -> Result:
    return _capture_event(resource)


def _on_pending(resource: Mapping[str, Any]) -> Result:
    return _capture_event(resource, expect_pending=True)


# --- refund events (A7) ------------------------------------------------------------------------
def _matching_attempt(refund: PayPalRefund) -> RefundAttempt | None:
    """Our portal refund: by PayPal refund id, else by `custom_id` (= its request id)."""
    attempt = RefundAttempt.objects.filter(paypal_refund_id=refund.id).first()
    if attempt is None and refund.custom_id:
        try:
            request_id = uuid.UUID(refund.custom_id)
        except ValueError:
            return None
        attempt = RefundAttempt.objects.filter(request_id=request_id).first()
    return attempt


def _refund_event(resource: Mapping[str, Any], *, dashboard_allowed: bool) -> Result:
    refund = get_paypal_client().get_refund(_resource_id(resource))
    if refund.capture_id is None:
        _alert(
            f"paypal-refund-noparent-{refund.id}",
            "PayPal refund without a capture",
            f"PayPal refund {refund.id} does not name its capture. Nothing was recorded.",
        )
        return (WebhookStatus.OK, "no parent capture")
    capture = _our_capture(refund.capture_id)
    if capture is None:  # not recorded (yet): wait; after the last try the owner is told
        raise _Retry("parent capture is not in the ledger")
    attempt = _matching_attempt(refund)
    if attempt is not None:
        gate.record_refund(attempt.pk, refund)
        return OK
    if RefundAttempt.objects.filter(
        capture=capture, status=RefundStatus.PENDING, paypal_refund_id__isnull=True
    ).exists():
        raise _Retry("a portal refund is pending: wait for its refund id")  # A7
    if not dashboard_allowed:
        return (WebhookStatus.IGNORED, "no refund attempt")
    outcome = gate.record_dashboard_refund(capture, refund)
    if outcome.verdict == Verdict.PENDING:
        raise _Retry("dashboard refund not completed yet")
    return OK


def _on_refunded(resource: Mapping[str, Any]) -> Result:
    return _refund_event(resource, dashboard_allowed=True)


def _on_refund_update(resource: Mapping[str, Any]) -> Result:
    return _refund_event(resource, dashboard_allowed=False)


# --- reversal (R6) -----------------------------------------------------------------------------
def _on_reversed(resource: Mapping[str, Any]) -> Result:
    """PAYMENT.CAPTURE.REVERSED. R6 (docs checked, no sample payload): PayPal documents the
    related method as "Refund captured payment", so the resource is taken to be a refund-shaped
    object (`resource_type: refund`, links `up` -> the capture). We GET it as a refund and use ITS
    amount and parent. If that cannot be fetched or does not fit, NO money is written from the
    payload: the order is flagged for the owner."""
    rid = resource.get("id")
    if not isinstance(rid, str) or not valid_id(rid) or len(rid) > 60:
        return _reversal_unverified(resource)
    try:
        refund = get_paypal_client().get_refund(rid)
    except NotFound:  # PAYPAL-ASSUMPTION: R6, the resource is not retrievable as a refund
        return _reversal_unverified(resource)
    except PayPalError:  # timeout / 5xx: flag the order now, and let the retry record the money
        _reversal_unverified(resource, check_failed=True)
        raise
    capture = _our_capture(refund.capture_id)
    if refund.capture_id is None or refund.currency != gate.EUR:
        return _reversal_unverified(resource)
    if capture is None:
        raise _Retry("parent capture is not in the ledger")
    if (
        RefundAttempt.objects.filter(paypal_refund_id=refund.id).exists()
        or Payment.objects.filter(paypal_refund_id=refund.id, kind=PaymentKind.REFUND).exists()
    ):
        return _reversal_unverified(resource)  # that id is one of our refunds, not a reversal
    if refund.status != "COMPLETED":
        raise _Retry("reversal not completed yet")
    gate.record_reversal(capture, resource_id=refund.id, amount=refund.amount)
    return OK


def _reversal_unverified(resource: Mapping[str, Any], *, check_failed: bool = False) -> Result:
    """Locate the order from the signed payload only (parent capture via the `up` link, or the
    resource id when it is a capture id), flag it and alert. No money row. Keyed per reversal
    resource, so a second reversal on the same capture is recorded again after the owner cleared
    the flag. `check_failed`: the GET failed (not a 404); the event stays queued for a retry."""
    candidates = [parse_up_capture_id(resource.get("links")), resource.get("id")]
    capture = next(
        (c for c in (_our_capture(x) for x in candidates if isinstance(x, str)) if c is not None),
        None,
    )
    if capture is None:
        _alert(
            f"paypal-reversal-unknown-{resource.get('id')}"[:100],
            "PayPal reversal for an unknown capture",
            "PayPal reported a reversal we cannot match to any payment. Check the dashboard.",
        )
        return (WebhookStatus.OK, "reversal for an unknown capture")
    rid = str(resource.get("id"))[:40]
    with transaction.atomic():
        order = lock_order(capture.order_id)
        money_risk(  # always recorded and alerted, even on an order flagged for something else
            order,
            "paypal_reversal_unverified",
            key=f"paypal-reversal-{'check' if check_failed else 'unverified'}-{capture.pk}-{rid}",
            title="PayPal reversal needs your check",
            message=(
                f"Order {order.number}: PayPal reports a reversal we could not verify. No money "
                "was recorded. Check the PayPal dashboard and the order."
            ),
        )
    return (WebhookStatus.OK, "flagged: reversal unverified")


# --- disputes (R7): flag and alert, never money ------------------------------------------------
def _dispute_order(resource: Mapping[str, Any]) -> Order | None:
    transactions = resource.get("disputed_transactions")
    for item in transactions if isinstance(transactions, list) else []:
        sid = item.get("seller_transaction_id") if isinstance(item, dict) else None
        capture = _our_capture(sid) if isinstance(sid, str) else None
        if capture is not None:
            return Order.objects.get(pk=capture.order_id)
    return None


def _code(value: object) -> str:
    return value if isinstance(value, str) and _CODE_RE.fullmatch(value) else "unknown"


def _dispute_id(resource: Mapping[str, Any]) -> str:
    value = resource.get("dispute_id")
    return value if isinstance(value, str) and valid_id(value) else "unknown"


def _on_dispute_open(resource: Mapping[str, Any]) -> Result:
    dispute_id = _dispute_id(resource)
    order = _dispute_order(resource)
    if order is None:
        _alert(
            f"paypal-dispute-unknown-{dispute_id}",
            "PayPal dispute for an unknown payment",
            f"PayPal dispute {dispute_id} does not match any of our payments. Check PayPal.",
        )
        return (WebhookStatus.OK, "dispute for an unknown payment")
    status = _code(resource.get("status"))
    with transaction.atomic():
        locked = lock_order(order)
        money_risk(  # always recorded and alerted, even on an order flagged for something else
            locked,
            "dispute",
            key=f"paypal-dispute-{dispute_id}-{status}",
            title="PayPal dispute",
            message=(
                f"Order {locked.number}: PayPal dispute {dispute_id} is {status}. "
                "Delivery is blocked until you review it."
            ),
        )
    return OK


def _on_dispute_resolved(resource: Mapping[str, Any]) -> Result:
    """R7: alert with the outcome; no reinstatement row and no flag change."""
    dispute_id = _dispute_id(resource)
    outcome = resource.get("dispute_outcome")
    code = _code(outcome.get("outcome_code") if isinstance(outcome, dict) else None)
    order = _dispute_order(resource)
    where = f"Order {order.number}: " if order is not None else ""
    _alert(
        f"paypal-dispute-resolved-{dispute_id}",
        "PayPal dispute resolved",
        f"{where}PayPal dispute {dispute_id} is resolved ({code}). Nothing was recorded; "
        "review the order and PayPal.",
    )
    return OK


_HANDLERS: dict[str, Callable[[Mapping[str, Any]], Result]] = {
    "PAYMENT.CAPTURE.COMPLETED": _on_completed,
    "PAYMENT.CAPTURE.PENDING": _on_pending,
    "PAYMENT.CAPTURE.DENIED": _on_pending,
    "PAYMENT.CAPTURE.DECLINED": _on_pending,  # the v2 name of the same thing
    "PAYMENT.CAPTURE.REFUNDED": _on_refunded,
    "PAYMENT.REFUND.PENDING": _on_refund_update,
    "PAYMENT.REFUND.FAILED": _on_refund_update,
    "PAYMENT.CAPTURE.REVERSED": _on_reversed,
    "CUSTOMER.DISPUTE.CREATED": _on_dispute_open,
    "CUSTOMER.DISPUTE.UPDATED": _on_dispute_open,
    "CUSTOMER.DISPUTE.RESOLVED": _on_dispute_resolved,
}
