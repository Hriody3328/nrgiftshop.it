"""Wishlist query parsing (S6): bad values are dropped, never an error."""

import re

from django import forms

MAX_IDS = 100
_ID = re.compile(r"[0-9]{1,18}")


class WishlistQueryForm(forms.Form):
    ids = forms.CharField(required=False, strip=True)

    def clean_ids(self) -> list[int]:
        """Positive integers from `ids=1,2,3`: non-integers ignored, order kept, duplicates
        dropped, at most MAX_IDS."""
        raw = str(self.cleaned_data.get("ids") or "")[:2500]  # 100 ids of 18 digits + commas
        seen: set[int] = set()
        out: list[int] = []
        for part in raw.split(","):
            part = part.strip()
            if not _ID.fullmatch(part):
                continue
            n = int(part)
            if n > 0 and n not in seen:
                seen.add(n)
                out.append(n)
                if len(out) == MAX_IDS:
                    break
        return out


def _is_id(value: object) -> bool:
    """A positive JSON integer (booleans are not ids)."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 10**18


class WishlistSyncForm(forms.Form):
    """JSON body of `wishlist_sync` POST: `{"ids": [...]}`, newest first, at most MAX_IDS."""

    ids = forms.Field(required=False)  # raw JSON value, checked in clean_*

    def clean_ids(self) -> list[int]:
        ids = self.cleaned_data["ids"]
        if not isinstance(ids, list) or len(ids) > MAX_IDS or not all(_is_id(i) for i in ids):
            raise forms.ValidationError("invalid ids")
        return list(ids)


class WishlistItemForm(forms.Form):
    """JSON body of `wishlist_items` POST: `{"product_id": n, "on": bool}`."""

    product_id = forms.Field(required=False)  # raw JSON value, checked in clean_*
    on = forms.Field(required=False)  # raw JSON value, checked in clean_*

    def clean_product_id(self) -> int:
        value = self.cleaned_data["product_id"]
        if not _is_id(value):
            raise forms.ValidationError("invalid product_id")
        return int(value)

    def clean_on(self) -> bool:
        value = self.cleaned_data["on"]
        if not isinstance(value, bool):
            raise forms.ValidationError("invalid on")
        return value
