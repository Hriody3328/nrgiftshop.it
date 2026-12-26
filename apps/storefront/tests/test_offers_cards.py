# ruff: noqa: F401, RUF001  (imported fixtures; typographic minus in the offer texts)
"""plan-010 OF-C: offer prices on cards and product page, menu dot, home strip and hero (A10)."""

import json
import re
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.catalogue.models import Category
from apps.catalogue.public_selectors import public_products
from apps.marketing.models import OfferLine
from apps.marketing.tests.conftest import shop_ready
from apps.stock.selectors.stock import annotate_product_stock
from apps.storefront.selectors.cards import shop_cards
from apps.storefront.selectors.home import home_sections
from apps.storefront.selectors.product import related_products
from apps.storefront.tests.offer_helpers import line, live, offer_of, product_url
from apps.storefront.tests.test_product_selectors import V, build_product, page_for

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "shop_settings")]


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def cat(db):
    return Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")


def card_html(html: str, name: str) -> str:
    """The markup of the card whose title is `name`."""
    return next(a for a in html.split("<article")[1:] if f">{name}</a>" in a).split("</article>")[0]


def cards_of(lang="it"):
    qs = annotate_product_stock(public_products()).order_by("slug_it")
    return {c.slug: c for c in shop_cards(qs, lang=lang)}


def test_card_carries_the_offer_and_the_html_shows_badge_and_struck_price(client, owner, cat):
    rose = live(cat, "rosa", "25.00")
    live(cat, "giglio", "30.00")
    offer_of(owner, line(rose, value="20"))
    found = cards_of()
    o = found["rosa"].offer
    assert o is not None and str(o.price) == "20.00" and str(o.list_price) == "25.00"
    assert o.pct == 20 and found["giglio"].offer is None
    html = client.get("/en/shop/").content.decode()
    card = card_html(html, "Rosa")
    assert 'class="pc-flag offer">-20%' in card and "€20.00<s>€25.00</s>" in card
    assert "price offer" in card
    assert "pc-flag offer" not in card_html(html, "Giglio")


def test_offer_badge_wins_over_new(client, owner, cat):
    rose = live(cat, "rosa", "25.00", is_new=True)
    offer_of(owner, line(rose))
    html = client.get("/en/shop/").content.decode()
    card = card_html(html, "Rosa")
    assert "pc-flag offer" in card and "pc-flag new" not in card


def test_multi_variant_card_shows_the_lowest_effective_price(owner, cat):
    built = build_product(
        cat, "rosa", options=(("S", "M"),), variants=[V("S", price="30.00"), V("M", price="20.00")]
    )
    small = built.variants[("S", None)]
    offer_of(owner, line(small, value="50"))  # 15.00 beats the normal 20.00
    o = cards_of()["rosa"].offer
    assert o is not None and o.variant_id == small.pk and str(o.price) == "15.00"
    assert str(o.list_price) == "30.00" and o.pct == 50


def test_card_says_from_when_effective_prices_differ(client, owner, cat):
    built = build_product(
        cat, "rosa", options=(("S", "M"),), variants=[V("S", price="30.00"), V("M", price="30.00")]
    )
    offer_of(owner, line(built.variants[("S", None)], value="20"))  # 24.00 vs 30.00
    o = cards_of()["rosa"].offer
    assert o is not None and o.varies and str(o.price) == "24.00"
    card = card_html(client.get("/en/shop/").content.decode(), "Rosa")
    assert "from €24.00" in card.replace("\n", " ").replace("  ", " ")


def test_card_has_no_from_when_every_variant_is_on_the_same_offer_price(client, owner, cat):
    built = build_product(
        cat, "rosa", options=(("S", "M"),), variants=[V("S", price="30.00"), V("M", price="30.00")]
    )
    offer_of(owner, *(line(v, value="20") for v in built.variants.values()))
    o = cards_of()["rosa"].offer
    assert o is not None and not o.varies
    assert "from" not in card_html(client.get("/en/shop/").content.decode(), "Rosa")


def test_card_offer_absent_when_another_variant_is_cheaper(owner, cat):
    built = build_product(
        cat, "rosa", options=(("S", "M"),), variants=[V("S", price="30.00"), V("M", price="10.00")]
    )
    offer_of(owner, line(built.variants[("S", None)], value="10"))  # 27.00 > 10.00
    assert cards_of()["rosa"].offer is None


def test_one_offer_prices_call_for_a_page_of_cards(owner, cat, django_assert_max_num_queries):
    variants = [live(cat, f"p{i}", "25.00") for i in range(4)]
    offer_of(owner, *[line(v) for v in variants])
    qs = annotate_product_stock(public_products())
    with CaptureQueriesContext(connection) as ctx:
        cards = shop_cards(qs, lang="it")
    assert all(c.offer for c in cards)
    offer_queries = [q for q in ctx.captured_queries if "marketing_offerline" in q["sql"]]
    assert len(offer_queries) == 1


def test_no_offer_without_stock_or_after_it_is_used_up(owner, cat):
    rose = live(cat, "rosa", "25.00")
    offer = offer_of(owner, line(rose, qty=2))
    OfferLine.objects.filter(offer=offer).update(sold_qty=2)
    assert cards_of()["rosa"].offer is None


def test_related_cards_carry_the_offer(client, owner, cat):
    rose = live(cat, "rosa", "25.00")
    lily = live(cat, "giglio", "30.00")
    offer_of(owner, line(lily, value="10"))
    from apps.catalogue.models import Product

    cards = related_products(Product.objects.get(pk=rose.product_id), lang="it")
    assert [c.offer.pct for c in cards if c.offer] == [10]
    html = client.get(product_url("rosa-en", "en")).content.decode()
    assert "pc-flag offer" in html.split("pdp-info")[-1]


# --- product page ------------------------------------------------------------------------------
def test_product_page_json_and_markup_carry_the_offer(client, owner, cat):
    built = build_product(
        cat,
        "rosa",
        options=(("S", "M"),),
        variants=[V("S", price="25.00", qty=10), V("M", price="25.00", qty=0)],
    )
    small, medium = built.variants[("S", None)], built.variants[("M", None)]
    offer_of(owner, line(small, qty=3, value="20"))
    page = page_for(built, lang="en", v=small.pk)
    sel = page.selected
    assert (sel.price_text, sel.compare_text, sel.sale_pct) == ("€20.00", "€25.00", 20)
    assert sel.on_offer and sel.offer_note == "Only 3 at this price"
    data = {v["id"]: v for v in page.variants_json}
    assert data[small.pk]["offer"] is True and data[small.pk]["note"] == "Only 3 at this price"
    # a sold-out variant is never on offer: normal price
    assert data[medium.pk]["offer"] is False and data[medium.pk]["price"] == "€25.00"
    html = client.get(product_url("rosa-en", "en") + f"?v={small.pk}").content.decode()
    assert "€20.00" in html and "&minus;20%" in html and "Only 3 at this price" in html
    blob = re.search(r'id="pdp-variants" type="application/json">(.*?)</script>', html, re.S)
    assert blob and any(v["offer"] for v in json.loads(blob.group(1)))


def test_product_page_hides_the_note_with_plenty_left(owner, cat):
    built = build_product(cat, "rosa", variants=[V(price="25.00", qty=20)])
    v = built.variants[(None, None)]
    offer_of(owner, line(v, qty=10))
    sel = page_for(built, lang="it").selected
    assert sel.on_offer and sel.offer_note == ""


def test_product_page_query_budget_with_an_offer(client, owner, cat, django_assert_max_num_queries):
    built = build_product(cat, "rosa", variants=[V(price="25.00", qty=20)])
    offer_of(owner, line(built.variants[(None, None)], qty=10))
    client.get(product_url("rosa"))  # warm
    with django_assert_max_num_queries(17):
        assert client.get(product_url("rosa")).status_code == 200


# --- menu, strip, hero -------------------------------------------------------------------------
def test_menu_dot_and_link_shape(client, owner, cat):
    rose, tulip = live(cat, "rosa"), live(cat, "tulipano", "20.00")
    html = client.get("/it/").content.decode()
    assert 'class="odot"' not in html and "?offer=" not in html
    first = offer_of(owner, line(rose), title_it="Natale", title_en="Christmas")
    html = client.get("/en/").content.decode()
    assert f'href="/en/shop/?offer={first.slug}"' in html
    assert html.count('class="odot"') == 2 and 'aria-label="active offers"' in html
    offer_of(owner, line(tulip), title_it="Pasqua", title_en="Easter")
    html = client.get("/en/").content.decode()
    assert 'href="/en/shop/?offer=all"' in html and "?offer=1" not in html


def test_menu_has_no_dot_for_a_scheduled_or_ended_offer(client, owner, cat):
    rose = live(cat, "rosa")
    offer_of(owner, line(rose), starts_at=timezone.now() + timedelta(days=1))
    assert 'class="odot"' not in client.get("/it/").content.decode()


def test_home_strip_shows_the_first_offer(client, owner, cat):
    rose, tulip = live(cat, "rosa"), live(cat, "tulipano", "20.00")
    assert "ostrip" not in client.get("/en/").content.decode()
    offer_of(owner, line(rose, value="10"), title_en="Low", priority=1)
    offer_of(owner, line(tulip, value="30"), title_en="High", title_it="Alto", priority=5)
    html = client.get("/en/").content.decode()
    strip = html.split('class="ostrip"')[1].split("</a>")[0]
    assert "High" in strip and "up to −30%" in strip and "Shop now" in strip and "Low" not in strip
    assert 'href="/en/shop/?offer=high"' in html


def test_hero_shows_the_real_offer_with_offer_prices_and_beats_the_demo(
    client, owner, cat, settings
):
    settings.STOREFRONT_DEMO_OFFER, settings.DEBUG = True, True
    for i in range(4):
        live(cat, f"demo{i}", "25.00")
    vs = [live(cat, f"p{i}", "40.00") for i in range(5)]
    live(cat, "esaurito", "40.00", qty=0)
    offer = offer_of(owner, *[line(v, qty=3, value="25") for v in vs], title_it="Natale")
    hero = home_sections("it").offer
    assert hero is not None and not hero.is_demo and hero.title == "Natale"
    assert hero.ends_at == offer.ends_at and hero.slug == offer.slug
    assert len(hero.cards) == 3 and all(
        c.offer and str(c.offer.price) == "30.00" for c in hero.cards
    )
    assert [c.slug for c in hero.cards] == ["p0", "p1", "p2"]
    html = client.get("/en/").content.decode()
    assert "data-countdown=" in html and "€30.00 <s>€40.00</s>" in html
    assert f'href="/en/shop/?offer={offer.slug}"' in html and "Offer of the week" not in html


def test_hero_demo_runs_only_without_a_real_offer(owner, cat, settings):
    settings.STOREFRONT_DEMO_OFFER, settings.DEBUG = True, True
    for name in ("a", "b", "c"):
        live(cat, name, "25.00")
    assert home_sections("it").offer is not None and home_sections("it").offer.is_demo
    far = live(cat, "z", "25.00")
    offer_of(owner, line(far, value="10"), starts_at=timezone.now() + timedelta(days=1))
    assert home_sections("it").offer.is_demo  # a scheduled offer is not "running"


def test_home_grids_show_offer_prices(client, owner, cat):
    rose = live(cat, "rosa", "25.00", is_new=True)
    offer_of(owner, line(rose))
    html = client.get("/en/").content.decode()
    assert "pc-flag offer" in html and "€20.00<s>€25.00</s>" in html


def test_it_and_en_titles(client, owner, cat):
    rose = live(cat, "rosa")
    offer_of(owner, line(rose), title_it="Offerta Natale", title_en="Christmas offer")
    assert "Offerta Natale" in client.get("/it/").content.decode()
    assert "Christmas offer" in client.get("/en/").content.decode()
    assert "Christmas offer" in client.get("/en/shop/?offer=all").content.decode()


def test_home_query_count_is_fixed_with_offers(client, owner, cat, django_assert_max_num_queries):
    for i in range(3):
        offer_of(owner, line(live(cat, f"a{i}", "25.00", is_new=True)))  # one product per offer
    with django_assert_max_num_queries(
        22
    ):  # 14 before offers: + active offers, hidden ids, hero lines, 3 offer_prices; + banners
        assert client.get("/it/").status_code == 200
    for i in range(20):
        live(cat, f"b{i}", "25.00", is_new=True)
    with django_assert_max_num_queries(
        22
    ):  # 14 before offers: + active offers, hidden ids, hero lines, 3 offer_prices; + banners
        assert client.get("/it/").status_code == 200
