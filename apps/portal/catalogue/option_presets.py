"""Ready-made options of the "Add an option" dialog: one tap fills the names, a chip adds a value.
Only suggestions: the server saves whatever the form sends."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Suggestion:
    it: str
    en: str
    swatch: str = ""  # CSS class suffix of the colour dot (products.css, .pv-sw-*)


@dataclass(frozen=True)
class Preset:
    key: str
    it: str
    en: str
    icon: str
    values: tuple[Suggestion, ...]


OPTION_PRESETS = (
    Preset(
        "colour",
        "Colore",
        "Colour",
        "palette",
        (
            Suggestion("Rosso", "Red", "red"),
            Suggestion("Rosa", "Pink", "pink"),
            Suggestion("Blu", "Blue", "blue"),
            Suggestion("Verde", "Green", "green"),
            Suggestion("Giallo", "Yellow", "yellow"),
            Suggestion("Nero", "Black", "black"),
            Suggestion("Bianco", "White", "white"),
            Suggestion("Oro", "Gold", "gold"),
            Suggestion("Argento", "Silver", "silver"),
        ),
    ),
    Preset(
        "size",
        "Taglia",
        "Size",
        "ruler",
        (
            Suggestion("Piccolo", "Small"),
            Suggestion("Medio", "Medium"),
            Suggestion("Grande", "Large"),
            Suggestion("S", "S"),
            Suggestion("M", "M"),
            Suggestion("L", "L"),
            Suggestion("XL", "XL"),
        ),
    ),
    Preset(
        "material",
        "Materiale",
        "Material",
        "layers",
        (
            Suggestion("Legno", "Wood"),
            Suggestion("Ceramica", "Ceramic"),
            Suggestion("Vetro", "Glass"),
            Suggestion("Metallo", "Metal"),
            Suggestion("Pelle", "Leather"),
            Suggestion("Tessuto", "Fabric"),
        ),
    ),
)

_SWATCHES = {v.it.lower(): v.swatch for p in OPTION_PRESETS for v in p.values if v.swatch}


def swatch_of(value_it: str) -> str:
    """The colour dot of a value with a known colour name ("" when there is none)."""
    return _SWATCHES.get(value_it.strip().lower(), "")
