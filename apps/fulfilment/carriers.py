"""Carrier keys and tracking links for manual tracking (plan-008 §2.5).

Templates are `https://` only; the number is `quote()`d before it goes in. `other` has no link.
The deep-link formats are public conventions the carriers can change: keep them in this one table.
"""

from dataclasses import dataclass
from urllib.parse import quote


@dataclass(frozen=True)
class CarrierInfo:
    name: str
    url_template: str | None  # contains "{number}"


CARRIERS: dict[str, CarrierInfo] = {
    "brt": CarrierInfo(
        "BRT", "https://www.mybrt.it/it/mybrt/my-parcels/incoming?parcelNumber={number}"
    ),
    "gls": CarrierInfo(
        "GLS",
        "https://www.gls-italy.com/?option=com_gls&view=track_e_trace&mode=search"
        "&numero_spedizione={number}&tipo_codice=nazionale",
    ),
    "poste": CarrierInfo(
        "Poste Italiane", "https://www.poste.it/cerca/index.html#/risultati-spedizioni/{number}"
    ),
    # SDA parcels are searched on poste.it (sda.it points there)
    "sda": CarrierInfo(
        "SDA", "https://www.poste.it/cerca/index.html#/risultati-spedizioni/{number}"
    ),
    "dhl": CarrierInfo("DHL", "https://www.dhl.com/it-it/home/tracking.html?tracking-id={number}"),
    "ups": CarrierInfo("UPS", "https://www.ups.com/track?tracknum={number}"),
    "other": CarrierInfo("Other", None),
}


def tracking_url(carrier: str, number: str) -> str:
    """The public tracking link, or "" for an unknown carrier, `other` or an empty number."""
    info = CARRIERS.get(carrier)
    if info is None or info.url_template is None or not number:
        return ""
    return info.url_template.format(number=quote(number, safe=""))
