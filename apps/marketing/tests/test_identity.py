from types import SimpleNamespace

import pytest

from apps.marketing import identity
from apps.orders.pricing import CustomerRef


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("natale10", "NATALE10"),
        ("  Natale-10 ", "NATALE-10"),
        ("ABC", "ABC"),
        ("AB", None),
        ("", None),
        (None, None),
        ("-ABC", None),
        ("AB C", None),
        ("A" * 40, "A" * 40),
        ("A" * 41, None),
        ("ÀBC1", None),
    ],
)
def test_normalize_code_k1(raw, expected):
    assert identity.normalize_code(raw) == expected


def test_email_key_lowercases_trims_and_drops_the_plus_tag():
    assert identity.email_key("  Anna+Promo@Example.TEST ") == "anna@example.test"
    assert identity.email_key("a.b@x.test") == "a.b@x.test"  # dots are kept (accepted)
    assert identity.email_key("anna+a+b@x.test") == "anna@x.test"


@pytest.mark.parametrize("bad", ["", None, "nope", "@x.test", "a@", "+tag@x.test"])
def test_email_key_gives_empty_for_a_non_email(bad):
    assert identity.email_key(bad) == ""


def test_email_hash_is_a_stable_salted_64_char_hex_and_not_the_key():
    h = identity.email_hash("anna@x.test")
    assert len(h) == 64 and h == identity.email_hash("anna@x.test")
    assert "anna" not in h and h != identity.email_hash("bob@x.test")
    assert identity.email_hash("") == ""


def test_customer_for_user():
    assert identity.customer_for_user(None) is None
    assert identity.customer_for_user(SimpleNamespace(is_authenticated=False)) is None
    user = SimpleNamespace(is_authenticated=True, pk=7, email="Anna@X.test")
    assert identity.customer_for_user(user) == CustomerRef(user_id=7, emails=("anna@x.test",))
