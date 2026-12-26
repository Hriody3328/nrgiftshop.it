"""The banner editor's live preview (plan-009 AC3, AC4): writes nothing, escapes, IT / EN, image
warnings, never a 500."""

# ruff: noqa: F403

import html as htmllib
import io
import re

import pytest
from django.urls import reverse
from PIL import Image

from apps.audit.models import ActivityLog
from apps.content import banner_rules
from apps.content.banner_models import Banner
from apps.content.tests.banner_helpers import image_file, make_banner, make_live, row
from apps.marketing import offer_selectors

from .stock_fixtures import *

pytestmark = pytest.mark.django_db
HARD = "Text may be hard to read"


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path), "base_url": "/media/"},
        },
    }
    return tmp_path


def preview(client, **data) -> str:
    response = client.post(reverse("portal:banner_preview"), data)
    assert response.status_code == 200
    return response.content.decode()


def frame(html: str) -> str:
    """The iframe document, as the browser reads it from `srcdoc`."""
    return htmllib.unescape(re.search(r'srcdoc="([^"]*)"', html)[1])


def test_post_only(owner_client):
    assert owner_client.get(reverse("portal:banner_preview")).status_code == 405


def test_writes_nothing_and_escapes(owner_client, media):
    html = preview(
        owner_client, slot="hero", headline_it='<script>x()</script> "a"', cta_text_it="Vai",
        cta_kind="shop", pending_image="1", pending_image_size="1920x800",
    )  # fmt: skip
    assert not Banner.objects.exists()
    assert not ActivityLog.objects.filter(action__startswith="content.").exists()
    assert list(media.rglob("*")) == []
    assert "<script>x()" not in html and "&amp;lt;script&amp;gt;x()" in html
    attribute = re.search(r'srcdoc="([^"]*)"', html)[1]
    assert "<" not in attribute
    doc = frame(html)
    assert "&lt;script&gt;x()&lt;/script&gt;" in doc and "<body" in doc and "inert" in doc
    assert "storefront/css/banners.css" in doc and 'data-bn-src="main"' in doc
    assert 'sandbox="allow-same-origin"' in html


def test_italian_and_english(owner_client):
    data = {"slot": "hero", "headline_it": "Buon Natale", "headline_en": "Merry Christmas",
            "cta_text_it": "Vai", "cta_kind": "shop"}  # fmt: skip
    italian = frame(preview(owner_client, **data, pv_lang="it"))
    assert "Buon Natale" in italian and "/it/" in italian and "Merry" not in italian
    english = frame(preview(owner_client, **data, pv_lang="en"))
    assert "Merry Christmas" in english and "/en/" in english and '<html lang="en">' in english


@pytest.mark.parametrize("slot", ["promo_a", "promo_b"])
def test_promo_shows_the_other_slot_beside_it(owner_client, owner, slot):
    other = "promo_b" if slot == "promo_a" else "promo_a"
    make_live(owner, other, headline_it="Vicino di casa")
    doc = frame(preview(owner_client, slot=slot, headline_it="Sto scrivendo"))
    assert "Vicino di casa" in doc and "Sto scrivendo" in doc
    assert (doc.index("Sto scrivendo") < doc.index("Vicino di casa")) == (slot == "promo_a")


@pytest.fixture
def thin_veil(monkeypatch):
    """Judge the bare photo: today's veils keep every photo readable (banner_rules.VEILS), and
    these tests check that a warning reaches the editor, the preview and the publish page."""
    veils = {key: (0.0, luma) for key, (_a, luma) in banner_rules.VEILS.items()}
    monkeypatch.setattr(banner_rules, "VEILS", veils)


@pytest.mark.usefixtures("thin_veil")
def test_readability_of_a_saved_bright_image(owner_client, owner):
    banner = make_banner(owner, image=image_file((1920, 800), (250, 250, 250)))
    data = {"banner": banner.pk, "slot": "hero", "tone": "light"}
    assert HARD in preview(owner_client, **data)
    assert HARD not in preview(owner_client, **{**data, "tone": "dark"})
    unsaved = preview(owner_client, **data, pending_image="1", pending_image_size="1920x800")
    assert HARD not in unsaved and "checked when you save" in unsaved
    page = owner_client.get(reverse("portal:banner_edit", kwargs={"banner_id": banner.pk}))
    assert HARD in page.content.decode()
    publish = owner_client.get(reverse("portal:banner_publish", kwargs={"banner_id": banner.pk}))
    assert HARD in publish.content.decode()
    banner.refresh_from_db()
    assert banner.tone == "light"


def test_size_hints_of_chosen_files(owner_client):
    html = preview(owner_client, slot="hero", pending_image="1", pending_image_size="600x200")
    assert "The image is too small: 600x200" in html
    html = preview(owner_client, slot="promo_a", pending_mobile="1", pending_mobile_size="700x500")
    assert "Phone image: The image may look soft: 700x500" in html


def test_saved_images_are_used_and_phone_removal_is_honoured(owner_client, owner):
    banner = make_banner(owner, image_mobile=image_file((1080, 1350)))
    kept = preview(owner_client, banner=banner.pk)
    assert banner.image_mobile.url in frame(kept) and "data-own-phone" in kept
    removed = preview(owner_client, banner=banner.pk, remove_image_mobile="on")
    assert banner.image_mobile.url not in frame(removed) and "data-own-phone" not in removed


def test_ended_banner_shows_what_is_stored(owner_client):
    banner = row(starts=-9, ends=-8)
    assert "Titolo" in frame(preview(owner_client, banner=banner.pk, pv_lang="en"))


@pytest.mark.parametrize(
    "junk",
    [
        {},
        {"slot": "nope", "tone": "x", "position": "x", "focus": "x", "cta_kind": "x"},
        {"banner": "999999999"},
        {"banner": "²"},
        {"banner": "9" * 40, "pv_lang": "zz"},
        {"headline_it": "a\x00b" * 500, "cta_kind": "path", "cta_path": "javascript:alert(1)",
         "cta_text_it": "x"},
        {"cta_kind": "category", "cta_category": "\x00<>", "cta_text_it": "x"},
        {"pending_image": "1", "pending_image_size": "0x0", "pending_mobile": "1",
         "pending_mobile_size": "1e9x-3"},
        {"pending_image": "1", "pending_image_size": "9999999999999x1"},
    ],
)  # fmt: skip
def test_junk_never_500(owner_client, junk):
    html = preview(owner_client, **junk)
    assert "javascript:alert" not in frame(html)
    assert not Banner.objects.exists()


def test_warnings_live_in_one_region_outside_the_swapped_preview(owner_client):
    page = owner_client.get(reverse("portal:banner_new"), {"slot": "hero"}).content.decode()
    assert page.count('id="bn-warns"') == 1 and "hx-swap-oob" not in page
    box = re.search(r'<div id="bn-preview"[^>]*>', page)[0]
    assert "aria-live" not in box and 'hx-disinherit="*"' in box
    swapped = preview(owner_client, slot="hero", pending_image="1", pending_image_size="600x200")
    region = swapped[swapped.index('<div id="bn-warns" hx-swap-oob="innerHTML">') :]
    assert "The image is too small: 600x200" in region and 'role="status"' not in swapped


@pytest.mark.usefixtures("thin_veil")
def test_an_offer_card_moves_the_judged_text_to_the_left(owner_client, owner, monkeypatch):
    picture = Image.new("RGB", (1920, 800), (20, 20, 20))
    picture.paste((255, 255, 255), (0, 0, 640, 800))  # only the left column is bright
    buf = io.BytesIO()
    picture.save(buf, format="PNG")
    buf.seek(0)
    banner = make_banner(owner, image=buf, position="right")
    data = {"banner": banner.pk, "slot": "hero", "tone": "light", "position": "right"}
    desktop = f"{HARD} on desktop"
    assert desktop not in preview(owner_client, **data)
    monkeypatch.setattr(offer_selectors, "active_offers", lambda now=None: (object(),))
    assert desktop in preview(owner_client, **data)
