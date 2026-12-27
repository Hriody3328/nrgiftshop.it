import pytest

from apps.content.legal import LegalCodes, accepted_current, builtin_codes


def test_builtin_codes_are_the_setting_twice(settings):
    settings.LEGAL_VERSION = "legal-x"
    assert builtin_codes() == LegalCodes("legal-x", "legal-x")


@pytest.mark.parametrize(
    "terms,privacy,expected",
    [
        ("terms-v2", "privacy-v1", True),
        ("terms-v1", "privacy-v1", False),
        ("terms-v2", "", False),
        ("", "privacy-v1", False),
        ("", "", False),
    ],
)
def test_accepted_current_once_a_version_is_live(terms, privacy, expected):
    assert accepted_current(terms, privacy, LegalCodes("terms-v2", "privacy-v1")) is expected


def test_no_codes_count_only_while_both_texts_are_built_in():
    live = builtin_codes()
    assert accepted_current("", "", live)
    assert accepted_current(live.terms, live.privacy, live)
    assert not accepted_current("", "", LegalCodes(live.terms, "privacy-v1"))
