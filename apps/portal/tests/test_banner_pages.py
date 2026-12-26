"""Home & banners portal (plan-009 slice A): access, list, New / Edit, publish and the other
actions (AC1, AC2, AC4, AC5, AC9, AC10)."""

# ruff: noqa: F403

import html as htmllib
import re
from datetime import timedelta

import pytest
from django.urls import resolve, reverse
from django.utils import timezone

from apps.content.banner_models import Banner
from apps.content.tests.banner_helpers import image_file, make_banner, make_live, row
from apps.portal import menu

from .stock_fixtures import *

pytestmark = pytest.mark.django_db
FMT = "%Y-%m-%dT%H:%M"
LIST = "/portal/banners/"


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


def url(name: str, **kw) -> str:
    return reverse(f"portal:{name}", kwargs=kw)


def local(delta: timedelta) -> str:
    return timezone.localtime(timezone.now() + delta).strftime(FMT)


def post_data(**over) -> dict:
    data = {
        "slot": "hero",
        "name": "Christmas",
        "headline_it": "Buon Natale",
        "cta_text_it": "Scopri",
        "cta_kind": "shop",
        "position": "left",
        "tone": "light",
        "focus": "mc",
        "starts_at": "",
        "ends_at": "",
        "intent": "save",
    }
    data.update(over)
    return data


def upload(size=(1920, 800)):
    file = image_file(size)
    file.name = "photo.png"
    return file


def edit_post(client, banner, **over) -> dict:
    """What the editor posts as it opens, with `over` on top."""
    form = client.get(url("banner_edit", banner_id=banner.pk)).context["form"]
    data = post_data(slot=banner.slot, name=banner.name)
    data["loaded_at"] = form["loaded_at"].value()
    data.update(over)
    return data


ROUTES = [
    ("banners", False),
    ("banner_new", False),
    ("banner_preview", False),
    ("banner_edit", True),
    ("banner_publish", True),
    ("banner_end", True),
    ("banner_unpublish", True),
    ("banner_delete", True),
    ("banner_duplicate", True),
]


@pytest.mark.parametrize(("name", "has_id"), ROUTES)
def test_every_route_is_owner_only(client, owner, staff, customer, name, has_id):
    banner = row()
    address = url(name, **({"banner_id": banner.pk} if has_id else {}))
    for method in (client.get, client.post):
        response = method(address)
        assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    for user in (staff, customer):
        client.force_login(user)
        assert client.get(address).status_code == 403
        assert client.post(address).status_code == 403
    assert Banner.objects.count() == 1


def test_menu_points_at_the_real_page(owner_client):
    item = next(i for i in menu.all_items() if i.key == "banners")
    assert item.path == LIST == url("banners")
    assert resolve(LIST).view_name == "portal:banners"
    assert menu.find_item("banners") is None  # not the "coming soon" page
    assert f'href="{LIST}"' in owner_client.get("/portal/").content.decode()


def test_empty_list_shows_the_built_in_slots(owner_client):
    response = owner_client.get(LIST)
    html = response.content.decode()
    assert response.status_code == 200
    assert "No banners yet" in html
    assert html.count("Built-in default") == 3
    assert f"{url('banner_new')}?slot=promo_b" in html


def test_list_counts_filters_and_waiting_hint(owner_client):
    live = row(name="Winner", starts=-1)
    row(name="Older", starts=-5)
    row(name="Later", starts=5)
    row(name="Idea", status="draft", starts=None)
    row(name="Old", starts=-9, ends=-8)
    response = owner_client.get(LIST)
    counts = {c["key"]: c["count"] for c in response.context["chips"]}
    assert counts == {"all": 5, "live": 1, "scheduled": 1, "draft": 1, "ended": 1}
    assert "a newer banner is shown" in response.content.decode()
    assert response.context["now_cards"][0]["banner"].pk == live.pk
    only = owner_client.get(LIST, {"status": "draft"})
    assert [r["b"].name for r in only.context["rows"]] == ["Idea"]
    none = owner_client.get(LIST, {"q": "zzz", "slot": "nope", "status": "bad"})
    assert "Nothing matches" in none.content.decode()


def test_list_query_count_does_not_grow(owner_client, django_assert_num_queries):
    row(name="One")
    with django_assert_num_queries(9) as captured:
        owner_client.get(LIST)
    for n in range(5):
        row(name=f"More {n}", slot="promo_a")
    with django_assert_num_queries(len(captured)):
        owner_client.get(LIST)


def test_new_shows_the_picker_without_a_valid_slot(owner_client):
    for query in ({}, {"slot": "footer"}):
        response = owner_client.get(url("banner_new"), query)
        assert response.status_code == 200
        assert "Where on the home page?" in response.content.decode()


def test_new_form_per_slot(owner_client):
    hero = owner_client.get(url("banner_new"), {"slot": "hero"}).content.decode()
    assert 'name="eyebrow_it"' in hero and 'name="cta2_kind"' in hero
    assert 'value="Hero ' in hero and "data-bn-editor" in hero and "<iframe" in hero
    promo = owner_client.get(url("banner_new"), {"slot": "promo_a"}).content.decode()
    assert 'name="eyebrow_it"' not in promo and 'name="cta2_kind"' not in promo


def test_create_draft_answers_303(owner_client):
    response = owner_client.post(url("banner_new"), post_data(image=upload()))
    banner = Banner.objects.get()
    assert response.status_code == 303
    assert response["Location"] == url("banner_edit", banner_id=banner.pk)
    assert banner.status == "draft" and banner.image


def test_a_lenient_draft_with_only_a_name(owner_client):
    data = {"slot": "promo_b", "name": "Later"}
    assert owner_client.post(url("banner_new"), data).status_code == 303
    assert Banner.objects.get().slot == "promo_b"


def test_create_and_publish_goes_to_the_confirm_page(owner_client):
    response = owner_client.post(url("banner_new"), post_data(intent="publish", image=upload()))
    banner = Banner.objects.get()
    assert response["Location"] == url("banner_publish", banner_id=banner.pk)
    assert banner.status == "draft"


def test_create_422_keeps_values_and_asks_for_the_image_again(owner_client):
    response = owner_client.post(
        url("banner_new"),
        post_data(name="", headline_it="Ciao", cta_kind="path", cta_path="//evil.com",
                  image=upload((100, 100))),
    )  # fmt: skip
    html = response.content.decode()
    form = response.context["form"]
    assert response.status_code == 422 and not Banner.objects.exists()
    assert {"name", "cta_path", "image"} <= set(form.errors)
    assert 'value="Ciao"' in html and "Choose the image again" in html


def test_links_use_only_the_control_of_the_kind(owner_client, category):
    data = post_data(cta_kind="category", cta_category=category.slug, cta_path="//evil.com")
    assert owner_client.post(url("banner_new"), data).status_code == 303
    assert Banner.objects.get().cta_ref == category.slug
    bad = owner_client.post(url("banner_new"), post_data(cta_kind="category", cta_category="nope"))
    assert bad.status_code == 422 and "cta_category" in bad.context["form"].errors
    missing = owner_client.post(url("banner_new"), post_data(ends_at="soon"))
    assert missing.status_code == 422 and "ends_at" in missing.context["form"].errors


def test_edit_get_and_save(owner_client, owner):
    banner = make_banner(owner)
    assert owner_client.get(url("banner_edit", banner_id=banner.pk)).status_code == 200
    data = edit_post(owner_client, banner, headline_it="Nuovo titolo")
    response = owner_client.post(url("banner_edit", banner_id=banner.pk), data)
    assert response.status_code == 303
    banner.refresh_from_db()
    assert banner.headline_it == "Nuovo titolo"
    assert owner_client.get(url("banner_edit", banner_id=999999)).status_code == 404


def test_edit_422_and_stale_409(owner_client, owner):
    banner = make_live(owner)
    address = url("banner_edit", banner_id=banner.pk)
    broken = owner_client.post(address, edit_post(owner_client, banner, headline_it=""))
    assert broken.status_code == 422 and "headline_it" in broken.context["form"].errors
    old = edit_post(owner_client, banner, headline_it="Uno")
    assert owner_client.post(address, old).status_code == 303
    stale = owner_client.post(address, {**old, "headline_it": "Due"})
    html = stale.content.decode()
    assert stale.status_code == 409
    assert "changed since you opened it" in html and "Reload the latest version" in html
    assert 'value="Due"' in html
    junk = owner_client.post(address, {**old, "loaded_at": "junk"})
    assert junk.status_code == 409
    banner.refresh_from_db()
    assert banner.headline_it == "Uno"


def test_a_started_start_is_locked_and_kept(owner_client, owner):
    banner = make_live(owner)
    started = banner.starts_at
    page = owner_client.get(url("banner_edit", banner_id=banner.pk))
    assert page.context["form"].fields["starts_at"].disabled
    assert "Live: changes show on the home page when you save." in page.content.decode()
    data = edit_post(owner_client, banner)
    del data["starts_at"]  # a disabled input is not posted
    assert owner_client.post(url("banner_edit", banner_id=banner.pk), data).status_code == 303
    banner.refresh_from_db()
    assert banner.starts_at == started


def start_field(response) -> str:
    """The value of the rendered (disabled) Start input."""
    tag = re.search(r'<input[^>]*name="starts_at"[^>]*>', response.content.decode())
    assert tag and "disabled" in tag[0]
    value = re.search(r'value="([^"]*)"', tag[0])
    return value[1] if value else ""


def test_a_locked_start_stays_shown_after_a_refused_save(owner_client, owner):
    banner = make_live(owner)
    stored = timezone.localtime(banner.starts_at).strftime("%Y-%m-%dT%H:%M")
    address = url("banner_edit", banner_id=banner.pk)
    data = edit_post(owner_client, banner, headline_it="")
    del data["starts_at"]  # a disabled input is not posted
    broken = owner_client.post(address, data)
    assert broken.status_code == 422 and start_field(broken).startswith(stored)
    stale = owner_client.post(address, {**data, "headline_it": "Due", "loaded_at": "junk"})
    assert stale.status_code == 409 and start_field(stale).startswith(stored)


def frame_of(response) -> str:
    """The first preview of the page, as the browser reads it from `srcdoc`."""
    return htmllib.unescape(re.search(r'srcdoc="([^"]*)"', response.content.decode())[1])


def test_a_refused_save_previews_the_posted_values(owner_client, owner):
    new = owner_client.post(url("banner_new"), post_data(name="", headline_it="Ciao <b>"))
    assert new.status_code == 422 and "Ciao &lt;b&gt;" in frame_of(new)
    banner = make_live(owner)
    address = url("banner_edit", banner_id=banner.pk)
    data = edit_post(owner_client, banner, headline_it="Titolo scritto", cta_text_it="")
    data.update(pv_lang="it", pending_image="1", pending_image_size="1920x800")
    broken = owner_client.post(address, data)
    assert broken.status_code == 422 and "Titolo scritto" in frame_of(broken)
    # the chosen file is gone after a refused save: no "unsaved image" note
    assert "checked when you save" not in broken.content.decode()


def test_ended_is_read_only(owner_client):
    banner = row(starts=-9, ends=-8)
    address = url("banner_edit", banner_id=banner.pk)
    html = owner_client.get(address).content.decode()
    assert "This banner has ended" in html and '<fieldset class="bn-fields" disabled>' in html
    assert 'name="intent"' not in html
    assert url("banner_delete", banner_id=banner.pk) in html
    assert url("banner_end", banner_id=banner.pk) not in html
    response = owner_client.post(address, post_data(headline_it="x"), follow=True)
    assert response.redirect_chain == [(address, 303)]
    assert "cannot be edited" in response.content.decode()
    banner.refresh_from_db()
    assert banner.headline_it == "Titolo"


@pytest.mark.parametrize(
    ("values", "allowed"),
    [
        ({"status": "draft", "starts": None}, {"publish", "delete"}),
        ({"starts": 5}, {"unpublish"}),
        ({"starts": -1}, {"end"}),
        ({"starts": -9, "ends": -8}, {"delete"}),
    ],
)
def test_actions_per_status(owner_client, values, allowed):
    banner = row(**values)
    edit = url("banner_edit", banner_id=banner.pk)
    for kind in ("publish", "end", "unpublish", "delete"):
        response = owner_client.get(url(f"banner_{kind}", banner_id=banner.pk))
        if kind in allowed:
            assert response.status_code == 200, kind
        else:
            assert response.status_code == 303 and response["Location"] == edit, kind


def test_publish_confirm_and_post(owner_client, owner):
    other = make_live(owner, name="Summer")
    banner = make_banner(owner, name="Winter")
    address = url("banner_publish", banner_id=banner.pk)
    page = owner_client.get(address)
    html = page.content.decode()
    assert page.status_code == 200 and "Replaces now" in html and "Summer" in html
    assert "<iframe" in html and other.pk != banner.pk
    response = owner_client.post(address, {"loaded_at": page.context["loaded_at"]})
    assert response.status_code == 303
    banner.refresh_from_db()
    assert banner.status == "published" and banner.starts_at <= timezone.now()


def test_publish_errors(owner_client, owner):
    draft = make_banner(owner, image=None, headline_it="")
    address = url("banner_publish", banner_id=draft.pk)
    loaded = draft.updated_at.isoformat()
    missing = owner_client.post(address, {"loaded_at": loaded})
    html = missing.content.decode()
    assert missing.status_code == 422
    assert "Choose an image." in html and "Write the Italian headline." in html
    assert url("banner_edit", banner_id=draft.pk) in html
    old = (draft.updated_at - timedelta(seconds=1)).isoformat()
    assert owner_client.post(address, {"loaded_at": old}).status_code == 409
    assert owner_client.post(address).status_code == 409
    live = make_live(owner)
    again = owner_client.post(
        url("banner_publish", banner_id=live.pk), {"loaded_at": live.updated_at.isoformat()}
    )
    assert again.status_code == 409


def test_schedule_then_unpublish(owner_client, owner):
    banner = make_banner(owner)
    data = edit_post(owner_client, banner, starts_at=local(timedelta(days=2)), intent="publish")
    response = owner_client.post(url("banner_edit", banner_id=banner.pk), data)
    assert response["Location"] == url("banner_publish", banner_id=banner.pk)
    page = owner_client.get(response["Location"])
    assert "From that time" in page.content.decode()
    owner_client.post(response["Location"], {"loaded_at": page.context["loaded_at"]})
    address = url("banner_unpublish", banner_id=banner.pk)
    assert owner_client.post(address).status_code == 303
    banner.refresh_from_db()
    assert banner.status == "draft"
    wrong = owner_client.post(address, follow=True)
    assert "Only a scheduled banner" in wrong.content.decode()


def test_end_then_delete(owner_client, owner):
    banner = make_live(owner)
    refused = owner_client.post(url("banner_delete", banner_id=banner.pk))
    assert refused.status_code == 303 and Banner.objects.count() == 1
    assert owner_client.post(url("banner_end", banner_id=banner.pk)).status_code == 303
    banner.refresh_from_db()
    assert banner.ends_at is not None and banner.ends_at <= timezone.now()
    response = owner_client.post(url("banner_delete", banner_id=banner.pk))
    assert response.status_code == 303 and response["Location"] == LIST
    assert not Banner.objects.exists()
    assert owner_client.post(url("banner_delete", banner_id=banner.pk)).status_code == 404


def test_duplicate(owner_client, owner):
    banner = make_live(owner)
    address = url("banner_duplicate", banner_id=banner.pk)
    assert owner_client.get(address).status_code == 405
    response = owner_client.post(address)
    copy = Banner.objects.exclude(pk=banner.pk).get()
    assert response.status_code == 303
    assert response["Location"] == url("banner_edit", banner_id=copy.pk)
    assert copy.status == "draft" and copy.image.name != banner.image.name


def test_thumbs_are_small_and_lazy(owner_client):
    html = owner_client.get(LIST).content.decode()
    assert "hero-sm.webp" in html and "img/hero.webp" not in html
    assert 'loading="lazy" decoding="async"' in html


@pytest.mark.parametrize(("newer", "text"), [(False, "leaves the home page"),
                                             (True, "not on the home page now")])  # fmt: skip
def test_end_confirm_is_worded_by_status(owner_client, newer, text):
    banner = row(starts=-5)
    if newer:
        row(name="Newer", starts=-1)
    html = owner_client.get(url("banner_end", banner_id=banner.pk)).content.decode()
    assert text in html
