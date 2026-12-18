"""The fulfilment privacy section (rank 15: after orders, before payments). Blocks erasure while
a Sendcloud label is open on an order that is not final, exports carrier and tracking numbers,
and on erase deletes the label PDFs and blanks the matching webhook bodies."""

from typing import Any

from apps.accounts.privacy import Subject
from apps.orders.models import Order
from apps.orders.privacy import subject_orders
from apps.orders.tokens import FINAL_STATUSES

from .models import SendcloudWebhookEvent, Shipment, ShipmentSource, ShipmentStatus
from .services.purge import delete_label_file

RANK = 15


def _order_ids(s: Subject) -> list[int]:
    """The ids the orders section captured under its locks (see the payments section)."""
    captured = s.captured.get("order_ids")
    if captured is not None:
        return list(captured)
    return list(subject_orders(s).values_list("pk", flat=True))


class FulfilmentSection:
    key = "fulfilment"
    rank = RANK

    def lock(self, s: Subject) -> None:
        """Nothing extra: shipments change under the Order row lock the orders section holds."""

    def blockers(self, s: Subject) -> list[str]:
        open_label = (
            Shipment.objects.filter(order_id__in=_order_ids(s), source=ShipmentSource.SENDCLOUD)
            .exclude(status=ShipmentStatus.VOIDED)
            .exclude(order__status__in=FINAL_STATUSES)
            .exists()
        )
        return ["label_open"] if open_label else []

    def export(self, s: Subject) -> dict[str, Any]:
        rows = Shipment.objects.filter(order_id__in=_order_ids(s))  # voided ones kept numbers too
        numbers = dict(Order.objects.filter(pk__in=_order_ids(s)).values_list("pk", "number"))
        return {
            "shipments": [
                {
                    "order": numbers.get(sh.order_id, ""),
                    "carrier": sh.carrier_name or sh.carrier_code,
                    "tracking_number": sh.tracking_number,
                }
                for sh in rows.order_by("id")
            ]
        }

    def erase(self, s: Subject) -> dict[str, int]:
        shipments = list(Shipment.objects.filter(order_id__in=_order_ids(s)))
        files = sum(delete_label_file(sh, strict=True) for sh in shipments)
        Shipment.objects.filter(pk__in=[sh.pk for sh in shipments]).exclude(void_reason="").update(
            void_reason=""
        )  # a staff-typed reason may name the customer
        parcel_ids = [sh.sendcloud_parcel_id for sh in shipments if sh.sendcloud_parcel_id]
        bodies = (
            SendcloudWebhookEvent.objects.filter(
                parcel_id__in=parcel_ids, raw_body__isnull=False
            ).update(raw_body=None)
            if parcel_ids
            else 0
        )
        return {"label_files": files, "webhook_bodies": bodies}
