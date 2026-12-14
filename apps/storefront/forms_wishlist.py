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
