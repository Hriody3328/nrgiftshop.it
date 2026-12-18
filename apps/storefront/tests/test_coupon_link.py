# ruff: noqa: F401  (the limiter fixture is imported from the checkout tests)
"""plan-011 C3: the `?coupon=` link ends in a slim banner on every storefront page, and the
banner never checks the database (no oracle, K22 / Q3)."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.storefront import context_processors
from apps.storefront.tests.coupon_helpers import make_coupon
from apps.storefront.tests.test_checkout_views import INLINE_SCRIPT, STYLE_ATTR, _env, u

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


def land(client, code: str, lang: str = "en"):
    """Open a page through a `?coupon=` link and follow the 302."""
    first = client.get(u("shop", lang=lang) + f"?coupon={code}")
    assert first.status_code == 302 and "coupon" not in first["Location"]
    return client.get(first["Location"])


def test_the_banner_shows_the_saved_code_on_any_page(client):
    make_coupon("NATALE10")
    page = land(client, "natale10")
    assert "Code NATALE10 saved: you will see it in your cart." in page.text
    assert 'class="coupon-banner"' in page.text and 'role="status"' in page.text
    assert "NATALE10" in client.get(u("about")).text
    assert not INLINE_SCRIPT.search(page.text) and not STYLE_ATTR.search(page.text)


def test_the_banner_is_the_same_for_a_code_that_does_not_exist(client):
    page = land(client, "ghost-code")  # no coupon row: still shown, so nothing is revealed
    assert "Code GHOST-CODE saved" in page.text


def test_a_bad_format_leaves_no_banner(client):
    page = land(client, "!!")
    assert "coupon-banner" not in page.text


def test_no_banner_without_a_code_and_after_removing_it(client):
    assert "coupon-banner" not in client.get(u("shop")).text
    land(client, "natale10")
    client.post(u("cart_coupon_remove"))
    assert "coupon-banner" not in client.get(u("shop")).text


def test_the_italian_banner(client):
    page = land(client, "natale10", lang="it")
    assert "Codice NATALE10 salvato" in page.text  # needs the Italian msgid merged (C5)


def test_the_context_processor_reads_the_session_lazily(rf, client):
    request = rf.get("/")
    request.session = client.session
    shell = context_processors.storefront(request)["sf"]
    with CaptureQueriesContext(connection) as queries:
        assert shell.coupon_code == ""
    assert len(queries) == 0
    request.session["coupon_code"] = "natale10"
    assert shell.coupon_code == "NATALE10"
    assert context_processors.StorefrontShell(None).coupon_code == ""
