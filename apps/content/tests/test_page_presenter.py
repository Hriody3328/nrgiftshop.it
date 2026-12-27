import pytest
from django.urls import NoReverseMatch

from apps.content import page_presenter as presenter
from apps.content.legal import LegalCodes
from apps.content.page_presenter import FaqItem, PageContent, view_of
from apps.content.page_selectors import LinkRow, LiveLinks, get_version
from apps.shop.models import ShopSettings

from .page_helpers import image_row, system_page, version_row

SHOP = ShopSettings(
    shop_name="Negozio",
    opening_hours_it="Lun 10-19",
    opening_hours_en="Mon 10-19",
)

PATHS = {
    "privacy": "privacy/",
    "terms": "terms-of-sale/",
    "about": "about/",
    "cookie_policy": "cookie-policy/",
    "returns_policy": "returns/",
    "shipping_info": "shipping/",
    "faq": "faq/",
    "corporate_gifts": "corporate-gifts/",
    "custom_page": "pages/",
    "contact": "contact/",
}


def _fake_reverse(name, args=()):
    from django.utils.translation import get_language

    tail = "".join(f"{a}/" for a in args)
    return f"/{get_language()}/{PATHS[name.removeprefix('storefront:')]}{tail}"


@pytest.fixture
def fake_urls(monkeypatch):
    """The logic of the links without the storefront routes (tested apart)."""
    monkeypatch.setattr(presenter, "reverse", _fake_reverse)


def _view(content, lang="it", key="shipping", **over):
    return view_of(content, key=key, kind="system", lang=lang, shop=SHOP, **over)


def test_english_falls_back_to_italian_per_field():
    content = PageContent(
        title_it="Titolo",
        title_en="Title",
        meta_it="Meta",
        body_it="<p>Orari: [opening_hours]</p>",
        body_en="<p> </p>",
    )
    view = _view(content, "en")
    assert (view.lang, view.title, view.title_lang) == ("en", "Title", "")
    assert (view.meta, view.meta_lang) == ("Meta", "it")
    assert view.body_lang == "it"
    assert view.body.strip() == "<p>Orari: Lun 10-19</p>"  # the values follow the text's language
    italian = _view(content, "it")
    assert (italian.title_lang, italian.body_lang) == ("", "")


def test_bodies_are_sanitised_again_and_tokens_filled():
    view = _view(PageContent(body_it='<p onclick="x">[shop_name] [boh]</p><script>x</script>'))
    assert view.body.strip() == "<p>Negozio [boh]</p>"
    assert view.shape == "plain"
    assert _view(PageContent(), key="terms").shape == "legal"
    assert _view(PageContent(), key="").shape == "plain"


def test_faq_items():
    content = PageContent(
        faq=(
            FaqItem(q_it="Uno?", q_en="One?", a_it="<p>[shop_name]</p>"),
            FaqItem(a_it="<p>senza domanda</p>"),
        )
    )
    (item,) = _view(content, "en", key="faq").faq
    assert (item.question, item.question_lang, item.answer_lang) == ("One?", "", "it")
    assert item.answer.strip() == "<p>Negozio</p>"


@pytest.mark.django_db
def test_content_of_page_and_version_carry_the_lead_image():
    image = image_row()
    about = system_page("about")
    about.lead_image, about.title_it = image, "Chi siamo"
    about.save()
    content = presenter.content_of_page(about)
    assert content.lead_image == presenter.LeadImage(image.file.url, 800, 600)
    version_row(about, 1, faq=[], lead_image=image)
    version = get_version(about.pk, 1)
    meta = presenter.meta_of(version)
    view = _view(presenter.content_of_version(version), key="about", version=meta)
    assert (view.version.number, view.version.code) == (1, "about-v1")
    assert view.lead_image.url == image.file.url
    assert view.body.strip() == "<p>Testo italiano</p>"


def _row(page_id, key="", slug="", in_footer=False, title_it="T", title_en=""):
    kind = "system" if key else "custom"
    return LinkRow(page_id, kind, key, slug, in_footer, title_it, title_en)


CODES = LegalCodes("terms-v1", "privacy-v1")


def test_links_for_orders_the_column_and_falls_back(fake_urls):
    rows = (
        _row(9, slug="zeta", in_footer=True, title_en="Zed"),
        _row(4, key="returns", title_it="Resi"),
        _row(3, key="faq", title_it="Domande", title_en="Questions"),
        _row(2, key="cookie"),
        _row(8, key="corporate"),
        _row(5, key="terms"),
    )
    links = presenter.links_for(LiveLinks(rows, CODES), "en")
    assert links.codes == CODES
    assert [(f.key, f.title, f.lang) for f in links.info] == [
        ("faq", "Questions", ""),
        ("returns", "Resi", "it"),
        ("custom", "Zed", ""),
    ]
    assert links.info[2].href == "/en/pages/zeta/"
    assert links.cookie == "/en/cookie-policy/"
    assert links.faq == "/en/faq/"
    assert links.corporate == "/en/corporate-gifts/"


def test_links_for_with_nothing_live(fake_urls):
    links = presenter.links_for(LiveLinks((), CODES), "it")
    assert (links.info, links.cookie, links.faq) == ((), "", "")
    assert links.corporate == "/it/contact/"


def test_corporate_points_to_the_real_contact_page_until_live():
    assert presenter.links_for(LiveLinks((), CODES), "it").corporate == "/it/contatti/"


@pytest.mark.parametrize(
    "key,it,en",
    [
        ("privacy", "/it/privacy/", "/en/privacy/"),
        ("cookie", "/it/cookie/", "/en/cookie-policy/"),
        ("terms", "/it/condizioni-di-vendita/", "/en/terms-of-sale/"),
        ("returns", "/it/resi/", "/en/returns/"),
        ("shipping", "/it/spedizioni/", "/en/shipping/"),
        ("faq", "/it/faq/", "/en/faq/"),
        ("about", "/it/chi-siamo/", "/en/about/"),
        ("corporate", "/it/regali-aziendali/", "/en/corporate-gifts/"),
    ],
)
def test_page_url_of_the_real_routes(key, it, en):
    try:
        found = presenter.page_url("system", key, "it"), presenter.page_url("system", key, "en")
    except NoReverseMatch:
        pytest.skip("the storefront route is not added yet")
    assert found == (it, en)


@pytest.mark.django_db
def test_a_version_is_sanitised_once_and_a_draft_every_time(monkeypatch):
    page = system_page("faq")
    faq = [{"q_it": f"D{i}", "a_it": f"<p>R{i}</p>"} for i in range(60)]
    version_row(page, 1, faq=faq, digest="cache-test")
    version = get_version(page.pk, 1)
    content, meta = presenter.content_of_version(version), presenter.meta_of(version)
    calls: list[str] = []
    real = presenter._clean
    monkeypatch.setattr(presenter, "_clean", lambda h, p: calls.append(h) or real(h, p))
    first = _view(content, key="faq", version=meta)
    assert len(calls) == 61 and isinstance(first.faq, tuple)
    assert _view(content, key="faq", version=meta) == first
    assert len(calls) == 61
    _view(content, "en", key="faq", version=meta)
    assert len(calls) == 122
    _view(content, key="faq")
    _view(content, key="faq")
    assert len(calls) == 244


def test_the_footer_shows_at_most_five_links(fake_urls):
    rows = tuple(_row(i, slug=f"p{i}", in_footer=True) for i in range(7))
    links = presenter.links_for(LiveLinks(rows, CODES), "it")
    assert len(links.info) == 7
    assert links.info_shown == links.info[: presenter.FOOTER_MAX]
    assert len(links.info_shown) == 5
