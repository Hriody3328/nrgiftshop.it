from django.conf import settings
from django.utils.module_loading import import_string

from .protocol import (
    FAILED_STATUS_CODES,
    MAX_PDF_BYTES,
    InvalidResponse,
    NotConfigured,
    NotFound,
    Parcel,
    ParcelRequest,
    Rejected,
    SendcloudClient,
    SendcloudError,
    Unknown,
    usable_parcels,
)

__all__ = [
    "FAILED_STATUS_CODES",
    "MAX_PDF_BYTES",
    "InvalidResponse",
    "NotConfigured",
    "NotFound",
    "Parcel",
    "ParcelRequest",
    "Rejected",
    "SendcloudClient",
    "SendcloudError",
    "Unknown",
    "get_sendcloud_client",
    "is_configured",
    "parse_sender_address_id",
    "sender_address_id",
    "shipping_option_code",
    "usable_parcels",
    "webhook_secret",
]

DEFAULT_CLIENT = "integrations.sendcloud.client.HttpSendcloudClient"
FAKE_CLIENT = "integrations.sendcloud.fake.FakeSendcloudClient"


def _client_class() -> type:
    path = getattr(settings, "SENDCLOUD_CLIENT", DEFAULT_CLIENT)
    if path == FAKE_CLIENT and not getattr(settings, "SENDCLOUD_FAKE_ALLOWED", False):
        raise NotConfigured("the fake Sendcloud client is only allowed in test settings")
    return import_string(path)


def get_sendcloud_client() -> SendcloudClient:
    """Client chosen by settings.SENDCLOUD_CLIENT (HTTP one raises NotConfigured without keys)."""
    client: SendcloudClient = _client_class()()
    return client


def is_configured() -> bool:
    """True when labels can be made: public key, secret key, shipping option code and sender
    address id are all set (v3 labels need a sender address), and the client is allowed."""
    try:
        client_ok = bool(getattr(_client_class(), "is_configured", lambda: True)())
    except NotConfigured:
        return False
    keys_set = all(
        str(getattr(settings, name, "") or "").strip()
        for name in ("SENDCLOUD_PUBLIC_KEY", "SENDCLOUD_SECRET_KEY")
    )
    return (
        client_ok and keys_set and bool(shipping_option_code()) and sender_address_id() is not None
    )


def shipping_option_code() -> str:
    """Setting SENDCLOUD_SHIPPING_OPTION_CODE holds the v3 shipping option code (a string)."""
    return str(getattr(settings, "SENDCLOUD_SHIPPING_OPTION_CODE", "") or "")


def parse_sender_address_id(raw: object) -> int | None:
    """The saved sender address id: a positive whole number, else None (also for "" or junk)."""
    text = str(raw or "").strip()
    if not text.isascii() or not text.isdigit():
        return None
    value = int(text)
    return value if value > 0 else None


def sender_address_id() -> int | None:
    return parse_sender_address_id(getattr(settings, "SENDCLOUD_SENDER_ADDRESS_ID", ""))


def webhook_secret() -> str:
    """The webhook signing secret: SENDCLOUD_WEBHOOK_SECRET, else the API secret key."""
    own = str(getattr(settings, "SENDCLOUD_WEBHOOK_SECRET", "") or "").strip()
    return own or str(getattr(settings, "SENDCLOUD_SECRET_KEY", "") or "").strip()
