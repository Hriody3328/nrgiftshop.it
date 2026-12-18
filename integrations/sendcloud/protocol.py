"""Sendcloud adapter contract (plan-008 B1): typed values, errors and the client Protocol.

Built on Sendcloud API v3 (Shipments API); see docs/ops/sendcloud.md. Nothing outside
`integrations/sendcloud` and the fulfilment app may import this package.
"""

from dataclasses import dataclass
from typing import Protocol

PDF_MAGIC = b"%PDF-"
MAX_PDF_BYTES = 5 * 1024 * 1024
# Parcel status codes of a parcel that is not (or no longer) a usable label.
FAILED_STATUS_CODES = frozenset({"ANNOUNCEMENT_FAILED", "CANCELLED"})


class SendcloudError(Exception):
    """Base class of every adapter error."""


class NotConfigured(SendcloudError):
    """Keys or the shipping option are missing."""


class Rejected(SendcloudError):
    """A definite 4xx answer (or a failed announcement): nothing was created, a new try is fine."""

    def __init__(self, message: str, *, status: int = 0, code: str = "", field: str = "") -> None:
        super().__init__(message)
        self.message = message  # fixed text + status + code + field name: never any value
        self.status = status
        self.code = code
        self.field = field


class Unknown(SendcloudError):
    """Timeout, connection error, 5xx or 429: the outcome is not known."""


class NotFound(SendcloudError):
    """The parcel or document does not exist (404)."""


class InvalidResponse(SendcloudError):
    """Sendcloud answered, but not in the documented shape (bad JSON, missing fields, not a PDF)."""


@dataclass(frozen=True)
class ParcelRequest:
    """Everything sent to Sendcloud for one labelled parcel. Nothing else leaves the shop."""

    recipient_name: str
    street: str
    city: str
    postal_code: str  # CAP
    weight_g: int
    external_reference: str  # Shipment.external_ref (UUID string): Sendcloud de-duplicates on it
    order_number: str
    shipping_option_code: (
        str  # v3 shipping option code, e.g. "brt:standard" (setting SENDCLOUD_SHIPPING_OPTION_CODE)
    )
    house_number: str = ""
    country: str = "IT"
    phone: str = ""
    email: str = ""
    sender_address_id: int | None = None


@dataclass(frozen=True)
class Parcel:
    """One Sendcloud parcel. `status_id` is None when the answer came from the API (v3 reports
    only the status code string); webhooks carry the numeric id."""

    id: int
    tracking_number: str
    carrier_code: str
    status_code: str
    status_message: str
    external_reference: str
    status_id: int | None = None
    shipment_id: str = ""


def usable_parcels(parcels: list[Parcel], external_reference: str) -> list[Parcel]:
    """Parcels found by a reference search that really are ours: the same external reference,
    exactly, and not failed or cancelled."""
    return [
        p
        for p in parcels
        if p.external_reference == external_reference and p.status_code not in FAILED_STATUS_CODES
    ]


class SendcloudClient(Protocol):
    def create_parcel(self, request: ParcelRequest) -> Parcel: ...

    def get_parcel(self, parcel_id: int) -> Parcel: ...

    def find_parcels(self, external_reference: str) -> list[Parcel]: ...

    def label_pdf(self, parcel_id: int) -> bytes: ...

    def cancel_parcel(self, parcel_id: int, shipment_id: str = "") -> None: ...
