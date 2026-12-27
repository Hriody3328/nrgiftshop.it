"""The privacy text version a consent refers to (plan-009 slice B).

accounts imports no higher app, so `content` registers the provider of the live code in
`ready()`; without one the built-in `settings.LEGAL_VERSION` is used.
"""

import re
import time
from collections.abc import Callable, Mapping, MutableMapping
from typing import Any

from django.conf import settings

PRIVACY_SHOWN_KEY = "nr_privacy_shown"  # session: [code, issued_at] of the login page
SHOWN_MAX_AGE = 30 * 60  # seconds; the session itself lives for hours
CODE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,19}")

PrivacyCodeProvider = Callable[[], str]

_provider: list[PrivacyCodeProvider] = []


def register_privacy_code(fn: PrivacyCodeProvider) -> None:
    """Idempotent: the last registered provider wins."""
    _provider[:] = [fn]


def current_privacy_code() -> str:
    """The code of the privacy text in force now."""
    return _provider[0]() if _provider else str(settings.LEGAL_VERSION)


def remember_privacy_code(session: MutableMapping[str, Any], code: str) -> None:
    """The visitor is being shown the notice with this code."""
    session[PRIVACY_SHOWN_KEY] = [code, int(time.time())]


def shown_privacy_code(session: Mapping[str, Any] | None) -> str:
    """The code the visitor saw a short while ago, else the live one."""
    value = session.get(PRIVACY_SHOWN_KEY) if session is not None else None
    if isinstance(value, list) and len(value) == 2:
        code, issued_at = value
        if (
            isinstance(code, str)
            and CODE_RE.fullmatch(code)
            and isinstance(issued_at, int)
            and 0 <= time.time() - issued_at <= SHOWN_MAX_AGE
        ):
            return code
    return current_privacy_code()


def registered() -> list[PrivacyCodeProvider]:
    """For tests: snapshot (copy) of the registry."""
    return list(_provider)


def restore(saved: list[PrivacyCodeProvider]) -> None:
    """For tests: put a snapshot back."""
    _provider[:] = saved
