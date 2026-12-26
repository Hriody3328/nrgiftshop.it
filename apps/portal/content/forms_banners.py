"""Shape checks of the banner editor (plan-009). Drafts are lenient: every business rule (required
fields, lengths, links, dates, images) is `apps.content.services.banners`'s; its field messages go
back on these fields (`put_errors`). The form checks the choices, the term slugs and the dates."""

from datetime import datetime
from typing import Any

from django import forms
from django.utils import timezone

from apps.catalogue.public_selectors import public_terms
from apps.content import banner_rules
from apps.content.banner_models import Banner, Focus, LinkKind, Position, Tone
from apps.content.services.banners import BannerInput

DT_FORMATS = ["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"]
DT_WIDGET = "%Y-%m-%dT%H:%M"
ACCEPT = "image/jpeg,image/png,image/webp"
PREFIXES = ("cta", "cta2")
TEXT_FIELDS = (
    "name", "eyebrow_it", "eyebrow_en", "headline_it", "headline_en", "accent_it", "accent_en",
    "text_it", "text_en", "cta_text_it", "cta_text_en", "cta2_text_it", "cta2_text_en",
)  # fmt: skip
_LABELS = {
    "name": "Name",
    "eyebrow_it": "Small line above (Italian)",
    "eyebrow_en": "Small line above (English)",
    "headline_it": "Headline (Italian)",
    "headline_en": "Headline (English)",
    "accent_it": "Highlighted words (Italian)",
    "accent_en": "Highlighted words (English)",
    "text_it": "Text (Italian)",
    "text_en": "Text (English)",
    "cta_text_it": "Button text (Italian)",
    "cta_text_en": "Button text (English)",
    "cta2_text_it": "Second button text (Italian)",
    "cta2_text_en": "Second button text (English)",
}


def max_length(name: str) -> int:
    return int(getattr(Banner._meta.get_field(name), "max_length", 0))


def link_ref(data: Any, prefix: str) -> str:
    """The `ref` of the control that matches the chosen kind; the other controls are ignored."""
    kind = data.get(f"{prefix}_kind") or ""
    if kind == LinkKind.PATH:
        return str(data.get(f"{prefix}_path") or "")
    if kind in banner_rules.TERM_KINDS:
        return str(data.get(f"{prefix}_{kind}") or "")
    return ""


def parse_stamp(raw: str) -> datetime | None:
    """The hidden `loaded_at`: ISO with microseconds and an offset, else None."""
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return value if timezone.is_aware(value) else None


def _text(name: str, **attrs: Any) -> forms.CharField:
    widget = forms.Textarea if name.startswith("text_") else forms.TextInput
    attrs = {"maxlength": max_length(name), "autocomplete": "off", **attrs}
    if widget is forms.Textarea:
        attrs["rows"] = 3
    return forms.CharField(required=False, label=_LABELS[name], widget=widget(attrs=attrs))


def _date(label: str, help_text: str) -> forms.DateTimeField:
    return forms.DateTimeField(
        required=False,
        input_formats=DT_FORMATS,
        label=label,
        help_text=help_text,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DT_WIDGET),
    )


def _choice(label: str, choices: list[tuple[str, str]]) -> forms.ChoiceField:
    return forms.ChoiceField(required=False, label=label, choices=choices)


class BannerForm(forms.Form):
    """The editor of one slot's banner (new and edit)."""

    position = _choice("Text position", Position.choices)
    tone = _choice("Text colour", Tone.choices)
    focus = _choice("Focus", Focus.choices)
    starts_at = _date("Start", "Empty: when published (Italian time).")
    ends_at = _date("End", "Optional, Italian time. After it the slot falls back by itself.")
    image = forms.FileField(
        required=False, label="Image", widget=forms.FileInput(attrs={"accept": ACCEPT})
    )
    image_mobile = forms.FileField(
        required=False, label="Phone image (optional)",
        widget=forms.FileInput(attrs={"accept": ACCEPT}),
    )  # fmt: skip
    remove_image_mobile = forms.BooleanField(required=False, label="Remove")
    loaded_at = forms.CharField(required=False, max_length=64, widget=forms.HiddenInput)

    def __init__(self, *args: Any, banner: Banner | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for name in TEXT_FIELDS:
            self.fields[name] = _text(name)
        terms = {kind: public_terms(kind.value) for kind in banner_rules.TERM_KINDS}
        for prefix in PREFIXES:
            empty = "No second button" if prefix == "cta2" else "Choose where it goes"
            self.fields[f"{prefix}_kind"] = _choice(
                "Second button goes to" if prefix == "cta2" else "Button goes to",
                [("", empty), *LinkKind.choices],
            )
            for kind, found in terms.items():
                choices = [("", "Choose from the list")]
                choices += [(t.slug, t.name_en or t.name_it) for t in found]
                # a saved term that left the shop stays choosable (the site falls back to the shop)
                if banner is not None and getattr(banner, f"{prefix}_kind") == kind:
                    saved = getattr(banner, f"{prefix}_ref")
                    if saved and saved not in dict(choices):
                        choices.append((saved, f"{saved} (not in the shop)"))
                self.fields[f"{prefix}_{kind.value}"] = _choice(kind.label, choices)
            self.fields[f"{prefix}_path"] = forms.CharField(
                required=False,
                label="Page address",
                help_text="A page of this site, starting with /it/ or /en/.",
                widget=forms.TextInput(
                    attrs={"autocapitalize": "none", "autocomplete": "off", "spellcheck": "false"}
                ),
            )

    def to_input(self, slot: str) -> BannerInput:
        data = self.cleaned_data
        values: dict[str, Any] = {name: data[name] for name in TEXT_FIELDS}
        for prefix in PREFIXES:
            values[f"{prefix}_kind"] = data[f"{prefix}_kind"]
            values[f"{prefix}_ref"] = link_ref(data, prefix)
        return BannerInput(
            slot=slot,
            position=data["position"] or Position.LEFT,
            tone=data["tone"] or Tone.LIGHT,
            focus=data["focus"] or Focus.MIDDLE_CENTER,
            starts_at=data["starts_at"],
            ends_at=data["ends_at"],
            image=data["image"] or None,
            image_mobile=data["image_mobile"] or None,
            remove_image_mobile=data["remove_image_mobile"],
            **values,
        )

    def put_errors(self, errors: dict[str, list[str]]) -> None:
        """Service messages on their field; a link target goes to the control of its kind."""
        for name, messages in errors.items():
            field: str | None = name
            if name in ("cta_ref", "cta2_ref"):
                prefix = name.removesuffix("_ref")
                kind = self.cleaned_data.get(f"{prefix}_kind") or ""
                field = f"{prefix}_{kind}" if banner_rules.needs_ref(kind) else f"{prefix}_kind"
            if field not in self.fields:
                field = None
            for message in messages:
                self.add_error(field, message)


def initial_of(banner: Banner) -> dict[str, Any]:
    initial: dict[str, Any] = {name: getattr(banner, name) for name in TEXT_FIELDS}
    for name in ("position", "tone", "focus", "starts_at", "ends_at"):
        initial[name] = getattr(banner, name)
    for prefix in PREFIXES:
        kind, ref = getattr(banner, f"{prefix}_kind"), getattr(banner, f"{prefix}_ref")
        initial[f"{prefix}_kind"] = kind
        if banner_rules.needs_ref(kind):
            initial[f"{prefix}_{kind}"] = ref
    initial["loaded_at"] = banner.updated_at.isoformat()
    return initial
