"""The offer card beside the home hero: title, end time (for the countdown) and 2-3 items.

Real offers (date-time range, offer lines) arrive with plan-010; until then `hero_offer()` returns
None and the hero shows no card. With `settings.STOREFRONT_DEMO_OFFER` (dev settings only, never
prod) it returns a demo offer built from public products, so the layout can be seen and tested.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import Exists, OuterRef
from django.utils import timezone
from django.utils.translation import gettext

from apps.catalogue.models import Variant
from apps.catalogue.public_selectors import public_products, with_card_related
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


def hero_offer(lang: str, now: datetime | None = None) -> HeroOffer | None:
    """The running offer for the home hero, or None. plan-010 replaces the demo branch with the
    real active offer (ends_at = its end time, cards = its first offer lines)."""
    now = now or timezone.now()
    if getattr(settings, "STOREFRONT_DEMO_OFFER", False) and settings.DEBUG:
        return _demo_offer(lang, now)
    return None
