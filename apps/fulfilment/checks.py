"""Go-live gaps of fulfilment (registered in `FulfilmentConfig.ready()`)."""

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
