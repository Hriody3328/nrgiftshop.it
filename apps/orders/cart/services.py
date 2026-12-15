"""Cart writes. Every item lookup is `CartItem.objects.get(cart=<current cart>, variant_id=...)`,
so a variant id that is not in the caller's own cart is simply not found (V23). Prices are never
accepted: the pricing engine reads the live ones."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.translation import get_language, gettext, gettext_noop

from apps.catalogue.models import Variant
from apps.stock.errors import ShortStockError

from ..errors import Msg, QuoteRefused, ValidationFailed
from ..models import Cart, CartItem
from ..models_cart import GIFT_NOTE_MAX, MAX_CART_LINES, MAX_CART_QTY
from ..pricing import UNBUYABLE, VariantInfo
from ..selectors import settings_snapshot, variant_infos
from . import session as cart_session
from .selectors import cap_reason

NOTICES_KEY = "cart_notices"


@dataclass(frozen=True)
class Added:
    """`qty` is the quantity now in the cart; `capped_to` is set when the wish was cut down to
    what can be sold ("Disponibili solo N")."""

    qty: int
    capped_to: int | None = None
    capped_by: str = ""  # "stock" or "line" (the shop's per-line limit) when `capped_to` is set


def _touch(cart: Cart) -> None:
    Cart.objects.filter(pk=cart.pk).update(updated_at=timezone.now())


def _lock(cart: Cart) -> Cart:
    return Cart.objects.select_for_update().get(pk=cart.pk)


def _check_qty(qty: int) -> None:
    if not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= MAX_CART_QTY:
        raise ValidationFailed(errors={"qty": [Msg(gettext_noop("Enter a valid quantity."))]})


def _clean_note(note: str) -> str:
    note = note.strip()
    if len(note) > GIFT_NOTE_MAX:
        raise ValidationFailed(errors={"gift_note": [Msg(gettext_noop("This text is too long."))]})
    return note


def _buyable_info(variant_id: int) -> VariantInfo:
    info = variant_infos([variant_id]).get(variant_id)
    if info is None or not info.buyable:
        raise QuoteRefused(Msg(gettext_noop("This item cannot be ordered.")), codes=(UNBUYABLE,))
    return info


def _line_cap(info: VariantInfo) -> tuple[int, str]:
    """What can be put in one line (free stock, at most the shop's `max_line_qty`) and which of
    the two sets it."""
    line_limit = settings_snapshot().max_line_qty
    cap = min(info.available, line_limit, MAX_CART_QTY)
    if cap <= 0:
        raise ShortStockError(
            "Not enough free stock.", variant_id=info.variant_id, available=max(info.available, 0)
        )
    return cap, cap_reason(info.available, line_limit)


def add_item(
    cart: Cart, variant_id: int, qty: int, gift_note: str = "", gift_wrap: bool = False
) -> Added:
    """Add `qty` units to the line (created if new), capped at `min(available, max_line_qty)`.
    Refuses an unbuyable variant, a sold-out one (ShortStockError) and a 21st line."""
    _check_qty(qty)
    note = _clean_note(gift_note)
    info = _buyable_info(variant_id)
    cap, by = _line_cap(info)
    with transaction.atomic():
        _lock(cart)
        item = CartItem.objects.filter(cart=cart, variant_id=variant_id).first()
        if item is None:
            if CartItem.objects.filter(cart=cart).count() >= MAX_CART_LINES:
                raise ValidationFailed(errors={"cart": [Msg(gettext_noop("Your cart is full."))]})
            wanted = qty
            item = CartItem(cart=cart, variant_id=variant_id)
        else:
            wanted = item.qty + qty
        final = min(wanted, cap)
        item.qty = final
        if note:
            item.gift_note = note
        if gift_wrap:
            item.gift_wrap = True
        item.save()
        _touch(cart)
    return Added(final, *((cap, by) if wanted > cap else (None, "")))


def set_item(
    cart: Cart,
    variant_id: int,
    qty: int,
    gift_note: str | None = None,
    gift_wrap: bool | None = None,
) -> Added:
    """Set the line (it must already be in THIS cart, else `CartItem.DoesNotExist`). `None` for
    a gift field leaves it as it is."""
    _check_qty(qty)
    note = None if gift_note is None else _clean_note(gift_note)
    with transaction.atomic():
        _lock(cart)
        item = CartItem.objects.get(cart=cart, variant_id=variant_id)
        info = _buyable_info(variant_id)
        cap, by = _line_cap(info)
        final = min(qty, cap)
        item.qty = final
        if note is not None:
            item.gift_note = note
        if gift_wrap is not None:
            item.gift_wrap = gift_wrap
        item.save()
        _touch(cart)
    return Added(final, *((cap, by) if qty > cap else (None, "")))


def remove_item(cart: Cart, variant_id: int) -> None:
    """Delete the line; `CartItem.DoesNotExist` when it is not in this cart."""
    with transaction.atomic():
        CartItem.objects.get(cart=cart, variant_id=variant_id).delete()
        _touch(cart)


def _name(variant: Variant) -> str:
    p = variant.product
    return (p.name_en or p.name_it) if (get_language() or "it").startswith("en") else p.name_it


def drop_unbuyable(cart: Cart) -> list[str]:
    """Remove lines whose variant can no longer be sold (inactive product / variant / category,
    no price, deleted). Returns one notice per removed line."""
    items = list(CartItem.objects.filter(cart=cart).select_related("variant__product"))
    infos = variant_infos(i.variant_id for i in items)
    notices: list[str] = []
    with transaction.atomic():
        for item in items:
            info = infos.get(item.variant_id)
            if info is not None and info.buyable:
                continue
            item.delete()
            notices.append(
                gettext("%(name)s is no longer available and was removed from your cart.")
                % {"name": _name(item.variant)}
            )
        if notices:
            _touch(cart)
    return notices


def clear(cart: Cart) -> None:
    CartItem.objects.filter(cart=cart).delete()
    _touch(cart)


def merge_on_login(sender: Any, request: Any, user: Any, **kwargs: Any) -> None:
    """`user_logged_in` receiver: fold the guest cart of this session into the account cart.
    Quantities add up and are capped at `min(available, max_line_qty)`; the account's gift note
    wins; unbuyable or sold-out guest lines are dropped; the guest cart is deleted. The session
    keeps its `cart_id` (the limits and `placed_session_hash` keep working)."""
    session = getattr(request, "session", None)
    digest = cart_session.session_hash(session) if session is not None else None
    if digest is None:
        return
    with transaction.atomic():
        guest = Cart.objects.select_for_update().filter(session_hash=digest).first()
        if guest is None:
            return
        mine = Cart.objects.get_or_create(user=user)[0]
        mine = _lock(mine)
        guest_items = list(CartItem.objects.filter(cart=guest).select_related("variant__product"))
        dropped: list[str] = []
        infos = variant_infos(i.variant_id for i in guest_items)
        max_line = settings_snapshot().max_line_qty
        existing = {i.variant_id: i for i in CartItem.objects.filter(cart=mine)}
        for g in guest_items:
            info = infos.get(g.variant_id)
            if info is None or not info.buyable:
                dropped.append(_name(g.variant))
                continue
            cap = min(info.available, max_line, MAX_CART_QTY)
            if cap <= 0:
                dropped.append(_name(g.variant))
                continue
            mine_item = existing.get(g.variant_id)
            if mine_item is not None:
                mine_item.qty = min(mine_item.qty + g.qty, cap)
                mine_item.gift_note = mine_item.gift_note or g.gift_note
                mine_item.gift_wrap = mine_item.gift_wrap or g.gift_wrap
                mine_item.save()
            elif len(existing) < MAX_CART_LINES:
                existing[g.variant_id] = CartItem.objects.create(
                    cart=mine,
                    variant_id=g.variant_id,
                    qty=min(g.qty, cap),
                    gift_note=g.gift_note,
                    gift_wrap=g.gift_wrap,
                )
            else:
                dropped.append(_name(g.variant))
        guest.delete()
        _touch(mine)
    if dropped and session is not None:
        # shown once by the cart page / drawer (`pop_merge_notices`)
        session[NOTICES_KEY] = [*session.get(NOTICES_KEY, []), *dropped][:MAX_CART_LINES]


def pop_merge_notices(session: Any) -> list[str]:
    """The one-time notice about guest lines the login merge could not keep (empty when none)."""
    names = session.pop(NOTICES_KEY, None)
    if not names:
        return []
    return [
        gettext("Some items from your earlier cart could not be added: %(names)s.")
        % {"names": ", ".join(str(n) for n in names)}
    ]


def prune_stale(days: int = 30) -> str:
    """Tick task: delete carts untouched for `days` days."""
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = Cart.objects.filter(updated_at__lt=cutoff).delete()
    return f"deleted {deleted} rows"
