"""plan-009 WP-B: the home page shows the live banners, else the built-in hero and promos."""

import html
import re
from dataclasses import replace
from datetime import timedelta

import pytest
from django.db import connection
from django.template.loader import render_to_string
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.content.presenter import default_view
from apps.content.services.banners import end_banner
from apps.content.tests.banner_helpers import image_file, make_banner, make_live, row
from apps.storefront.selectors.home import home_banners, home_sections
from apps.storefront.tests.offer_helpers import line, live, offer_of

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path), "base_url": "/media/"},
        },
    }


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def stocked(make_category):
    """One public product: an empty shop shows "opening soon" instead of the promos."""
    live(make_category("fiori", "Fiori", name_en="Flowers"), "rosa")


def page(client, lang="it") -> str:
    res = client.get(f"/{lang}/")
    assert res.status_code == 200
    return res.content.decode()


def hero_of(body: str) -> str:
    start = body.index('<section class="hero">')
    return body[start : body.index("</section>", start)]


def hero_img(body: str) -> str:
    found = re.search(r'<img[^>]*fetchpriority="high"[^>]*>', body)
    assert found
    return found.group(0)


def attr(tag: str, name: str) -> str:
    found = re.search(rf'\s{name}="([^"]*)"', tag)
    assert found, f"{name} missing in {tag}"
    return found.group(1)


def preloads(body: str) -> list[tuple[str, str]]:
    """(href, media) of every image preload."""
    out = []
    for tag in re.findall(r'<link rel="preload" as="image"[^>]*>', body):
        media_query = attr(tag, "media") if " media=" in tag else ""
        out.append((attr(tag, "href"), media_query))
    return out


def assert_preload_matches(body: str) -> None:
    hero = hero_of(body)
    source = re.search(r"<source[^>]*>", hero)
    assert source
    assert preloads(body) == [
        (attr(source.group(0), "srcset"), attr(source.group(0), "media")),
        (attr(hero_img(body), "src"), "(min-width: 641px)"),
    ]


@pytest.mark.parametrize(
    ("lang", "texts", "shop"),
    [
        (
            "en",
            ["Welcome to Florence", "The right gift, <em>chosen in Florence.</em>",
             "Discover the shop", "Ready-made gift boxes", "Choose a box", "Just in",
             "See the new arrivals"],
            "/en/shop/",
        ),
        (
            "it",
            ["Benvenuti a Firenze", "<em>", "Scopri il negozio"],
            "/it/negozio/",
        ),
    ],
)  # fmt: skip
def test_no_banners_shows_the_built_in_content(client, stocked, lang, texts, shop):
    body = html.unescape(page(client, lang))
    for text in texts:
        assert text in body
    if lang == "it":
        assert "The right gift," not in body and "Just in" not in body
    assert f'href="{shop}"' in body and f'href="{shop}?new=1"' in body
    img = hero_img(body)
    assert "storefront/img/hero" in attr(img, "src")
    assert attr(img, "width") == "1600" and attr(img, "height") == "900"
    assert "loading=" not in img
    assert 'class="hero-in hero-brand bn-tone-light bn-pos-left bn-f-mc"' in body
    assert "storefront/img/promo-boxes" in body and "storefront/img/promo-new" in body
    assert_preload_matches(body)


def test_live_hero_is_shown_with_matching_preload(client, owner):
    make_live(
        owner,
        headline_it="Buon Natale",
        accent_it="da Firenze",
        eyebrow_it="Dicembre",
        text_it="Regali pronti.",
        cta2_text_it="Chi siamo",
        cta2_kind="about",
        position="right",
        tone="dark",
        focus="tl",
        image_mobile=image_file((1080, 1350)),
    )
    body = page(client)
    hero = hero_of(body)
    assert "<h1>Buon Natale <em>da Firenze</em></h1>" in hero
    assert "Dicembre" in hero and "Regali pronti." in hero
    assert '<a class="btn btn-light" href="/it/negozio/">Scopri</a>' in hero
    assert '<a class="btn btn-ghost" href="/it/chi-siamo/">Chi siamo</a>' in hero
    assert "bn-tone-dark bn-pos-right bn-f-tl bn-fm" in hero
    assert attr(hero_img(body), "src").startswith("/media/banners/")
    assert 'data-bn-src="phone"' in hero and 'data-bn-src="main"' in hero
    assert "storefront/img/hero" not in body
    assert_preload_matches(body)


def test_draft_scheduled_and_ended_are_not_shown(client, owner):
    make_banner(owner, headline_it="Bozza")
    row(starts=2, headline_it="Programmato")
    row(starts=-5, ends=-1, headline_it="Scaduto")
    body = page(client)
    for text in ("Bozza", "Programmato", "Scaduto"):
        assert text not in body
    assert "storefront/img/hero.webp" in body


def test_the_later_start_wins_and_the_older_returns(client, owner):
    row(starts=-10, headline_it="Vecchio")
    newer = row(starts=-1, headline_it="Nuovo")
    body = page(client)
    assert "Nuovo" in body and "Vecchio" not in body
    end_banner(newer.pk, actor=owner)
    body = page(client)
    assert "Vecchio" in body and "Nuovo" not in body


def test_window_follows_now(owner):
    row(starts=1, ends=2, headline_it="Domani")
    sections = home_sections("it")
    assert home_banners("it", sections).hero.is_default
    later = timezone.now() + timedelta(hours=1, minutes=30)
    assert home_banners("it", sections, now=later).hero.headline == "Domani"


def test_live_promo_replaces_only_its_slot(client, owner, stocked):
    make_live(owner, "promo_a", headline_it="Cesti di Natale", text_it="Pronti.", tone="dark")
    body = page(client)
    assert "Cesti di Natale" in body and "storefront/img/promo-boxes" not in body
    tag = re.search(r'<a class="promo promo-a[^"]*" href="([^"]*)"', body)
    assert tag and tag.group(1) == "/it/negozio/" and "bn-tone-dark" in tag.group(0)
    assert "storefront/img/promo-new" in body and "storefront/img/hero.webp" in body
    promo = body[body.index('class="promo promo-a') : body.index('class="promo promo-b')]
    assert 'loading="lazy"' in promo and "/media/banners/" in promo


def test_a_picture_without_a_phone_crop_has_one_preload_and_no_source(client):
    row(headline_it="Senza telefono")  # no small copy, no phone image
    body = page(client)
    assert preloads(body) == [(attr(hero_img(body), "src"), "")]
    assert "<source" not in hero_of(body)


def test_promo_without_a_button_links_to_the_shop():
    view = replace(default_view("promo_a", "it"), cta=None)
    out = render_to_string("storefront/home/_promo.html", {"p": view, "cls": "promo-a"})
    assert 'href="/it/negozio/"' in out and 'class="btn"' not in out


def test_english_falls_back_to_italian_per_field(client, owner):
    make_live(owner, headline_it="Buon Natale", headline_en="Merry Christmas", text_it="Solo IT")
    body = page(client, "en")
    hero = hero_of(body)
    assert "Merry Christmas" in hero and "Buon Natale" not in hero
    assert "Solo IT" in hero and 'href="/en/shop/">Scopri</a>' in hero


def test_texts_are_escaped(client):
    row(headline_it="<script>alert(1)</script>")
    body = page(client)
    assert "<script>alert(1)</script>" not in body and "&lt;script&gt;" in body


def test_offer_and_banner_keep_the_card_and_trust_line(client, owner, make_category, shop_settings):
    cat = make_category("fiori", "Fiori", name_en="Flowers")
    offer_of(owner, line(live(cat, "rosa")))
    make_live(owner, headline_it="Buon Natale", position="center")
    body = page(client)
    hero = hero_of(body)
    assert "hero-in hero-brand has-offer bn-tone-light bn-pos-center" in hero
    assert 'class="hero-offer"' in hero and 'class="services trust"' in body
    assert "Buon Natale" in hero


def test_no_inline_style_or_script(client, owner, stocked):
    make_live(owner, position="right", tone="dark")
    make_live(owner, "promo_b", position="center")
    body = page(client)
    assert not re.search(r"\sstyle\s*=", body)
    assert not re.search(r"<script(?![^>]*src)(?![^>]*application/(?:ld\+)?json)", body)
    assert "css/banners.css" in body
    assert body.index("css/pages.css") < body.index("css/banners.css")


def test_banners_cost_one_query(client, owner, stocked, django_assert_num_queries):
    sections = home_sections("it")
    with django_assert_num_queries(1):
        home_banners("it", sections)

    def home_queries() -> int:
        with CaptureQueriesContext(connection) as queries:
            page(client)
        return len(queries)

    before = home_queries()
    assert before <= 19  # with the page links and the gift finder (2)
    for slot in ("hero", "promo_a", "promo_b"):
        make_live(owner, slot)
    assert home_queries() == before
