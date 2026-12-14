"""Wishlist page (a shell filled by wishlist.js from localStorage) and its cards fragment."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import get_language

from apps.catalogue.public_selectors import public_products, with_card_related
from apps.stock.selectors.stock import annotate_product_stock
from apps.storefront.forms_wishlist import WishlistQueryForm
from apps.storefront.selectors.cards import ShopCard, shop_cards


def wishlist(request: HttpRequest) -> HttpResponse:
    return render(request, "storefront/wishlist.html", {"page_key": "wishlist"})


def wishlist_cards(request: HttpRequest) -> HttpResponse:
    """Cards of the public products among `ids`, in the order given. Others are dropped."""
    form = WishlistQueryForm(request.GET)
    form.is_valid()
    ids: list[int] = form.cleaned_data.get("ids", [])
    cards: list[ShopCard] = []
    if ids:
        lang = "en" if (get_language() or "it").startswith("en") else "it"
        qs = annotate_product_stock(with_card_related(public_products().filter(pk__in=ids)))
        position = {pk: i for i, pk in enumerate(ids)}
        cards = sorted(shop_cards(qs, lang=lang), key=lambda c: position[c.product_id])
    return render(request, "storefront/wishlist/_cards.html", {"cards": cards})
