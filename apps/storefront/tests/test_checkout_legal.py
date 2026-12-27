# ruff: noqa: F401, F811  (fixtures imported from the orders and checkout tests)
"""plan-009 slice B (WP-L): the legal text codes on the checkout page and on the order."""

import re
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.content.page_models import SystemKey
from apps.content.tests.page_helpers import publish_system, system_page, version_row
from apps.orders.models import Order
from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.stock.models import VariantStock
from apps.storefront.tests.test_checkout_views import (
    _env,
    cart_for,
    form_data,
    make_customer,
    stocked,
    u,
)
from apps.storefront.views import checkout as checkout_views

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]

NOTICE = "The terms of sale or the privacy notice have changed."
BUILTIN = settings.LEGAL_VERSION


def hidden(html: str, name: str) -> str:
    found = re.search(rf'<input type="hidden" name="{name}" value="([^"]*)">', html)
    assert found, name
    return found.group(1)


def codes(html: str) -> tuple[str, str]:
    return hidden(html, "terms_version"), hidden(html, "privacy_version")


def box(html: str) -> str:
    return re.search(r'<input type="checkbox" id="id_accept_terms"[^>]*>', html).group(0)


def reserved(item) -> int:
    return VariantStock.objects.get(variant=item).reserved


def assert_refused(r, fresh: tuple[str, str]) -> None:
    assert r.status_code == 409
    assert r.text.count(NOTICE) == 1
    assert "checked" not in box(r.text)
    assert codes(r.text) == fresh


def test_the_page_carries_the_live_codes(client, stocked, owner):
    cart_for(client, stocked)
    first = client.get(u("checkout"))
    assert codes(first.text) == (BUILTIN, BUILTIN)
    assert NOTICE not in first.text
    publish_system(owner, SystemKey.TERMS)
    assert codes(client.get(u("checkout")).text) == ("terms-v1", BUILTIN)


def test_stale_codes_give_409_and_nothing_is_placed_or_reserved(client, stocked, owner):
    cart_for(client, stocked)
    data = form_data(client, stocked, terms_version=BUILTIN, privacy_version=BUILTIN)
    publish_system(owner, SystemKey.TERMS)
    before = reserved(stocked)
    r = client.post(u("checkout"), data)
    assert_refused(r, ("terms-v1", BUILTIN))
    assert Order.objects.count() == 0 and reserved(stocked) == before
    # the checkout key was not used: accepting the new text places the order with it
    again = client.post(u("checkout"), {**data, "terms_version": "terms-v1"})
    assert again.status_code == 303
    order = Order.objects.get()
    assert (order.terms_version, order.privacy_version) == ("terms-v1", BUILTIN)


def test_missing_codes_give_409_once_a_version_is_live(client, stocked, owner):
    cart_for(client, stocked)
    publish_system(owner, SystemKey.TERMS)
    r = client.post(u("checkout"), form_data(client, stocked))
    assert_refused(r, ("terms-v1", BUILTIN))
    assert Order.objects.count() == 0


def test_empty_codes_pass_while_the_texts_are_built_in(client, stocked):
    cart_for(client, stocked)
    assert client.post(u("checkout"), form_data(client, stocked)).status_code == 303
    order = Order.objects.get()
    assert (order.terms_version, order.privacy_version) == (BUILTIN, BUILTIN)


def test_a_422_with_stale_codes_unticks_the_box(client, stocked, owner):
    cart_for(client, stocked)
    publish_system(owner, SystemKey.PRIVACY)
    data = form_data(client, stocked, name="", terms_version=BUILTIN, privacy_version=BUILTIN)
    r = client.post(u("checkout"), data)
    assert r.status_code == 422 and r.text.count(NOTICE) == 1
    assert "checked" not in box(r.text) and codes(r.text) == (BUILTIN, "privacy-v1")


def test_a_422_with_live_codes_keeps_the_tick(client, stocked):
    cart_for(client, stocked)
    data = form_data(client, stocked, name="", terms_version=BUILTIN, privacy_version=BUILTIN)
    r = client.post(u("checkout"), data)
    assert r.status_code == 422 and NOTICE not in r.text and "checked" in box(r.text)


def test_matching_codes_are_stored_on_the_order(client, stocked, owner):
    cart_for(client, stocked)
    publish_system(owner, SystemKey.TERMS)
    publish_system(owner, SystemKey.PRIVACY)
    data = form_data(client, stocked, terms_version="terms-v1", privacy_version="privacy-v1")
    assert client.post(u("checkout"), data).status_code == 303
    order = Order.objects.get()
    assert (order.terms_version, order.privacy_version) == ("terms-v1", "privacy-v1")


def test_a_version_becoming_due_between_get_and_post_gives_409(client, stocked):
    cart_for(client, stocked)
    shown = codes(client.get(u("checkout")).text)
    version_row(system_page(SystemKey.TERMS), hours=-0.01)
    data = form_data(client, stocked, terms_version=shown[0], privacy_version=shown[1])
    assert_refused(client.post(u("checkout"), data), ("terms-v1", BUILTIN))
    assert Order.objects.count() == 0


def test_a_tampered_code_is_never_stored(client, stocked):
    cart_for(client, stocked)
    page = system_page(SystemKey.TERMS)
    version_row(page, 1, hours=-2)
    version_row(page, 2, hours=-1)
    data = form_data(client, stocked, terms_version="terms-v1", privacy_version=BUILTIN)
    assert_refused(client.post(u("checkout"), data), ("terms-v2", BUILTIN))
    assert Order.objects.count() == 0


def test_a_replay_after_a_new_version_returns_the_first_order(client, stocked, owner):
    cart_for(client, stocked)
    publish_system(owner, SystemKey.TERMS)
    data = form_data(client, stocked, terms_version="terms-v1", privacy_version=BUILTIN)
    first = client.post(u("checkout"), data)
    assert first.status_code == 303
    version_row(system_page(SystemKey.TERMS), 2, hours=0)
    second = client.post(u("checkout"), data)
    assert second.status_code == 303 and second["Location"] == first["Location"]
    assert Order.objects.count() == 1
    assert Order.objects.get().terms_version == "terms-v1"


def test_the_no_js_coupon_page_renders_the_codes(client, stocked, owner):
    cart_for(client, stocked)
    publish_system(owner, SystemKey.TERMS)
    r = client.post(u("checkout_coupon"), {"code": "x!"})
    assert r.status_code == 422  # "x!" is not a coupon
    assert codes(r.text) == ("terms-v1", BUILTIN)
    assert NOTICE not in r.text


def test_a_429_with_stale_codes_unticks_the_box(client, stocked, owner, monkeypatch):
    cart_for(client, stocked)
    data = form_data(client, stocked, terms_version=BUILTIN, privacy_version=BUILTIN)
    publish_system(owner, SystemKey.TERMS)
    monkeypatch.setattr(
        checkout_views, "_limits", lambda request: SimpleNamespace(allowed=False, retry_after=60)
    )
    r = client.post(u("checkout"), data)
    assert r.status_code == 429 and r.text.count(NOTICE) == 1
    assert "checked" not in box(r.text)
    assert codes(r.text) == ("terms-v1", BUILTIN)
    assert Order.objects.count() == 0


@pytest.mark.parametrize("used", [True, False], ids=["has-order", "unused"])
def test_a_foreign_key_with_stale_codes_is_the_plain_legal_refusal(client, stocked, owner, used):
    """The answer must not tell whether someone else's key has an order."""
    cart_for(client, stocked)
    theirs = form_data(client, stocked)
    if used:
        assert client.post(u("checkout"), theirs).status_code == 303
    outsider = Client()
    cart_for(outsider, stocked)
    data = form_data(outsider, stocked, checkout_key=theirs["checkout_key"])
    publish_system(owner, SystemKey.TERMS)
    assert_refused(outsider.post(u("checkout"), data), ("terms-v1", BUILTIN))
    assert Order.objects.count() == int(used)


def test_a_logged_in_replay_after_a_new_version_returns_the_first_order(client, stocked, owner):
    user = make_customer()
    cart_for(client, stocked, user=user)
    data = form_data(client, stocked, user=user, terms_version=BUILTIN, privacy_version=BUILTIN)
    first = client.post(u("checkout"), data)
    assert first.status_code == 303
    publish_system(owner, SystemKey.TERMS)
    second = client.post(u("checkout"), data)
    assert second.status_code == 303 and second["Location"] == first["Location"]
    assert Order.objects.count() == 1


def test_another_409_with_the_live_codes_keeps_the_tick(client, stocked):
    cart_for(client, stocked)
    data = form_data(
        client,
        stocked,
        terms_version=BUILTIN,
        privacy_version=BUILTIN,
        quote_fingerprint="0" * 64,
    )
    r = client.post(u("checkout"), data)
    assert r.status_code == 409 and NOTICE not in r.text
    assert "checked" in box(r.text)
    assert Order.objects.count() == 0


def test_codes_are_compared_stripped(client, stocked):
    cart_for(client, stocked)
    data = form_data(
        client, stocked, name="", terms_version=f" {BUILTIN} ", privacy_version=f"{BUILTIN} "
    )
    r = client.post(u("checkout"), data)
    assert r.status_code == 422 and NOTICE not in r.text and "checked" in box(r.text)


def page_reads(call) -> tuple[int, int]:
    """(status, number of queries touching the page versions)."""
    with CaptureQueriesContext(connection) as queries:
        status = call().status_code
    return status, sum("content_pageversion" in q["sql"] for q in queries.captured_queries)


def test_checkout_reads_the_page_versions_once_per_request(client, stocked, owner):
    cart_for(client, stocked)
    publish_system(owner, SystemKey.TERMS)
    assert page_reads(lambda: client.get(u("checkout"))) == (200, 1)
    stale = form_data(client, stocked, terms_version=BUILTIN, privacy_version=BUILTIN)
    assert page_reads(lambda: client.post(u("checkout"), stale)) == (409, 1)
    good = {**stale, "terms_version": "terms-v1"}
    assert page_reads(lambda: client.post(u("checkout"), good)) == (303, 1)
