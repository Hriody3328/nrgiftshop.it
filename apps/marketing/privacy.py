"""The marketing privacy section (plan-011 D7, rank 25: after payments, before the catalogue).

No lock and no blockers: a reserved use implies an open order, which the orders section already
blocks. Export lists the subject's coupon uses and the personal coupons naming them. Erase deletes
the `CouponRecipient` rows (plaintext email keys); `CouponUse` stays, it holds only a salted hash
(D6), so "one per customer" survives erase-and-re-register.
"""

from typing import Any

from django.db.models import Q

from apps.accounts.privacy import Subject, iso
from apps.orders.privacy import subject_orders

from .identity import email_key
from .models import CouponRecipient, CouponUse

RANK = 25


def _order_ids(s: Subject) -> list[int]:
    captured = s.captured.get("order_ids")
    if captured is not None:
        return list(captured)
    return list(subject_orders(s).values_list("pk", flat=True))


def _keys(s: Subject) -> list[str]:
    emails = {*s.emails, s.account_email}
    return sorted({k for k in (email_key(e) for e in emails) if k})


def _recipient_q(s: Subject) -> Q:
    keys = _keys(s)
    return Q(user_id=s.user_id) | (Q(email_key__in=keys) if keys else Q(pk__in=[]))


class MarketingSection:
    key = "marketing"
    rank = RANK

    def lock(self, s: Subject) -> None:
        """Nothing: coupon uses change under the Order lock the orders section holds."""

    def blockers(self, s: Subject) -> list[str]:
        return []

    def export(self, s: Subject) -> dict[str, Any]:
        uses = (
            CouponUse.objects.filter(order_id__in=_order_ids(s))
            .select_related("coupon", "order")
            .order_by("id")
        )
        personal = (
            CouponRecipient.objects.filter(_recipient_q(s)).select_related("coupon").order_by("id")
        )
        return {
            "coupon_uses": [
                {
                    "code": u.coupon.code,
                    "order": u.order.number,
                    "state": u.state,
                    "discount": str(u.discount),
                    "shipping_waived": str(u.shipping_waived),
                    "reserved_at": iso(u.reserved_at),
                    "consumed_at": iso(u.consumed_at),
                }
                for u in uses
            ],
            "personal_coupons": [
                {"code": r.coupon.code, "created_at": iso(r.coupon.created_at)} for r in personal
            ],
        }

    def erase(self, s: Subject) -> dict[str, int]:
        deleted, _ = CouponRecipient.objects.filter(_recipient_q(s)).delete()
        return {"recipients": deleted}
