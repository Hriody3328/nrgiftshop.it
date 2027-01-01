"""Cart reads. `cart_view` loads the facts once (`build_context`) and prices the basket with the
pure engine, so the drawer shows the same numbers checkout and the order will."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.db.models import Prefetch, Sum
from django.utils.translation import get_language, gettext

from apps.catalogue.models import ProductImage

from .. import pricing
from ..models import Cart, CartItem
from ..models_cart import MAX_CART_QTY
from ..pricing import CustomerRef, Quote, QuoteItem
from ..selectors import build_context
from . import session as cart_session


def current_cart(request: Any, create: bool = False) -> Cart | None:
    """The account's cart for a logged-in user, else the session's guest cart. Without `create`
    nothing is written: no cart_id and no row appear for a visitor who never added anything."""
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        if create:
            return Cart.objects.get_or_create(user=user)[0]
        return Cart.objects.filter(user=user).first()
    digest = cart_session.session_hash(request.session, create=create)
    if digest is None:
        return None
    if create:
        return Cart.objects.get_or_create(session_hash=digest)[0]
    return Cart.objects.filter(session_hash=digest).first()


def cart_count(request: Any) -> int:
    """Units in the cart (0 without a cart)."""
    cart = current_cart(request)
    if cart is None:
        return 0
    return CartItem.objects.filter(cart=cart).aggregate(n=Sum("qty"))["n"] or 0


def cap_reason(available: int, line_limit: int) -> str:
    """Why a line stops growing: "stock" (free stock is the lower bound) or "line" (the shop's
    per-line limit is)."""
    return "stock" if available <= min(line_limit, MAX_CART_QTY) else "line"


@dataclass(frozen=True)
class CartPart:
    """One priced part of a cart line: an offer part and/or a normal part (plan-010 OF8)."""

    qty: int
    unit_price: Decimal
    list_price: Decimal
    line_total: Decimal
    on_offer: bool = False
    offer_split: str = ""


@dataclass(frozen=True)
class CartLine:
    variant_id: int
    name: str
    label: str
    image: str
    slug: str
    qty: int
    max_qty: int
    gift_note: str
    gift_wrap: bool
    list_price: Decimal
    unit_price: Decimal
    line_total: Decimal
    error: str | None = None
    available: int | None = None
    cap_reason: str = "stock"
    parts: tuple[CartPart, ...] = ()  # offer part first, then the normal part
    on_offer: bool = False  # any part is on offer
    offer_split: str = ""  # why the offer part is smaller than the line ("left" / "max")
    returnable: bool = True  # False: the customer must know before ordering


@dataclass(frozen=True)
class CartView:
    lines: list[CartLine]
    quote: Quote
    free_ship_left: Decimal | None  # None: no free-shipping threshold set
    notices: list[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return sum(ln.qty for ln in self.lines)


def _english() -> bool:
    return (get_language() or "it").startswith("en")


def _pick(it: str, en: str) -> str:
    return (en or it) if _english() else it


def short_text(name: str, left: int) -> str:
    """What the shopper reads when a cart line asks for more than there is."""
    if left <= 0:
        return gettext("%(name)s is sold out. Remove it from your cart.") % {"name": name}
    return gettext("%(name)s: only %(n)d available.") % {"name": name, "n": left}


def _items_for_view(cart: Cart) -> list[CartItem]:
    images = Prefetch(
        "variant__product__images", queryset=ProductImage.objects.order_by("sort", "id")
    )
    return list(
        CartItem.objects.filter(cart=cart)
        .select_related("variant__product", "variant__value1", "variant__value2", "variant__image")
        .prefetch_related(images)
        .order_by("id")
    )


def _label(item: CartItem) -> str:
    values = [v for v in (item.variant.value1, item.variant.value2) if v is not None]
    return " / ".join(_pick(v.value_it, v.value_en) for v in values)


def _image(item: CartItem) -> str:
    img = item.variant.image
    if img is None:
        imgs = list(item.variant.product.images.all())
        img = imgs[0] if imgs else None
    return img.thumb.url if img is not None and img.thumb else ""


def cart_view(
    cart: Cart | None,
    *,
    delivery: str = "standard",
    cap: str = "",
    option: str = "A",
    level: str = "guest",
    coupon_code: str = "",
    customer: CustomerRef | None = None,
) -> CartView:
    """Lines and totals of `cart` for the drawer / checkout (read-only, no writes)."""
    items = _items_for_view(cart) if cart is not None else []
    quote_items = [QuoteItem(i.variant_id, i.qty, i.gift_note, i.gift_wrap) for i in items]
    ctx = build_context(
        quote_items,
        delivery_method=delivery,
        cap=cap,
        payment_option=option,
        level=level,
        coupon_code=coupon_code,
        customer=customer,
    )
    q = pricing.quote(quote_items, ctx)
    by_variant: dict[int, list[pricing.QuoteLine]] = {}
    for qline in q.lines:  # a split gives two quote lines of one variant, offer part first
        by_variant.setdefault(qline.variant_id, []).append(qline)
    cap_line = ctx.settings.max_line_qty
    lines: list[CartLine] = []
    notices: list[str] = []
    for item in items:
        parts = by_variant.get(item.variant_id, [])
        ql = parts[0] if parts else None
        info = ctx.variants.get(item.variant_id)
        free = info.available if info is not None else 0
        product = item.variant.product
        name = _pick(product.name_it, product.name_en)
        if ql is not None and ql.error == pricing.SHORT_STOCK:
            notices.append(short_text(name, ql.available or 0))
        lines.append(
            CartLine(
                variant_id=item.variant_id,
                name=name,
                label=_label(item),
                image=_image(item),
                slug=_pick(product.slug_it, product.slug_en),
                qty=item.qty,
                max_qty=max(min(free, cap_line), 0),
                gift_note=item.gift_note,
                returnable=product.returnable,
                gift_wrap=item.gift_wrap,
                list_price=ql.list_price if ql else Decimal("0.00"),
                unit_price=ql.unit_price if ql else Decimal("0.00"),
                line_total=sum((p.line_total for p in parts), Decimal("0.00")),
                error=ql.error if ql else pricing.UNBUYABLE,
                available=ql.available if ql else None,
                cap_reason=cap_reason(free, cap_line),
                parts=tuple(
                    CartPart(
                        p.qty, p.unit_price, p.list_price, p.line_total, p.on_offer, p.offer_split
                    )
                    for p in parts
                ),
                on_offer=any(p.on_offer for p in parts),
                offer_split=next((p.offer_split for p in parts if p.on_offer), ""),
            )
        )
    threshold = ctx.settings.free_shipping_threshold
    goods = q.subtotal - q.coupon_discount  # K9: the same value the shipping provider compares
    left = None if threshold is None else max(threshold - goods, Decimal("0.00"))
    return CartView(lines=lines, quote=q, free_ship_left=left, notices=notices)
