"""plan-003 F1, Q2: home sections, the Novità fragment, ordering, query count."""

import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.template.loader import render_to_string
from django.utils import timezone

from apps.catalogue.models import Category, Product, Recipient, Variant
from apps.catalogue.selectors import card_from_values
from apps.catalogue.services import products
from apps.orders.tests.factories import make_line, make_order
from apps.stock.services._common import SYSTEM
from apps.stock.services.purchases import LineInput, receive_purchase
from apps.storefront.selectors.home import home_sections, new_block

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def make_live(owner, make_category):
    def _make(name, *, cat=None, qty=5, **fields) -> Product:
        cat = (
            cat
            or Category.objects.filter(slug="fiori").first()
            or make_category("fiori", "Fiori", name_en="Flowers", sort=1)
        )
        product = products.create_product(
            actor=owner, category=cat, name_it=name, price=Decimal("10.00")
        )
        Product.objects.filter(pk=product.pk).update(**{"active": True, **fields})
        variant = Variant.objects.get(product=product)
        Variant.objects.filter(pk=variant.pk).update(active=True)
        if qty:
            receive_purchase(
                actor=SYSTEM,
                entry_key=uuid.uuid4(),
                supplier_id=None,
                date=timezone.localdate(),
                lines=[LineInput(variant.pk, qty, Decimal("1.00"))],
            )
        product.refresh_from_db()
        return product

    return _make


def _old(days=60):
    return timezone.now() - timedelta(days=days)


def test_empty_catalogue_shows_opening_soon(client, shop_settings):
    html = client.get("/en/").content.decode()
    assert "The shop is opening soon" in html
    assert "The latest arrivals in our shop." not in html
    assert "Most loved" not in html


def test_home_sections_with_data(client, shop_settings, make_live, make_category, make_occasion):
    other = make_category("dolci", "Dolci", name_en="Sweets", sort=2)
    make_category("vecchi", "Vecchi", sort=3, active=False)
    make_live("Rosa rossa")
    make_live("Cioccolato", cat=other)
    make_live("Prodotto spento", qty=1, active=False)
    occ = make_occasion("compleanno", "Compleanno", name_en="Birthday")
    Product.objects.get(name_it="Rosa rossa").occasions.add(occ)
    html = client.get("/en/").content.decode()
    assert "Flowers" in html and "Sweets" in html
    assert "cat=vecchi" not in html
    assert "Prodotto spento" not in html
    assert "The latest arrivals in our shop." in html and "Most loved" in html
    assert 'hx-get="/en/new-arrivals/?cat=fiori"' in html
    assert 'href="/en/shop/?occ=compleanno"' in html
    assert "Birthday" in html


def test_home_has_no_inline_styles_or_fake_claims(client, shop_settings, make_live):
    make_live("Rosa")
    html = client.get("/it/").content.decode()
    assert not re.search(r"\sstyle\s*=", html)
    assert not re.search(r"<script(?![^>]*src)(?![^>]*application/(?:ld\+)?json)", html)
    assert "hx-on" not in html
    for fake in ("2.300", "recensioni", "unsplash"):
        assert fake not in html.lower()


def test_gift_box_links_only_when_category_exists(client, shop_settings, make_live, make_category):
    make_live("Rosa")
    assert "cat=box-regalo" not in client.get("/en/").content.decode()
    box = make_category("box-regalo", "Box regalo", name_en="Gift boxes", sort=5)
    make_live("Box dolce", cat=box)
    assert "/en/shop/?cat=box-regalo" in client.get("/en/").content.decode()


def test_new_tabs_are_first_four_categories_with_new_products(make_live, make_category):
    cats = [make_category(f"c{i}", f"Cat {i}", sort=i) for i in range(6)]
    make_live("Old in c0", cat=cats[0], created_at=_old())  # not new
    for i in (1, 2, 3, 4, 5):
        make_live(f"New {i}", cat=cats[i])
    block = new_block("it")
    assert [t.slug for t in block.tabs] == ["c1", "c2", "c3", "c4"]
    assert block.active == ""
    assert len(block.cards) == 5
    assert new_block("it", "c2").active == "c2"
    assert [c.card.name for c in new_block("it", "c2").cards] == ["New 2"]
    assert new_block("it", "c5").active == ""  # not a tab: falls back to all


def test_new_cards_capped_at_twelve_newest_first(make_live):
    for i in range(14):
        make_live(f"P{i:02d}", created_at=timezone.now() - timedelta(hours=i))
    cards = new_block("it").cards
    assert len(cards) == 12
    assert cards[0].card.name == "P00"


def test_best_pins_then_sales_then_newest(make_live):
    plain_new = make_live("Plain new", created_at=timezone.now())
    sold = make_live("Sold", created_at=_old(40))
    pinned = make_live("Pinned", created_at=_old(50), is_bestseller_pin=True)
    plain_old = make_live("Plain old", created_at=_old(45))
    make_line(make_order(status="confirmed", created_at=timezone.now()), sold.variants.get(), qty=3)
    make_line(
        make_order(status="new", created_at=timezone.now()), plain_old.variants.get(), qty=99
    )  # unconfirmed orders do not count
    names = [c.card.name for c in home_sections("it").best_cards]
    assert names == [pinned.name_it, sold.name_it, plain_new.name_it, plain_old.name_it]


def test_best_puts_sold_out_last_and_falls_back_to_newest(make_live):
    make_live("Empty pinned", qty=0, is_bestseller_pin=True)
    make_live("Older", created_at=_old(10))
    make_live("Newest", created_at=timezone.now())
    names = [c.card.name for c in home_sections("it").best_cards]
    assert names == ["Newest", "Older", "Empty pinned"]


def test_new_arrivals_put_sold_out_last(make_live):
    make_live("Empty newest", qty=0, is_new=True)
    make_live("Older", created_at=_old(3))
    make_live("Newer")
    assert [c.card.name for c in new_block("it").cards] == ["Newer", "Older", "Empty newest"]


def _finder(html: str) -> str:
    return html.split('<div class="finder">')[1].split("</section>")[0]


def test_gift_finder_links_only_choices_with_products(client, shop_settings, make_live):
    rose = make_live("Rosa")
    Variant.objects.filter(product=make_live("Borsa")).update(price=Decimal("100.00"))
    Variant.objects.filter(product=make_live("Nascosto", active=False)).update(price=Decimal("30"))
    her = Recipient.objects.create(slug="lei", name_it="Lei", name_en="Her", sort=1)
    Recipient.objects.create(slug="lui", name_it="Lui", name_en="Him", sort=2)
    rose.recipients.add(her)
    assert [(b.slug, b.count) for b in home_sections("en").budgets] == [("0-25", 1), ("100-", 1)]
    finder = _finder(client.get("/en/").text)
    assert re.findall(r'href="([^"]+)"', finder) == [
        "/en/shop/?per=lei",
        "/en/shop/?price=0-25",
        "/en/shop/?price=100-",
    ]
    assert "Up to €25" in finder and "€100 and up" in finder
    for link, name in (("?per=lei", "Rosa"), ("?price=100-", "Borsa")):
        page = client.get("/en/shop/" + link).text
        other = "Borsa" if name == "Rosa" else "Rosa"
        assert name in page and other not in page


def test_trust_facts_come_from_the_settings(client, shop_settings, make_live):
    make_live("Rosa")
    shop_settings.return_window_days = 21
    shop_settings.free_shipping_threshold = None
    shop_settings.save()
    trust = client.get("/en/").text.split('class="services trust"')[1].split("</section>")[0]
    assert "Returns within 21 days" in trust and "Free shipping" not in trust


def test_hidden_products_never_listed(make_live, make_category):
    make_live("Visible")
    make_live("Off category", cat=make_category("spenta", "Spenta", active=False))
    Variant.objects.filter(product__name_it="Visible").update(active=False)
    s = home_sections("it")
    assert s.new.cards == [] and s.best_cards == [] and s.empty


def test_home_query_count_is_fixed(client, shop_settings, make_live, django_assert_max_num_queries):
    for i in range(3):
        make_live(f"A{i}")
    with django_assert_max_num_queries(
        19
    ):  # 15 (the grids share one offer_prices call) + banners, page links, gift finder (2)
        assert client.get("/it/").status_code == 200
    for i in range(30):
        make_live(f"B{i}")
    with django_assert_max_num_queries(
        19
    ):  # 15 (the grids share one offer_prices call) + banners, page links, gift finder (2)
        assert client.get("/it/").status_code == 200


def test_home_new_htmx_returns_the_fragment(client, shop_settings, make_live, make_category):
    dolci = make_category("dolci", "Dolci", name_en="Sweets", sort=2)
    make_live("Rosa")
    make_live("Cioccolato", cat=dolci)
    res = client.get("/en/new-arrivals/?cat=dolci", HTTP_HX_REQUEST="true")
    html = res.content.decode()
    assert res.status_code == 200
    assert "Vary" in res and "HX-Request" in res["Vary"]
    assert html.lstrip().startswith('<div id="new-block">')
    assert "<html" not in html
    assert "Cioccolato" in html and "Rosa" not in html
    assert 'aria-current="true"' in html


def test_home_new_bad_cat_is_ignored(client, shop_settings, make_live):
    make_live("Rosa")
    res = client.get("/en/new-arrivals/?cat=%3Cscript%3E", HTTP_HX_REQUEST="true")
    assert res.status_code == 200 and "Rosa" in res.content.decode()
    res = client.get("/en/new-arrivals/?cat=%3Cscript%3E")
    assert res.status_code == 302 and res["Location"] == "/en/shop/?new=1"


def test_home_new_without_htmx_redirects_to_shop(client, shop_settings):
    res = client.get("/it/novita/?cat=fiori")
    assert res.status_code == 302
    assert res["Location"] == "/it/negozio/?new=1&cat=fiori"
    assert "HX-Request" in res["Vary"]


# ---- offer card beside the hero (owner 2026-12-14; real offers come with plan-010) -------------


def test_no_offer_card_without_an_offer(client, shop_settings, make_live):
    make_live("Rosa")
    html = client.get("/it/").content.decode()
    assert "data-countdown" not in html and "has-offer" not in html
    assert home_sections("it").offer is None


def test_demo_offer_never_runs_without_debug(settings, make_live):
    settings.STOREFRONT_DEMO_OFFER, settings.DEBUG = True, False
    for name in ("A", "B", "C"):
        make_live(name)
    assert home_sections("it").offer is None


def test_demo_offer_card_shows_countdown_and_up_to_3_items(
    client, settings, shop_settings, make_live
):
    settings.STOREFRONT_DEMO_OFFER, settings.DEBUG = True, True
    for name in ("Uno", "Due", "Tre", "Quattro"):
        make_live(name)
    make_live("Esaurito", qty=0)
    offer = home_sections("it").offer
    assert offer is not None and offer.ends_at > timezone.now()
    assert 2 <= len(offer.cards) <= 3
    assert all(not c.sold_out for c in offer.cards)
    assert set(offer.left) == {"d", "h", "m", "s"} and all(len(v) == 2 for v in offer.left.values())
    html = client.get("/it/").content.decode()
    assert "has-offer" in html and "data-countdown=" in html
    assert html.count('class="ho-items"') == 1
    assert "Termina tra" in html


# ---- the shop card (2027-01-01) -----------------------------------------------------------------


def test_card_button_names_the_product_and_sold_out_leads_to_it(
    client, settings, shop_settings, make_live
):
    settings.STOREFRONT_CART_ENABLED = True
    make_live("Rosa")
    make_live("Finito", qty=0)
    html = client.get("/en/shop/").text
    assert 'aria-label="Add to bag: Rosa"' in html and "Add to bag: Finito" not in html
    assert re.search(r'class="btn btn-line pc-see" href="[^"]+" aria-label="Details: Finito"', html)


def test_card_has_the_second_photo_only_when_there_is_one():
    def card(hover: str, mode: str = "shop") -> str:
        data = card_from_values(
            name_it="Rosa", prices=[Decimal("5")], image_url="/m/1.webp", slug="rosa"
        )
        return render_to_string(
            "catalogue/partials/product_card.html",
            {"card": data, "mode": mode, "slug": "rosa", "hover_image": hover},
        )

    assert '<img class="b" src="/m/2.webp" alt="" loading="lazy"' in card("/m/2.webp")
    assert 'class="b"' not in card("") and 'class="b"' not in card("/m/2.webp", "portal")
    assert "pc-shop" not in card("", "portal")
