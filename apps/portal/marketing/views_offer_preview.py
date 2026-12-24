"""The live preview and the product pickers of the offer form (plan-010 OF31, A16, A18). The owner
only; none of them writes anything. The preview POST leaves out the file inputs, so it shows the
saved image (or the styled card), never an upload. The preview renders the storefront's own
partials (strip, shop banner, product card) in Italian and English, so it cannot drift from the
shop."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue.models import Product, Variant
from apps.catalogue.selectors import ProductCard, card_from_values
from apps.marketing import offer_rules
from apps.marketing import offer_selectors as osel
from apps.marketing.models import Offer
from apps.portal.orders.views import protect

from .forms_offers import (
    MAX_PRODUCTS,
    MAX_VARIANTS_HINT,
    Block,
    OfferForm,
    blocks_for_new_products,
    blocks_from_post,
    is_digits,
    over_budget,
)

LANGS = (("it", "IT"), ("en", "EN"))


@dataclass(frozen=True)
class PreviewOffer:
    """Shaped like the storefront's `ActiveOffer` (what `_offer_strip` / `_offer_banner` read)."""

    title_it: str
    title_en: str
    subtitle_it: str
    subtitle_en: str
    ends_at: datetime | None
    max_pct: int
    banner_desktop_url: str
    banner_mobile_url: str


@dataclass(frozen=True)
class PreviewCardOffer:
    """Shaped like the storefront's `CardOffer` (what `product_card.html` reads as `card_offer`)."""

    price: Decimal
    list_price: Decimal
    pct: int
    varies: bool


def _picked(request: HttpRequest) -> set[int]:
    """Product ids already in the form: every block posts a hidden `present` id, kept or removed
    (a removed block comes back with "Undo", never as a second block with the same ids)."""
    raw = (
        request.GET.getlist("present")
        + request.GET.getlist("products")
        + request.GET.getlist("exclude")
    )
    return {int(i) for i in raw if is_digits(i)}


def banner_urls(offer: Offer | None, form: OfferForm) -> tuple[str, str]:
    """The saved banner images the preview shows (none when the owner ticked Remove)."""
    if offer is None:
        return "", ""
    out = []
    for name in ("banner_desktop", "banner_mobile"):
        image = getattr(offer, name)
        removed = bool(form.data.get(f"remove_{name}"))
        out.append(image.url if image and not removed else "")
    return out[0], out[1]


def preview_context(
    form: OfferForm, blocks: list[Block], images: tuple[str, str] = ("", "")
) -> dict[str, Any]:
    """Template context of `_preview.html`: the storefront strip, shop banner and one product
    card for the values as they stand now, in Italian and English. Nothing is validated here
    beyond what is needed to price a line (the save does the rest)."""
    if form.is_bound:
        form.is_valid()  # fills `cleaned_data` with the fields that are valid
        data: dict[str, Any] = form.cleaned_data
    else:
        data = dict(form.initial)
    priced = [(b, r) for b in blocks for r in b.rows if r.on and r.offer_price is not None]
    title_it = data.get("title_it", "")
    if not title_it and not priced:
        return {"pv": None}
    top = max(
        (offer_rules.pct_of(r.price, r.offer_price) for _b, r in priced if r.offer_price), default=0
    )
    offer = PreviewOffer(
        title_it=title_it or "…",
        title_en=data.get("title_en", ""),
        subtitle_it=data.get("subtitle_it", ""),
        subtitle_en=data.get("subtitle_en", ""),
        ends_at=data.get("ends_at"),
        max_pct=top,
        banner_desktop_url=images[0],
        banner_mobile_url=images[1],
    )
    card_offer: PreviewCardOffer | None = None
    cards: dict[str, ProductCard] = {}
    if priced:
        block, row = min(priced, key=lambda br: br[1].offer_price or br[1].price)
        offered = row.offer_price or row.price
        shown = [r.price for r in block.rows if r.on and r.offer_price is not None]
        card_offer = PreviewCardOffer(
            price=offered,
            list_price=row.price,
            pct=offer_rules.pct_of(row.price, offered),
            varies=len({r.offer_price for r in block.rows if r.on and r.offer_price}) > 1,
        )
        cards = {
            code: card_from_values(
                name_it=block.name, category_it=block.category, prices=shown, lang=code
            )
            for code, _tag in LANGS
        }
    return {
        "pv": {
            "langs": [
                {"code": code, "tag": tag, "card": cards.get(code), "card_offer": card_offer}
                for code, tag in LANGS
            ],
            "offer": offer,
            "count": len(priced),
            "max_pct": top,
        }
    }


@require_role(Role.OWNER)
@require_POST
def offer_preview(request: HttpRequest) -> HttpResponse:
    """The form as it stands now (always 200). `offer` names the offer being edited so its saved
    banner images show."""
    form = OfferForm(request.POST)
    blocks = blocks_from_post(request.POST)
    offer_id = request.POST.get("offer", "")
    offer = Offer.objects.filter(pk=int(offer_id)).first() if is_digits(offer_id) else None
    context = preview_context(form, blocks, banner_urls(offer, form))
    return protect(render(request, "portal/offers/_preview.html", context))


@require_role(Role.OWNER)
@require_GET
def offer_products(request: HttpRequest) -> HttpResponse:
    """Up to 20 products matching the search (2+ characters), minus the ones already in the form."""
    q = request.GET.get("q", "").strip()
    skip = _picked(request)
    found = [p for p in osel.search_products(q) if p.product_id not in skip]
    context = {"found": found, "q": q, "short": 0 < len(q) < 2}
    return protect(render(request, "portal/offers/_pick.html", context), form=False)


def _blocks_response(request: HttpRequest, blocks: list[Block]) -> HttpResponse:
    """The new blocks, or a short refusal when they would not fit the form's field budget (the
    refusal is swapped into `#of-limit`; a success clears it)."""
    picked = _picked(request)
    have = Variant.objects.filter(product_id__in=picked).count() if picked else 0
    products = len(picked) + len(blocks)
    variants = have + sum(len(b.rows) for b in blocks)
    if over_budget(products, variants):
        message = _(
            "Not added: one form holds up to %(n)s products and about %(v)s variants. "
            "Remove a product first, or make a second offer."
        ) % {"n": MAX_PRODUCTS, "v": MAX_VARIANTS_HINT}
        response = render(request, "portal/offers/_limit.html", {"message": message})
        response["HX-Retarget"] = "#of-limit"
        response["HX-Reswap"] = "innerHTML"
        return protect(response, form=False)
    return protect(
        render(request, "portal/offers/_blocks.html", {"blocks": blocks, "clear_limit": True}),
        form=False,
    )


@require_role(Role.OWNER)
@require_GET
def offer_product_lines(request: HttpRequest, product_id: int) -> HttpResponse:
    """One product block with its variants and the free stock of each (nothing when the product
    is already in the form)."""
    if not Product.objects.filter(pk=product_id).exists():
        raise Http404("No such product")
    if product_id in _picked(request):
        return HttpResponse("")
    return _blocks_response(request, blocks_for_new_products([product_id]))


@require_role(Role.OWNER)
@require_GET
def offer_category_lines(request: HttpRequest, category_id: int | None = None) -> HttpResponse:
    """ "Add a whole category": a block per active product of the category, at most 50 (A18).
    The category is the path id, or `category` from the picker's select."""
    if category_id is None:
        raw = request.GET.get("category", "")
        if not is_digits(raw):
            return HttpResponse("")
        category_id = int(raw)
    skip = _picked(request)
    picks = osel.category_lines(category_id, limit=MAX_PRODUCTS)
    ids = [p.product_id for p in picks if p.variants and p.product_id not in skip]
    return _blocks_response(request, blocks_for_new_products(ids))
