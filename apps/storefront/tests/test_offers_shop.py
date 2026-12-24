# ruff: noqa: F401, RUF001  (imported fixtures; typographic minus in the offer texts)
"""plan-010 OF-C: the shop offer filter, facet, banner, menu dot, strip and hiding (OF24-OF27)."""

from datetime import timedelta

import pytest
from django.db import connection
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.catalogue.models import Category
from apps.marketing.models import Offer, OfferLine
from apps.marketing.tests.conftest import shop_ready
from apps.stock.services.adjustments import adjust_stock
from apps.storefront.forms import ShopFilterForm
from apps.storefront.tests.offer_helpers import line, live, offer_of, product_url

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "shop_settings")]

HX = {"HX-Request": "true"}


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def cat(db):
    return Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")


@pytest.fixture
def rose(cat):
    return live(cat, "rosa", "25.00")


@pytest.fixture
def tulip(cat):
    return live(cat, "tulipano", "20.00")


@pytest.fixture
def plain(cat):
    return live(cat, "giglio", "30.00")


def names(html: str) -> set[str]:
    return {n for n in ("Rosa", "Tulipano", "Giglio") if f">{n}</a>" in html}


def count_stock(owner, variant, counted: int, was: int = 10) -> None:
    adjust_stock(
        actor=owner, variant_id=variant.pk, mode="count", expected_on_hand=was,
        note="recount", counted=counted,
    )  # fmt: skip


# --- the filter ---------------------------------------------------------------------------------
def test_filter_all_slug_invalid_q_and_cat(client, owner, rose, tulip, plain):
    offer = offer_of(owner, line(rose), line(tulip))
    assert names(client.get("/it/negozio/").content.decode()) == {"Rosa", "Tulipano", "Giglio"}
    assert names(client.get("/it/negozio/?offer=all").content.decode()) == {"Rosa", "Tulipano"}
    assert names(client.get(f"/it/negozio/?offer={offer.slug}").content.decode()) == {
        "Rosa",
        "Tulipano",
    }
    # anything else is dropped: the full shop shows, no error
    for bad in ("nope", "<script>", "1", "ALLX"):
        r = client.get(f"/it/negozio/?offer={bad}")
        assert r.status_code == 200 and names(r.content.decode()) == {"Rosa", "Tulipano", "Giglio"}
    both = client.get("/it/negozio/?offer=all&q=rosa").content.decode()
    assert names(both) == {"Rosa"}
    assert names(client.get("/it/negozio/?offer=all&cat=fiori").content.decode()) == {
        "Rosa",
        "Tulipano",
    }


def test_filter_and_facet_ignore_a_line_with_qty_left_but_no_free_stock(
    client, owner, rose, tulip, plain
):
    offer_of(owner, line(rose), line(tulip))
    count_stock(owner, rose, 0)  # offer qty is left, the shelf is empty
    html = client.get("/it/negozio/?offer=all").content.decode()
    assert names(html) == {"Tulipano"}
    assert 'id="fc-offer-christmas">1<' in html


def test_offer_all_lists_only_products_of_the_offers_in_the_facet(client, owner, rose, tulip):
    offer_of(owner, line(rose))
    offer_of(owner, line(tulip), starts_at=timezone.now() + timedelta(days=1))  # not running
    html = client.get("/it/negozio/?offer=all").content.decode()
    assert names(html) == {"Rosa"} and 'id="fc-offer-christmas">1<' in html


def test_form_keeps_offer_only_for_an_active_slug():
    data = QueryDict("offer=natale")
    assert ShopFilterForm(data, offers=["natale"]).to_query().offer == "natale"
    assert ShopFilterForm(QueryDict("offer=ALL"), offers=["natale"]).to_query().offer == "all"
    assert ShopFilterForm(data).to_query().offer == ""  # no active offer: dropped
    assert ShopFilterForm(QueryDict("offer=all")).to_query().offer == ""
    assert ShopFilterForm(QueryDict("offer=other"), offers=["natale"]).to_query().offer == ""


def test_offer_filter_is_dropped_while_no_offer_runs(client, owner, rose, plain):
    offer = offer_of(owner, line(rose), starts_at=timezone.now() + timedelta(days=1))
    html = client.get(f"/it/negozio/?offer={offer.slug}").content.decode()
    assert names(html) == {"Rosa", "Giglio"} and "fgroup-offers" not in html
    assert 'class="odot"' not in html


def test_facet_one_entry_per_offer_and_only_while_active(client, owner, rose, tulip, plain):
    html = client.get("/it/negozio/").content.decode()
    assert "fgroup-offers" not in html  # nothing running
    one = offer_of(owner, line(rose), title_it="Natale", title_en="Christmas")
    assert one.slug == "christmas"
    html = client.get("/it/negozio/").content.decode()
    assert "fgroup-offers" in html and 'type="checkbox" name="offer"' in html
    assert (
        f'value="{one.slug}"' in html
        and 'id="fc-offer-christmas"' in client.get("/en/shop/").content.decode()
    )
    offer_of(owner, line(tulip), title_it="Pasqua", title_en="Easter")
    html = client.get("/it/negozio/?offer=all").content.decode()
    assert 'type="radio" name="offer"' in html and 'id="fc-offer-all"' in html
    assert 'id="fc-offer-easter"' in html and 'id="fc-offer-christmas"' in html
    fragment = client.get("/it/negozio/?offer=all", headers=HX).content.decode()
    assert 'id="fc-offer-easter" hx-swap-oob="true"' in fragment


def test_facet_counts_follow_the_other_filters(client, owner, rose, tulip):
    offer_of(owner, line(rose), line(tulip))
    html = client.get("/it/negozio/?q=rosa").content.decode()
    assert 'id="fc-offer-christmas">1<' in html


# --- banner -----------------------------------------------------------------------------------
def test_banner_is_a_styled_card_without_images(client, owner, rose):
    offer_of(owner, line(rose, value="30"), subtitle_en="Until Christmas", title_en="Natale <b>")
    assert "obanner" not in client.get("/it/negozio/").content.decode()
    html = client.get("/en/shop/?offer=all").content.decode()
    assert 'class="obanner"' in html and "has-img" not in html
    assert "Natale &lt;b&gt;" in html and "Natale <b>" not in html  # escaped
    assert "Until Christmas" in html and "up to −30%" in html and "Ends on" in html
    assert "<img" not in html.split('class="obanner"')[1].split("</section>")[0]


def test_banner_uses_the_images_with_alt_title(client, owner, rose):
    offer = offer_of(owner, line(rose))
    Offer.objects.filter(pk=offer.pk).update(
        banner_desktop="offers/d.webp", banner_mobile="offers/m.webp"
    )
    html = client.get(f"/en/shop/?offer={offer.slug}").content.decode()
    box = html.split('class="obanner has-img"')[1].split("</section>")[0]
    assert 'media="(min-width: 768px)" srcset="/media/offers/d.webp"' in box
    assert 'src="/media/offers/m.webp"' in box and 'alt="Christmas"' in box
    assert "up to −20%" in box


def test_banner_follows_the_chosen_offer_and_updates_with_htmx(client, owner, rose, tulip):
    a = offer_of(owner, line(rose), title_it="Natale", title_en="Natale", priority=1)
    offer_of(owner, line(tulip), title_it="Pasqua", title_en="Pasqua")
    assert "Natale" in client.get("/it/negozio/?offer=all", headers=HX).content.decode()
    html = client.get("/it/negozio/?offer=pasqua", headers=HX).content.decode()
    assert "obanner" in html and "Pasqua" in html and names(html) == {"Tulipano"}
    assert "obanner" not in client.get("/it/negozio/", headers=HX).content.decode()
    assert a.slug == "natale"


# --- hide when sold out (OF24) --------------------------------------------------------------------
def test_sold_out_offer_hides_the_product_everywhere_but_the_direct_link(
    client, owner, cat, rose, tulip, plain
):
    a = offer_of(owner, line(rose, qty=3), hide_when_sold_out=True)
    b = offer_of(owner, line(tulip, qty=3), title_it="Altro", title_en="Other")  # no hide flag
    assert "Rosa" in names(client.get("/it/negozio/").content.decode())
    OfferLine.objects.filter(offer__in=[a, b]).update(sold_qty=3)  # nothing left of either offer
    html = client.get("/it/negozio/").content.decode()
    assert names(html) >= {"Giglio", "Tulipano"} and "Rosa" not in names(html)
    assert "Rosa" not in names(client.get("/it/negozio/?q=rosa").content.decode())
    assert "Rosa" not in client.get("/it/cerca/suggerimenti/?q=ros", headers=HX).content.decode()
    assert client.get(product_url("rosa")).status_code == 200  # direct link still works
    assert "Rosa" in client.get(product_url("rosa")).content.decode()


def test_hidden_when_the_offer_qty_is_used_up(client, owner, rose, plain):
    offer = offer_of(owner, line(rose, qty=1), hide_when_sold_out=True)
    assert "Rosa" in names(client.get("/it/negozio/").content.decode())
    OfferLine.objects.filter(offer=offer).update(sold_qty=1)
    html = client.get("/it/negozio/").content.decode()
    assert "Rosa" not in names(html) and "Giglio" in names(html)
    assert client.get("/it/negozio/?offer=all").status_code == 200


def test_hidden_product_leaves_related_and_home(client, owner, cat, rose, plain):
    offer = offer_of(owner, line(rose, qty=1), hide_when_sold_out=True)
    OfferLine.objects.filter(offer=offer).update(sold_qty=1)
    page = client.get(product_url("giglio")).content.decode()
    assert "Rosa" not in page.split("pdp-info")[-1]
    assert "Rosa" not in client.get("/it/").content.decode()


def test_hide_flag_without_sold_out_keeps_the_product(client, owner, rose):
    offer_of(owner, line(rose, qty=5), hide_when_sold_out=True)
    assert "Rosa" in names(client.get("/it/negozio/").content.decode())


# --- query counts (A9) -------------------------------------------------------------------------
def test_shop_query_count_is_fixed_with_offers(client, owner, cat, django_assert_max_num_queries):
    first = [live(cat, f"p{i}", "25.00") for i in range(3)]
    offer_of(owner, *[line(v) for v in first])
    with django_assert_max_num_queries(20):
        assert client.get("/it/negozio/?offer=all").status_code == 200
    with CaptureQueriesContext(connection) as small:
        client.get("/it/negozio/?offer=all")
    for i in range(30):
        live(cat, f"q{i}", "25.00")
    with CaptureQueriesContext(connection) as big:
        client.get("/it/negozio/?offer=all")
    assert len(big) == len(small)
