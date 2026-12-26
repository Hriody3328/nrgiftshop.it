import pytest
from django.utils import translation

from apps.content import presenter
from apps.content.banner_models import Banner

HERO_TEXTS = {
    "en": (
        "Welcome to Florence",
        "The right gift,",
        "chosen in Florence.",
        "Flowers, sweets, leather and small treasures. You choose, we take care of the wrapping.",
        "Discover the shop",
        "Gift boxes",
    ),
    "it": (
        "Benvenuti a Firenze",
        "Il regalo giusto,",
        "scelti a Firenze.",
        None,  # checked against the catalogue below
        "Scopri il negozio",
        "Box regalo",
    ),
}
SHOP = {"it": "/it/negozio/", "en": "/en/shop/"}


@pytest.mark.parametrize("lang", ["it", "en"])
def test_default_hero_is_todays_content(lang):
    eyebrow, headline, accent, text, cta, cta2 = HERO_TEXTS[lang]
    v = presenter.default_view("hero", lang, "box-regalo")
    assert (v.eyebrow, v.headline, v.accent) == (eyebrow, headline, accent)
    if text:
        assert v.text == text
    else:
        assert v.text != HERO_TEXTS["en"][3] and v.text
    assert v.cta == presenter.Cta(cta, SHOP[lang])
    assert v.cta2 == presenter.Cta(cta2, f"{SHOP[lang]}?cat=box-regalo")
    assert v.is_default and v.classes == "bn-tone-light bn-pos-left bn-f-mc"
    p = v.picture
    assert p.src.startswith("/static/storefront/img/hero.webp") and (p.width, p.height) == (
        1600,
        900,
    )
    assert "hero-sm.webp" in p.phone_src and (p.phone_width, p.phone_height) == (800, 1000)
    assert not p.phone_uploaded


def test_default_without_a_gift_box():
    assert presenter.default_view("hero", "en", "").cta2 is None
    assert presenter.default_view("promo_a", "en", "").cta.href == "/en/shop/"


@pytest.mark.parametrize(
    ("lang", "slot", "headline", "text", "cta", "tail", "image"),
    [
        ("en", "promo_a", "Ready-made gift boxes",
         "Put together by us, wrapped and ready to give.", "Choose a box", "?cat=box-regalo",
         "promo-boxes"),
        ("it", "promo_a", "Scatole regalo già pronte",
         "Composti da noi, confezionati e pronti da regalare.", "Scegli una scatola",
         "?cat=box-regalo", "promo-boxes"),
        ("en", "promo_b", "Just in", "See what has arrived in the shop this month.",
         "See the new arrivals", "?new=1", "promo-new"),
        ("it", "promo_b", "Appena arrivati",
         "Scopri cosa è arrivato in negozio questo mese.", "Scopri le novità", "?new=1",
         "promo-new"),
    ],
)  # fmt: skip
def test_default_promos(lang, slot, headline, text, cta, tail, image):
    v = presenter.default_view(slot, lang, "box-regalo")
    assert (v.headline, v.text) == (headline, text)
    assert v.cta == presenter.Cta(cta, SHOP[lang] + tail)
    assert image in v.picture.src and (v.picture.width, v.picture.height) == (1000, 640)
    assert (v.eyebrow, v.accent, v.cta2, v.picture.phone_src) == ("", "", None, "")


@pytest.mark.parametrize(
    ("kind", "ref", "it", "en"),
    [
        ("shop", "", "/it/negozio/", "/en/shop/"),
        ("new", "", "/it/negozio/?new=1", "/en/shop/?new=1"),
        ("offers", "", "/it/negozio/?offer=all", "/en/shop/?offer=all"),
        ("category", "x", "/it/negozio/?cat=x", "/en/shop/?cat=x"),
        ("category", "hidden", "/it/negozio/", "/en/shop/"),
        ("occasion", "natale", "/it/negozio/?occ=natale", "/en/shop/?occ=natale"),
        ("recipient", "lei", "/it/negozio/?per=lei", "/en/shop/?per=lei"),
        ("about", "", None, "/en/about/"),
        ("contact", "", None, "/en/contact/"),
        ("path", "/it/x", "/it/x", "/it/x"),
        ("path", "//evil.com", "/it/negozio/", "/en/shop/"),
        ("", "", "/it/negozio/", "/en/shop/"),
    ],
)
def test_href_for(kind, ref, it, en):
    with translation.override("it"):
        assert presenter.href_for(kind, ref, "en", {"x"}) == en
    got = presenter.href_for(kind, ref, "it", {"x"})
    assert got == it if it else got.startswith("/it/")


def _hero(**over):
    values = {
        "slot": "hero",
        "name": "n",
        "headline_it": "Titolo",
        "headline_en": "Title",
        "accent_it": "Accento",
        "eyebrow_it": "Sopra",
        "text_it": "Testo",
        "cta_text_it": "Vai",
        "cta_kind": "category",
        "cta_ref": "x",
        "cta2_text_it": "Altro",
        "cta2_text_en": "More",
        "cta2_kind": "about",
        "tone": "dark",
        "position": "right",
        "focus": "tl",
    }
    return Banner(**{**values, **over})


def test_view_of_falls_back_to_italian_per_field():
    v = presenter.view_of(_hero(), "en", {"x"})
    assert (v.headline, v.accent, v.eyebrow, v.text) == ("Title", "Accento", "Sopra", "Testo")
    assert v.cta == presenter.Cta("Vai", "/en/shop/?cat=x")
    assert v.cta2 == presenter.Cta("More", "/en/about/")
    assert v.classes == "bn-tone-dark bn-pos-right bn-f-tl" and not v.is_default
    assert presenter.view_of(_hero(), "it", {"x"}).headline == "Titolo"


def test_view_of_an_empty_draft_uses_the_static_picture():
    v = presenter.view_of(Banner(slot="promo_b", name="n"), "it", set())
    assert v.cta is None and v.cta2 is None and v.headline == ""
    assert "promo-new" in v.picture.src


def test_view_of_pictures():
    b = _hero(image="banners/a.webp", image_w=3000, image_h=1000, image_small="banners/s.webp")
    p = presenter.view_of(b, "it", set()).picture
    assert (p.src, p.width, p.height) == ("/media/banners/a.webp", 1920, 640)
    assert (p.phone_src, p.phone_width, p.phone_height) == ("/media/banners/s.webp", 960, 320)
    assert not p.phone_uploaded
    b.image_mobile, b.mobile_w, b.mobile_h = "banners/m.webp", 1080, 1350
    v = presenter.view_of(b, "it", set())
    assert (v.picture.phone_src, v.picture.phone_width, v.picture.phone_height) == (
        "/media/banners/m.webp",
        864,
        1080,
    )
    assert v.picture.phone_uploaded and v.classes.endswith(" bn-fm")


def test_home_views_mixes_live_and_default():
    home = presenter.home_views("en", {"hero": _hero()}, "box-regalo", {"x", "box-regalo"})
    assert home.hero.headline == "Title" and not home.hero.is_default
    assert home.promo_a.is_default and home.promo_b.is_default
    assert home.promo_a.slot == "promo_a" and home.promo_b.slot == "promo_b"


@pytest.mark.parametrize("slot", ["hero", "promo_a", "promo_b"])
def test_preview_views_is_the_home_page_with_the_edited_banner(slot):
    edited = Banner(slot=slot, headline_it="Modificato")
    live = {"promo_b": Banner(slot="promo_b", headline_it="Acceso")}
    views = presenter.preview_views(edited, "it", live, "", ())
    assert views == presenter.home_views("it", {**live, slot: edited}, "", ())
    assert getattr(views, slot).headline == "Modificato"
