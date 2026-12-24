"""Query-string forms for the public storefront (plan-003 S6).

Every value comes from a URL a visitor can edit, so these forms never fail: a bad value is dropped
and the default is used (never a 400 or a 500). Lists and lengths are capped.
"""

import re
from collections.abc import Collection
from decimal import Decimal, InvalidOperation
from typing import Any

from django import forms

from .selectors.shop import MAX_PAGE, PRICE_BUCKETS, SORTS, ShopQuery

_SLUG = re.compile(r"[-\w]{1,80}", re.ASCII)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
MAX_SLUGS = 20
MAX_Q = 80
MAX_IDS = 100
MAX_PRICE = Decimal("100000")


def clean_search_text(raw: str) -> str:
    """Trim, drop control characters, collapse spaces, cap at MAX_Q characters."""
    return " ".join(_CONTROL.sub(" ", raw).split())[:MAX_Q]


def _slugs(values: list[str]) -> tuple[str, ...]:
    """Slugs from repeated or comma-separated values: valid ones only, deduplicated, in order."""
    seen: dict[str, None] = {}
    for value in values:
        for part in value[:2000].split(","):
            part = part.strip().lower()
            if _SLUG.fullmatch(part) and part not in seen:
                seen[part] = None
                if len(seen) >= MAX_SLUGS:
                    return tuple(seen)
    return tuple(seen)


def _money(raw: str) -> Decimal | None:
    try:
        value = Decimal(raw.strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value < 0 or value > MAX_PRICE:
        return None
    return value.quantize(Decimal("0.01"))


class ShopFilterForm(forms.Form):
    """The shop query string (`?cat=&occ=&per=&price=&min=&max=&new=&q=&sort=&page=&offer=`)."""

    cat = forms.CharField(required=False)
    occ = forms.CharField(required=False)
    per = forms.CharField(required=False)
    price = forms.CharField(required=False)
    min = forms.CharField(required=False)
    max = forms.CharField(required=False)
    new = forms.CharField(required=False)
    q = forms.CharField(required=False)
    sort = forms.CharField(required=False)
    page = forms.CharField(required=False)
    offer = forms.CharField(required=False)

    def __init__(self, *args: Any, offers: Collection[str] = (), **kwargs: Any) -> None:
        """`offers` = slugs of the active offers: the only values `?offer=` may take besides
        `all` (and only while one is active)."""
        super().__init__(*args, **kwargs)
        self._offers = frozenset(offers)

    def _list(self, name: str) -> tuple[str, ...]:
        return _slugs(self.data.getlist(name))

    def clean_cat(self) -> tuple[str, ...]:
        return self._list("cat")

    def clean_occ(self) -> tuple[str, ...]:
        return self._list("occ")

    def clean_per(self) -> tuple[str, ...]:
        return self._list("per")

    def clean_price(self) -> str:
        value = str(self.cleaned_data.get("price", "")).strip()
        return value if value in PRICE_BUCKETS else ""

    def clean_min(self) -> Decimal | None:
        return _money(str(self.cleaned_data.get("min", "")))

    def clean_max(self) -> Decimal | None:
        return _money(str(self.cleaned_data.get("max", "")))

    def clean_new(self) -> bool:
        return str(self.cleaned_data.get("new", "")).strip().lower() in {"1", "true", "on", "yes"}

    def clean_q(self) -> str:
        return clean_search_text(str(self.cleaned_data.get("q", "")))

    def clean_sort(self) -> str:
        value = str(self.cleaned_data.get("sort", "")).strip()
        return value if value in SORTS else "featured"

    def clean_page(self) -> int:
        raw = str(self.cleaned_data.get("page", "")).strip()
        if not raw.isascii() or not raw.isdigit() or len(raw) > 6:
            return 1
        return min(max(int(raw), 1), MAX_PAGE)

    def clean_offer(self) -> str:
        value = str(self.cleaned_data.get("offer", "")).strip().lower()
        if value == "all":
            return value if self._offers else ""
        return value if value in self._offers else ""

    def to_query(self) -> ShopQuery:
        self.is_valid()  # never fails; fills cleaned_data
        data: dict[str, Any] = self.cleaned_data
        low, high = data.get("min"), data.get("max")
        if low is not None and high is not None and low > high:
            low, high = high, low
        custom = low is not None or high is not None
        return ShopQuery(
            cats=data.get("cat", ()),
            occs=data.get("occ", ()),
            pers=data.get("per", ()),
            price="" if custom else data.get("price", ""),  # custom min/max replaces the bucket
            min_price=low,
            max_price=high,
            new=bool(data.get("new")),
            q=data.get("q", ""),
            sort=data.get("sort", "featured"),
            page=data.get("page", 1),
            offer=data.get("offer", ""),
        )


class WishlistIdsForm(forms.Form):
    """`?ids=1,2,3` -> at most 100 positive ints: non-ints ignored, order kept, deduped."""

    ids = forms.CharField(required=False)

    def clean_ids(self) -> list[int]:
        found: dict[int, None] = {}
        for part in str(self.cleaned_data.get("ids", ""))[:2500].split(","):
            part = part.strip()
            if part.isascii() and part.isdigit() and len(part) <= 18 and int(part) > 0:
                found.setdefault(int(part), None)
                if len(found) >= MAX_IDS:
                    break
        return list(found)

    def id_list(self) -> list[int]:
        self.is_valid()
        return list(self.cleaned_data.get("ids", []))


class SuggestForm(forms.Form):
    """`?q=` for the live search: normalised text, empty when absent."""

    q = forms.CharField(required=False)

    def clean_q(self) -> str:
        return clean_search_text(str(self.cleaned_data.get("q", "")))

    def text(self) -> str:
        self.is_valid()
        return str(self.cleaned_data.get("q", ""))
