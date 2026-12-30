"""Offers portal pages (plan-010 OF-D): list with status cards, New / Edit behind the password,
Duplicate, End now, Delete, the live preview, the product pickers, the products-table column and the
product-edit note, the R18 detail, owner-only access (OT14, OT15; F10, OF22-OF33, A16)."""

# ruff: noqa: F403, F405, RUF001

import json
import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.marketing import offer_selectors as osel
from apps.marketing.models import Offer, OfferLine
from apps.marketing.services import offers as svc
from apps.marketing.tests.offer_helpers import line, make_offer
from apps.orders.tests.svc import stock_up
from apps.portal import menu
from apps.portal.activity.labels import action_label

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
D = Decimal
FMT = "%Y-%m-%dT%H:%M"


def url(name: str, **kw) -> str:
    return reverse(f"portal:{name}", kwargs=kw)


def local(delta: timedelta) -> str:
    return timezone.localtime(timezone.now() + delta).strftime(FMT)


def post_data(variant, **over) -> dict:
    pid, vid = variant.product_id, variant.pk
    data = {
        "title_it": "Natale",
        "title_en": "Christmas",
        "subtitle_it": "",
        "subtitle_en": "",
        "slug": "",
        "starts_at": "",
        "ends_at": local(timedelta(days=2)),
        "priority": "0",
        "max_qty_per_order": "",
        "products": [str(pid)],
        f"p{pid}_type": "pct",
        f"p{pid}_value": "20",
        f"v{vid}_on": "on",
        f"v{vid}_qty": "5",
    }
    data.update(over)
    return data


def new_token(client) -> str:
    return client.get(url("offer_new")).context["issued"]


def edit_post(client, offer, variant, **over) -> dict:
    """What the edit form posts as it opens, with `over` on top."""
    page = client.get(url("offer_edit", offer_id=offer.pk))
    form = page.context["form"]
    data = post_data(variant)
    for name in ("title_it", "title_en", "slug", "priority", "loaded_at"):
        data[name] = form[name].value()
    data["starts_at"] = timezone.localtime(offer.starts_at).strftime(FMT)
    data["ends_at"] = timezone.localtime(offer.ends_at).strftime(FMT)
    data["issued"] = page.context["issued"]
    data.update(over)
    return data


@pytest.fixture
def stocked2(owner, variant2):
    stock_up(owner, variant2, 40)
    return variant2


def no_script_or_style(html: str) -> None:
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)
    assert not re.search(r"<[a-z][^>]*\sstyle=", html) and "hx-on" not in html


# --- access (OF28) -----------------------------------------------------------------------------
def test_every_page_is_owner_only(client, owner_client, staff_client, customer_client, stocked):
    pages = [
        ("offers", {}),
        ("offer_new", {}),
        ("offer_preview", {}),
        ("offer_products", {}),
        ("offer_product_lines", {"product_id": stocked.product_id}),
        ("offer_category_lines", {"category_id": stocked.product.category_id}),
        ("offer_category_pick", {}),
    ]
    for name, kw in pages:
        target = url(name, **kw)
        assert client.get(target).status_code == 302, name
        assert customer_client.get(target).status_code == 403, name
        assert staff_client.get(target).status_code in (403, 405), name
        assert staff_client.post(target).status_code == 403, name
    assert owner_client.get(url("offers")).status_code == 200


def test_staff_has_no_access_to_an_offers_pages(staff_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    for name in ("offer_detail", "offer_edit", "offer_end", "offer_delete"):
        target = url(name, offer_id=offer.pk)
        assert staff_client.get(target).status_code == 403, name
        assert staff_client.post(target).status_code == 403, name
    assert Offer.objects.get(pk=offer.pk).ends_at == offer.ends_at


def test_owner_gated_get_goes_to_the_password(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    stale(owner_client)
    for target in (url("offer_new"), url("offer_edit", offer_id=offer.pk)):
        response = owner_client.get(target)
        assert response.status_code == 302 and "/accounts/reauthenticate/" in response["Location"]


def test_menu_items_point_to_the_real_pages():
    items = {i.key: i for i in menu.all_items()}
    assert items["offers"].url == "/portal/offers/" and items["offers"].roles == menu.OWNER_ONLY
    assert items["new-offer"].url == "/portal/offers/new/"
    assert items["new-offer"].roles == menu.OWNER_ONLY


# --- the list ----------------------------------------------------------------------------------
def _card_count(html: str, key: str) -> int:
    hit = re.search(
        rf'class="s-stat is-{key}[^"]*"[^>]*>.*?<strong class="s-stat-n">(\d+)</strong>', html, re.S
    )
    assert hit, key
    return int(hit.group(1))


def test_list_empty_state_and_no_script(owner_client):
    html = owner_client.get(url("offers")).content.decode()
    assert "No offers yet" in html
    no_script_or_style(html)


def test_list_cards_count_what_each_filter_shows(owner_client, owner, stocked, stocked2):
    now = timezone.now()
    live = make_offer(owner, line(stocked), title_it="Natale", title_en="Christmas")
    make_offer(
        owner,
        line(stocked2),
        title_it="Pasqua",
        title_en="Easter",
        starts_at=now + timedelta(days=3),
        ends_at=now + timedelta(days=6),
    )
    gone = make_offer(owner, line(stocked2, 1), title_it="Estate", title_en="Summer")
    svc.end_now(gone.pk, actor=owner)
    counts = osel.offer_status_counts(now=timezone.now())
    assert counts == {"": 3, "active": 1, "scheduled": 1, "ended": 1}
    for status in ("active", "scheduled", "ended"):  # the cards and the filters agree
        assert counts[status] == osel.offer_list(status=status, now=timezone.now()).count()
    html = owner_client.get(url("offers")).content.decode()
    for key, n in (("all", 3), ("active", 1), ("scheduled", 1), ("ended", 1)):
        assert _card_count(html, key) == n, key
    scheduled = owner_client.get(url("offers"), {"status": "scheduled"}).content.decode()
    assert "Easter" in scheduled and "Christmas" not in scheduled
    assert re.search(r'class="s-stat is-scheduled on"[^>]*aria-current="true"', scheduled)
    ended = owner_client.get(url("offers"), {"status": "ended"}).content.decode()
    assert "Summer" in ended and "Easter" not in ended
    hit = owner_client.get(url("offers"), {"q": "christ"}).content.decode()
    assert "Christmas" in hit and "Easter" not in hit
    assert _card_count(hit, "all") == 1 and _card_count(hit, "scheduled") == 0
    assert "Nothing matches" in owner_client.get(url("offers"), {"q": "zzzz"}).content.decode()
    junk = owner_client.get(url("offers"), {"status": "bogus", "page": "-3"})
    assert junk.status_code == 200 and "Christmas" in junk.content.decode()
    assert live.slug in hit


def test_list_row_actions_follow_the_state(owner_client, owner, stocked, stocked2):
    now = timezone.now()
    running = make_offer(owner, line(stocked))
    soon = make_offer(
        owner,
        line(stocked2),
        title_it="Pasqua",
        title_en="Easter",
        starts_at=now + timedelta(days=3),
        ends_at=now + timedelta(days=6),
    )
    html = owner_client.get(url("offers")).content.decode()
    assert url("offer_end", offer_id=running.pk) in html
    assert url("offer_delete", offer_id=running.pk) not in html
    assert url("offer_delete", offer_id=soon.pk) in html
    assert url("offer_end", offer_id=soon.pk) not in html
    assert f"?from={running.pk}" in html and "confirm(" not in html
    assert '<progress class="cp-bar" value="0" max="5"></progress>' in html


def test_list_query_count_is_flat(owner_client, owner, stocked):
    make_offer(owner, line(stocked))
    owner_client.get(url("offers"))  # warm
    with CaptureQueriesContext(connection) as few:
        owner_client.get(url("offers"))
    now = timezone.now()
    for i in range(8):
        make_offer(
            owner,
            line(stocked, 1),
            title_it=f"Extra {i}",
            title_en=f"Extra {i}",
            starts_at=now + timedelta(days=10 + 3 * i),
            ends_at=now + timedelta(days=12 + 3 * i),
        )
    with CaptureQueriesContext(connection) as many:
        owner_client.get(url("offers"))
    assert len(many) == len(few) <= 12


def test_list_paging_and_rows_per_page(owner_client, owner, stocked):
    now = timezone.now()
    for i in range(22):
        make_offer(
            owner,
            line(stocked, 1),
            title_it=f"Off {i:02d}",
            title_en=f"Off {i:02d}",
            starts_at=now + timedelta(days=10 + 3 * i),
            ends_at=now + timedelta(days=12 + 3 * i),
        )
    page1 = owner_client.get(url("offers")).content.decode()
    assert 'rel="next"' in page1 and "of 22" in page1
    page2 = owner_client.get(url("offers"), {"page": 2}).content.decode()
    assert page2.count('<li class="s-row cp-row of-row ') == 2
    assert owner_client.post(url("offers_per_page_pref"), {"per_page": "50"}).status_code == 303
    assert owner_client.post(url("offers_per_page_pref"), {"per_page": "7"}).status_code == 400


# --- New (re-auth gated) -------------------------------------------------------------------
def test_new_page_has_the_form_and_no_inline_script_or_style(owner_client):
    reauth(owner_client)
    response = owner_client.get(url("offer_new"))
    html = response.content.decode()
    assert response.status_code == 200 and 'name="issued"' in html
    assert (
        'enctype="multipart/form-data"' in html
        and 'hx-params="not banner_desktop,banner_mobile"' in html
    )
    assert response["Referrer-Policy"] == "same-origin" and "no-store" in response["Cache-Control"]
    no_script_or_style(html)
    assert "Up to 100 products and about" in html and "variants per offer" in html


def test_create_end_to_end_with_audit(owner_client, owner, stocked):
    reauth(owner_client)
    response = owner_client.post(
        url("offer_new"), post_data(stocked, issued=new_token(owner_client))
    )
    offer = Offer.objects.get()
    assert response.status_code == 303
    assert response["Location"] == url("offer_detail", offer_id=offer.pk)
    assert offer.created_by_id == owner.pk and offer.slug
    ln = OfferLine.objects.get()
    assert (ln.variant_id, ln.offer_qty, ln.discount_type, ln.value) == (
        stocked.pk,
        5,
        "pct",
        D("20.00"),
    )
    log = ActivityLog.objects.get(action="marketing.offer.created")
    assert log.data["lines"] == 1
    page = owner_client.get(response["Location"])
    assert "Christmas" in " ".join(messages_of(page))


def test_create_refuses_a_form_without_or_with_a_foreign_token(owner_client, stocked):
    reauth(owner_client)
    for token in ("", "junk"):
        response = owner_client.post(url("offer_new"), post_data(stocked, issued=token))
        assert response.status_code == 422 and "too old" in response.content.decode()
        assert 'value="Natale"' in response.content.decode()  # typed values kept
    assert not Offer.objects.exists()


def test_create_422_keeps_the_typed_values_and_shows_errors_under_the_fields(owner_client, stocked):
    reauth(owner_client)
    vid = stocked.pk
    response = owner_client.post(
        url("offer_new"),
        post_data(
            stocked,
            title_it="",
            **{f"v{vid}_qty": "999", f"p{stocked.product_id}_value": "15"},
            issued=new_token(owner_client),
        ),
    )
    html = response.content.decode()
    assert response.status_code == 422 and not Offer.objects.exists()
    assert "Enter a title" in html and "only 40 in stock" in html
    assert 'value="999"' in html and 'value="15"' in html  # typed values kept
    assert f'name="v{vid}_on" value="on" checked' in html
    # a value that is not a number never reaches the service
    bad = owner_client.post(
        url("offer_new"),
        post_data(
            stocked, **{f"p{stocked.product_id}_value": "abc"}, issued=new_token(owner_client)
        ),
    )
    assert bad.status_code == 422 and "Enter a valid amount" in bad.content.decode()
    assert not Offer.objects.exists()


def test_create_refuses_a_variant_in_another_running_offer(owner_client, owner, stocked):
    make_offer(owner, line(stocked))
    reauth(owner_client)
    response = owner_client.post(
        url("offer_new"), post_data(stocked, issued=new_token(owner_client))
    )
    assert response.status_code == 422 and "is already in Christmas until" in (
        response.content.decode()
    )
    assert Offer.objects.count() == 1


def test_create_drops_a_removed_block_and_needs_a_line(owner_client, stocked):
    reauth(owner_client)
    response = owner_client.post(
        url("offer_new"),
        post_data(stocked, products=[], issued=new_token(owner_client)),
    )
    assert response.status_code == 422 and "Add at least one product" in response.content.decode()
    assert not Offer.objects.exists()


def test_create_with_a_banner_upload(owner_client, stocked):
    from io import BytesIO

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (40, 30), "red").save(buf, "PNG")
    reauth(owner_client)
    data = post_data(stocked, issued=new_token(owner_client))
    data["banner_desktop"] = SimpleUploadedFile("b.png", buf.getvalue(), content_type="image/png")
    response = owner_client.post(url("offer_new"), data)
    assert response.status_code == 303
    assert Offer.objects.get().banner_desktop


def test_duplicate_prefills_with_empty_dates_and_the_lines(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked, 7, "amount", "3"), subtitle_it="Sotto")
    reauth(owner_client)
    response = owner_client.get(url("offer_new"), {"from": offer.pk})
    form = response.context["form"]
    assert form["starts_at"].value() is None and form["ends_at"].value() is None
    assert form["title_it"].value() == "Natale" and form["subtitle_it"].value() == "Sotto"
    html = response.content.decode()
    pid = stocked.product_id
    assert f'name="products" value="{pid}"' in html and 'value="7"' in html
    assert f'name="p{pid}_type" value="amount" checked' in html
    assert owner_client.get(url("offer_new"), {"from": "junk"}).status_code == 200
    assert owner_client.get(url("offer_new"), {"from": "99999"}).status_code == 404


# --- Edit: stale, locked, ended (OF22) ----------------------------------------------------------
def test_edit_prefills_and_saves_a_running_offer(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked, 5, "pct", "20"))
    reauth(owner_client)
    page = owner_client.get(url("offer_edit", offer_id=offer.pk))
    html = page.content.decode()
    pid = stocked.product_id
    assert page.status_code == 200 and f'name="p{pid}_value" value="20"' in html
    assert f'name="v{stocked.pk}_qty" value="5"' in html
    assert 'name="slug" value="' in html and "disabled" in html  # start and slug are locked
    no_script_or_style(html)
    data = edit_post(owner_client, offer, stocked, title_en="Winter", **{f"p{pid}_value": "30"})
    response = owner_client.post(url("offer_edit", offer_id=offer.pk), data)
    assert response.status_code == 303
    offer.refresh_from_db()
    ln = OfferLine.objects.get()
    assert offer.title_en == "Winter" and ln.value == D("30.00")
    log = ActivityLog.objects.get(action="marketing.offer.updated")
    assert "title_en" in log.data["fields"]


def test_edit_409_when_the_offer_changed_after_the_page_loaded(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    reauth(owner_client)
    data = edit_post(owner_client, offer, stocked, title_en="Mine")
    Offer.objects.filter(pk=offer.pk).update(updated_at=timezone.now() + timedelta(seconds=5))
    response = owner_client.post(url("offer_edit", offer_id=offer.pk), data)
    assert response.status_code == 409
    assert "changed since you opened it" in response.content.decode()
    assert "Reload the latest version" in response.content.decode()
    offer.refresh_from_db()
    assert offer.title_en == "Christmas"


def test_edit_refuses_a_changed_start_once_started(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    reauth(owner_client)
    data = edit_post(
        owner_client, offer, stocked, starts_at=local(timedelta(hours=5)), title_en="Nope"
    )
    response = owner_client.post(url("offer_edit", offer_id=offer.pk), data)
    assert response.status_code == 409 and "locked" in response.content.decode()
    offer.refresh_from_db()
    assert offer.title_en == "Christmas"


def test_edit_a_line_with_orders_cannot_be_removed(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked, 5))
    OfferLine.objects.filter(offer=offer).update(sold_qty=2)
    from apps.marketing.offer_models import OfferUse  # noqa: F401

    reauth(owner_client)
    page = owner_client.get(url("offer_edit", offer_id=offer.pk))
    assert "already reserved or sold" not in page.content.decode()
    # lowering the qty under what is sold is refused next to the field
    data = edit_post(owner_client, offer, stocked, **{f"v{stocked.pk}_qty": "1"})
    response = owner_client.post(url("offer_edit", offer_id=offer.pk), data)
    assert response.status_code == 422 and "already reserved or sold" in response.content.decode()


def test_edit_of_an_ended_offer_goes_back_to_the_read_only_page(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    svc.end_now(offer.pk, actor=owner)
    reauth(owner_client)
    response = owner_client.get(url("offer_edit", offer_id=offer.pk))
    assert response.status_code == 303 and response["Location"] == url(
        "offer_detail", offer_id=offer.pk
    )
    assert owner_client.get(url("offer_edit", offer_id=0)).status_code == 404
    detail = owner_client.get(response["Location"]).content.decode()
    assert "Duplicate" in detail and url("offer_edit", offer_id=offer.pk) not in detail


# --- End now and Delete (OF23) -------------------------------------------------------------
def test_end_now_confirm_then_post(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    page = owner_client.get(url("offer_end", offer_id=offer.pk))
    html = page.content.decode()
    assert page.status_code == 200 and "End offer now" in html and "Christmas" in html
    no_script_or_style(html)
    assert Offer.objects.get(pk=offer.pk).ends_at > timezone.now()  # a GET changes nothing
    response = owner_client.post(url("offer_end", offer_id=offer.pk))
    assert response.status_code == 303
    assert Offer.objects.get(pk=offer.pk).ends_at <= timezone.now()
    assert "Offer ended." in " ".join(messages_of(owner_client.get(response["Location"])))
    again = owner_client.post(url("offer_end", offer_id=offer.pk))  # already ended: a message
    assert again.status_code == 303
    assert "already ended" in " ".join(messages_of(owner_client.get(again["Location"])))
    ended_page = owner_client.get(url("offer_end", offer_id=offer.pk)).content.decode()
    assert "already ended" in ended_page and 'method="post"' not in ended_page


def test_end_now_of_a_scheduled_offer_is_refused(owner_client, owner, stocked):
    now = timezone.now()
    offer = make_offer(
        owner, line(stocked), starts_at=now + timedelta(days=1), ends_at=now + timedelta(days=3)
    )
    response = owner_client.post(url("offer_end", offer_id=offer.pk))
    assert response.status_code == 303
    assert "not started" in " ".join(messages_of(owner_client.get(response["Location"])))
    assert Offer.objects.get(pk=offer.pk).ends_at > now + timedelta(days=2)


def test_delete_a_scheduled_offer_and_refuse_a_running_one(owner_client, owner, stocked, stocked2):
    now = timezone.now()
    soon = make_offer(
        owner,
        line(stocked2),
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=3),
    )
    running = make_offer(owner, line(stocked))
    page = owner_client.get(url("offer_delete", offer_id=soon.pk))
    assert page.status_code == 200 and "cannot be undone" in page.content.decode()
    assert Offer.objects.filter(pk=soon.pk).exists()  # a GET deletes nothing
    refused_page = owner_client.get(url("offer_delete", offer_id=running.pk)).content.decode()
    assert "Only an offer that has not started" in refused_page
    assert 'method="post"' not in refused_page.split("<main")[-1] or "Delete offer" in refused_page
    refused = owner_client.post(url("offer_delete", offer_id=running.pk))
    assert refused.status_code == 303 and Offer.objects.filter(pk=running.pk).exists()
    assert "cannot be deleted" in " ".join(messages_of(owner_client.get(refused["Location"])))
    done = owner_client.post(url("offer_delete", offer_id=soon.pk))
    assert done.status_code == 303 and done["Location"] == url("offers")
    assert not Offer.objects.filter(pk=soon.pk).exists()
    assert ActivityLog.objects.filter(action="marketing.offer.deleted").exists()
    assert owner_client.post(url("offer_delete", offer_id=soon.pk)).status_code == 404


# --- preview and pickers (OF31, A16, A18) --------------------------------------------------
def test_preview_writes_nothing_and_shows_the_offer_price(owner_client, stocked):
    data = post_data(stocked, title_it="Natale", title_en="Christmas", subtitle_en="All blue")
    with CaptureQueriesContext(connection) as ctx:
        response = owner_client.post(url("offer_preview"), data)
    html = response.content.decode()
    assert response.status_code == 200
    assert not [
        q
        for q in ctx.captured_queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        and "django_session" not in q["sql"]
    ]
    assert not Offer.objects.exists()
    assert not ActivityLog.objects.filter(action__startswith="marketing.offer").exists()
    assert "Natale" in html and "Christmas" in html and "All blue" in html
    assert "−20%" in html and "fino a" in html and "up to" in html and "Shop now" in html
    assert f"€{stocked.price * D('0.8'):.2f}" in html  # the offer price on the sample card
    assert "<form" not in html
    empty = owner_client.post(url("offer_preview"), {}).content.decode()
    assert "Add a title and a discount" in empty


def test_preview_ignores_a_posted_file_and_shows_the_saved_banner(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    data = post_data(stocked, offer=str(offer.pk), remove_banner_desktop="on")
    response = owner_client.post(url("offer_preview"), data)
    assert response.status_code == 200 and "<img" not in response.content.decode()


def test_product_search_needs_two_letters_and_skips_what_is_in_the_form(owner_client, stocked):
    name = stocked.product.name_it
    short = owner_client.get(url("offer_products"), {"q": name[:1]}).content.decode()
    assert "at least 2 letters" in short
    found = owner_client.get(url("offer_products"), {"q": name[:3]}).content.decode()
    assert name in found and url("offer_product_lines", product_id=stocked.product_id) in found
    again = owner_client.get(
        url("offer_products"), {"q": name[:3], "products": [str(stocked.product_id)]}
    ).content.decode()
    assert url("offer_product_lines", product_id=stocked.product_id) not in again
    assert (
        "No product found"
        in owner_client.get(url("offer_products"), {"q": "zzzz"}).content.decode()
    )


def test_product_block_has_the_stock_and_field_names(owner_client, stocked):
    pid, vid = stocked.product_id, stocked.pk
    response = owner_client.get(url("offer_product_lines", product_id=pid))
    html = response.content.decode()
    assert response.status_code == 200 and f'name="p{pid}_type"' in html
    assert f'name="v{vid}_on"' in html and f'name="v{vid}_qty"' in html and "available 40" in html
    assert f'name="products" value="{pid}"' in html and f'id="keep{pid}"' in html
    no_script_or_style(html)
    present = owner_client.get(url("offer_product_lines", product_id=pid), {"products": [str(pid)]})
    assert present.status_code == 200 and present.content.decode().strip() == ""
    assert owner_client.get(url("offer_product_lines", product_id=0)).status_code == 404


def test_a_whole_category_adds_a_block_per_product(owner_client, stocked, stocked2):
    cid = stocked.product.category_id
    by_path = owner_client.get(url("offer_category_lines", category_id=cid)).content.decode()
    by_select = owner_client.get(url("offer_category_pick"), {"category": cid}).content.decode()
    for html in (by_path, by_select):
        assert html.count('name="products"') == 2
    skipped = owner_client.get(
        url("offer_category_lines", category_id=cid), {"products": [str(stocked.product_id)]}
    ).content.decode()
    assert skipped.count('name="products"') == 1
    assert owner_client.get(url("offer_category_pick"), {"category": "x"}).content == b""


# --- the detail (R18, OF32) ----------------------------------------------------------------
def test_detail_shows_the_numbers_and_the_margin_to_the_owner(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked, 10, "pct", "20"))
    OfferLine.objects.filter(offer=offer).update(reserved_qty=2, sold_qty=3)
    response = owner_client.get(url("offer_detail", offer_id=offer.pk))
    html = response.content.decode()
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    assert response.status_code == 200
    assert (
        "Christmas" in html and "View in shop" in html and "/shop/?offer=" in html
    ) or "?offer=" in html
    assert f"€{stocked.price:.2f}" in text and f"€{stocked.price * D('0.8'):.2f}" in text
    assert "Offer qty 10" in text and "Reserved 2" in text and "Sold 3" in text and "Left 5" in text
    assert "Margin" in html and "€0.00" in html
    assert "End now" in html and url("offer_end", offer_id=offer.pk) in html
    no_script_or_style(html)
    assert owner_client.get(url("offer_detail", offer_id=0)).status_code == 404


def test_detail_of_an_ended_offer_has_duplicate_and_no_edit(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    svc.end_now(offer.pk, actor=owner)
    html = owner_client.get(url("offer_detail", offer_id=offer.pk)).content.decode()
    assert "Duplicate" in html and "View in shop" not in html and "End now" not in html
    assert url("offer_edit", offer_id=offer.pk) not in html


HX = {"HTTP_HX_REQUEST": "true"}
PASSWORD = "Offer-Page-Pass-91"


@pytest.fixture
def boss(client, owner):
    """The owner, signed in, with a password that is known here and not typed yet."""
    owner.set_password(PASSWORD)
    owner.save()
    client.force_login(owner)
    return client


def test_only_the_password_of_edit_is_in_the_dialog(boss, staff_client, owner, stocked):
    offer = make_offer(owner, line(stocked, 5, "pct", "20"))
    page = url("offer_edit", offer_id=offer.pk)
    target = page + "?modal=1"
    assert target in boss.get(url("offer_detail", offer_id=offer.pk)).content.decode()
    assert target in boss.get(url("offers")).content.decode()
    assert staff_client.get(target, **HX).status_code == 403
    step = boss.get(target, **HX).content.decode()
    assert 'type="password"' in step and "offer-form" not in step and 'name="resume"' not in step
    wrong = boss.post(target, {"password_step": "1", "password": "no"}, **HX)
    assert wrong.status_code == 422 and "HX-Location" not in wrong
    right = boss.post(target, {"password_step": "1", "password": PASSWORD}, **HX)
    assert right.status_code == 204 and json.loads(right["HX-Location"])["path"] == page
    again = boss.get(target, **HX)  # inside the 5 minutes: straight to the page
    assert again.status_code == 204 and json.loads(again["HX-Location"])["path"] == page
    html = boss.get(page, **HX).content.decode()
    assert "<html" in html and "data-pw-form" in html and 'id="pe-modal"' in html


SAVE = {**HX, "HTTP_HX_BOOSTED": "true", "HTTP_X_PASSWORD_STEP": "1"}


def age_password(client) -> None:
    session = client.session
    session["account_authentication_methods"] = [
        {**r, "at": r["at"] - 1000} for r in session["account_authentication_methods"]
    ]
    session.save()


def test_a_save_after_the_password_ran_out_asks_for_it_over_the_page(boss, owner, stocked):
    offer = make_offer(owner, line(stocked, 5, "pct", "20"))
    page = url("offer_edit", offer_id=offer.pk)
    reauth(boss)
    data = edit_post(boss, offer, stocked, title_en="Late")
    age_password(boss)
    late = boss.post(page, data, **SAVE)
    html = late.content.decode()
    assert late["HX-Retarget"] == "#pe-modal-body" and late["HX-Push-Url"] == "false"
    assert 'name="resume"' in html and f'action="{page}?modal=1"' in html and "Late" not in html
    assert "account_reauthentication_state" not in boss.session
    offer.refresh_from_db()
    assert offer.title_en == "Christmas"  # nothing saved before the password
    typed = {"password_step": "1", "resume": "1"}
    wrong = boss.post(page + "?modal=1", {**typed, "password": "no"}, **HX)
    assert wrong.status_code == 422 and 'name="resume"' in wrong.content.decode()
    assert "HX-Trigger" not in wrong
    right = boss.post(page + "?modal=1", {**typed, "password": PASSWORD}, **HX)
    events = json.loads(right["HX-Trigger"])
    assert right.status_code == 204 and events["peModalClose"] is True
    # the old issue time is refused, the new one saves
    assert boss.post(page, data, **SAVE).status_code == 422
    done = boss.post(page, {**data, "issued": events["peGateOpen"]["issued"]}, **SAVE)
    assert done.status_code == 303
    offer.refresh_from_db()
    assert offer.title_en == "Late"


def test_the_new_issue_time_needs_the_password(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    target = url("offer_edit", offer_id=offer.pk) + "?modal=1"
    answer = owner_client.post(target, {"resume": "1"}, **HX)
    assert "HX-Trigger" not in answer and 'type="password"' in answer.content.decode()


def test_duplicate_keeps_the_source_after_the_password(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    link = f"{url('offer_new')}?from={offer.pk}&amp;modal=1"
    assert link in owner_client.get(url("offer_detail", offer_id=offer.pk)).content.decode()
    reauth(owner_client)
    go = owner_client.get(url("offer_new"), {"from": offer.pk, "modal": "1"}, **HX)
    page = json.loads(go["HX-Location"])["path"]
    assert page == f"{url('offer_new')}?from={offer.pk}"
    assert 'value="Christmas"' in owner_client.get(page).content.decode()


def test_end_now_in_the_dialog(owner_client, staff_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    target = url("offer_end", offer_id=offer.pk) + "?modal=1"
    assert target in owner_client.get(url("offer_detail", offer_id=offer.pk)).content.decode()
    assert staff_client.get(target, **HX).status_code == 403
    html = owner_client.get(target, **HX).content.decode()
    assert "<html" not in html and "End offer now" in html and "keep the offer price" in html
    assert "<html" in owner_client.get(target).content.decode()  # no script: the full page
    done = owner_client.post(target, **HX)
    assert done.status_code == 204
    assert url("offer_detail", offer_id=offer.pk) in done["HX-Location"]
    assert (
        "Offer ended." in owner_client.get(url("offer_detail", offer_id=offer.pk)).content.decode()
    )
    again = owner_client.get(target, **HX).content.decode()
    assert "already ended" in again and 'type="submit"' not in again


def test_delete_in_the_dialog_goes_to_the_list(owner_client, owner, stocked):
    start = timezone.now() + timedelta(days=2)
    offer = make_offer(owner, line(stocked), starts_at=start, ends_at=start + timedelta(days=2))
    target = url("offer_delete", offer_id=offer.pk) + "?modal=1"
    assert target in owner_client.get(url("offer_detail", offer_id=offer.pk)).content.decode()
    assert "cannot be undone" in owner_client.get(target, **HX).content.decode()
    done = owner_client.post(target, **HX)
    assert done.status_code == 204 and url("offers") in done["HX-Location"]
    assert not Offer.objects.filter(pk=offer.pk).exists()


# --- products table column and product-edit note ------------------------------------------
def test_products_table_has_an_offer_price_column_with_one_query(
    owner_client, staff_client, owner, stocked, stocked2
):
    make_offer(owner, line(stocked, 5, "pct", "20"))
    for client in (owner_client, staff_client):  # shown to every role, like Price
        html = client.get(reverse("portal:product_list")).content.decode()
        assert "Offer price" in html and "Christmas" in html
        assert f"€{stocked.price * D('0.8'):.2f}" in html and "−20%" in html
    owner_client.get(reverse("portal:product_list"))  # warm
    with CaptureQueriesContext(connection) as ctx:
        owner_client.get(reverse("portal:product_list"))
    marks = [q for q in ctx.captured_queries if "marketing_offerline" in q["sql"]]
    assert len(marks) == 1


def test_product_edit_note_is_visible_to_staff_and_owner_links_the_offer(
    owner_client, staff_client, owner, stocked
):
    offer = make_offer(owner, line(stocked, 5, "pct", "20"))
    target = reverse("portal:product_edit", kwargs={"product_id": stocked.product_id})
    ends = timezone.localtime(offer.ends_at).strftime("%d/%m")
    owner_html = owner_client.get(target).content.decode()
    assert f"On offer: Christmas −20 % until {ends}" in owner_html
    assert url("offer_detail", offer_id=offer.pk) in owner_html
    staff_html = staff_client.get(target).content.decode()
    assert f"On offer: Christmas −20 % until {ends}" in staff_html
    assert url("offer_detail", offer_id=offer.pk) not in staff_html
    svc.end_now(offer.pk, actor=owner)
    assert "On offer:" not in owner_client.get(target).content.decode()


# --- activity labels (OF29) ----------------------------------------------------------------
def test_activity_log_words_for_offer_actions(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    svc.end_now(offer.pk, actor=owner)
    labels = {
        e.action: action_label(e)
        for e in ActivityLog.objects.filter(action__startswith="marketing.offer.")
    }
    assert labels["marketing.offer.created"] == "Offer created"
    assert labels["marketing.offer.ended"] == "Offer ended"
    page = owner_client.get(reverse("portal:activity_log")).content.decode()
    assert "Offer created" in page and url("offer_detail", offer_id=offer.pk) in page


def test_edit_keeps_a_line_whose_variant_was_deactivated(owner_client, owner, stocked):
    from apps.catalogue.models import Variant

    offer = make_offer(owner, line(stocked, 5, "pct", "20"))
    OfferLine.objects.filter(offer=offer).update(sold_qty=2)
    Variant.objects.filter(pk=stocked.pk).update(active=False)
    reauth(owner_client)
    html = owner_client.get(url("offer_edit", offer_id=offer.pk)).content.decode()
    assert f'name="v{stocked.pk}_qty" value="5"' in html and "inactive" in html
    data = edit_post(
        owner_client,
        offer,
        stocked,
        ends_at=local(timedelta(days=4)),
        **{f"v{stocked.pk}_on": "on"},
    )
    response = owner_client.post(url("offer_edit", offer_id=offer.pk), data)
    assert response.status_code == 303
    assert OfferLine.objects.get().ends_at > offer.ends_at


def test_the_margin_is_not_rendered_when_the_owner_check_fails(
    owner_client, owner, stocked, monkeypatch
):
    from apps.portal.marketing import views_offers

    offer = make_offer(owner, line(stocked, 5))
    monkeypatch.setattr(views_offers.present, "is_owner", lambda request: False)
    html = owner_client.get(url("offer_detail", offer_id=offer.pk)).content.decode()
    assert "Margin" not in html and "Offer qty" in html


def test_the_form_hints_a_max_per_order_for_a_small_offer(owner_client):
    reauth(owner_client)
    html = owner_client.get(url("offer_new")).content.decode()
    assert "set a max per order" in html


# --- fix round 2 (portal): limits, odd digits, locked message, preview, undo, 0 stock -----------
def test_more_than_100_products_is_refused_and_nothing_is_saved(owner_client, stocked):
    reauth(owner_client)
    extra = [str(10_000 + i) for i in range(100)]  # 101 ids in all: the cut must not hide it
    data = post_data(stocked, products=[str(stocked.product_id), *extra])
    response = owner_client.post(url("offer_new"), {**data, "issued": new_token(owner_client)})
    html = response.content.decode()
    assert response.status_code == 422 and not Offer.objects.exists()
    assert "too big for one form" in html and "up to 100 products" in html


def test_a_form_over_the_field_budget_is_refused(owner_client, stocked, monkeypatch):
    from apps.portal.marketing import forms_offers

    monkeypatch.setattr(forms_offers, "FIELDS_BUDGET", 45)  # 40 fixed + 4 + 2 per variant = 46
    reauth(owner_client)
    response = owner_client.post(
        url("offer_new"), post_data(stocked, issued=new_token(owner_client))
    )
    assert response.status_code == 422 and "too big for one form" in response.content.decode()
    assert not Offer.objects.exists()


def test_a_category_add_over_the_budget_is_refused_with_a_short_message(
    owner_client, stocked, stocked2, monkeypatch
):
    from apps.portal.marketing import forms_offers

    monkeypatch.setattr(forms_offers, "FIELDS_BUDGET", 50)  # two products need 40 + 8 + 4 = 52
    cid = stocked.product.category_id
    response = owner_client.get(url("offer_category_lines", category_id=cid))
    assert response.status_code == 200 and "Not added" in response.content.decode()
    assert 'name="products"' not in response.content.decode()
    assert response["HX-Retarget"] == "#of-limit"
    one = owner_client.get(url("offer_product_lines", product_id=stocked.product_id))
    assert 'name="products"' in one.content.decode() and "HX-Retarget" not in one


def test_a_normal_add_clears_the_limit_message_out_of_band(owner_client, stocked):
    html = owner_client.get(
        url("offer_product_lines", product_id=stocked.product_id)
    ).content.decode()
    assert 'id="of-limit"' in html and 'hx-swap-oob="innerHTML"' in html


def test_odd_digits_never_cause_a_500(owner_client, owner, stocked):
    reauth(owner_client)
    offer = make_offer(owner, line(stocked))
    vid = stocked.pk
    for bad in ("²", "9" * 5000, "١٢"):
        data = post_data(stocked, offer=bad, **{f"v{vid}_qty": bad})
        assert owner_client.post(url("offer_preview"), data).status_code == 200
        page = owner_client.get(url("offer_new"), {"from": bad})
        assert page.status_code == 200 and not page.context["blocks"]
        assert (
            owner_client.get(url("offer_products"), {"q": "ab", "products": bad}).status_code == 200
        )
        assert owner_client.get(url("offer_category_pick"), {"category": bad}).content == b""
        saved = owner_client.post(
            url("offer_new"),
            post_data(stocked, products=[bad], issued=new_token(owner_client)),
        )
        assert saved.status_code == 422
    ok = owner_client.get(url("offer_new"), {"from": str(offer.pk)})
    assert ok.status_code == 200 and len(ok.context["blocks"]) == 1


def test_a_started_offer_gets_its_own_locked_message(owner_client, owner, stocked):
    offer = make_offer(owner, line(stocked))
    reauth(owner_client)
    data = edit_post(owner_client, offer, stocked, starts_at=local(timedelta(hours=5)))
    response = owner_client.post(url("offer_edit", offer_id=offer.pk), data)
    html = response.content.decode()
    assert response.status_code == 409
    assert "The offer has started: its start time and slug can no longer change." in html
    assert "after the first use" not in html


def test_the_preview_is_the_shops_own_markup_in_italian_and_english(owner_client, stocked):
    data = post_data(stocked, subtitle_en="All blue", subtitle_it="Tutto blu")
    html = owner_client.post(url("offer_preview"), data).content.decode()
    assert html.count('class="ostrip"') == 2 and html.count("obanner has-img") == 0
    assert html.count('<section class="obanner"') == 2 and html.count('<article class="pc') == 2
    assert "fino a −20%" in html and "up to −20%" in html
    assert "Tutto blu" in html and "All blue" in html
    assert f"€{stocked.price * D('0.8'):.2f}" in html


def test_a_removed_product_comes_back_with_undo_not_as_a_second_block(owner_client, stocked):
    pid = stocked.product_id
    block = owner_client.get(url("offer_product_lines", product_id=pid)).content.decode()
    # the keep box carries the id (un-ticked = removed, not posted) and every block also posts a
    # hidden `present` id, kept or removed: the adders skip a product that already has a block,
    # so re-adding never makes a second block with the same element ids ("Undo" restores it)
    assert f'class="of-keep" id="keep{pid}" name="products" value="{pid}" checked' in block
    assert f'name="present" value="{pid}"' in block
    assert "Undo" in block
    removed = {"products": "", "present": str(pid)}
    assert owner_client.get(url("offer_product_lines", product_id=pid), removed).content == b""
    q = stocked.product.name_it[:6]
    assert (
        f"/lines/product/{pid}/"
        in owner_client.get(url("offer_products"), {"q": q}).content.decode()
    )
    found = owner_client.get(url("offer_products"), {"q": q, **removed})
    assert f"/lines/product/{pid}/" not in found.content.decode()
    reauth(owner_client)
    form = owner_client.get(url("offer_new")).content.decode()
    assert 'id="of-keep-none" name="products" value=""' in form
    assert form.count("#of-blocks input[name='present']") == 2  # search + category Add


def test_a_removed_block_is_not_saved(owner_client, owner, stocked, stocked2):
    offer = make_offer(owner, line(stocked), line(stocked2))
    reauth(owner_client)
    data = edit_post(owner_client, offer, stocked, products=[str(stocked.product_id)])
    response = owner_client.post(url("offer_edit", offer_id=offer.pk), data)
    assert response.status_code == 303
    assert list(OfferLine.objects.filter(offer=offer).values_list("variant_id", flat=True)) == [
        stocked.pk
    ]


def test_duplicate_leaves_a_variant_without_stock_off(owner, stocked, monkeypatch):
    from apps.marketing.offer_selectors import PickProduct, PickVariant
    from apps.marketing.services.offers import LineInput
    from apps.portal.marketing import forms_offers

    pick = PickProduct(
        stocked.product_id, "Rose", "Cat", (PickVariant(stocked.pk, "", "SKU", D("10.00"), 0),)
    )
    monkeypatch.setattr(forms_offers, "load_catalog", lambda ids, inc=(): {pick.product_id: pick})
    blocks = forms_offers.blocks_from_input((LineInput(stocked.pk, "pct", D("20"), 5),))
    row = blocks[0].rows[0]
    assert (row.on, row.qty) == (False, "")


def test_the_offer_price_column_skips_inactive_variants(owner, stocked):
    from django.db.models import Prefetch

    from apps.catalogue.models import Product
    from apps.portal.marketing.columns import best_offer_prices

    make_offer(owner, line(stocked, 5, "pct", "20"))
    products = list(Product.objects.prefetch_related("variants"))
    assert stocked.product_id in best_offer_prices(products)
    stocked.active = False
    stocked.save(update_fields=["active"])
    products = list(Product.objects.prefetch_related(Prefetch("variants")))
    assert stocked.product_id not in best_offer_prices(products)
