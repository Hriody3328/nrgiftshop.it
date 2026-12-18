"""Sendcloud `parcel_status_changed` webhook: verify, store, apply to the shipment.

It updates the shipment's carrier status only. It never calls an orders status or money service
and takes no Order lock (the Shipment row lock only), so a carrier "delivered" leaves the order
Shipped. Nothing but `raw_body` holds personal data; logs carry ids and codes only.
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.orders.emails import portal_order_url
from apps.orders.models import Order
from apps.orders.services._common import alert_portal_users
from integrations.sendcloud import webhook_secret
from integrations.sendcloud.signature import SIGNATURE_HEADER, verify_signature

from .. import carrier_status
from ..models import SendcloudWebhookEvent, Shipment, ShipmentStatus, WebhookResult
from .labels import normalise_tracking

__all__ = ["SIGNATURE_HEADER", "BadSignature", "BadWebhook", "receive"]

logger = logging.getLogger("apps.fulfilment")

ACTION = "parcel_status_changed"


class BadSignature(Exception):
    """The signature header does not match the body. Nothing was stored."""


class BadWebhook(Exception):
    """Valid signature, unusable JSON or shape. The delivery was stored with result=error."""


@dataclass(frozen=True)
class Parsed:
    action: str
    parcel_id: int
    status_id: int
    status_text: str
    event_at: datetime  # for the audit row only (carrier time, else the processing time)
    carrier_at: datetime | None  # the carrier's own change time: the only one used for ordering
    tracking: str = ""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _ms_to_datetime(value: Any) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def parse(raw: bytes) -> Parsed | str:
    """The usable parts of the body, or a short error text (no body content in it)."""
    try:
        data = json.loads(raw)
    except ValueError:
        return "not JSON"
    if not isinstance(data, dict):
        return "body is not an object"
    action = data.get("action")
    if not isinstance(action, str):
        return "no action"
    parcel = data.get("parcel")
    status = parcel.get("status") if isinstance(parcel, dict) else None
    if not isinstance(parcel, dict) or not _is_int(parcel.get("id")):
        return "no parcel id"
    if not isinstance(status, dict) or not _is_int(status.get("id")):
        return "no status id"
    # Sendcloud: order by the carrier's own change time, not by `timestamp` (processing time).
    # When it is null nothing time-ordered is taken from the event.
    carrier_at = _ms_to_datetime(data.get("carrier_status_change_timestamp"))
    event_at = carrier_at or _ms_to_datetime(data.get("timestamp"))
    if event_at is None:
        return "no timestamp"
    text = status.get("message")
    tracking = parcel.get("tracking_number")
    return Parsed(
        action=action[:60],
        parcel_id=parcel["id"],
        status_id=status["id"],
        status_text=text if isinstance(text, str) else "",
        event_at=event_at,
        carrier_at=carrier_at,
        tracking=tracking if isinstance(tracking, str) else "",
    )


def _loose_parcel_id(raw: bytes) -> int | None:
    """The parcel id of a body that failed `parse`, when it still has an integer one (so an
    erasure finds the error row)."""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    parcel = data.get("parcel") if isinstance(data, dict) else None
    value = parcel.get("id") if isinstance(parcel, dict) else None
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) < 2**62:
        return value
    return None


def _alert_problem(shipment: Shipment, status_id: int) -> None:
    order = Order.objects.get(pk=shipment.order_id)
    alert_portal_users(
        f"shipment-{shipment.pk}-problem-{status_id}",
        "Parcel problem",
        f"The carrier reports a problem with the parcel of order {order.number}.",
        url=portal_order_url(order),
    )


def _apply(shipment: Shipment, parsed: Parsed) -> str:
    """Under the Shipment lock. Returns the event result."""
    if shipment.status == ShipmentStatus.VOIDED:
        return WebhookResult.IGNORED
    fields: list[str] = []
    if parsed.tracking and not shipment.tracking_number:
        number = normalise_tracking(parsed.tracking)
        if number:
            shipment.tracking_number = number
            fields.append("tracking_number")
    if parsed.carrier_at is None:  # no carrier time: keep the status and the clock as they are
        if fields:
            shipment.save(update_fields=fields)
        return WebhookResult.OK
    at = shipment.carrier_status_at
    if at is not None and (
        parsed.carrier_at < at
        or (parsed.carrier_at == at and shipment.carrier_status_code == str(parsed.status_id))
    ):
        if fields:
            shipment.save(update_fields=fields)
        return WebhookResult.STALE
    old_status = shipment.status
    new_status = carrier_status.next_status(parsed.status_id, old_status)
    shipment.carrier_status_code = str(parsed.status_id)
    shipment.carrier_status_text = parsed.status_text[:120]
    shipment.carrier_status_at = parsed.carrier_at
    fields += ["carrier_status_code", "carrier_status_text", "carrier_status_at"]
    if new_status is not None and new_status != old_status:
        shipment.status = new_status
        fields.append("status")
        if new_status == ShipmentStatus.VOIDED:
            shipment.voided_at = timezone.now()
            shipment.void_reason = "Cancelled at Sendcloud."
            fields += ["voided_at", "void_reason"]
    shipment.save(update_fields=fields)
    if new_status == ShipmentStatus.PROBLEM and old_status != ShipmentStatus.PROBLEM:
        _alert_problem(shipment, parsed.status_id)
    return WebhookResult.OK


def receive(raw_body: bytes, signature_header: str) -> str:
    """Verify the signature (before anything is stored), then store and apply the event in one
    transaction. Returns the result (`ok`, `ignored`, `unknown_parcel`, `stale`); a duplicate
    delivery answers `ok`. Raises `BadSignature` (nothing stored), `BadWebhook` (stored with
    result=error); a database error propagates so Sendcloud retries."""
    if not verify_signature(raw_body, signature_header, webhook_secret()):
        raise BadSignature()
    key = hashlib.sha256(raw_body).hexdigest()
    parsed = parse(raw_body)
    now = timezone.now()
    with transaction.atomic():
        existing = SendcloudWebhookEvent.objects.filter(event_key=key).first()
        if existing is not None:
            return _duplicate(existing)
        try:
            with transaction.atomic():
                event = SendcloudWebhookEvent.objects.create(
                    event_key=key,
                    action=parsed.action if isinstance(parsed, Parsed) else "",
                    parcel_id=(
                        parsed.parcel_id
                        if isinstance(parsed, Parsed)
                        else _loose_parcel_id(raw_body)
                    ),
                    status_code=str(parsed.status_id)[:20] if isinstance(parsed, Parsed) else "",
                    event_at=parsed.event_at if isinstance(parsed, Parsed) else None,
                    raw_body=raw_body,
                    received_at=now,
                )
        except IntegrityError:  # a parallel delivery of the same body won the insert
            return _duplicate(SendcloudWebhookEvent.objects.get(event_key=key))
        if isinstance(parsed, str):
            event.result = WebhookResult.ERROR
            event.error_text = parsed[:200]
        elif parsed.action != ACTION:
            event.result = WebhookResult.IGNORED
        else:
            shipment = (
                Shipment.objects.select_for_update()
                .filter(sendcloud_parcel_id=parsed.parcel_id)
                .first()
            )
            event.result = (
                WebhookResult.UNKNOWN_PARCEL if shipment is None else _apply(shipment, parsed)
            )
        event.processed_at = timezone.now()
        event.save(update_fields=["result", "error_text", "processed_at"])
        result = event.result
    if result == WebhookResult.ERROR:
        raise BadWebhook()
    return result


def _duplicate(existing: SendcloudWebhookEvent) -> str:
    if existing.result == WebhookResult.ERROR:
        raise BadWebhook()
    return WebhookResult.OK
