"""Damaged-stock screens (plan-004 Build B, F9): staff see quantities only, every action is
owner-only, each action is a confirm page with a stale stamp (409) and 422 with typed values."""

import json
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.stock.models import DamagedLot, StockMovement, SupplierCredit, VariantStock
from apps.stock.services.damaged import mark_damaged, write_off
from apps.stock.tests.reservation_helpers import hold_stock

from .stock_fixtures import *  # noqa: F403
from .stock_fixtures import COST

pytestmark = pytest.mark.django_db

LIST = "/portal/damaged/"
NEW = "/portal/damaged/new/"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)


@pytest.fixture
def damaged(owner, variant, receive) -> DamagedLot:
    """Two units of Rosa (cost 17.31) marked damaged; 3 stay on the shelf."""
    receive(owner, (variant, 5, COST))
    return mark_damaged(
        actor=owner, variant_id=variant.pk, qty=2, expected_on_hand=5, note="Dropped in the van"
    )[0]


def url(lot, action) -> str:
    return f"/portal/damaged/{lot.pk}/{action}/"


def counters(variant) -> tuple[int, int]:
    s = VariantStock.objects.get(pk=variant.pk)
    return s.on_hand, s.damaged


def act(lot, **fields) -> dict:
    data = {"qty": "1", "expected_qty_left": str(DamagedLot.objects.get(pk=lot.pk).qty_left)}
    data.update({"note": "Checked by the owner"} | fields)
    return data


# ---- role matrix --------------------------------------------------------------------------------


def test_anonymous_goes_to_login(client, damaged):
    for path in (LIST, NEW, url(damaged, "write-off")):
        response = client.get(path)
        assert response.status_code == 302 and "/accounts/login/" in response["Location"], path


def test_customer_gets_403(customer_client, damaged):
    for path in (LIST, NEW, url(damaged, "repair")):
        assert customer_client.get(path).status_code == 403, path


def test_staff_may_open_the_list_but_no_action(staff_client, damaged, variant):
    assert staff_client.get(LIST).status_code == 200
    for path in (NEW, url(damaged, "write-off"), url(damaged, "repair")):
        assert staff_client.get(path).status_code == 403, path
    for action in ("write-off", "repair"):
        assert staff_client.post(url(damaged, action), act(damaged)).status_code == 403
    assert staff_client.post(NEW, {"variant": variant.pk, "qty": "1"}).status_code == 403
    assert counters(variant) == (3, 2)
    assert DamagedLot.objects.get(pk=damaged.pk).qty_left == 2


def test_menu_item_is_real_and_visible_to_both(owner_client, staff_client):
    from apps.portal import menu

    item = next(i for i in menu.all_items() if i.key == "damaged")
    assert item.url == "/portal/damaged/"
    assert set(item.roles) == {"owner", "staff"}
    assert 'href="/portal/damaged/"' in staff_client.get("/portal/").content.decode()


# ---- staff list: quantities only ----------------------------------------------------------------


def test_staff_list_has_no_money_and_no_actions(staff_client, damaged):
    html = staff_client.get(LIST).content.decode()
    assert "Rosa" in html and ">2<" in html
    assert "€" not in html
    assert COST not in html and "17.3" not in html
    assert "at risk" not in html.lower()
    for hidden in ("Write off", "Repair", "To supplier", "Mark damaged", "/write-off/"):
        assert hidden not in html, hidden
    assert "Dropped in the van" not in html  # the note stays on owner screens


@pytest.mark.usefixtures("strict_templates")
def test_staff_pages_render_clean(staff_client, damaged):
    for path in (LIST, LIST + "?page=1", LIST + "?page=99"):
        html = staff_client.get(path).content.decode()
        assert "INVALID" not in html, path
        assert COST not in html, path


def test_owner_list_shows_cost_at_risk_and_the_two_actions(owner_client, damaged):
    html = owner_client.get(LIST).content.decode()
    assert "€34.62" in html  # 2 x 17.31, in the header and on the row
    assert html.count("€34.62") >= 2
    for action in ("write-off", "repair"):
        assert f"/portal/damaged/{damaged.pk}/{action}/" in html
    assert "/supplier/" not in html and "To supplier" not in html
    assert "Mark damaged" in html


def test_cards_search_and_source_filter(owner_client, staff_client, damaged):
    """One card per source with its count; a tap and the search narrow the list. Staff get the
    cards without the owner's amount."""
    card = re.compile(r'<a class="s-stat is-(\w+)[^"]*".*?<strong class="s-stat-n">(\d+)<', re.S)
    row = '<li class="s-row s-drow">'
    html = owner_client.get(LIST).content.decode()
    assert dict(card.findall(html)) == {"all": "1", "stock": "1", "return": "0"}
    assert owner_client.get(LIST, {"source": "stock"}).content.decode().count(row) == 1
    assert owner_client.get(LIST, {"source": "return"}).content.decode().count(row) == 0
    assert owner_client.get(LIST, {"q": "zzz-nothing"}).content.decode().count(row) == 0
    staff = staff_client.get(LIST).content.decode()
    assert dict(card.findall(staff)) == {"all": "1", "stock": "1", "return": "0"}
    assert "is-value" not in staff and "€" not in staff


def test_empty_list(owner_client, staff_client):
    assert "No damaged stock" in owner_client.get(LIST).content.decode()
    assert "No damaged stock" in staff_client.get(LIST).content.decode()


def test_emptied_lots_leave_the_list(owner_client, owner, damaged):
    write_off(damaged.pk, actor=owner, qty=2, expected_qty_left=2, note="All of it")
    assert "No damaged stock" in owner_client.get(LIST).content.decode()


# ---- mark damaged -------------------------------------------------------------------------------


def test_mark_form_and_flow(owner_client, owner, variant, receive):
    receive(owner, (variant, 5, COST))
    assert "Choose a product" in owner_client.get(NEW).content.decode()
    html = owner_client.get(f"{NEW}?variant={variant.pk}").content.decode()
    assert 'id="damaged-form"' in html and 'name="expected_on_hand"' in html
    response = owner_client.post(
        NEW,
        {
            "variant": variant.pk,
            "expected_on_hand": "5",
            "qty": "2",
            "note": "Crushed in transit",
        },
    )
    assert response.status_code == 302 and response["Location"] == LIST
    assert counters(variant) == (3, 2)
    lot = DamagedLot.objects.get()
    assert (lot.qty_in, str(lot.unit_cost)) == (2, COST)


def test_mark_stale_422_and_short(owner_client, owner, variant, receive):
    receive(owner, (variant, 5, COST))
    base = {"variant": variant.pk, "expected_on_hand": "5", "qty": "1", "note": "Typed note"}
    stale = owner_client.post(NEW, base | {"expected_on_hand": "7"})
    assert stale.status_code == 409
    assert "The stock changed since you opened this." in stale.content.decode()
    assert "Typed note" in stale.content.decode()
    bad = owner_client.post(NEW, base | {"qty": "0", "note": "x"})
    assert bad.status_code == 422
    html = bad.content.decode()
    assert "Enter a quantity from 1 to 99,999." in html and "Write a note of 3 to 300" in html
    hold_stock(variant, 4)
    short = owner_client.post(NEW, base | {"qty": "3"})
    assert short.status_code == 409 and "Only 1 unit is free to take." in short.content.decode()
    assert counters(variant) == (5, 0)
    assert owner_client.post(NEW, {"qty": "1"}).status_code == 422  # no variant


# ---- write off / repair -----------------------------------------------------------


def test_confirm_pages_show_the_lot(owner_client, damaged):
    for action, title in (("write-off", "Write off"), ("repair", "Repair")):
        html = owner_client.get(url(damaged, action)).content.decode()
        assert title in html and "€17.31" in html and "€34.62" in html
        assert 'name="expected_qty_left"' in html and 'name="note"' in html
        assert 'name="credit_amount"' not in html and 'name="supplier"' not in html


def test_write_off(owner_client, damaged, variant):
    response = owner_client.post(url(damaged, "write-off"), act(damaged, qty="2"))
    assert response.status_code == 302 and response["Location"] == LIST
    assert counters(variant) == (3, 0)
    assert StockMovement.objects.filter(kind="write_off").count() == 1
    assert DamagedLot.objects.get(pk=damaged.pk).qty_left == 0


def test_repair_goes_back_into_the_origin_lot(owner_client, damaged, variant):
    response = owner_client.post(url(damaged, "repair"), act(damaged, qty="1"))
    assert response.status_code == 302
    assert counters(variant) == (4, 1)
    damaged.lot.refresh_from_db()
    assert damaged.lot.qty_left == 4


def test_to_supplier_action_is_gone(owner_client, damaged, variant, supplier):
    assert owner_client.get(url(damaged, "supplier")).status_code == 404
    response = owner_client.post(
        url(damaged, "supplier"),
        act(damaged, qty="2", supplier=str(supplier.pk), credit_amount="30,00"),
    )
    assert response.status_code == 404
    assert counters(variant) == (3, 2)
    assert not SupplierCredit.objects.exists()


def test_old_supplier_return_still_reads_in_the_stock_history(
    owner_client, damaged, variant, supplier
):
    import uuid

    credit = SupplierCredit.objects.create(supplier=supplier, amount="5.00")
    StockMovement.objects.create(
        variant=variant,
        kind="supplier_return",
        on_hand_delta=0,
        damaged_delta=-1,
        batch=uuid.uuid4(),
        damaged_lot=damaged,
        supplier_credit=credit,
        reason="supplier",
        note="old return",
    )
    response = owner_client.get(f"/portal/stock/v/{variant.pk}/movements/")
    assert response.status_code == 200
    assert "Returned to supplier" in response.content.decode()


@pytest.mark.parametrize("action", ["write-off", "repair"])
def test_stale_stamp_is_409_and_nothing_changes(owner_client, damaged, variant, action):
    data = act(damaged, qty="1", note="Typed note") | {"expected_qty_left": "9"}
    response = owner_client.post(url(damaged, action), data)
    assert response.status_code == 409
    html = response.content.decode()
    assert "The damaged stock changed since you opened this." in html
    assert "Nothing was saved." in html and "Typed note" in html
    assert counters(variant) == (3, 2)


@pytest.mark.parametrize(("action", "expected"), [("write-off", (3, 0)), ("repair", (5, 0))])
def test_double_submit_does_not_write_twice(owner_client, damaged, variant, action, expected):
    data = act(damaged, qty="2")
    assert owner_client.post(url(damaged, action), data).status_code == 302
    again = owner_client.post(url(damaged, action), data)
    # the lot is empty now: back to the list with a message, never a second write
    assert again.status_code == 302 and again["Location"] == LIST
    assert counters(variant) == expected


def test_qty_above_left_and_bad_values_are_422_with_values_kept(owner_client, damaged, variant):
    over = owner_client.post(url(damaged, "write-off"), act(damaged, qty="3", note="Typed note"))
    assert over.status_code == 422
    assert "More units than are left in this damaged lot." in over.content.decode()
    assert "Typed note" in over.content.decode()
    for bad in (act(damaged, qty="0"), act(damaged, qty="abc"), act(damaged, note="")):
        assert owner_client.post(url(damaged, "write-off"), bad).status_code == 422
    junk = act(damaged) | {"expected_qty_left": "x"}
    assert owner_client.post(url(damaged, "write-off"), junk).status_code == 422
    assert counters(variant) == (3, 2)


def test_unknown_lot_or_action_is_404(owner_client, damaged):
    assert owner_client.get("/portal/damaged/999999/write-off/").status_code == 404
    assert owner_client.get(url(damaged, "explode")).status_code == 404
    assert owner_client.post(url(damaged, "explode"), act(damaged)).status_code == 404


# ---- strict templates, CSP, queries -------------------------------------------------------------


@pytest.mark.usefixtures("strict_templates")
def test_owner_pages_render_clean(owner_client, damaged, variant):
    pages = [
        LIST,
        NEW,
        f"{NEW}?variant={variant.pk}",
        url(damaged, "write-off"),
        url(damaged, "repair"),
    ]
    for path in pages:
        response = owner_client.get(path)
        assert response.status_code == 200, path
        html = response.content.decode()
        assert "INVALID" not in html, path
        assert not INLINE_SCRIPT.search(html), path
        assert not STYLE_ATTR.search(html), path
        assert "hx-on" not in html, path
        assert not re.search(r"<button(?![^>]*\btype=)", html), path


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_list_queries_do_not_grow_with_rows(request, who, owner, make_product, receive):
    client = request.getfixturevalue(who)
    first = make_product("Uno").variants.get()
    receive(owner, (first, 3, "1.00"))
    mark_damaged(actor=owner, variant_id=first.pk, qty=1, expected_on_hand=3, note="First one")
    with CaptureQueriesContext(connection) as small:
        assert client.get(LIST).status_code == 200
    for i in range(8):
        v = make_product(f"Item {i}").variants.get()
        receive(owner, (v, 3, "1.00"))
        mark_damaged(actor=owner, variant_id=v.pk, qty=1, expected_on_hand=3, note="More ones")
    with CaptureQueriesContext(connection) as big:
        assert client.get(LIST).status_code == 200
    assert len(big) == len(small) <= 12


def test_action_page_query_cap(owner_client, damaged, django_assert_max_num_queries):
    with django_assert_max_num_queries(12):
        assert owner_client.get(url(damaged, "repair")).status_code == 200
    with django_assert_max_num_queries(16):
        assert owner_client.get(f"{NEW}?variant={damaged.variant_id}").status_code == 200


def test_replayed_mark_damaged_form_says_already_saved(owner_client, owner, variant, receive):
    import uuid

    from django.contrib.messages import get_messages

    receive(owner, (variant, 5, COST))
    form = {
        "variant": str(variant.pk),
        "expected_on_hand": "5",
        "batch": str(uuid.uuid4()),
        "qty": "2",
        "note": "Dropped in the van",
    }
    assert owner_client.post(NEW, form).status_code == 302
    owner_client.post(
        f"/portal/damaged/{DamagedLot.objects.get().pk}/repair/",
        {"qty": "2", "expected_qty_left": "2", "note": "Repaired by hand"},
    )
    assert counters(variant) == (5, 0)
    replay = owner_client.post(NEW, form)
    assert replay.status_code == 302
    assert [str(m) for m in get_messages(replay.wsgi_request)][-1] == "Already saved."
    assert counters(variant) == (5, 0) and DamagedLot.objects.count() == 1


# ---- write off / repair in the list's dialog ----------------------------------------------------

HX = {"HTTP_HX_REQUEST": "true"}


def behind(query: str = "", path: str = LIST) -> dict[str, str]:
    return HX | {"HTTP_HX_CURRENT_URL": f"http://testserver{path}{query}"}


def went_to(response) -> str:
    assert response.status_code == 204
    return json.loads(response["HX-Location"])["path"]


@pytest.mark.usefixtures("strict_templates")
@pytest.mark.parametrize("action", ["write-off", "repair"])
def test_dialog_gives_the_form_only(owner_client, damaged, action):
    html = owner_client.get(LIST).content.decode()
    assert f'hx-get="{url(damaged, action)}?modal=1"' in html and 'id="pe-modal"' in html
    response = owner_client.get(f"{url(damaged, action)}?modal=1", **HX)
    html = response.content.decode()
    assert response.status_code == 200 and "<html" not in html and "INVALID" not in html
    assert f'hx-post="{url(damaged, action)}?modal=1"' in html
    assert 'data-da-max="2"' in html and 'data-da-cents="1731"' in html and "€34.62" in html
    assert not STYLE_ATTR.search(html) and not re.search(r"<button(?![^>]*\btype=)", html)
    # without htmx (a new tab) the same address is the full page
    assert "<html" in owner_client.get(f"{url(damaged, action)}?modal=1").content.decode()


@pytest.mark.parametrize(("action", "after"), [("write-off", (3, 1)), ("repair", (4, 1))])
def test_dialog_save_returns_to_the_same_search(owner_client, damaged, variant, action, after):
    address = f"{url(damaged, action)}?modal=1"
    response = owner_client.post(address, act(damaged), **behind("?q=rosa&page=1"))
    assert went_to(response) == f"{LIST}?q=rosa&page=1"
    assert counters(variant) == after


@pytest.mark.parametrize("path", ["/portal/orders/", "//evil.example/", "/portal/damaged/new/"])
def test_dialog_save_never_leads_to_another_page(owner_client, damaged, path):
    address = f"{url(damaged, 'repair')}?modal=1"
    response = owner_client.post(address, act(damaged), **behind("?q=x", path))
    assert went_to(response) == LIST


def test_dialog_keeps_a_refused_form(owner_client, damaged, variant):
    address = f"{url(damaged, 'write-off')}?modal=1"
    bad = owner_client.post(address, act(damaged, qty="3", note="Typed note"), **HX)
    html = bad.content.decode()
    assert bad.status_code == 422 and "<html" not in html and "Typed note" in html
    assert "More units than are left in this damaged lot." in html
    stale = owner_client.post(address, act(damaged) | {"expected_qty_left": "9"}, **HX)
    html = stale.content.decode()
    assert stale.status_code == 409 and "Nothing was saved." in html
    assert f'hx-get="{address}"' in html  # Reload stays in the dialog
    assert counters(variant) == (3, 2)


def test_dialog_of_an_emptied_lot_goes_back_to_the_list(owner_client, owner, damaged, variant):
    write_off(damaged.pk, actor=owner, qty=2, expected_qty_left=2, note="All of it")
    address = f"{url(damaged, 'repair')}?modal=1"
    assert went_to(owner_client.get(address, **behind())) == LIST
    data = {"qty": "1", "expected_qty_left": "2", "note": "Too late"}
    assert went_to(owner_client.post(address, data, **behind())) == LIST
    assert counters(variant) == (3, 0)
    assert owner_client.get("/portal/damaged/999999/repair/?modal=1", **HX).status_code == 404


def test_dialog_is_owner_only(staff_client, damaged, variant):
    for action in ("write-off", "repair"):
        address = f"{url(damaged, action)}?modal=1"
        assert staff_client.get(address, **HX).status_code == 403
        assert staff_client.post(address, act(damaged), **HX).status_code == 403
    assert counters(variant) == (3, 2)
    assert "pe-modal-body" not in staff_client.get(LIST).content.decode().split("<template")[0]
