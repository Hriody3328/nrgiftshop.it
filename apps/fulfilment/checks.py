"""Go-live gaps and system checks of fulfilment (registered in `FulfilmentConfig.ready()`).
The checks read settings and one `ShippingMethod` row; no HTTP, no secret in any message."""

from typing import Any

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.db import DatabaseError

from apps.accounts import privacy

PRIVACY_SECTION_KEY = "fulfilment"


def go_live_gaps() -> list[str]:
    """Build A has no privacy section for shipments (planned in Build B, B2): an erasure would
    keep the tracking numbers. The gap closes once a section with key `fulfilment` registers."""
    if any(s.key == PRIVACY_SECTION_KEY for s in privacy.registered_sections()):
        return []
    return [
        "fulfilment privacy section (plan-008 Build B, B2) not built: "
        "erasure would keep tracking numbers"
    ]


SENDCLOUD_SETTINGS = (
    "SENDCLOUD_PUBLIC_KEY",
    "SENDCLOUD_SECRET_KEY",
    "SENDCLOUD_SHIPPING_OPTION_CODE",
    "SENDCLOUD_SENDER_ADDRESS_ID",
)


def _value(name: str) -> str:
    return str(getattr(settings, name, "") or "").strip()


@register(Tags.security)
def check_sendcloud_settings(app_configs: Any, **kwargs: Any) -> list[Error | Warning]:
    from integrations.sendcloud import is_configured, sender_address_id

    found: list[Error | Warning] = []
    present = [name for name in SENDCLOUD_SETTINGS if _value(name)]
    if present and len(present) != len(SENDCLOUD_SETTINGS):
        missing = [name for name in SENDCLOUD_SETTINGS if not _value(name)]
        found.append(
            Error(
                "The Sendcloud settings are partly set; missing: " + ", ".join(missing) + ".",
                hint="Set all four Sendcloud settings or none of them.",
                id="fulfilment.E001",
            )
        )
    if _value("SENDCLOUD_SENDER_ADDRESS_ID") and sender_address_id() is None:
        found.append(
            Error(
                "SENDCLOUD_SENDER_ADDRESS_ID must be a positive whole number.",
                hint="Use the numeric id of the saved sender address from the Sendcloud panel.",
                id="fulfilment.E001",
            )
        )
    if _value("SENDCLOUD_CLIENT").endswith("FakeSendcloudClient") and not getattr(
        settings, "SENDCLOUD_FAKE_ALLOWED", False
    ):
        found.append(
            Error(
                "SENDCLOUD_CLIENT is the fake client outside the test settings.",
                id="fulfilment.E002",
            )
        )
    if not is_configured() and _standard_uses_sendcloud():
        found.append(
            Warning(
                "The Standard shipping method uses Sendcloud but Sendcloud is not configured: "
                "manual tracking only.",
                id="fulfilment.W001",
            )
        )
    return found


def _standard_uses_sendcloud() -> bool:
    from apps.shop.models import ShippingMethod

    try:
        return ShippingMethod.objects.filter(
            code="standard", active=True, carrier="sendcloud"
        ).exists()
    except DatabaseError:  # tables not migrated yet (first `migrate`, `check` in CI)
        return False
