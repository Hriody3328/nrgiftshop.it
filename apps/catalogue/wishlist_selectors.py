"""Read side of the server wishlist (F16)."""

from .models import WishlistItem

MAX_ITEMS = 100


def ids_for(user_id: int) -> list[int]:
    """Product ids of the user's wishlist, newest first, at most MAX_ITEMS. One query."""
    return list(
        WishlistItem.objects.filter(user_id=user_id)
        .order_by("-added_at", "-id")
        .values_list("product_id", flat=True)[:MAX_ITEMS]
    )
