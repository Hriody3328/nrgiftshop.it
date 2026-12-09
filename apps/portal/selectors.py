from apps.accounts.models import User

from .models import PortalPreference

# Allowed values per key, and the default used when nothing (valid) is stored.
REGISTRY: dict[str, frozenset[str]] = {"products.view": frozenset({"table", "site"})}
DEFAULTS: dict[str, str] = {"products.view": "table"}


def get_preference(user: User, key: str) -> str:
    """Stored value for `key`, or the registry default (also when the stored value is invalid)."""
    default = DEFAULTS[key]
    value = (
        PortalPreference.objects.filter(user=user, key=key).values_list("value", flat=True).first()
    )
    return value if value in REGISTRY[key] else default
