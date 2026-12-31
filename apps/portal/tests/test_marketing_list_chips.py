"""The offer and coupon lists' small parts: the one-line time chip, the sold share, the offer's
banner as the row picture, the quiet dash for nothing given, and "Copy code" only where the viewer
may read the code."""

import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.marketing.tests.conftest import make_coupon  # noqa: F401  (fixture)
from apps.marketing.tests.offer_helpers import line, make_offer
from apps.portal.marketing.texts import short_span
from apps.portal.marketing.views_offers import _time

from .orders_fixtures import *  # noqa: F403

MIN, HOUR, DAY = 60, 3600, 86400


def url(name: str, **kw) -> str:
    return reverse(f"portal:{name}", kwargs=kw)


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html))


@pytest.mark.parametrize(
    ("seconds", "shown"),
    [
        (0, "1m"),
        (59, "1m"),
        (12 * MIN + 30, "12m"),
        (HOUR, "1h"),
        (5 * HOUR + 20 * MIN, "5h 20m"),
        (23 * HOUR + 59 * MIN, "23h 59m"),
        (DAY, "1d"),
        (DAY + 12 * HOUR + 5 * MIN, "1d 12h"),
        (13 * DAY + 23 * HOUR, "13d 23h"),
        (14 * DAY, "2 weeks"),
        (59 * DAY, "8 weeks"),
        (60 * DAY, "2 months"),
        (400 * DAY, "13 months"),
    ],
)
def test_short_span_fits_one_line(seconds, shown):
    assert short_span(seconds) == shown


def test_time_chip_turns_amber_in_the_last_day():
    now = timezone.now()
    offer = SimpleNamespace(starts_at=now - timedelta(days=1), ends_at=now + timedelta(hours=5))
    assert _time("active", offer, now) == ("5h left", True)
    offer.ends_at = now + timedelta(days=2, hours=3)
    assert _time("active", offer, now) == ("2d 3h left", False)
    offer.starts_at = now + timedelta(days=21)
    assert _time("scheduled", offer, now) == ("in 3 weeks", False)
    assert _time("ended", offer, now) == ("Ended", False)


@pytest.mark.django_db
def test_offer_rows_show_the_chip_and_no_share_before_a_sale(owner_client, owner, stocked):
    make_offer(owner, line(stocked))
    html = owner_client.get(url("offers")).content.decode()
    assert 'class="of-chip"' in html and "left</span>" in html
    assert "Ends in" not in html and "of-pct" not in html  # nothing sold yet: no "0%"
    assert "of-thumb" not in html  # no banner: the icon stays


@pytest.mark.django_db
def test_offer_row_uses_the_banner_as_its_picture(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    type(offer).objects.filter(pk=offer.pk).update(banner_mobile="offers/banner-x.webp")
    html = owner_client.get(url("offers")).content.decode()
    assert re.search(r'class="cp-ico of-thumb"[^>]*><img src="[^"]*offers/banner-x\.webp"', html)
    assert 'loading="lazy"' in html


@pytest.mark.django_db
def test_coupon_given_dash_keeps_the_amount_for_readers(owner_client, make_coupon):  # noqa: F811
    make_coupon("NATALE10", max_uses=100)
    html = owner_client.get(url("coupons")).content.decode()
    assert 'class="cp-v cp-nil"' in html
    assert "Discount given €0.00" in text_of(html)


@pytest.mark.django_db
def test_copy_code_only_where_the_code_can_be_read(
    owner_client,
    staff_client,
    make_coupon,  # noqa: F811
):
    open_code = make_coupon("FIORI20")
    secret = make_coupon("MARIA-ONLY", personal=True, recipients=("maria@example.test",))
    owner_list = owner_client.get(url("coupons")).content.decode()
    assert 'data-copy="FIORI20"' in owner_list and 'data-copy="MARIA-ONLY"' in owner_list
    owner_detail = owner_client.get(url("coupon_detail", coupon_id=secret.pk)).content.decode()
    assert 'data-copy="MARIA-ONLY"' in owner_detail
    staff_detail = staff_client.get(url("coupon_detail", coupon_id=secret.pk)).content.decode()
    assert "data-copy" not in staff_detail  # the code is masked for staff: nothing to copy
    staff_open = staff_client.get(url("coupon_detail", coupon_id=open_code.pk)).content.decode()
    assert 'data-copy="FIORI20"' in staff_open
