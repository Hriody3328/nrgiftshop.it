from dataclasses import dataclass

from django.db.models import Q, QuerySet

from .models import ActivityLog


def recent_activity(
    *, action: str | None = None, actor_id: int | None = None, limit: int = 100
) -> QuerySet[ActivityLog]:
    qs = ActivityLog.objects.all()
    if action:
        qs = qs.filter(action=action)
    if actor_id is not None:
        qs = qs.filter(actor_id=actor_id)
    return qs[:limit]


def for_object(object_type: str, object_id: str | int) -> QuerySet[ActivityLog]:
    return ActivityLog.objects.filter(object_type=object_type, object_id=str(object_id))


# rows whose object is a payment / refund attempt keep the order id in `data["order_id"]`
PAYMENT_OBJECT_TYPES = ("payments.paymentattempt", "payments.refundattempt")


@dataclass(frozen=True)
class ActivityPage:
    rows: list[ActivityLog]
    next_before_id: int | None  # pass as `before_id` to get the next (older) page


def activity_page(
    *,
    actor_id: int | None = None,
    area: str | None = None,
    object_type: str | None = None,
    object_id: str | int | None = None,
    order_id: int | None = None,
    before_id: int | None = None,
    limit: int = 50,
) -> ActivityPage:
    """Newest first, keyset paging by id (no COUNT, stable while rows are appended).

    `order_id` adds the payment and refund attempts of that order. `area` is an action prefix
    without the dot ("order" matches "order.confirmed"). Ids grow with time, so id order is time
    order. One query (the actor comes with the rows)."""
    qs = ActivityLog.objects.select_related("actor")
    if actor_id is not None:
        qs = qs.filter(actor_id=actor_id)
    if area:
        qs = qs.filter(action__startswith=f"{area}.")
    if object_type:
        qs = qs.filter(object_type=object_type)
    if object_id not in (None, ""):
        qs = qs.filter(object_id=str(object_id))
    if order_id is not None:  # the order itself, plus payment / refund attempts that name it
        qs = qs.filter(
            Q(object_type="orders.order", object_id=str(order_id))
            | Q(object_type__in=PAYMENT_OBJECT_TYPES, data__order_id=order_id)
        )
    if before_id is not None:
        qs = qs.filter(id__lt=before_id)
    rows = list(qs.order_by("-id")[: limit + 1])
    more = len(rows) > limit
    rows = rows[:limit]
    return ActivityPage(rows=rows, next_before_id=rows[-1].pk if more else None)
