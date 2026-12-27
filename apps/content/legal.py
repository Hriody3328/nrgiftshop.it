"""Legal text codes a customer accepts (plan-009 slice B). Pure: no queries."""

from dataclasses import dataclass

from django.conf import settings


@dataclass(frozen=True)
class LegalCodes:
    terms: str
    privacy: str


def builtin_codes() -> LegalCodes:
    """The codes of the built-in templates, until a version is published."""
    version = str(settings.LEGAL_VERSION)
    return LegalCodes(terms=version, privacy=version)


def accepted_current(posted_terms: str, posted_privacy: str, live: LegalCodes) -> bool:
    """Exact match with the live codes. No codes at all (a page rendered before codes were
    posted) counts only while both texts are still the built-in ones."""
    if not posted_terms and not posted_privacy:
        return live == builtin_codes()
    return posted_terms == live.terms and posted_privacy == live.privacy
