"""Form for a category, occasion or recipient. It only checks shape; the service owns the rules
(unique slug, image processing, owner check)."""

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

IMAGE_KINDS = ("category", "occasion")


class TermForm(forms.Form):
    name_it = forms.CharField(label=_("Name (Italian)"), max_length=80)
    name_en = forms.CharField(label=_("Name (English)"), max_length=80, required=False)
    slug = forms.SlugField(
        label=_("Slug"),
        max_length=80,
        required=False,
        help_text=_("Leave empty to build it from the Italian name."),
    )
    image = forms.FileField(
        label=_("Image"),
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": "image/*"}),
    )
    clear_image = forms.BooleanField(label=_("Remove the current image"), required=False)
    active = forms.BooleanField(label=_("Visible in the shop"), required=False)

    def __init__(self, *args: Any, kind: str, term: Any = None, **kwargs: Any) -> None:
        if term is not None and "initial" not in kwargs:
            kwargs["initial"] = {
                "name_it": term.name_it,
                "name_en": term.name_en,
                "slug": term.slug,
                "active": getattr(term, "active", True),
            }
        elif term is None:
            kwargs.setdefault("initial", {"active": True})
        super().__init__(*args, **kwargs)
        self.kind = kind
        self.has_image = kind in IMAGE_KINDS
        if kind not in IMAGE_KINDS:
            del self.fields["image"], self.fields["clear_image"]
        if kind != "category":
            del self.fields["active"]
        # one field name per template block; the IT name is the one the owner types first
        self.fields["name_it"].widget.attrs.update(
            {"autocomplete": "off", "autocapitalize": "words"}
        )
