"""Coupons portal pages (plan-011 C4): list, read-only detail, New / Edit / Resume behind the
password, Pause / End now, stale + locked 409s, preview, picker, menu, activity labels
(CT12, CT13, CT14, K25-K28, D2, D20, D22, D23)."""

# ruff: noqa: F403, F405, F811

import re
import time
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.marketing.models import Coupon, CouponUse
from apps.marketing.services import coupons as svc
from apps.marketing.tests.conftest import make_coupon  # noqa: F401  (fixture)
from apps.portal import menu
from apps.portal.orders import formage

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
D = Decimal


def url(name: str, **kw) -> str:
    return reverse(f"portal:{name}", kwargs=kw)


def post_data(**over) -> dict:
    data = {
        "code": "NATALE10",
        "name": "Christmas",
        "text_it": "10% di sconto",
        "text_en": "10% off",
        "status": "active",
        "kind": "percent",
        "value": "10",
        "max_discount": "",
        "starts_at": "",
        "ends_at": "",
        "min_subtotal": "",
        "applies_to": "all",
        "max_uses": "",
        "max_uses_per_customer": "1",
    }
    data.update(over)
    return data


def new_token(client) -> str:
    return client.get(url("coupon_new")).context["issued"]


def edit_page(client, coupon):
    return client.get(url("coupon_edit", coupon_id=coupon.pk))


def edit_data(client, coupon, **over) -> dict:
    """What the edit form of `coupon` posts (initial values), with `over` on top."""
    page = edit_page(client, coupon)
    form = page.context["form"]
    data = {
        name: (
            ""
            if form[name].value() is None
            else (
                form[name].value().strftime("%Y-%m-%dT%H:%M")
                if hasattr(form[name].value(), "strftime")
                else form[name].value()
            )
        )
        for name in (
            "code",
            "name",
            "text_it",
            "text_en",
            "status",
            "kind",
            "value",
            "max_discount",
            "starts_at",
            "ends_at",
            "min_subtotal",
            "applies_to",
            "max_uses",
            "max_uses_per_customer",
            "loaded_at",
        )
    }
    data["value"] = f"{coupon.value:.2f}"
    data["issued"] = page.context["issued"]
    data.update(over)
    return data


# --- access (CT12) -----------------------------------------------------------------------------
def test_list_and_detail_access(client, owner_client, staff_client, customer_client, make_coupon):
    c = make_coupon("NATALE10")
    for target in (url("coupons"), url("coupon_detail", coupon_id=c.pk)):
        assert client.get(target).status_code == 302
        assert customer_client.get(target).status_code == 403
        assert owner_client.get(target).status_code == 200
        assert staff_client.get(target).status_code == 200


def test_staff_has_no_write_page_and_every_post_is_403(staff_client, make_coupon):
    c = make_coupon("NATALE10")
    for name, kw in (
        ("coupon_new", {}),
        ("coupon_edit", {"coupon_id": c.pk}),
        ("coupon_resume", {"coupon_id": c.pk}),
        ("coupon_pause", {"coupon_id": c.pk}),
        ("coupon_end", {"coupon_id": c.pk}),
        ("coupon_preview", {}),
        ("coupon_generate_code", {}),
        ("coupon_products", {}),
    ):
        assert staff_client.get(url(name, **kw)).status_code in (403, 405), name
        assert staff_client.post(url(name, **kw), post_data()).status_code == 403, name
    assert Coupon.objects.get(pk=c.pk).status == "active"
    assert Coupon.objects.count() == 1


def test_owner_gated_get_goes_to_the_password(owner_client, make_coupon):
    c = make_coupon("NATALE10")
    stale(owner_client)
    for target in (
        url("coupon_new"),
        url("coupon_edit", coupon_id=c.pk),
        url("coupon_resume", coupon_id=c.pk),
    ):
        response = owner_client.get(target)
        assert response.status_code == 302 and "/accounts/reauthenticate/" in response["Location"]


def test_staff_list_has_no_actions_and_detail_shows_a_recipient_count(
    staff_client, owner, make_coupon
):
    c = make_coupon("MARIA-ONLY", personal=True, recipients=("maria@example.test",))
    html = staff_client.get(url("coupons")).content.decode()
    assert "MARIA-ONLY" in html and "New coupon" not in html and "Duplicate" not in html
    assert "End now" not in html and "/pause/" not in html
    assert "cp-menu" not in html and "has-menu" not in html  # no actions column for staff
    detail = staff_client.get(url("coupon_detail", coupon_id=c.pk)).content.decode()
    assert "Recipients: 1" in detail and "maria@example.test" not in detail
    assert "Edit" not in detail.split("</header>")[0]


def test_owner_detail_lists_the_recipient_emails(owner_client, make_coupon):
    c = make_coupon("MARIA-ONLY", personal=True, recipients=("maria@example.test",))
    html = owner_client.get(url("coupon_detail", coupon_id=c.pk)).content.decode()
    assert "maria@example.test" in html
    assert owner_client.get(url("coupon_detail", coupon_id=0)).status_code == 404


# --- the list ----------------------------------------------------------------------------------
def test_list_cards_status_chips_search_and_empty(owner_client, make_coupon):
    assert "No coupons yet" in owner_client.get(url("coupons")).content.decode()
    make_coupon("NATALE10")
    live = make_coupon("SOON5", starts_at=timezone.now() + timedelta(days=3))
    old = make_coupon("OLD", starts_at=timezone.now() - timedelta(days=9))
    svc.end_now(old.pk, actor=live.created_by)
    html = owner_client.get(url("coupons")).content.decode()
    for code in ("NATALE10", "SOON5", "OLD"):
        assert code in html
    assert "10% off" in html or "10%" in html
    scheduled = owner_client.get(url("coupons"), {"status": "scheduled"}).content.decode()
    assert "SOON5" in scheduled and "NATALE10" not in scheduled
    expired = owner_client.get(url("coupons"), {"status": "expired"}).content.decode()
    assert "OLD" in expired and "NATALE10" not in expired
    hit = owner_client.get(url("coupons"), {"q": "natale"}).content.decode()
    assert "NATALE10" in hit and "SOON5" not in hit
    assert "Nothing matches" in owner_client.get(url("coupons"), {"q": "zzzz"}).content.decode()
    junk = owner_client.get(url("coupons"), {"status": "bogus", "page": "-4"})
    assert junk.status_code == 200 and "NATALE10" in junk.content.decode()


def test_list_row_actions_follow_the_state(owner_client, make_coupon, owner):
    a = make_coupon("RUNNING")
    b = make_coupon("PAUSED1")
    svc.pause(b.pk, actor=owner)
    html = owner_client.get(url("coupons")).content.decode()
    assert url("coupon_pause", coupon_id=a.pk) in html
    assert url("coupon_end", coupon_id=a.pk) in html
    assert url("coupon_pause", coupon_id=b.pk) not in html
    assert url("coupon_resume", coupon_id=b.pk) in html
    assert url("coupon_end", coupon_id=b.pk) not in html
    assert f"?from={a.pk}" in html


def test_list_uses_and_money_columns(owner_client, make_coupon, stocked):
    from apps.marketing.services import uses  # noqa: F401  (the services own the use rows)

    c = make_coupon("NATALE10", max_uses=100)
    html = owner_client.get(url("coupons")).content.decode()
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html))
    assert "Uses 0 / 100" in text and "Discount given €0.00" in text
    assert '<progress class="cp-bar" value="0" max="100"></progress>' in html
    assert c.code in html


def _card_count(html: str, key: str) -> int:
    hit = re.search(
        rf'class="s-stat is-{key}[^"]*"[^>]*>.*?<strong class="s-stat-n">(\d+)</strong>', html, re.S
    )
    assert hit, key
    return int(hit.group(1))


def test_list_status_cards_count_what_each_filter_shows(owner_client, owner, make_coupon, stocked):
    from apps.marketing import selectors as sel
    from apps.orders.tests.svc import place

    make_coupon("LIVE1")
    make_coupon("LIVE2", name="Second spring")
    make_coupon("SOON", starts_at=timezone.now() + timedelta(days=3))
    svc.pause(make_coupon("HOLD").pk, actor=owner)
    svc.end_now(make_coupon("GONE", starts_at=timezone.now() - timedelta(days=9)).pk, actor=owner)
    make_coupon("ONCE", max_uses=1)
    order = place((stocked, 1), coupon_code="ONCE").order  # its live use fills the only slot
    now = timezone.now()
    counts = sel.coupon_status_counts(now=now)
    want = {"": 6, "active": 2, "scheduled": 1, "paused": 1, "expired": 1, "used_up": 1}
    assert counts == want
    for status in want:  # the cards and the filters agree
        assert counts[status] == sel.coupon_list(status=status, now=now).count(), status
    spring = sel.coupon_status_counts(q="spring", now=now)
    assert spring == {**dict.fromkeys(want, 0), "": 1, "active": 1}
    html = owner_client.get(url("coupons")).content.decode()
    for status, n in want.items():
        assert _card_count(html, status or "all") == n, status
    paused = owner_client.get(url("coupons"), {"status": "paused"}).content.decode()
    assert re.search(r'class="s-stat is-paused on"[^>]*aria-current="true"', paused)
    assert 'class="s-row cp-row is-paused"' in paused and "LIVE1" not in paused
    # "Discount given" adds up the consumed uses only (the reserved one gives nothing yet)
    assert sel.discount_given_total() == Decimal("0.00")
    CouponUse.objects.filter(order=order).update(
        state="consumed", consumed_at=timezone.now(), discount=Decimal("2.50")
    )
    assert sel.discount_given_total() == Decimal("2.50")
    html = owner_client.get(url("coupons")).content.decode()
    given = html.split('aria-label="Discount given"')[1].split("</div>")[0]
    assert "€2.50" in given


def test_list_query_count_is_flat(owner_client, make_coupon):
    make_coupon("FIRST1")
    owner_client.get(url("coupons"))  # warm
    with CaptureQueriesContext(connection) as few:
        owner_client.get(url("coupons"))
    for i in range(12):
        make_coupon(f"BULK{i}")
    with CaptureQueriesContext(connection) as many:
        owner_client.get(url("coupons"))
    assert len(many) == len(few) <= 10


def test_list_paging_and_rows_per_page(owner_client, owner, make_coupon):
    for i in range(23):
        make_coupon(f"PG{i:02d}")
    page1 = owner_client.get(url("coupons")).content.decode()
    assert 'rel="next"' in page1 and "of 23" in page1
    assert 'id="p-more"' in page1  # the phone scroll window
    page2 = owner_client.get(url("coupons"), {"page": 2}).content.decode()
    assert page2.count('<li class="s-row cp-row ') == 3
    done = owner_client.post(url("coupons_per_page_pref"), {"per_page": "50"})
    assert done.status_code == 303
    assert owner_client.get(url("coupons")).content.decode().count('<li class="s-row cp-row ') == 23
    assert owner_client.post(url("coupons_per_page_pref"), {"per_page": "7"}).status_code == 400


# --- New (re-auth gated) ---------------------------------------------------------------
def test_new_page_has_the_form_and_no_inline_script_or_style(owner_client):
    reauth(owner_client)
    response = owner_client.get(url("coupon_new"))
    html = response.content.decode()
    assert response.status_code == 200 and 'name="issued"' in html
    assert response["Referrer-Policy"] == "same-origin" and "no-store" in response["Cache-Control"]
    assert 'name="referrer" content="same-origin"' in html
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)
    assert not re.search(r"<[a-z][^>]*\sstyle=", html) and "hx-on" not in html
    assert (
        'name="applies_to"' in html
        and 'name="include_products"'
        not in html.split('class="cp-chiplist"')[0].split('name="include_categories"')[0]
    )


def test_create_end_to_end_with_audit_and_no_emails(owner_client, owner):
    reauth(owner_client)
    token = new_token(owner_client)
    response = owner_client.post(
        url("coupon_new"),
        post_data(
            code="maria-vip",
            personal="on",
            recipients="maria@example.test\nluca@example.test",
            issued=token,
        ),
    )
    assert response.status_code == 303 and response["Location"] == url("coupons")
    c = Coupon.objects.get(code="MARIA-VIP")
    assert c.personal and c.created_by_id == owner.pk
    log = ActivityLog.objects.get(action="marketing.coupon.created")
    assert log.data["recipients"] == 2 and "example.test" not in str(log.data)
    assert "MARIA-VIP" in messages_of(owner_client.get(url("coupons")))[0]


def test_create_refuses_a_form_without_or_with_a_foreign_token(owner_client):
    reauth(owner_client)
    other = formage.issue("coupon", "99")
    for token in ("", "junk", other, formage.issue("coupon-sorry", "new")):
        response = owner_client.post(url("coupon_new"), post_data(issued=token))
        assert response.status_code == 422
        assert "too old" in response.content.decode()
        assert 'value="NATALE10"' in response.content.decode()  # typed values kept
    assert not Coupon.objects.exists()


def test_create_refuses_a_form_issued_before_the_latest_password(owner_client):
    reauth(owner_client)
    token = new_token(owner_client)
    time.sleep(0.05)
    reauth(owner_client)  # a newer password: the old form is a replay
    response = owner_client.post(url("coupon_new"), post_data(issued=token))
    assert response.status_code == 422 and not Coupon.objects.exists()
    fresh = re.search(r'name="issued" value="([^"]+)"', response.content.decode()).group(1)
    assert fresh != token  # the re-rendered page carries a fresh token
    assert owner_client.post(url("coupon_new"), post_data(issued=fresh)).status_code == 303


def test_create_validation_422_keeps_the_typed_values(owner_client):
    reauth(owner_client)
    token = new_token(owner_client)
    response = owner_client.post(
        url("coupon_new"),
        post_data(code="x", name="", value="150", text_it="ciao", issued=token),
    )
    html = response.content.decode()
    assert response.status_code == 422
    assert "Use 3 to 40 letters" in html and "Enter a name" in html
    assert "between 0.01 and 100" in html and 'value="ciao"' in html
    assert not Coupon.objects.exists()
    bad = owner_client.post(
        url("coupon_new"), post_data(value="abc", ends_at="nope", issued=new_token(owner_client))
    )
    assert bad.status_code == 422 and not Coupon.objects.exists()


def test_create_requires_an_include_when_the_scope_is_not_all(owner_client):
    reauth(owner_client)
    response = owner_client.post(
        url("coupon_new"),
        post_data(applies_to="categories", issued=new_token(owner_client)),
    )
    assert response.status_code == 422 and "Choose at least one category" in (
        response.content.decode()
    )


def test_create_with_categories_products_and_scope(owner_client, category, variant):
    reauth(owner_client)
    product = variant.product
    response = owner_client.post(
        url("coupon_new"),
        {
            **post_data(applies_to="products", issued=new_token(owner_client)),
            "include_products": [str(product.pk)],
            "exclude_categories": [str(category.pk)],
        },
    )
    assert response.status_code == 303
    c = Coupon.objects.get(code="NATALE10")
    assert c.applies_to == "products"
    page = owner_client.get(url("coupon_detail", coupon_id=c.pk)).content.decode()
    assert product.name_it in page and category.name_it in page


def test_duplicate_prefills_without_code_and_paused(owner_client, make_coupon, category):
    c = make_coupon(
        "NATALE10",
        text_it="ciao",
        applies_to="categories",
        include_categories=(category.pk,),
        personal=True,
        recipients=("maria@example.test",),
    )
    reauth(owner_client)
    response = owner_client.get(url("coupon_new"), {"from": c.pk})
    form = response.context["form"]
    assert form["code"].value() == "" and form["status"].value() == "paused"
    assert form["text_it"].value() == "ciao" and form["applies_to"].value() == "categories"
    assert "maria@example.test" in form["recipients"].value()
    assert category.pk in form.ids("include_categories")
    assert owner_client.get(url("coupon_new"), {"from": "junk"}).status_code == 200


def test_a_taken_code_is_a_field_error(owner_client, make_coupon):
    make_coupon("NATALE10")
    reauth(owner_client)
    response = owner_client.post(url("coupon_new"), post_data(issued=new_token(owner_client)))
    assert response.status_code == 422 and "already in use" in response.content.decode()


# --- Edit: stale, locked, max_uses (CT12) ------------------------------------------------------
def test_edit_saves_and_audits_changed_field_names(owner_client, make_coupon):
    c = make_coupon("NATALE10")
    reauth(owner_client)
    data = edit_data(owner_client, c, name="Renamed", text_en="ten off")
    response = owner_client.post(url("coupon_edit", coupon_id=c.pk), data)
    assert response.status_code == 303
    c.refresh_from_db()
    assert c.name == "Renamed" and c.text_en == "ten off"
    log = ActivityLog.objects.get(action="marketing.coupon.updated")
    assert set(log.data["fields"]) == {"name", "text_en"}  # the unchanged start is not a change


def test_edit_stale_is_409_and_keeps_the_typed_values(owner_client, owner, make_coupon):
    c = make_coupon("NATALE10")
    reauth(owner_client)
    data = edit_data(owner_client, c, name="My new name")
    svc.pause(c.pk, actor=owner)  # someone else changed the coupon meanwhile
    response = owner_client.post(url("coupon_edit", coupon_id=c.pk), data)
    html = response.content.decode()
    assert response.status_code == 409
    assert "changed since you opened it" in html and "Reload the latest version" in html
    assert 'value="My new name"' in html
    c.refresh_from_db()
    assert c.name != "My new name"


def used_coupon(make_coupon, stocked, owner):
    """A coupon with one real use (a placed order), so K26 locks apply."""
    from apps.orders.tests.svc import place

    c = make_coupon("NATALE10", max_uses=5)
    placed = place((stocked, 1), option="A", delivery="pickup", coupon_code="NATALE10")
    assert placed.order.coupon_code == "NATALE10"
    assert CouponUse.objects.filter(coupon=c).count() == 1
    return c


def test_locked_fields_after_a_use_are_409(owner_client, owner, make_coupon, stocked):
    c = used_coupon(make_coupon, stocked, owner)
    reauth(owner_client)
    page = edit_page(owner_client, c)
    html = page.content.decode()
    assert "Locked after the first use" in html and "disabled" in html
    assert sorted(page.context["locked"]) == ["code", "kind", "max_discount", "value"]
    data = edit_data(owner_client, c, value="25")
    response = owner_client.post(url("coupon_edit", coupon_id=c.pk), data)
    assert response.status_code == 409 and "locked after the first use" in response.content.decode()
    c.refresh_from_db()
    assert c.value == D("10.00")
    # the unchanged locked values are carried by hidden inputs, so a normal save still works
    ok = owner_client.post(
        url("coupon_edit", coupon_id=c.pk), edit_data(owner_client, c, name="New name")
    )
    assert ok.status_code == 303
    # and a client that leaves them out does not trip the lock either
    data = edit_data(owner_client, c, name="Another")
    for name in ("code", "kind", "value", "max_discount"):
        data.pop(name)
    assert owner_client.post(url("coupon_edit", coupon_id=c.pk), data).status_code == 303


def test_max_uses_below_the_used_count_is_422(owner_client, owner, make_coupon, stocked):
    c = used_coupon(make_coupon, stocked, owner)
    reauth(owner_client)
    response = owner_client.post(
        url("coupon_edit", coupon_id=c.pk), edit_data(owner_client, c, max_uses="0")
    )
    assert response.status_code == 422  # the field itself starts at 1
    from apps.orders.tests.svc import place

    place((stocked, 1), option="A", delivery="pickup", coupon_code="NATALE10", email="b@x.test")
    response = owner_client.post(
        url("coupon_edit", coupon_id=c.pk), edit_data(owner_client, c, max_uses="1")
    )
    assert response.status_code == 422
    assert "cannot be below the uses already made" in response.content.decode()


def test_edit_unknown_id_is_404(owner_client):
    reauth(owner_client)
    assert owner_client.get(url("coupon_edit", coupon_id=0)).status_code == 404
    assert owner_client.get(url("coupon_resume", coupon_id=0)).status_code == 404


def test_edit_refuses_a_foreign_token_and_a_missing_loaded_at(owner_client, make_coupon):
    c = make_coupon("NATALE10")
    reauth(owner_client)
    data = edit_data(owner_client, c, name="Hack")
    bad = owner_client.post(
        url("coupon_edit", coupon_id=c.pk), {**data, "issued": formage.issue("coupon", "new")}
    )
    assert bad.status_code == 422
    nostamp = owner_client.post(
        url("coupon_edit", coupon_id=c.pk), edit_data(owner_client, c, loaded_at="")
    )
    assert nostamp.status_code == 422
    c.refresh_from_db()
    assert c.name != "Hack"


# --- Pause, Resume, End now --------------------------------------------------------------------
def test_pause_and_end_are_plain_owner_posts(owner_client, make_coupon):
    c = make_coupon("NATALE10")
    stale(owner_client)  # no password is needed
    r = owner_client.post(url("coupon_pause", coupon_id=c.pk))
    assert r.status_code == 303 and Coupon.objects.get(pk=c.pk).status == "paused"
    assert ActivityLog.objects.filter(action="marketing.coupon.paused").count() == 1
    r = owner_client.post(url("coupon_end", coupon_id=c.pk))
    assert r.status_code == 303 and Coupon.objects.get(pk=c.pk).ends_at is not None
    assert owner_client.get(url("coupon_pause", coupon_id=c.pk)).status_code == 405
    assert owner_client.post(url("coupon_pause", coupon_id=0)).status_code == 404


def test_end_now_before_the_start_is_refused_with_a_message(owner_client, make_coupon):
    c = make_coupon("SOON5", starts_at=timezone.now() + timedelta(days=2))
    r = owner_client.post(url("coupon_end", coupon_id=c.pk))
    assert r.status_code == 303
    assert Coupon.objects.get(pk=c.pk).ends_at is None
    assert "has not started yet" in " ".join(follow_messages(owner_client, r))


def test_resume_is_a_confirm_page_behind_the_password(owner_client, owner, make_coupon):
    c = make_coupon("NATALE10")
    svc.pause(c.pk, actor=owner)
    reauth(owner_client)
    page = owner_client.get(url("coupon_resume", coupon_id=c.pk))
    assert page.status_code == 200 and "NATALE10" in page.content.decode()
    token = page.context["issued"]
    refused = owner_client.post(url("coupon_resume", coupon_id=c.pk), {"issued": "junk"})
    assert refused.status_code == 422 and Coupon.objects.get(pk=c.pk).status == "paused"
    done = owner_client.post(url("coupon_resume", coupon_id=c.pk), {"issued": token})
    assert done.status_code == 303 and Coupon.objects.get(pk=c.pk).status == "active"
    assert ActivityLog.objects.filter(action="marketing.coupon.resumed").count() == 1


# --- preview, generator, picker (CT13) ---------------------------------------------------------
def test_preview_renders_the_storefront_partial_in_both_languages_and_writes_nothing(
    owner_client, django_assert_max_num_queries
):
    before = (Coupon.objects.count(), ActivityLog.objects.count())
    response = owner_client.post(
        url("coupon_preview"), post_data(text_it="Dieci per cento", text_en="Ten percent")
    )
    html = response.content.decode()
    assert response.status_code == 200 and 'class="coupon-line coupon-line--applied"' in html
    assert html.count("coupon-line--applied") == 2  # IT and EN
    assert "-€6.00" in html and "Dieci per cento" in html and "Ten percent" in html
    assert "Sample cart: €60.00" in html and "After the code:" in html and "€54.00" in html
    assert (Coupon.objects.count(), ActivityLog.objects.count()) == before


def test_preview_sample_total_and_errors(owner_client):
    html = owner_client.post(
        url("coupon_preview"), post_data(sample_subtotal="200")
    ).content.decode()
    assert "-€20.00" in html and "Sample cart: €200.00" in html
    junk = owner_client.post(
        url("coupon_preview"), post_data(sample_subtotal="abc")
    ).content.decode()
    assert "Sample cart: €60.00" in junk
    bad = owner_client.post(url("coupon_preview"), post_data(value="500"))
    assert "between 0.01 and 100" in bad.content.decode() and bad.status_code == 200
    shape = owner_client.post(url("coupon_preview"), post_data(value="abc")).content.decode()
    assert "coupon-line" not in shape and "cp-pv-errors" in shape
    free = owner_client.post(
        url("coupon_preview"), post_data(kind="free_shipping", value="", sample_subtotal="10")
    ).content.decode()
    assert "coupon-line--applied" in free and "Free shipping" in free
    assert "nothing to waive" not in free.lower()
    over = owner_client.post(
        url("coupon_preview"), post_data(kind="free_shipping", value="")
    ).content.decode()
    assert "no shipping charge to waive" in over  # a cart over the free-shipping limit


def test_preview_ignores_dates_status_and_recipients(owner_client):
    html = owner_client.post(
        url("coupon_preview"),
        post_data(
            status="paused",
            starts_at=(timezone.now() + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M"),
            personal="on",
        ),
    ).content.decode()
    assert "coupon-line--applied" in html


def test_generate_code_returns_a_fresh_code_field(owner_client):
    html = owner_client.get(url("coupon_generate_code")).content.decode()
    code = re.search(r'name="code" id="id_code" value="([^"]*)"', html).group(1)
    assert re.fullmatch(r"[0-9A-Z]{8}", code) and 'id="cp-code-field"' in html


def test_product_picker_search_keeps_chosen_and_caps_at_twenty(owner_client, make_product, variant):
    for i in range(25):
        make_product(f"Candela {i:02d}")
    chosen = variant.product
    response = owner_client.get(
        url("coupon_products"),
        {"q": "Candela", "target": "exclude", "exclude_products": [chosen.pk]},
    )
    html = response.content.decode()
    assert html.count('name="exclude_products"') == 21  # 20 matches + the chosen chip
    assert f'value="{chosen.pk}" checked' in html
    assert 'id="cp-picks-exclude"' in html and 'form="cp-nobody"' in html
    assert "Search a product by name" not in html
    none = owner_client.get(url("coupon_products"), {"q": "zzzz"}).content.decode()
    assert "Search a product by name" in none and 'id="cp-picks-include"' in none


# --- menu, labels, i18n of routes (D20, D23) ---------------------------------------------------
def test_menu_coupons_visible_to_staff_and_new_coupon_owner_only(client, make_user):
    items = {i.key: i for i in menu.all_items()}
    assert items["coupons"].roles == menu.ALL and items["coupons"].url == "/portal/coupons/"
    assert items["new-coupon"].roles == menu.OWNER_ONLY
    assert items["new-coupon"].url == "/portal/coupons/new/"
    client.force_login(make_user("st@example.test", "staff"))
    html = client.get("/portal/").content.decode()
    assert 'href="/portal/coupons/"' in html and 'href="/portal/coupons/new/"' not in html
    client.force_login(make_user("ow@example.test", "owner"))
    html = client.get("/portal/").content.decode()
    assert 'href="/portal/coupons/"' in html and 'href="/portal/coupons/new/"' in html


def test_coupon_routes_are_real_pages_not_the_section_stub():
    from django.urls import resolve

    for path in ("/portal/coupons/", "/portal/coupons/new/", "/portal/coupons/7/"):
        match = resolve(path)
        assert match.url_name != "section" and not getattr(match.func, "placeholder", False)
    assert resolve("/portal/coupons/per-page/").url_name == "coupons_per_page_pref"
    assert resolve("/portal/coupons/NR-2026-000123/".replace("NR", "sorry/NR")).url_name == (
        "coupon_sorry"
    )


def test_activity_log_has_the_marketing_area_labels_and_a_coupon_link(
    owner_client, owner, make_coupon
):
    c = make_coupon("NATALE10")
    svc.pause(c.pk, actor=owner)
    svc.resume(c.pk, actor=owner)
    html = owner_client.get(reverse("portal:activity_log")).content.decode()
    assert "Coupon created" in html and "Coupon paused" in html and "Coupon resumed" in html
    assert url("coupon_detail", coupon_id=c.pk) in html and "NATALE10" in html
    by_area = owner_client.get(
        reverse("portal:activity_log"), {"area": "marketing"}
    ).content.decode()
    assert "Coupon created" in by_area
    assert ">Marketing<" in by_area
    ActivityLog.objects.create(
        action="marketing.coupon.ended", object_type="marketing.coupon", object_id="999999"
    )
    assert "Coupon #999999" in owner_client.get(reverse("portal:activity_log")).content.decode()


def test_activity_rows_never_hold_recipient_emails(owner, make_coupon):
    make_coupon("MARIA-ONLY", personal=True, recipients=("maria@example.test",))
    assert "example.test" not in str(list(ActivityLog.objects.values_list("data", flat=True)))
