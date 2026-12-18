"""Sendcloud labels: create (two phases), look up a pending one, read the PDF, void.

One HTTP call per step and never inside a transaction (the fake client asserts it). Lock order
everywhere: the Order row first, then the Shipment row. Results the caller must show:
`create_label` / `lookup_pending` return the Shipment, whose status is `label_created`,
`label_pending` ("Sendcloud did not answer: check again") or `voided` (`void_reason` says why).
Nothing here logs a tracking number or any customer data: ids, codes and the carrier only.
"""

import logging
import re
import uuid
from datetime import timedelta

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.actors import SYSTEM
from apps.accounts.models import User
from apps.orders.emails import portal_order_url
from apps.orders.errors import Msg, TransitionRefused, ValidationFailed
from apps.orders.models import DeliveryMethod, Order, OrderLine, OrderStatus
from apps.orders.services._common import (
    Actor,
    alert_owners,
    alert_portal_users,
    forbid_own_order,
    fresh_actor,
    lock_order,
    log,
)
from apps.shop.models import ShippingMethod
from integrations.sendcloud import (
    NotConfigured,
    NotFound,
    Parcel,
    ParcelRequest,
    Rejected,
    get_sendcloud_client,
    is_configured,
    sender_address_id,
    shipping_option_code,
    usable_parcels,
)

from ..carriers import CARRIERS
from ..models import TRACKING_REGEX, Shipment, ShipmentSource, ShipmentStatus
from .purge import label_retention_over

logger = logging.getLogger("apps.fulfilment")

DEFAULT_LINE_WEIGHT_G = 500
MAX_WEIGHT_G = 70_000
TRACKING_RE = re.compile(TRACKING_REGEX)
_NOT_TRACKING_CHARS = re.compile(r"[^A-Z0-9-]")
ORPHAN_ORDER_STATUSES = (OrderStatus.CANCELLED, OrderStatus.EXPIRED, OrderStatus.REJECTED)
ORPHAN_BATCH = 10
LOOKUP_MIN_AGE = timedelta(minutes=10)  # "check again" waits at least this long after the request


class NoLabel(Exception):
    """The shipment has no Sendcloud label to show (the view answers 404)."""


def normalise_tracking(raw: str) -> str:
    """Strip spaces, upper-case, drop characters outside [A-Z0-9-]; "" when it still fails the
    4-40 rule (the CHECK would otherwise reject the row)."""
    cleaned = _NOT_TRACKING_CHARS.sub("", (raw or "").upper().replace(" ", ""))
    return cleaned if TRACKING_RE.match(cleaned) else ""


def default_weight_g(order: Order) -> int:
    """Sum of variant weight x qty; a line whose variant has no weight counts 500 g."""
    total = 0
    for line in OrderLine.objects.filter(order_id=order.pk).select_related("variant"):
        weight = line.variant.weight_g
        total += weight * line.qty if weight > 0 else DEFAULT_LINE_WEIGHT_G
    return max(total, 1)


def _user(who: Actor) -> User | None:
    return who if isinstance(who, User) else None


def _live(shipments: list[Shipment]) -> Shipment | None:
    return next((s for s in shipments if s.status != ShipmentStatus.VOIDED), None)


def _lock_shipments(order_id: int) -> list[Shipment]:
    return list(Shipment.objects.select_for_update().filter(order_id=order_id).order_by("id"))


def _order_id_of(shipment_id: int) -> int:
    row = Shipment.objects.filter(pk=shipment_id).values_list("order_id", flat=True).first()
    if row is None:
        raise ValidationFailed("No such shipment.", errors={"shipment": ["No such shipment."]})
    return int(row)


def _standard_uses_sendcloud() -> bool:
    return ShippingMethod.objects.filter(code="standard", carrier="sendcloud").exists()


def _void(shipment: Shipment, who: Actor, reason: str) -> None:
    shipment.status = ShipmentStatus.VOIDED
    shipment.voided_at = timezone.now()
    shipment.voided_by = _user(who)
    shipment.void_reason = reason[:200]
    shipment.save(update_fields=["status", "voided_at", "voided_by", "void_reason"])


def _refusal_reason(exc: Exception) -> str:
    """Fixed text plus the HTTP status, Sendcloud's error code and the field name. Never a
    Sendcloud message: it may echo the address we sent."""
    if not isinstance(exc, Rejected):
        return "Sendcloud is not configured."
    parts = [f"HTTP {exc.status}" if exc.status else "", exc.code, exc.field]
    detail = " ".join(x for x in parts if x)
    return f"Sendcloud refused the label ({detail})." if detail else "Sendcloud refused the label."


def _mark_problem(shipment: Shipment) -> None:
    shipment.status = ShipmentStatus.PROBLEM
    shipment.save(update_fields=["status"])


def _carrier_name(code: str) -> str:
    info = CARRIERS.get(code)
    return info.name if info else code.upper()[:60]


def _finish_created(shipment_id: int, parcel: Parcel, who: Actor) -> Shipment:
    """tx2: Order lock, then Shipment lock; label_pending -> label_created."""
    order_id = _order_id_of(shipment_id)
    with transaction.atomic():
        order = lock_order(order_id)
        shipment = Shipment.objects.select_for_update().get(pk=shipment_id)
        if shipment.status != ShipmentStatus.LABEL_PENDING:
            return shipment  # a double tap or a lookup finished first
        shipment.status = ShipmentStatus.LABEL_CREATED
        shipment.sendcloud_parcel_id = parcel.id
        shipment.sendcloud_shipment_id = parcel.shipment_id[:64]
        shipment.carrier_code = parcel.carrier_code[:20]
        shipment.carrier_name = _carrier_name(parcel.carrier_code)
        shipment.tracking_number = normalise_tracking(parcel.tracking_number)
        shipment.save(
            update_fields=[
                "status",
                "sendcloud_parcel_id",
                "sendcloud_shipment_id",
                "carrier_code",
                "carrier_name",
                "tracking_number",
            ]
        )
        log(
            who,
            "shipment.label_created",
            order,
            {"shipment": shipment.pk, "carrier": shipment.carrier_code},
        )
        return shipment


def _finish_voided(shipment_id: int, who: Actor, reason: str, action: str) -> Shipment:
    order_id = _order_id_of(shipment_id)
    with transaction.atomic():
        order = lock_order(order_id)
        shipment = Shipment.objects.select_for_update().get(pk=shipment_id)
        if shipment.status == ShipmentStatus.VOIDED:
            return shipment
        _void(shipment, who, reason)
        log(who, action, order, {"shipment": shipment.pk})
        return shipment


def _parcel_request(order: Order, shipment: Shipment) -> ParcelRequest:
    # The order keeps the street and number in one line (no house number column): the whole line
    # goes in `street` and `house_number` stays empty.
    return ParcelRequest(
        recipient_name=order.addr_recipient or order.name,
        street=order.addr_street,
        city=order.addr_city,
        postal_code=order.addr_cap,
        weight_g=shipment.weight_g or DEFAULT_LINE_WEIGHT_G,
        external_reference=str(shipment.external_ref),
        order_number=order.number,
        shipping_option_code=shipping_option_code(),
        phone=order.addr_phone or order.phone,
        email=order.email or "",
        sender_address_id=sender_address_id(),
    )


def create_label(order_id: int, *, actor: Actor, weight_g: int | None = None) -> Shipment:
    """Confirmed Standard order with a Sendcloud method -> a label. Returns the shipment (see the
    module docstring for its possible states). Refusals: `TransitionRefused` (409),
    `PermissionDeniedError` (403), `ValidationFailed` (422, bad weight)."""
    if weight_g is not None and not 1 <= weight_g <= MAX_WEIGHT_G:
        raise ValidationFailed(
            errors={"weight_g": [Msg(gettext_noop("Enter a weight between 1 and 70000 grams."))]}
        )
    with transaction.atomic():
        order = lock_order(order_id)
        who = fresh_actor(actor)
        forbid_own_order(order, who)
        if not is_configured() or not _standard_uses_sendcloud():
            raise TransitionRefused(Msg(gettext_noop("Sendcloud labels are not available.")))
        if (
            order.status != OrderStatus.CONFIRMED
            or order.delivery_method != DeliveryMethod.STANDARD
        ):
            raise TransitionRefused(
                Msg(gettext_noop("A label can be made only for a confirmed standard order."))
            )
        if _live(_lock_shipments(order.pk)) is not None:
            raise TransitionRefused(Msg(gettext_noop("This order already has a shipment.")))
        try:
            with transaction.atomic():
                shipment = Shipment.objects.create(
                    order=order,
                    source=ShipmentSource.SENDCLOUD,
                    status=ShipmentStatus.LABEL_PENDING,
                    weight_g=weight_g or default_weight_g(order),
                    created_by=_user(who),
                )
        except IntegrityError:  # ful_one_live: a double tap that slipped past the lock
            raise TransitionRefused(
                Msg(gettext_noop("This order already has a shipment."))
            ) from None
        request = _parcel_request(order, shipment)
        log(who, "shipment.label_requested", order, {"shipment": shipment.pk})
    return _announce(shipment.pk, request, who)


def _announce(shipment_id: int, request: ParcelRequest, who: Actor) -> Shipment:
    """The HTTP step (no transaction open) and tx2."""
    try:
        parcel = get_sendcloud_client().create_parcel(request)
    except (Rejected, NotConfigured) as exc:
        return _finish_voided(shipment_id, who, _refusal_reason(exc), "shipment.label_rejected")
    except Exception as exc:  # Unknown, InvalidResponse, NotFound: the outcome is not known
        logger.warning("sendcloud create_parcel unknown outcome: %s", type(exc).__name__)
        return Shipment.objects.get(pk=shipment_id)
    return _finish_created(shipment_id, parcel, who)


def lookup_pending(shipment_id: int, *, actor: Actor) -> Shipment:
    """ "Check again" for a `label_pending` shipment: found at Sendcloud -> label_created; not
    found -> voided (a new label may be made); no answer -> unchanged. Nothing found while the
    request is under 10 minutes old (Sendcloud may still be creating it) leaves it pending and
    raises `TransitionRefused` ("Sendcloud has not confirmed this label yet...")."""
    order_id = _order_id_of(shipment_id)
    with transaction.atomic():
        order = lock_order(order_id)
        who = fresh_actor(actor)
        forbid_own_order(order, who)
        shipment = Shipment.objects.select_for_update().get(pk=shipment_id)
        if (
            shipment.source != ShipmentSource.SENDCLOUD
            or shipment.status != ShipmentStatus.LABEL_PENDING
        ):
            raise TransitionRefused(Msg(gettext_noop("This label is not waiting for a check.")))
        reference = str(shipment.external_ref)
        young = timezone.now() - shipment.created_at < LOOKUP_MIN_AGE
    try:
        found = usable_parcels(get_sendcloud_client().find_parcels(reference), reference)
    except NotConfigured:  # keys removed: nothing can ever answer, so manual shipping must work
        return _finish_voided(
            shipment_id, who, "Sendcloud is off; label abandoned.", "shipment.label_abandoned"
        )
    except Exception as exc:  # no answer: stay pending
        logger.warning("sendcloud find_parcels failed: %s", type(exc).__name__)
        return Shipment.objects.get(pk=shipment_id)
    if found:
        return _finish_created(shipment_id, found[0], who)
    if young:
        raise TransitionRefused(
            Msg(
                gettext_noop(
                    "Sendcloud has not confirmed this label yet. Check again in a few minutes."
                )
            )
        )
    return _finish_voided(
        shipment_id, who, "No label was made at Sendcloud.", "shipment.label_not_found"
    )


def _read_file(shipment: Shipment) -> bytes | None:
    if not shipment.label_file:
        return None
    try:
        with shipment.label_file.open("rb") as handle:
            return bytes(handle.read())
    except (FileNotFoundError, OSError):
        return None


def label_pdf(shipment_id: int) -> bytes:
    """The label PDF. The first call downloads it from Sendcloud and keeps it in private storage
    (`fulfilment/labels/<shipment id>/<uuid4>.pdf`); later calls read that file. Access control is
    the caller's (staff / owner views). Raises `NoLabel` (no label) or a `SendcloudError`."""
    shipment = Shipment.objects.filter(pk=shipment_id).first()
    if (
        shipment is None
        or shipment.source != ShipmentSource.SENDCLOUD
        or shipment.status in (ShipmentStatus.VOIDED, ShipmentStatus.LABEL_PENDING)
        or shipment.sendcloud_parcel_id is None
        or label_retention_over(shipment.order_id)  # the purge deleted (or will delete) the file
    ):
        raise NoLabel()
    cached = _read_file(shipment)
    if cached is not None:
        return cached
    pdf = get_sendcloud_client().label_pdf(shipment.sendcloud_parcel_id)
    storage = storages["private"]
    name = storage.save(f"fulfilment/labels/{shipment.pk}/{uuid.uuid4()}.pdf", ContentFile(pdf))
    with transaction.atomic():
        locked = Shipment.objects.select_for_update().get(pk=shipment.pk)
        existing = _read_file(locked)
        if existing is not None:  # a parallel request stored one first: keep that, drop ours
            storage.delete(name)
            return existing
        locked.label_file.name = name
        locked.save(update_fields=["label_file"])
    return pdf


def _cancel_at_sendcloud(shipment: Shipment, parcel_id: int) -> None:
    """Cancel at Sendcloud by the stored shipment id (one call; older rows without one make the
    client look it up). "Queued" (202) counts as success; a 404 on the cancel call means it is
    already gone. `Rejected` propagates (the caller decides), so do `Unknown` and
    `InvalidResponse`."""
    try:
        get_sendcloud_client().cancel_parcel(parcel_id, shipment.sendcloud_shipment_id)
    except NotFound:
        return


SHIPPED_MEANWHILE = gettext_noop(
    "The order was shipped meanwhile; the label is cancelled at Sendcloud, "
    "add the tracking by hand."
)
CANCELLABLE = (ShipmentStatus.LABEL_CREATED, ShipmentStatus.PROBLEM)


def void_label(shipment_id: int, *, actor: Actor, reason: str) -> Shipment:
    """Cancel a `label_created` or `problem` label while the order is still Confirmed. Errors:
    `TransitionRefused` (not allowed / Sendcloud refused / the order was shipped during the
    cancel call: the label is then at Sendcloud cancelled, the shipment is marked `problem` and
    the owners and staff get an alert), `ValidationFailed` (no reason), and a `SendcloudError`
    (Unknown / InvalidResponse) when Sendcloud gave no answer: nothing changed."""
    text = (reason or "").strip()
    if not text:
        raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
    order_id = _order_id_of(shipment_id)
    with transaction.atomic():
        order = lock_order(order_id)
        who = fresh_actor(actor)
        forbid_own_order(order, who)
        shipment = Shipment.objects.select_for_update().get(pk=shipment_id)
        if (
            order.status != OrderStatus.CONFIRMED
            or shipment.source != ShipmentSource.SENDCLOUD
            or shipment.status not in CANCELLABLE
            or shipment.sendcloud_parcel_id is None
        ):
            raise TransitionRefused(Msg(gettext_noop("This label cannot be cancelled now.")))
        parcel_id = shipment.sendcloud_parcel_id
    try:
        _cancel_at_sendcloud(shipment, parcel_id)
    except Rejected:
        raise TransitionRefused(
            Msg(gettext_noop("Sendcloud would not cancel this label."))
        ) from None
    shipped_meanwhile = False
    with transaction.atomic():
        order = lock_order(order_id)
        shipment = Shipment.objects.select_for_update().get(pk=shipment_id)
        if shipment.status != ShipmentStatus.VOIDED:
            if order.status != OrderStatus.CONFIRMED:
                # Shipped (or changed) during the HTTP call: a voided shipment would leave the
                # order without one. Keep it as a problem for a person to settle.
                if shipment.status != ShipmentStatus.PROBLEM:
                    _mark_problem(shipment)
                log(who, "shipment.label_void_raced", order, {"shipment": shipment.pk})
                shipped_meanwhile = True
            else:
                _void(shipment, who, text)
                log(who, "shipment.label_voided", order, {"shipment": shipment.pk})
    if shipped_meanwhile:
        alert_portal_users(
            f"shipment-{shipment.pk}-void-raced",
            "Label cancelled after shipping",
            f"The label of order {order.number} was cancelled at Sendcloud while the order was "
            "being shipped. Add the tracking by hand.",
            url=portal_order_url(order),
        )
        raise TransitionRefused(Msg(SHIPPED_MEANWHILE))
    return shipment


def void_orphans(limit: int = ORPHAN_BATCH) -> dict[str, int]:
    """Tick: `label_created` labels on orders that became Cancelled / Expired / Rejected are
    cancelled at Sendcloud and voided. At most `limit` per run; a failure leaves the label for
    the next run, except a refusal by Sendcloud: that label becomes `problem` (owners alerted)
    and leaves the queue."""
    ids = list(
        Shipment.objects.filter(
            source=ShipmentSource.SENDCLOUD,
            status=ShipmentStatus.LABEL_CREATED,
            order__status__in=ORPHAN_ORDER_STATUSES,
        )
        .order_by("id")
        .values_list("pk", flat=True)[:limit]
    )
    stats = {"voided": 0, "problem": 0, "failed": 0}
    for shipment_id in ids:
        try:
            stats["voided" if _void_orphan(shipment_id) else "problem"] += 1
        except Exception as exc:  # one bad label must not stop the others
            logger.warning("orphan label %s not voided: %s", shipment_id, type(exc).__name__)
            stats["failed"] += 1
    return stats


def _void_orphan(shipment_id: int) -> bool:
    """True when voided, False when Sendcloud refused and the label became a problem."""
    order_id = _order_id_of(shipment_id)
    with transaction.atomic():
        lock_order(order_id)
        shipment = Shipment.objects.select_for_update().get(pk=shipment_id)
        if shipment.status != ShipmentStatus.LABEL_CREATED or shipment.sendcloud_parcel_id is None:
            return True
        parcel_id = shipment.sendcloud_parcel_id
    try:
        _cancel_at_sendcloud(shipment, parcel_id)
    except Rejected as exc:
        with transaction.atomic():
            order = lock_order(order_id)
            shipment = Shipment.objects.select_for_update().get(pk=shipment_id)
            if shipment.status == ShipmentStatus.LABEL_CREATED:
                _mark_problem(shipment)
                log(SYSTEM, "shipment.label_cancel_refused", order, {"shipment": shipment.pk})
        alert_owners(
            f"shipment-{shipment_id}-orphan-cancel-refused",
            "Label not cancelled",
            f"Sendcloud would not cancel the label of order {order.number} "
            f"(HTTP {exc.status or '?'}). Cancel it in the Sendcloud panel.",
            url=portal_order_url(order),
        )
        return False
    with transaction.atomic():
        order = lock_order(order_id)
        shipment = Shipment.objects.select_for_update().get(pk=shipment_id)
        if shipment.status != ShipmentStatus.VOIDED:
            _void(shipment, SYSTEM, "The order is no longer open.")
            log(SYSTEM, "shipment.label_voided", order, {"shipment": shipment.pk})
    return True


__all__ = [
    "NoLabel",
    "create_label",
    "label_pdf",
    "lookup_pending",
    "normalise_tracking",
    "void_label",
    "void_orphans",
]
