"""Pages portal (plan-009 slice B): access, list, New / Edit and the suggested text (AC1, AC3,
AC16)."""

# ruff: noqa: F403

import html as htmllib
import re

import pytest
from django.http import QueryDict
from django.urls import resolve, reverse

from apps.content import page_selectors
from apps.content.page_models import Page, PageKind, SystemKey
from apps.content.services.pages import RAW_MAX
from apps.content.tests.page_helpers import (
    draft,
    ensure_system_pages,
    make_custom,
    publish,
    system_page,
)
from apps.portal import menu
from apps.portal.content.forms_pages import LEAD_GONE, TOO_LONG, PageForm

from .stock_fixtures import *

pytestmark = pytest.mark.django_db
LIST = "/portal/pages/"


@pytest.fixture(autouse=True)
def pages_seeded(db):
    ensure_system_pages()


def url(name: str, **kw) -> str:
    return reverse(f"portal:{name}", kwargs=kw)


def edit_post(client, page, **over) -> dict:
    """What the editor posts as it opens, with `over` on top."""
    form = client.get(url("page_edit", page_id=page.pk)).context["form"]
    data = {name: form[name].value() or "" for name in ("title_it", "title_en", "meta_it")}
    data.update(
        body_it=form["body_it"].value() or "",
        loaded_at=form["loaded_at"].value(),
        slug=page.slug,
        intent="save",
    )
    data.update(over)
    return data


def no_inline_code(markup: str) -> None:
    """The portal page itself (the preview's srcdoc is escaped text) has no style or script."""
    main = markup.split("<main", 1)[1].split("</main>", 1)[0]
    assert " style=" not in main and "<script" not in main


ROUTES = [
    ("pages", {}),
    ("page_new", {}),
    ("page_preview", {}),
    ("page_edit", {"page_id": True}),
    ("page_starter", {"page_id": True}),
    ("page_publish", {"page_id": True}),
    ("page_history", {"page_id": True}),
    ("page_delete", {"page_id": True}),
    ("page_version", {"page_id": True, "number": 1}),
    ("page_version_restore", {"page_id": True, "number": 1}),
    ("page_version_withdraw", {"page_id": True, "number": 1}),
]


@pytest.mark.parametrize(("name", "kwargs"), ROUTES)
def test_every_route_is_owner_only(client, owner, staff, customer, name, kwargs):
    page = make_custom(owner)
    kwargs = {k: page.pk if k == "page_id" else v for k, v in kwargs.items()}
    address = url(name, **kwargs)
    for method in (client.get, client.post):
        response = method(address)
        assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    for user in (staff, customer):
        client.force_login(user)
        assert client.get(address).status_code == 403
        assert client.post(address).status_code == 403
    assert Page.objects.filter(kind=PageKind.CUSTOM).count() == 1


def test_menu_points_at_the_real_page(owner_client):
    item = next(i for i in menu.all_items() if i.key == "pages")
    assert item.path == LIST == url("pages")
    assert resolve(LIST).view_name == "portal:pages"
    assert menu.find_item("pages") is None  # not the "coming soon" page
    assert f'href="{LIST}"' in owner_client.get("/portal/").content.decode()


def test_list_shows_the_shop_pages_in_order(owner_client):
    response = owner_client.get(LIST)
    markup = response.content.decode()
    rows = response.context["system_rows"]
    assert [r["label"] for r in rows] == [str(SystemKey(k).label) for k in SystemKey.values]
    assert [r["status"].pill for r in rows] == [
        "builtin", "empty", "builtin", "empty", "empty", "empty", "builtin", "empty",
    ]  # fmt: skip
    assert response.context["total"] == 8
    assert "No pages of your own yet." in markup and "Legal" in markup
    no_inline_code(markup)


def test_a_missing_shop_row_shows_as_empty(owner_client, monkeypatch):
    """A row lost by a TRUNCATE: the system pages cannot be deleted, so the read is faked."""
    rows = [p for p in page_selectors.system_pages() if p.key != SystemKey.SHIPPING]
    monkeypatch.setattr(page_selectors, "system_pages", lambda: rows)
    found = owner_client.get(LIST).context["system_rows"]
    assert len(found) == 8
    assert (found[4]["status"].label, found[4]["url"]) == ("Empty", "")


def test_list_states_and_search(owner_client, owner):
    page = make_custom(owner, "natale", title_it="Natale", in_footer=True)
    publish(owner, page)
    draft(owner, page, title_it="Natale 2", slug="natale", in_footer=True)
    make_custom(owner, "idea", title_it="Idea")
    response = owner_client.get(LIST)
    by_label = {r["label"]: r for r in response.context["rows"]}
    live = by_label["Natale 2"]
    assert live["status"].label == "Live v1" and live["status"].draft_changes
    assert live["address"] == "/it/pagine/natale/"
    assert by_label["Idea"]["status"].label == "Draft"
    assert not by_label["Idea"]["status"].draft_changes
    assert response.content.decode().count("Draft changes") == 1
    assert "In footer" in response.content.decode()
    found = owner_client.get(LIST, {"q": "nat"})
    assert [r["label"] for r in found.context["rows"]] == ["Natale 2"]
    assert found.context["total"] == 10
    assert "Nothing matches" in owner_client.get(LIST, {"q": "zzz\x00"}).content.decode()


def test_list_footer_note(owner_client, owner):
    for n in range(5):
        publish(owner, make_custom(owner, f"p{n}", in_footer=True))
    assert not owner_client.get(LIST).context["footer_full"]
    publish(owner, make_custom(owner, "p9", in_footer=True))
    assert "The footer shows the first 5 links." in owner_client.get(LIST).content.decode()


def test_list_query_count_does_not_grow(owner_client, owner, django_assert_max_num_queries):
    publish(owner, make_custom(owner, "one"))
    with django_assert_max_num_queries(20) as captured:
        owner_client.get(LIST)
    before = len(captured)
    for n in range(5):
        publish(owner, make_custom(owner, f"more-{n}"))
    with django_assert_max_num_queries(before):
        owner_client.get(LIST)


def test_new_page_form(owner_client):
    markup = owner_client.get(url("page_new")).content.decode()
    assert 'name="slug"' in markup and 'name="body_en"' in markup
    assert 'name="faq_q_it"' not in markup and "<iframe" in markup
    assert "[pay_later_limit]" in markup and "data-pg-editor" in markup
    no_inline_code(markup)


def test_create_sanitises_and_answers_303(owner_client):
    response = owner_client.post(
        url("page_new"),
        {
            "slug": "News",
            "title_it": "Notizie",
            "body_it": '<p onclick="x()">Ciao [nope]</p>\r\n<script>alert(1)</script>',
            "intent": "save",
        },
    )
    page = Page.objects.get(kind=PageKind.CUSTOM)
    assert response.status_code == 303
    assert response["Location"] == url("page_edit", page_id=page.pk)
    assert page.slug == "news" and "onclick" not in page.body_it and "alert" not in page.body_it
    after = owner_client.get(response["Location"]).content.decode()
    assert "Unknown live field: [nope]" in after and "Draft saved." in after


def test_create_and_publish_goes_to_the_confirm_page(owner_client):
    data = {"slug": "a", "title_it": "A", "body_it": "<p>a</p>", "intent": "publish"}
    response = owner_client.post(url("page_new"), data)
    page = Page.objects.get(kind=PageKind.CUSTOM)
    assert response["Location"] == url("page_publish", page_id=page.pk)


def test_422_shows_the_sanitised_text_only(owner_client):
    response = owner_client.post(
        url("page_new"),
        {
            "slug": "not a slug",
            "title_en": "T",
            "body_it": '<p>Keep</p><img src=x onerror="bad()"><script>evil()</script>',
        },
    )
    markup = response.content.decode()
    assert response.status_code == 422 and not Page.objects.filter(kind=PageKind.CUSTOM).exists()
    assert "slug" in response.context["form"].errors
    assert "Keep" in markup and "onerror" not in markup and "evil()" not in markup


def test_stale_save_is_409(owner_client, owner):
    page = make_custom(owner)
    data = edit_post(owner_client, page, title_it="Mine")
    draft(owner, page, title_it="Other", slug=page.slug)
    response = owner_client.post(url("page_edit", page_id=page.pk), data)
    markup = response.content.decode()
    assert response.status_code == 409 and "Reload the latest version" in markup
    assert 'value="Mine"' in markup
    page.refresh_from_db()
    assert page.title_it == "Other"
    missing = owner_client.post(url("page_edit", page_id=page.pk), {**data, "loaded_at": "x"})
    assert missing.status_code == 409


def test_saving_the_same_text_changes_nothing(owner_client, owner):
    page = make_custom(owner, body_it="<p>Uno</p>\n<p>Due</p>")
    publish(owner, page)
    data = edit_post(owner_client, page)
    data["body_it"] = data["body_it"].replace("\n", "\r\n")
    assert owner_client.post(url("page_edit", page_id=page.pk), data).status_code == 303
    page.refresh_from_db()
    assert page.draft_digest == page.published_digest


def test_address_is_locked_after_publish(owner_client, owner):
    page = make_custom(owner)
    publish(owner, page)
    markup = owner_client.get(url("page_edit", page_id=page.pk)).content.decode()
    assert "readonly" in markup and 'href="/it/pagine/news/" hx-boost="false"' in markup
    data = edit_post(owner_client, page, slug="other")
    response = owner_client.post(url("page_edit", page_id=page.pk), data)
    assert response.status_code == 422 and "cannot change" in response.content.decode()


def test_faq_rows_order_and_blanks(owner_client):
    page = system_page("faq")
    markup = owner_client.get(url("page_edit", page_id=page.pk)).content.decode()
    assert markup.count('name="faq_q_it"') == 2
    data = {
        "title_it": "FAQ",
        "loaded_at": page.updated_at.isoformat(),
        "faq_pos": ["2", "1", "3"],
        "faq_q_it": ["Seconda?", "Prima?", ""],
        "faq_q_en": ["", "First?", ""],
        "faq_a_it": ["<p>b</p>", "<p>a</p><script>x</script>", "   "],
        "faq_a_en": ["", "", ""],
    }
    assert owner_client.post(url("page_edit", page_id=page.pk), data).status_code == 303
    page.refresh_from_db()
    assert [i["q_it"] for i in page.faq] == ["Prima?", "Seconda?"]
    assert "script" not in page.faq[0]["a_it"]
    again = owner_client.get(url("page_edit", page_id=page.pk)).content.decode()
    assert again.count('name="faq_q_it"') == 4
    broken = {**data, "faq_pos": ["1"]}
    assert owner_client.post(url("page_edit", page_id=page.pk), broken).status_code == 422


def test_about_keeps_its_lead_image_field(owner_client):
    page = system_page("about")
    markup = owner_client.get(url("page_edit", page_id=page.pk)).content.decode()
    assert 'name="lead_image"' in markup


def test_a_purged_lead_image_is_cleared_from_the_refused_form(owner_client):
    page = system_page("about")
    data = edit_post(owner_client, page, title_it="Chi", body_it="<p>Noi</p>", lead_image="999999")
    response = owner_client.post(url("page_edit", page_id=page.pk), data)
    markup = response.content.decode()

    assert response.status_code == 422 and LEAD_GONE in markup
    assert response.context["form"]["lead_image"].value() == ""
    assert "999999" not in markup.split("<main", 1)[1]
    assert re.search(r"data-pg-lead-remove>", markup)  # not hidden
    again = owner_client.post(url("page_edit", page_id=page.pk), {**data, "lead_image": ""})
    assert again.status_code == 303


def test_starter_fills_an_empty_draft(owner_client):
    page = system_page("shipping")
    markup = owner_client.get(url("page_edit", page_id=page.pk)).content.decode()
    assert "Load suggested text" in markup
    loaded = re.search(r'name="loaded_at" value="([^"]+)"', markup)
    assert loaded
    data = {"loaded_at": htmllib.unescape(loaded[1])}
    response = owner_client.post(url("page_starter", page_id=page.pk), data)
    assert response.status_code == 303
    page.refresh_from_db()
    assert "[free_shipping_threshold]" in page.body_it
    again = owner_client.post(
        url("page_starter", page_id=page.pk), {"loaded_at": page.updated_at.isoformat()}
    )
    assert again.status_code == 303
    assert "not empty" in owner_client.get(again["Location"]).content.decode()
    assert "Load suggested text" not in owner_client.get(again["Location"]).content.decode()


def test_unknown_page_is_404(owner_client):
    assert owner_client.get(url("page_edit", page_id=999999)).status_code == 404


def test_a_body_over_the_limit_says_it_was_not_kept(owner_client, owner):
    page = make_custom(owner, body_it="<p>Salvato</p>")
    data = edit_post(owner_client, page, body_it="x" * (RAW_MAX + 1))
    response = owner_client.post(url("page_edit", page_id=page.pk), data)
    assert response.status_code == 422
    assert response.context["form"].errors["body_it"] == [f"This text {TOO_LONG}"]
    assert f'<p class="err">This text {TOO_LONG}</p>' in response.content.decode()
    page.refresh_from_db()
    assert "Salvato" in page.body_it


def test_line_ends_do_not_count_twice_against_the_limit(owner_client, owner):
    page = make_custom(owner)
    body = "<p>" + "a\r\n" * (RAW_MAX // 2 - 10) + "</p>"  # over the limit only with CRLF
    data = QueryDict(mutable=True)
    data.update(edit_post(owner_client, page, body_it=body))
    form = PageForm(data)
    assert len(body) > RAW_MAX and form.is_valid()


def test_a_faq_answer_over_the_limit_says_it_was_not_kept(owner_client):
    page = system_page("faq")
    data = edit_post(owner_client, page)
    data.update(
        faq_pos=["1"], faq_q_it=["Come?"], faq_q_en=[""], faq_a_it=["x" * (RAW_MAX + 1)],
        faq_a_en=[""],
    )  # fmt: skip
    response = owner_client.post(url("page_edit", page_id=page.pk), data)
    assert response.status_code == 422
    assert f"The Italian answer of question 1 {TOO_LONG}" in response.content.decode()
