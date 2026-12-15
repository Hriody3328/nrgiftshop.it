"""The shopping cart (plan-005 Build B). One cart per account or per anonymous session; prices
are never stored here (the pricing engine reads the live ones). Imported by `models.py`."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

MAX_CART_LINES = 20
MAX_CART_QTY = 99
GIFT_NOTE_MAX = 200


class Cart(models.Model):
    """Exactly one owner: a logged-in `user`, or a guest identified by `session_hash`
    (sha256 of the `cart_id` kept in the session)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="cart",
    )
    session_hash = models.CharField(max_length=64, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(Q(user__isnull=False) & Q(session_hash__isnull=True))
                | (Q(user__isnull=True) & Q(session_hash__isnull=False)),
                name="cart_one_owner",
            ),
        ]

    def __str__(self) -> str:
        return f"cart {self.pk}"


class CartItem(models.Model):
    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name="items")
    variant = models.ForeignKey("catalogue.Variant", on_delete=models.CASCADE, related_name="+")
    qty = models.PositiveSmallIntegerField()
    gift_note = models.CharField(max_length=GIFT_NOTE_MAX, blank=True)
    gift_wrap = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["cart", "variant"], name="cartitem_unique_variant"),
            models.CheckConstraint(
                condition=Q(qty__gte=1, qty__lte=MAX_CART_QTY), name="cartitem_qty_range"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.qty} x variant {self.variant_id}"
