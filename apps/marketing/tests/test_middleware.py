"""`?coupon=` link capture (K23, R2, D17) and the session / rate-limit helpers."""

import pytest
from django.test import RequestFactory

from apps.core.models import RateBucket
from apps.marketing import session
from apps.marketing.middleware import CouponLinkMiddleware

pytestmark = pytest.mark.django_db


class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the limiter refuses."""

    def __init__(self, conn):
        self._conn = conn

    in_atomic_block = False

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _limiter(monkeypatch):
    from apps.core import ratelimit

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    RateBucket.objects.all().delete()


def stored(client) -> str:
    return client.session.get("coupon_code", "")


def test_a_link_stores_the_code_and_redirects_without_it(client):
    r = client.get("/it/?coupon=natale10&utm=x&utm=y")
    assert r.status_code == 302
    assert r["Location"] == "/it/?utm=x&utm=y"  # other params kept, coupon dropped
    assert "no-store" in r["Cache-Control"]
    assert stored(client) == "NATALE10"


def test_the_english_prefix_works_and_the_last_coupon_param_wins(client):
    r = client.get("/en/?coupon=first1&coupon=second2")
    assert r["Location"] == "/en/" and stored(client) == "SECOND2"


@pytest.mark.parametrize("bad", ["x", "bad code", "-abc", "A" * 41, ""])
def test_a_bad_format_is_dropped_but_the_param_is_still_stripped(client, bad):
    r = client.get("/it/", {"coupon": bad})
    assert r.status_code == 302 and "coupon" not in r["Location"]
    assert stored(client) == ""


def test_a_new_link_replaces_the_stored_code(client):
    client.get("/it/?coupon=first1")
    client.get("/it/?coupon=second2")
    assert stored(client) == "SECOND2"


@pytest.mark.parametrize(
    "path",
    [
        "/portal/?coupon=NATALE10",
        "/accounts/login/?coupon=NATALE10",
        "/i18n/setlang/?coupon=NATALE10",
        "/healthz?coupon=NATALE10",
        "/healthz/live?coupon=NATALE10",
        "/static/x.css?coupon=NATALE10",
        "/admin-x/?coupon=NATALE10",
        "/?coupon=NATALE10",
        "/italy/?coupon=NATALE10",
    ],
)
def test_other_paths_are_untouched(client, path):
    client.get(path)
    assert stored(client) == ""  # nothing captured, whatever the page answered


def test_a_double_slash_host_path_is_never_a_redirect_target(client):
    from django.http import HttpResponse

    # the test client re-parses "//host/..." as a netloc, so build the request by hand
    request = RequestFactory().get("/it/", {"coupon": "NATALE10"})
    request.path = "//evil.test/it/"
    request.session = client.session
    response = CouponLinkMiddleware(lambda r: HttpResponse("passed on"))(request)
    assert response.status_code == 200 and b"passed on" in response.content  # allow-list: no match
    r = client.get("/it//evil.test/?coupon=NATALE10")
    assert r.status_code == 302 and r["Location"] == "/it//evil.test/"  # still one origin
    assert not r["Location"].startswith("//")


def test_post_and_other_methods_are_not_captured(client):
    r = client.post("/it/?coupon=NATALE10")
    assert r.status_code != 302 or "coupon" in r.get("Location", "")
    assert stored(client) == ""


def test_the_link_rate_limit_drops_the_code_silently(client):
    for i in range(10):
        client.get(f"/it/?coupon=code{i}x")
    r = client.get("/it/?coupon=eleventh1")
    assert r.status_code == 302 and "coupon" not in r["Location"]
    assert stored(client) != "ELEVENTH1"


def test_the_link_does_no_coupon_lookup(client, django_assert_max_num_queries):
    # session + rate limit only: no Coupon query for a link
    from apps.marketing.models import Coupon

    with django_assert_max_num_queries(6):
        client.get("/it/?coupon=NOSUCH1")
    assert not Coupon.objects.exists()


def test_session_helpers_roundtrip_and_reject_bad_codes(client):
    rf = RequestFactory()
    request = rf.get("/")
    request.session = client.session
    assert session.get_code(request) == ""
    assert session.set_code(request, " natale10 ") == "NATALE10"
    assert session.get_code(request) == "NATALE10"
    assert session.set_code(request, "x") == "" and session.get_code(request) == "NATALE10"
    session.clear_code(request)
    assert session.get_code(request) == ""
    request.session["coupon_code"] = "not valid!"
    assert session.get_code(request) == ""  # a stored junk value reads as absent


def test_check_rate_hits_session_and_ip_scopes_and_limits_the_session_first(client):
    rf = RequestFactory()
    request = rf.get("/", REMOTE_ADDR="203.0.113.9")
    request.session = client.session
    from django.contrib.auth.models import AnonymousUser

    request.user = AnonymousUser()
    results = [session.check_rate(request).allowed for _ in range(11)]
    assert results == [True] * 10 + [False]
    assert RateBucket.objects.count() == 2  # cpn:ses and cpn:ip; the ip scope is hit only on allow
    assert CouponLinkMiddleware  # imported for the module under test
