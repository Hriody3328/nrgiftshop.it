"""Pure input normalisers shared by accounts, orders and storefront (no model imports)."""

import re
import unicodedata

from django.core.exceptions import ValidationError

_CAP_RE = re.compile(r"^[0-9]{5}$")
_PROVINCE_RE = re.compile(r"^[A-Z]{2}$")
_MOBILE_STRIP_RE = re.compile(r"[\s.\-()]")
# [0-9], not \d: \d also matches Arabic-Indic, full-width and other Unicode digits.
_IT_MOBILE_RE = re.compile(r"^3[0-9]{8,9}$")
_INTL_RE = re.compile(r"^\+[0-9]{8,15}$")


def normalize_cap(value: str) -> str:
    """Italian postal code: exactly five digits."""
    cap = (value or "").strip()
    if not _CAP_RE.fullmatch(cap):
        raise ValidationError("Enter a 5-digit CAP.", code="cap")
    return cap


def normalize_province(value: str) -> str:
    """Two-letter province code, upper-cased."""
    province = (value or "").strip().upper()
    if not _PROVINCE_RE.fullmatch(province):
        raise ValidationError("Enter the 2-letter province.", code="province")
    return province


def normalize_mobile(value: str) -> str:
    """Italian mobile -> `+393...`; other `+` numbers (8-15 digits) kept; else ValidationError."""
    number = _MOBILE_STRIP_RE.sub("", value or "")
    if number.startswith("00"):
        number = "+" + number[2:]
    if number.startswith("+39"):
        rest = number[3:]
        if _IT_MOBILE_RE.fullmatch(rest):
            return "+39" + rest
        raise ValidationError("Enter a valid mobile number.", code="mobile")
    if _IT_MOBILE_RE.fullmatch(number):
        return "+39" + number
    if _INTL_RE.fullmatch(number):
        return number
    raise ValidationError("Enter a valid mobile number.", code="mobile")


def clean_line(value: str, max_len: int) -> str:
    """Strip, collapse whitespace, reject control characters and over-long text."""
    text = value or ""
    if any(unicodedata.category(ch) in ("Cc", "Cf") and ch not in "\t\n\r " for ch in text):
        raise ValidationError("Control characters are not allowed.", code="control")
    text = " ".join(text.split())
    if len(text) > max_len:
        raise ValidationError(f"Use at most {max_len} characters.", code="max_length")
    return text
