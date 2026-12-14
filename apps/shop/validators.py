"""Pure input checks and normalisers (no database)."""

import re
from urllib.parse import urlsplit

_CAP_RE = re.compile(r"^[0-9]{5}$")
_PHONE_RE = re.compile(r"^\+?[0-9]{6,15}$")
_SEPARATORS = re.compile(r"[\s,;]+")
_PHONE_JUNK = re.compile(r"[\s().\-/]")


def normalize_vat_number(raw: str) -> str:
    """Strip spaces and an `IT` prefix; return the 11 digits ("" for empty input).

    Raises ValueError (English message) when the number is not a valid Italian P.IVA."""
    text = re.sub(r"[\s.\-]", "", raw or "").upper()
    if text.startswith("IT"):
        text = text[2:]
    if not text:
        return ""
    if not re.fullmatch(r"[0-9]{11}", text) or text == "0" * 11:
        raise ValueError("The VAT number (P.IVA) must be 11 digits.")
    total = 0
    for i, ch in enumerate(text[:10]):
        digit = int(ch)
        if i % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    if (10 - total % 10) % 10 != int(text[10]):
        raise ValueError("The VAT number (P.IVA) is not valid (check digit).")
    return text


def parse_caps(text: str, limit: int = 500) -> list[str]:
    """Split on whitespace, comma or semicolon; each token must be 5 digits.

    Returns the de-duplicated, sorted list. Raises ValueError listing the bad tokens or when
    more than `limit` CAPs are given."""
    tokens = [t for t in _SEPARATORS.split(text or "") if t]
    bad = [t for t in tokens if not _CAP_RE.match(t)]
    if bad:
        shown = ", ".join(dict.fromkeys(bad[:5]))
        raise ValueError(f"Not a valid CAP (5 digits): {shown}")
    caps = sorted(set(tokens))
    if len(caps) > limit:
        raise ValueError(f"At most {limit} CAPs are allowed.")
    return caps


def normalize_phone(raw: str) -> str:
    """Strip spaces, dots, dashes, brackets; `00` prefix becomes `+`. Raises ValueError."""
    text = _PHONE_JUNK.sub("", raw or "")
    if not text:
        return ""
    if text.startswith("00"):
        text = "+" + text[2:]
    if not _PHONE_RE.match(text):
        raise ValueError("Enter a phone number of 6 to 15 digits (a leading + is allowed).")
    return text


_WHATSAPP_RE = re.compile(r"^\+?[0-9]{8,15}$")
_WHATSAPP_JUNK = re.compile(r"[\s\-]")
SOCIAL_HOSTS = {
    "instagram": ("instagram.com", "www.instagram.com"),
    "facebook": ("facebook.com", "www.facebook.com"),
}


def normalize_whatsapp(raw: str) -> str:
    """Strip spaces and dashes, keep a leading +. Raises ValueError (English message)."""
    text = _WHATSAPP_JUNK.sub("", raw or "")
    if not text:
        return ""
    if not _WHATSAPP_RE.match(text):
        raise ValueError("Enter a WhatsApp number of 8 to 15 digits (a leading + is allowed).")
    return text


def check_social_url(raw: str, network: str) -> str:
    """Return the trimmed https URL for `network` ("instagram" / "facebook"), "" for empty.

    Raises ValueError (English message) for http, other hosts, credentials or odd characters."""
    text = (raw or "").strip()
    if not text:
        return ""
    message = f"Enter a full https:// link to {network}.com."
    if len(text) > 200 or re.search(r"[\s<>\"'\\]", text):
        raise ValueError(message)
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise ValueError(message) from None
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or (parts.hostname or "") not in SOCIAL_HOSTS[network]
    ):
        raise ValueError(message)
    return text
