"""plan-015 C6: robots.txt and X-Robots-Tag keep every private path out of search results."""

import re

import pytest
from django.conf import settings
from django.urls import URLPattern, reverse
from django.utils import translation

from apps.core import robots
from apps.storefront.urls import urlpatterns as storefront_patterns

pytestmark = pytest.mark.django_db

# Storefront pages that are meant for search results. Every other storefront URL is private:
# a new page is private by default, and this test fails until it is covered or listed here.
PUBLIC = {
    "home",
    "home_new",
    "shop",
    "product",
    "about",
    "contact",
    "privacy",
    "terms",
    "cookie_policy",
    "returns_policy",
    "shipping_info",
    "faq",
    "corporate_gifts",
    "custom_page",
}


def _disallowed(body: str) -> list[str]:
    return re.findall(r"^Disallow: (\S+)$", body, re.MULTILINE)


def _sample_path(pattern: URLPattern) -> str:
    args = []
    for converter in pattern.pattern.converters.values():
        args.append(1 if converter.regex == "[0-9]+" else "x")
    return reverse(f"storefront:{pattern.name}", args=args)


def test_robots_txt_is_plain_text_for_every_crawler(client):
    res = client.get("/robots.txt")
    assert res.status_code == 200
    assert res["Content-Type"] == "text/plain; charset=utf-8"
    assert "public" in res["Cache-Control"]
    body = res.content.decode()
    assert body.startswith("User-agent: *\n")
    assert body.endswith("\n")


def test_robots_txt_disallows_the_private_paths_in_both_languages(client):
    rules = _disallowed(client.get("/robots.txt").content.decode())
    for path in ("/portal/", "/accounts/", "/payments/", "/fulfilment/", "/i18n/"):
        assert path in rules
    for path in ("/it/carrello/", "/en/cart/", "/it/cassa/", "/en/checkout/", "/en/account/"):
        assert path in rules
    assert "/it/ordine/" in rules and "/en/order/" in rules


def test_robots_txt_never_names_the_admin_url(client):
    body = client.get("/robots.txt").content.decode()
    assert settings.ADMIN_URL.strip("/") not in body


def test_robots_txt_leaves_the_shop_open(client):
    rules = _disallowed(client.get("/robots.txt").content.decode())
    assert "/" not in rules
    for code, _name in settings.LANGUAGES:
        with translation.override(code):
            for name in ("home", "shop", "about"):
                path = reverse(f"storefront:{name}")
                assert not any(path.startswith(rule) for rule in rules), path
            product = reverse("storefront:product", args=["a-gift"])
            assert not any(product.startswith(rule) for rule in rules)


def test_robots_txt_has_no_rule_inside_another():
    rules = robots.storefront_private()
    assert len(rules) == len(set(rules))
    assert not any(a != b and a.startswith(b) for a in rules for b in rules)


def test_robots_txt_answers_get_and_head_only(client):
    assert client.head("/robots.txt").status_code == 200
    assert client.post("/robots.txt").status_code == 405


@pytest.mark.parametrize(
    "path",
    [
        "/portal/",
        "/accounts/login/",
        "/it/carrello/",
        "/en/checkout/",
        "/it/ordine/NR-2026-000001/",
        "/en/order/NR-2026-000001/receipt/",
        "/en/account/",
        "/it/accedi/",
        "/healthz",
    ],
)
def test_private_paths_carry_noindex(client, path):
    res = client.get(path)
    assert "noindex" in res.get("X-Robots-Tag", ""), (path, res.status_code)


def test_the_admin_carries_noindex(client):
    res = client.get("/" + settings.ADMIN_URL)
    assert res["X-Robots-Tag"] == "noindex, nofollow"


@pytest.mark.parametrize("path", ["/it/", "/en/", "/it/chi-siamo/", "/en/shop/"])
def test_public_pages_have_no_noindex(client, shop_settings, path):
    res = client.get(path)
    assert res.status_code == 200
    assert "X-Robots-Tag" not in res


def test_every_storefront_page_is_public_or_private():
    """A new storefront URL must be either listed in PUBLIC or covered by a private prefix."""
    names = {p.name for p in storefront_patterns if isinstance(p, URLPattern)}
    assert names >= PUBLIC, PUBLIC - names
    uncovered = []
    for code, _name in settings.LANGUAGES:
        with translation.override(code):
            for pattern in storefront_patterns:
                if not isinstance(pattern, URLPattern) or pattern.name in PUBLIC:
                    continue
                path = _sample_path(pattern)
                if not robots.is_private(path):
                    uncovered.append((code, pattern.name, path))
    assert uncovered == []


def test_public_storefront_pages_are_not_private():
    for code, _name in settings.LANGUAGES:
        with translation.override(code):
            for pattern in storefront_patterns:
                if isinstance(pattern, URLPattern) and pattern.name in PUBLIC:
                    assert not robots.is_private(_sample_path(pattern)), pattern.name
