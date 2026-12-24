"""The offer card beside the home hero: title, end time (for the countdown) and 2-3 items.

`hero_offer()` returns the real running offer (plan-010 OF27): the first active offer, its end time
for the countdown and up to three of its products that are not sold out, with their offer price.
With `settings.STOREFRONT_DEMO_OFFER` and DEBUG (dev only, never prod) a demo offer built from
public products shows when NO real offer is running, so the layout can be seen and tested.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import Exists, F, OuterRef, QuerySet
from django.utils import timezone
from django.utils.translation import gettext

from apps.catalogue.models import Product, Variant
from apps.catalogue.public_selectors import public_products, with_card_related
from apps.marketing.models import OfferLine
from apps.marketing.offer_selectors import ActiveOffer, active_offers
from apps.stock.selectors.stock import annotate_product_stock

from .cards import ShopCard, shop_cards

OFFER_ITEMS = 3
DEMO_DAYS = 3


@dataclass(frozen=True)
class HeroOffer:
    title: str
    ends_at: datetime  # aware; the countdown runs to this moment
    cards: list[ShopCard]
    is_demo: bool = False
    slug: str = ""  # the shop view of this offer (?offer=<slug>); "" for the demo

    @property
    def left(self) -> dict[str, str]:
        """Time left at render time (two digits each), so the countdown is right before JS runs."""
        secs = max(0, int((self.ends_at - timezone.now()).total_seconds()))
        parts = {"d": secs // 86400, "h": secs // 3600 % 24, "m": secs // 60 % 60, "s": secs % 60}
        return {k: f"{v:02d}" for k, v in parts.items()}


def _demo_offer(lang: str, now: datetime) -> HeroOffer | None:
    """Demo: products on sale first (a live variant with a compare-at price), then the newest.
    Ends at local midnight DEMO_DAYS days from today."""
    on_sale = Variant.objects.filter(
        product_id=OuterRef("pk"), active=True, price__isnull=False, compare_at_price__isnull=False
    )
    qs = (
        annotate_product_stock(with_card_related(public_products()))
        .annotate(on_sale=Exists(on_sale))
        .order_by("-on_sale", "-created_at", "-id")
    )
    cards = [c for c in shop_cards(qs[: OFFER_ITEMS * 2], lang=lang) if not c.sold_out]
    if len(cards) < 2:
        return None
    local = timezone.localtime(now)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return HeroOffer(
        title=gettext("Offer of the week"),
        ends_at=midnight + timedelta(days=DEMO_DAYS),
        cards=cards[:OFFER_ITEMS],
        is_demo=True,
    )


@dataclass(frozen=True)
class HeroPlan:
    """The running offer and the query of its candidate products, before any card is built."""

    offer: ActiveOffer
    qs: QuerySet[Product]
    order: dict[int, int]


def hero_plan(offer: ActiveOffer, now: datetime) -> HeroPlan | None:
    """The offer's first products (in line order) that could show; None when it has no line left."""
    ids = list(
        dict.fromkeys(
            OfferLine.objects.filter(
                offer_id=offer.id,
                starts_at__lte=now,
                ends_at__gt=now,
                offer_qty__gt=F("reserved_qty") + F("sold_qty"),
            )
            .order_by("pk")
            .values_list("product_id", flat=True)[: OFFER_ITEMS * 4]
        )
    )
    if not ids:
        return None
    qs = annotate_product_stock(with_card_related(public_products().filter(pk__in=ids)))
    return HeroPlan(offer, qs, {pk: i for i, pk in enumerate(ids)})


def hero_finish(plan: HeroPlan, cards: list[ShopCard], lang: str) -> HeroOffer | None:
    """Keep the in-stock cards that carry the offer price (the grid's `offer_prices` call filled
    them), in line order."""
    cards = sorted(
        (c for c in cards if not c.sold_out and c.offer is not None),
        key=lambda c: plan.order[c.product_id],
    )[:OFFER_ITEMS]
    if not cards:
        return None
    offer = plan.offer
    return HeroOffer(title=offer.title(lang), ends_at=offer.ends_at, cards=cards, slug=offer.slug)


def _real_offer(offer: ActiveOffer, lang: str, now: datetime) -> HeroOffer | None:
    plan = hero_plan(offer, now)
    if plan is None:
        return None
    return hero_finish(plan, shop_cards(plan.qs, lang=lang), lang)


def hero_offer(
    lang: str,
    now: datetime | None = None,
    offers: tuple[ActiveOffer, ...] | None = None,
) -> HeroOffer | None:
    """The running offer for the home hero, or None. A real offer always wins over the demo."""
    now = now or timezone.now()
    found = active_offers(now) if offers is None else offers
    for offer in found[:1]:
        real = _real_offer(offer, lang, now)
        if real is not None:
            return real
    if not found and getattr(settings, "STOREFRONT_DEMO_OFFER", False) and settings.DEBUG:
        return _demo_offer(lang, now)
    return None
