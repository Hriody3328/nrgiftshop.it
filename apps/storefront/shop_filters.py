"""What the shop page says about the chosen filters: its title and one removable tag per filter.

Pure presentation (D0008): the filters themselves are parsed by `ShopFilterForm` and applied by
`selectors.shop`. A tag is a plain link to the same page without that filter, so it also works
without JavaScript.
"""

from dataclasses import dataclass
from decimal import Decimal

from django.http import QueryDict
from django.utils.translation import gettext

from apps.core.money import format_eur

from .selectors.shop import FacetOption, Facets, ShopQuery


@dataclass(frozen=True)
class FilterTag:
    label: str
    href: str  # "?..." of the same page without this filter
    name: str  # the field of the filter form and, for a tick box, its value: shop.js unticks it
    value: str = ""


def _without(params: QueryDict, names: tuple[str, ...], value: str = "") -> str:
    """The query string without `names` (or, with `value`, without that one of its values). The
    page number goes too: fewer filters means a new list."""
    left = params.copy()
    for name in ("page", "more"):
        left.pop(name, None)
    for name in names:
        rest = [v for v in left.getlist(name) if value and v != value]
        if rest:
            left.setlist(name, rest)
        else:
            left.pop(name, None)
    for name in [key for key in left if not any(left.getlist(key))]:
        left.pop(name)  # the filter form also sends its empty fields
    return f"?{left.urlencode()}"


def _price_label(low: Decimal | None, high: Decimal | None) -> str:
    if low is not None and high is not None:
        return f"{format_eur(low)} - {format_eur(high)}"
    if low is not None:
        return gettext("From %(price)s") % {"price": format_eur(low)}
    return gettext("Up to %(price)s") % {"price": format_eur(high or 0)}


def _names(options: list[FacetOption]) -> dict[str, str]:
    return {o.slug: o.name for o in options}


def filter_tags(query: ShopQuery, facets: Facets, params: QueryDict) -> list[FilterTag]:
    """One tag per active filter, in the order of the sidebar; unknown slugs get none."""
    tags: list[FilterTag] = []
    if query.q:
        tags.append(FilterTag(f"“{query.q}”", _without(params, ("q",)), "q"))
    if query.offer:
        name = _names(facets.offers).get(query.offer, gettext("All offers"))
        tags.append(FilterTag(name, _without(params, ("offer",)), "offer"))
    groups = (
        ("cat", query.cats, facets.cats),
        ("occ", query.occs, facets.occs),
        ("per", query.pers, facets.pers),
    )
    for key, chosen, options in groups:
        names = _names(options)
        tags += [
            FilterTag(names[slug], _without(params, (key,), slug), key, slug)
            for slug in chosen
            if slug in names
        ]
    if query.custom_price:
        label = _price_label(query.min_price, query.max_price)
        tags.append(FilterTag(label, _without(params, ("min", "max", "price")), "price"))
    elif query.price:
        label = _names(facets.prices).get(query.price, query.price)
        tags.append(FilterTag(label, _without(params, ("price",)), "price"))
    if query.new:
        tags.append(FilterTag(gettext("New arrivals"), _without(params, ("new",)), "new", "1"))
    return tags


def shop_title(query: ShopQuery, facets: Facets) -> str:
    """The name of the only category or offer chosen, else "Shop"."""
    if query.q:
        return gettext("Search results")
    if len(query.cats) == 1 and query.cats[0] in _names(facets.cats):
        return _names(facets.cats)[query.cats[0]]
    if not query.cats and query.offer:
        return _names(facets.offers).get(query.offer, gettext("Offers"))
    return gettext("Shop")
