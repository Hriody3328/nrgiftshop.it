"""Server wishlist writes (F16). Only products the public storefront may show are kept."""

from collections.abc import Iterable
from typing import Any

from django.contrib.auth import get_user_model
from django.db import transaction

from apps.accounts.models import Role

from ..errors import CatalogueError, PermissionDeniedError
from ..models import WishlistItem
from ..public_selectors import public_products
from ..wishlist_selectors import MAX_ITEMS, ids_for


class WishlistProductNotFound(CatalogueError):
    """The product is unknown or not public. -> 404"""


class NotCustomer(PermissionDeniedError):
    """The account is no longer a live customer (erased or deactivated). -> 403"""


class WishlistFull(CatalogueError):
    """The list already holds MAX_ITEMS. -> 409 {"code": "limit", "max": 100}"""


def _public_ids(ids: Iterable[int]) -> set[int]:
    return set(public_products().filter(pk__in=set(ids)).values_list("pk", flat=True))


def _lock(user: Any) -> None:
    """Serialise writers of one user (row lock on the user, V25 step 6b), so the cap cannot
    be raced. Uses the user model, not `type(user)`: views pass a lazy `request.user`. The
    caller's object may be stale, so the live-customer check runs on the locked row."""
    row = get_user_model().objects.select_for_update(no_key=True).filter(pk=user.pk).first()
    if row is None or row.role != Role.CUSTOMER or not row.is_active or row.erased_at is not None:
        raise NotCustomer("not an active customer account")


def _trim(user: Any) -> None:
    """Keep the newest MAX_ITEMS rows."""
    keep = list(
        WishlistItem.objects.filter(user=user)
        .order_by("-added_at", "-id")
        .values_list("pk", flat=True)[:MAX_ITEMS]
    )
    WishlistItem.objects.filter(user=user).exclude(pk__in=keep).delete()


@transaction.atomic
def merge(user: Any, ids: Iterable[int]) -> list[int]:
    """Add a guest list. Non-public ids are dropped; the guest order is kept (last = newest)."""
    _lock(user)
    ordered = list(dict.fromkeys(ids))
    allowed = _public_ids(ordered)
    have = set(WishlistItem.objects.filter(user=user).values_list("product_id", flat=True))
    fresh = [pid for pid in ordered if pid in allowed and pid not in have]
    # Guest lists are stored newest first: create the oldest first so added_at follows.
    WishlistItem.objects.bulk_create(
        [WishlistItem(user=user, product_id=pid) for pid in reversed(fresh[:MAX_ITEMS])],
        ignore_conflicts=True,
    )
    _trim(user)
    return ids_for(user.pk)


@transaction.atomic
def add(user: Any, product_id: int) -> list[int]:
    _lock(user)
    if product_id not in _public_ids([product_id]):
        raise WishlistProductNotFound(f"product {product_id} is not available")
    items = WishlistItem.objects.filter(user=user)
    if not items.filter(product_id=product_id).exists():
        if items.count() >= MAX_ITEMS:
            raise WishlistFull(f"the wishlist is limited to {MAX_ITEMS} items")
        WishlistItem.objects.bulk_create(
            [WishlistItem(user=user, product_id=product_id)], ignore_conflicts=True
        )
    return ids_for(user.pk)


@transaction.atomic
def remove(user: Any, product_id: int) -> list[int]:
    _lock(user)
    WishlistItem.objects.filter(user=user, product_id=product_id).delete()
    return ids_for(user.pk)
