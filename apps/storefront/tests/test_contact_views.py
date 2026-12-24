"""plan-003 C1-C10: the contact page."""

import re
import time

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import translation

from apps.content.models import ContactMessage
from apps.core.models import RateBucket
from apps.notify.models import NotificationOutbox
from apps.shop.models import ShopSettings
from apps.storefront.forms_contact import make_token

pytestmark = pytest.mark.django_db


class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the limiter refuses: look the same
    as a real request (autocommit) for the limiter only."""

    def __init__(self, conn):
        self._conn = conn

    in_atomic_block = False

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    from apps.core import ratelimit

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    cache.clear()
    RateBucket.objects.all().delete()
    ShopSettings.objects.filter(pk=1).update(email="shop@example.test")


def url(lang="it"):
    with translation.override(lang):
        return reverse("storefront:contact")


def payload(**over):
    data = {
        "name": "Mario Rossi",
        "email": "mario@example.test",
        "phone": "",
        "message": "Vorrei informazioni su una box.",
        "privacy": "on",
        "website": "",
        "ts": make_token(time.time() - 60),
    }
    data.update(over)
    return data


def test_get_renders_form_and_info_card():
    ShopSettings.objects.filter(pk=1).update(
        phone="+39 055 123", whatsapp="+39333000111", opening_hours_it="Lun-Ven\n10-19"
    )
    r = Client().get(url())
    html = r.content.decode()
    assert r.status_code == 200
    assert 'autocomplete="email"' in html and 'name="website"' in html
    assert "tel:+39055123" in html and "https://wa.me/39333000111" in html
    assert "mailto:shop@example.test" in html
    assert "Lun-Ven<br>10-19" in html


def test_empty_info_items_are_hidden():
    ShopSettings.objects.filter(pk=1).update(email="", phone="", whatsapp="")
    html = Client().get(url()).content.decode()
    assert "mailto:" not in html and "wa.me" not in html and "tel:" not in html


def test_c1_valid_post_saves_and_queues():
    r = Client().post(url(), payload())
    assert r.status_code == 302 and r["Location"].endswith("?sent=1")
    assert ContactMessage.objects.count() == 1
    box = NotificationOutbox.objects.get()
    assert box.template == "contact_message" and box.to_address == "shop@example.test"
    row = ContactMessage.objects.get()
    assert row.ip_key and row.ip_key != "127.0.0.1"
    assert row.privacy_version


def test_sent_state_hides_form():
    html = Client().get(url() + "?sent=1").content.decode()
    assert ('name="message"' not in html and "Thank you" in html) or "Grazie" in html


def test_c2_blank_shop_email_goes_to_owners(make_user):
    ShopSettings.objects.filter(pk=1).update(email="")
    make_user("o1@example.test", "owner")
    make_user("o2@example.test", "owner")
    Client().post(url(), payload())
    assert NotificationOutbox.objects.count() == 2


@pytest.mark.parametrize("over", [{"website": "http://spam.test"}, {"ts": "make-fast"}])
def test_c3_bots_get_fake_success(over):
    if over.get("ts") == "make-fast":
        over = {"ts": make_token()}
    r = Client().post(url(), payload(**over))
    assert r.status_code == 302 and r["Location"].endswith("?sent=1")
    assert ContactMessage.objects.count() == 0 and NotificationOutbox.objects.count() == 0
    assert RateBucket.objects.count() == 0


def test_c4_expired_or_missing_ts_is_422():
    for ts in (make_token(time.time() - 3 * 3600), "", "garbage"):
        r = Client().post(url(), payload(ts=ts))
        assert r.status_code == 422
    assert ContactMessage.objects.count() == 0


def test_c5_sixth_post_in_an_hour_is_429():
    c = Client()
    for i in range(5):
        assert c.post(url(), payload(email=f"u{i}@example.test")).status_code == 302
    r = c.post(url(), payload(email="u9@example.test"))
    assert r.status_code == 429
    assert int(r["Retry-After"]) > 0
    assert b"cbanner" in r.content
    assert ContactMessage.objects.count() == 5


def test_email_limit_is_3_per_hour():
    c = Client()
    for i in range(3):
        c.post(url(), payload(), REMOTE_ADDR=f"10.0.0.{i}")
    assert c.post(url(), payload(), REMOTE_ADDR="10.0.0.9").status_code == 429


def test_invalid_posts_do_not_burn_quota():
    c = Client()
    for _ in range(8):
        assert c.post(url(), payload(message="x")).status_code == 422
    assert c.post(url(), payload()).status_code == 302


@pytest.mark.parametrize(
    "over",
    [
        {"name": "Mario\nRossi"},
        {"name": ""},
        {"message": "short"},
        {"message": "x" * 2001},
        {"email": "nope"},
        {"privacy": ""},
        {"phone": "1" * 21},
    ],
)
def test_c6_invalid_fields_are_422(over):
    r = Client().post(url(), payload(**over))
    assert r.status_code == 422
    assert ContactMessage.objects.count() == 0
    assert b"fmsg" in r.content or b"cbanner" in r.content


def test_crlf_message_counts_once():
    msg = "\r\n".join(["abcdefghi"] * 150)  # 1500 chars + 149 line breaks
    assert Client().post(url(), payload(message=msg)).status_code == 302


def test_c10_missing_csrf_is_403():
    r = Client(enforce_csrf_checks=True).post(url(), payload())
    assert r.status_code == 403


def test_product_prefill_only_for_public_products(make_user):
    from decimal import Decimal

    from apps.catalogue.models import Category, Product, Variant
    from apps.catalogue.services import products

    owner = make_user("own@example.test", "owner")
    cat = Category.objects.create(slug="fiori", name_it="Fiori")
    p = products.create_product(
        actor=owner, category=cat, name_it="Rosa rossa", price=Decimal("10.00")
    )
    Product.objects.filter(pk=p.pk).update(active=True)
    Variant.objects.filter(product=p).update(active=True)
    p.refresh_from_db()
    html = Client().get(url("en") + f"?product={p.slug_it}").content.decode()
    assert "Product: Rosa rossa" in html
    Product.objects.filter(pk=p.pk).update(active=False)
    html = Client().get(url("en") + f"?product={p.slug_it}").content.decode()
    assert "Rosa rossa" not in html
    assert "Product:" not in Client().get(url("en") + "?product=nope").content.decode()


def test_english_page_and_no_inline_script_or_style():
    html = Client().get(url("en")).content.decode()
    assert "/en/contact/" in url("en")
    before_main_end = html.split("</main>")[0]
    assert not re.search(r"<script(?![^>]*\bsrc=)", before_main_end)  # no inline script
    # the only script before </main> is the head flag that sets html.js before the first paint
    srcs = re.findall(r"<script[^>]*\bsrc=\"([^\"?]+)", before_main_end)
    assert srcs == ["/static/storefront/js/js-flag.js"]
    assert "style=" not in html.split("<main")[1].split("</main>")[0]
    assert "hx-on" not in html


def test_fast_empty_submit_shows_errors_not_fake_success():
    r = Client().post(url(), {"ts": make_token(), "website": ""})
    assert r.status_code == 422
    assert ContactMessage.objects.count() == 0


def test_quick_resubmit_after_an_error_is_saved():
    """The re-rendered form keeps the posted token, so fixing a field and sending again at once
    is not read as a bot (reviewer M1)."""
    c = Client()
    first = payload(privacy="")
    r = c.post(url(), first)
    assert r.status_code == 422
    assert first["ts"].encode() in r.content
    assert c.post(url(), payload(ts=first["ts"])).status_code == 302
    assert ContactMessage.objects.count() == 1


def test_refused_posts_do_not_fill_the_shop_wide_bucket():
    """One IP past its limit must not count toward contact:all (security M1)."""
    from apps.core.ratelimit import _bucket_key

    c = Client()
    for i in range(9):
        c.post(url(), payload(email=f"u{i}@example.test"))
    row = RateBucket.objects.get(key=_bucket_key("contact:all", "all"))
    assert row.count == 5
    assert Client().post(url(), payload(), REMOTE_ADDR="10.9.9.9").status_code == 302
