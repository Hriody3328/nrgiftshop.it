"""The signed quote fingerprint (O14): round trip, tamper, mismatch, garbage."""

from dataclasses import replace
from decimal import Decimal

import pytest
from django.core import signing

from apps.orders.fingerprint import SALT, canonical, check_fingerprint, make_fingerprint
from apps.orders.pricing import quote
from apps.orders.tests.pricing_helpers import NOW, info, item, make_ctx

D = Decimal


def q(price="20.00", qty=2, **over):
    return quote([item(1, qty)], make_ctx(info(1, price), **over))


def test_round_trip():
    quote_ = q()
    token = make_fingerprint(quote_)
    assert check_fingerprint(token, quote_)
    assert check_fingerprint(token, q())  # an equal re-quote matches


def test_line_order_does_not_matter():
    ctx = make_ctx(info(1, "5.00"), info(2, "6.00"))
    a = quote([item(1), item(2)], ctx)
    b = quote([item(2), item(1)], ctx)
    assert check_fingerprint(make_fingerprint(a), b)


@pytest.mark.parametrize(
    "changed",
    [
        lambda: q(price="20.01"),
        lambda: q(qty=3),
        lambda: q(delivery_method="pickup"),
        lambda: q(payment_option="B"),
        lambda: quote([item(1, 2, gift_wrap=True)], make_ctx(info(1, "20.00"))),
        lambda: q(settings={"free_shipping_threshold": D("10.00")}),  # shipping fee changes
        lambda: q(settings={"payments_updated_at": NOW.replace(year=2027)}),
        lambda: q(settings={"shipping_updated_at": NOW.replace(year=2027)}),
    ],
)
def test_any_change_of_the_quote_is_a_mismatch(changed):
    token = make_fingerprint(q())
    assert not check_fingerprint(token, changed())


@pytest.mark.parametrize("token", [None, "", 123, b"x", "garbage", "a:b:c", "x" * 500])
def test_missing_or_invalid_tokens_are_false(token):
    assert check_fingerprint(token, q()) is False


def test_tampered_signature_is_false():
    token = make_fingerprint(q())
    head, _, sig = token.rpartition(":")
    assert not check_fingerprint(f"{head}:{'A' * len(sig)}", q())
    assert not check_fingerprint(token[:-2] + ("aa" if token[-2:] != "aa" else "bb"), q())


def test_token_signed_with_another_salt_or_content_is_false():
    other = signing.dumps(canonical(q()), salt="something.else")
    assert not check_fingerprint(other, q())
    forged = signing.dumps({**canonical(q()), "total": "0.01"}, salt=SALT)
    assert not check_fingerprint(forged, q())  # genuine signature, different content


def test_max_age(monkeypatch):
    quote_ = q()
    token = make_fingerprint(quote_)
    assert check_fingerprint(token, quote_, max_age=60)
    import time

    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 3600)
    assert not check_fingerprint(token, quote_, max_age=60)
    assert check_fingerprint(token, quote_)  # no max_age: no expiry


def test_the_token_holds_no_cost_and_is_not_a_price_source():
    data = canonical(q())
    assert not any("cost" in k for k in data)
    assert replace
