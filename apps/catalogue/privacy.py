"""The catalogue privacy section (plan-007 §2.17, rank 30): the wishlist."""

from typing import Any

from apps.accounts.privacy import Subject, iso

from .models import WishlistItem

RANK = 30


class CatalogueSection:
    key = "catalogue"
    rank = RANK

    def lock(self, s: Subject) -> None:
        """Nothing to lock: the accounts profile lock serialises the customer's own writes."""

    def blockers(self, s: Subject) -> list[str]:
        return []

    def export(self, s: Subject) -> dict[str, Any]:
        rows = WishlistItem.objects.filter(user_id=s.user_id).select_related("product")
        return {
            "wishlist": [
                {"product": w.product.name_it, "added_at": iso(w.added_at)}
                for w in rows.order_by("-added_at", "id")
            ]
        }

    def erase(self, s: Subject) -> dict[str, int]:
        return {"wishlist_items": WishlistItem.objects.filter(user_id=s.user_id).delete()[0]}
