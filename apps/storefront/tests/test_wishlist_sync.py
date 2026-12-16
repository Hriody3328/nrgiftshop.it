"""plan-007 S3 (T48-T52): the wishlist JSON views, the body markers and the privacy wording."""

import json

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import translation

from apps.catalogue.models import Category, Product, WishlistItem
from apps.catalogue.wishlist_selectors import MAX_ITEMS
from apps.core.models import RateBucket

from .test_product_selectors import V, build_product

pytestmark = pytest.mark.django_db

JSON = "application/json"


class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the limiter refuses."""

    def __init__(self, conn):
        self._conn = conn

    in_atomic_block = False

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    from apps.core import ratelimit

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    cache.clear()
    RateBucket.objects.all().delete()


@pytest.fixture(autouse=True)
def _accounts_on(settings):
    settings.CUSTOMER_ACCOUNTS_ENABLED = True


@pytest.fixture
def make_live(db):
    cat = Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")

    def _make(name: str, **fields) -> Product:
        return build_product(cat, name.lower(), name_it=name, variants=[V()], **fields).product

    return _make


@pytest.fixture
def sync_url():
    return reverse("storefront:wishlist_sync")


@pytest.fixture
def items_url():
    return reverse("storefront:wishlist_items")


@pytest.fixture
def customer(make_user):
    return make_user("c1@example.test", "customer")


@pytest.fixture
def cclient(customer):
    c = Client()
    c.force_login(customer)
    return c


def post(client, url, payload, **extra):
    return client.post(url, data=json.dumps(payload), content_type=JSON, **extra)


# --- T48 ---------------------------------------------------------------------------------------


def test_sync_get_roles(client, sync_url, make_user, cclient, customer, make_live):
    r = client.get(sync_url)
    assert r.status_code == 401 and r.json() == {"code": "login_required"}
    staff = Client()
    staff.force_login(make_user("s@example.test", "staff"))
    r = staff.get(sync_url)
    assert r.status_code == 403 and r.json() == {"code": "not_customer"}
    p = make_live("Rosa")
    WishlistItem.objects.create(user=customer, product=p)
    r = cclient.get(sync_url)
    assert r.status_code == 200
    assert r.json() == {"ids": [p.pk], "count": 1, "max": MAX_ITEMS}
    assert "no-store" in r["Cache-Control"] and r["Content-Type"].startswith(JSON)


def test_views_404_when_accounts_off(cclient, sync_url, items_url, settings):
    settings.CUSTOMER_ACCOUNTS_ENABLED = False
    assert cclient.get(sync_url).status_code == 404
    assert post(cclient, items_url, {"product_id": 1, "on": True}).status_code == 404


def test_other_methods_405(cclient, sync_url, items_url):
    assert cclient.put(sync_url).status_code == 405
    assert cclient.get(items_url).status_code == 405


# --- T49 ---------------------------------------------------------------------------------------


def test_sync_post_needs_csrf(customer, sync_url):
    c = Client(enforce_csrf_checks=True)
    c.force_login(customer)
    assert post(c, sync_url, {"ids": []}).status_code == 403
    # The header token comes from the page the customer sees (data-csrf).
    html = c.get(reverse("storefront:home")).content.decode()
    token = html.split('data-csrf="')[1].split('"')[0]
    r = post(c, sync_url, {"ids": []}, HTTP_X_CSRFTOKEN=token)
    assert r.status_code == 200


def test_items_post_needs_csrf(customer, items_url, make_live):  # S09 (T49)
    p = make_live("Rosa")
    c = Client(enforce_csrf_checks=True)
    c.force_login(customer)
    assert post(c, items_url, {"product_id": p.pk, "on": True}).status_code == 403
    assert (
        post(c, items_url, {"product_id": p.pk, "on": True}, HTTP_X_CSRFTOKEN="forged").status_code
        == 403
    )
    assert not WishlistItem.objects.filter(user=customer).exists()
    html = c.get(reverse("storefront:home")).content.decode()
    token = html.split('data-csrf="')[1].split('"')[0]
    r = post(c, items_url, {"product_id": p.pk, "on": True}, HTTP_X_CSRFTOKEN=token)
    assert r.status_code == 200
    assert WishlistItem.objects.filter(user=customer).count() == 1


def test_sync_post_with_a_forged_token_is_403(customer, sync_url):  # S09 (T49)
    c = Client(enforce_csrf_checks=True)
    c.force_login(customer)
    assert post(c, sync_url, {"ids": []}, HTTP_X_CSRFTOKEN="forged").status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        {"ids": "1,2"},
        {"ids": [1, "2"]},
        {"ids": [1, True]},
        {"ids": [0]},
        {"ids": [-3]},
        {"ids": list(range(1, 102))},
        {"nope": []},
        [1, 2],
    ],
)
def test_sync_post_bad_payload_400(cclient, sync_url, payload):
    r = post(cclient, sync_url, payload)
    assert r.status_code == 400 and r.json() == {"code": "bad_request"}


def test_sync_post_bad_json_and_type_400(cclient, sync_url):
    r = cclient.post(sync_url, data="{oops", content_type=JSON)
    assert r.status_code == 400
    r = cclient.post(sync_url, data=json.dumps({"ids": []}), content_type="text/plain")
    assert r.status_code == 400


def test_sync_post_merges_newest_first(cclient, sync_url, make_live):
    a, b, c = make_live("A"), make_live("B"), make_live("C")
    r = post(cclient, sync_url, {"ids": [a.pk, b.pk, 99999999]})
    assert r.status_code == 200
    assert r.json()["ids"] == [a.pk, b.pk]  # the first id is the newest
    r = post(cclient, sync_url, {"ids": [c.pk, a.pk]})
    assert r.json()["ids"][0] == c.pk and r.json()["count"] == 3


def test_sync_rate_limited(cclient, sync_url):
    codes = [post(cclient, sync_url, {"ids": []}).status_code for _ in range(21)]
    assert codes[:20] == [200] * 20 and codes[20] == 429
    r = post(cclient, sync_url, {"ids": []})
    assert r.json() == {"code": "rate_limited"} and int(r["Retry-After"]) >= 1


# --- T50 ---------------------------------------------------------------------------------------


def test_items_on_off(cclient, items_url, make_live, customer):
    p = make_live("Rosa")
    r = post(cclient, items_url, {"product_id": p.pk, "on": True})
    assert r.status_code == 200 and r.json()["ids"] == [p.pk]
    assert "no-store" in r["Cache-Control"]
    r = post(cclient, items_url, {"product_id": p.pk, "on": False})
    assert r.json() == {"ids": [], "count": 0, "max": MAX_ITEMS}
    assert not WishlistItem.objects.filter(user=customer).exists()


def test_items_bad_payload_400(cclient, items_url):
    for payload in ({"product_id": "1", "on": True}, {"product_id": 1, "on": 1}, {"on": True}):
        assert post(cclient, items_url, payload).status_code == 400


def test_items_not_public_404(cclient, items_url, make_live):
    p = make_live("Hidden")
    Product.objects.filter(pk=p.pk).update(active=False)
    r = post(cclient, items_url, {"product_id": p.pk, "on": True})
    assert r.status_code == 404 and r.json() == {"code": "not_found"}
    assert post(cclient, items_url, {"product_id": 987654, "on": True}).status_code == 404


def test_items_anon_and_staff(client, items_url, make_user):
    assert post(client, items_url, {"product_id": 1, "on": True}).status_code == 401
    staff = Client()
    staff.force_login(make_user("s2@example.test", "staff"))
    assert post(staff, items_url, {"product_id": 1, "on": True}).status_code == 403


def test_items_limit_409(cclient, items_url, make_live, customer):
    for n in range(MAX_ITEMS):
        WishlistItem.objects.create(user=customer, product=make_live(f"P{n}"))
    extra = make_live("Extra")
    r = post(cclient, items_url, {"product_id": extra.pk, "on": True})
    assert r.status_code == 409 and r.json() == {"code": "limit", "max": MAX_ITEMS}


# --- T51 ---------------------------------------------------------------------------------------


def test_body_markers(client, customer, make_user):
    html = client.get(reverse("storefront:home")).content.decode()
    assert "data-csrf" not in html and "data-wish-owner" not in html
    c1 = Client()
    c1.force_login(customer)
    h1 = c1.get(reverse("storefront:home")).content.decode()
    owner1 = h1.split('data-wish-owner="')[1].split('"')[0]
    assert len(owner1) == 16 and 'data-csrf="' in h1
    assert reverse("storefront:wishlist_sync") in h1 and reverse("storefront:wishlist_items") in h1
    assert c1.get(reverse("storefront:home")).content.decode().count(owner1) >= 1
    c2 = Client()
    c2.force_login(make_user("c2@example.test", "customer"))
    owner2 = (
        c2.get(reverse("storefront:home"))
        .content.decode()
        .split('data-wish-owner="')[1]
        .split('"')[0]
    )
    assert owner2 != owner1
    staff = Client()
    staff.force_login(make_user("s3@example.test", "staff"))
    assert "data-wish-owner" not in staff.get(reverse("storefront:home")).content.decode()


# --- T52 ---------------------------------------------------------------------------------------


def test_privacy_wording(client):
    with translation.override("en"):
        html = client.get(reverse("storefront:privacy")).content.decode()
    assert "also in your account so it follows you" in html
    assert "do not store it on our servers" not in html
    with translation.override("it"):
        html_it = client.get(reverse("storefront:privacy")).content.decode()
    assert "anche nel tuo account" in html_it
