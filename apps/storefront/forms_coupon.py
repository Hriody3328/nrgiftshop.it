"""The coupon box: one text field. Everything else (price, discount, email) is never read."""

from typing import Any

from django import forms

from apps.marketing.identity import normalize_code

MAX_TYPED = 40  # the K1 format allows at most 40 characters


class CouponForm(forms.Form):
    code = forms.CharField(max_length=200, required=False, strip=True)

    def typed(self) -> str:
        """What was typed, cut to a size that is safe to show again."""
        return str(self.data.get("code", "") or "").strip()[:MAX_TYPED]

    def normalized(self) -> str | None:
        """The K1 form of the typed code, or None (empty, too long, bad characters)."""
        data: Any = self.cleaned_data if self.is_valid() else {}
        return normalize_code(data.get("code"))
