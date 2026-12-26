"""Adjustment screens (plan-004 Build B, F8): role matrix, the three modes, stale 409, 422 with the
typed values kept, the picker, strict-template rendering and query caps."""

import re
import uuid
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.audit.models import ActivityLog
from apps.stock.models import StockLot, StockMovement, SupplierCredit, VariantStock
from apps.stock.services.adjustments import adjust_stock
from apps.stock.tests.reservation_helpers import hold_stock

from .stock_fixtures import *  # noqa: F403
from .stock_fixtures import COST

pytestmark = pytest.mark.django_db

LIST = "/portal/adjustments/"
NEW = "/portal/adjustments/new/"
PICK = "/portal/stock/pick/"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)


def form_url(variant) -> str:
    return f"{NEW}?variant={variant.pk}"


def on_hand(variant) -> int:
    return VariantStock.objects.get(pk=variant.pk).on_hand


def post(variant, mode, **fields) -> dict:
    data = {
        "variant": str(variant.pk),
        "expected_on_hand": str(on_hand(variant)),
        "mode": mode,
        "note": "Counted on the shelf",
    }
    data.update(fields)
    return data


# ---- role matrix --------------------------------------------------------------------------------


@pytest.mark.parametrize("path", [LIST, NEW, PICK + "?to=adjust&q=ro"])
def test_anonymous_goes_to_login(client, path):
    response = client.get(path)
    assert response.status_code == 302
    assert "/accounts/login/" in response["Location"]


@pytest.mark.parametrize("path", [LIST, NEW, PICK + "?to=adjust&q=ro"])
@pytest.mark.parametrize("who", ["staff_client", "customer_client"])
def test_staff_and_customer_get_403(request, who, path):
    assert request.getfixturevalue(who).get(path).status_code == 403


def test_staff_post_is_403_and_changes_nothing(staff_client, owner, variant, receive):
    receive(owner, (variant, 5, COST))
    response = staff_client.post(NEW, post(variant, "remove", qty="1", reason="gift"))
    assert response.status_code == 403
    assert on_hand(variant) == 5


@pytest.mark.parametrize("path", [LIST, NEW])
def test_owner_pages_open(owner_client, path):
    assert owner_client.get(path).status_code == 200


def test_menu_items_and_owner_only(owner_client, staff_client):
    from apps.portal import menu

    item = next(i for i in menu.all_items() if i.key == "adjustments")
    assert item.url == "/portal/adjustments/"
    assert item.roles == menu.OWNER_ONLY
    assert 'href="/portal/adjustments/"' in owner_client.get("/portal/").content.decode()
    assert 'href="/portal/adjustments/"' not in staff_client.get("/portal/").content.decode()


def test_per_page_pref_for_adjustments_is_owner_only(owner_client, staff_client):
    url = "/portal/stock/per-page/"
    data = {"key": "adjustments", "per_page": "50", "next": LIST}
    assert staff_client.post(url, data).status_code == 400
    response = owner_client.post(url, data)
    assert response.status_code == 302 and response["Location"] == LIST


# ---- picker -------------------------------------------------------------------------------------


def test_picker_finds_variants_as_links(owner_client, variant, multi_variants):
    html = owner_client.get(PICK, {"to": "adjust", "q": "ros"}).content.decode()
    assert f'href="{NEW}?variant={variant.pk}"' in html
    html = owner_client.get(PICK, {"to": "adjust", "q": "scat"}).content.decode()
    for v in multi_variants:
        assert f"?variant={v.pk}" in html
    assert (
        "Type 2 or more letters"
        in owner_client.get(PICK, {"to": "adjust", "q": "r"}).content.decode()
    )
    assert (
        "No product found"
        in owner_client.get(PICK, {"to": "adjust", "q": "zzzzz"}).content.decode()
    )
    assert owner_client.get(PICK, {"to": "nope", "q": "ro"}).status_code == 404


def test_picker_shows_each_variants_stock(owner_client, owner, variant, multi_variants, receive):
    """Owner 2026-12-23: the item-wise stock shows in the picker, before a product is chosen."""
    receive(owner, (variant, 7, COST))
    hold_stock(variant, 2)
    small, medium = multi_variants
    receive(owner, (small, 4, COST))
    html = owner_client.get(PICK, {"to": "adjust", "q": "ros"}).content.decode()
    stock = re.search(r'<span class="s-pick-stock">(.*?)</span></a>', html, re.S)
    assert stock, html
    assert "<b>7</b>" in stock.group(1) and "on hand" in stock.group(1)
    assert "2 reserved" in stock.group(1)
    html = owner_client.get(PICK, {"to": "damaged", "q": "scat"}).content.decode()
    chip = re.compile(r'\?variant=(\d+)">[^<]*<span class="s-vchip-n([^"]*)">(\d+)')
    chips = {int(v): (cls, int(n)) for v, cls, n in chip.findall(html)}
    assert chips[small.pk] == ("", 4), chips
    assert chips[medium.pk] == (" is-out", 0), chips  # never stocked: 0, marked as out


def test_new_without_variant_offers_the_picker(owner_client):
    html = owner_client.get(NEW).content.decode()
    assert "Choose a product" in html
    assert 'id="adjust-form"' not in html
    assert 'role="dialog"' in html and 'aria-modal="true"' in html


def test_unknown_variant_is_404(owner_client):
    assert owner_client.get(f"{NEW}?variant=999999").status_code == 404


def test_form_shows_numbers_modes_and_the_last_cost(owner_client, owner, variant, receive):
    receive(owner, (variant, 4, COST))
    html = owner_client.get(form_url(variant)).content.decode()
    assert 'id="adjust-form"' in html
    assert 'name="expected_on_hand"' in html and 'value="4"' in html
    for label in ("Count", "Add", "Remove"):
        assert label in html
    assert "Return to supplier" not in html
    assert 'value="supplier"' not in html and 'name="credit_amount"' not in html
    assert f"€{COST}" in html  # the last cost hint (owner page)
    assert f'value="{COST}"' in html  # unit cost prefilled
    # a note is always required: the field is there, and buttons are typed
    assert 'name="note"' in html
    assert not re.search(r"<button(?![^>]*\btype=)", html)


# ---- the four modes -----------------------------------------------------------------------------


def test_count_down(owner_client, owner, variant, receive):
    receive(owner, (variant, 5, COST))
    response = owner_client.post(NEW, post(variant, "count", counted="3"))
    assert response.status_code == 302 and response["Location"] == LIST
    assert on_hand(variant) == 3
    assert ActivityLog.objects.filter(action="stock.adjusted").count() == 1


def test_count_up_uses_the_cost_typed_or_the_latest(owner_client, owner, variant, receive):
    receive(owner, (variant, 2, COST))
    assert owner_client.post(NEW, post(variant, "count", counted="5")).status_code == 302
    lot = StockLot.objects.filter(variant=variant, source="adjustment").get()
    assert lot.qty_in == 3 and str(lot.unit_cost) == COST
    resp = owner_client.post(NEW, post(variant, "count", counted="6", unit_cost="1,50"))
    assert resp.status_code == 302
    assert str(StockLot.objects.filter(variant=variant, qty_in=1).get().unit_cost) == "1.50"


def test_count_equal_is_422_and_keeps_typed_values(owner_client, owner, variant, receive):
    receive(owner, (variant, 5, COST))
    response = owner_client.post(NEW, post(variant, "count", counted="5", note="Kept note"))
    assert response.status_code == 422
    html = response.content.decode()
    assert "The counted quantity equals the stock." in html
    assert 'value="5"' in html and "Kept note" in html
    assert on_hand(variant) == 5


def test_add_creates_a_lot_with_the_cost(owner_client, variant):
    response = owner_client.post(NEW, post(variant, "add", qty="4", unit_cost="2.50"))
    assert response.status_code == 302
    lot = StockLot.objects.get(variant=variant)
    assert (lot.qty_in, str(lot.unit_cost), lot.source) == (4, "2.50", "adjustment")


def test_add_without_cost_is_422(owner_client, variant):
    response = owner_client.post(NEW, post(variant, "add", qty="4"))
    assert response.status_code == 422
    assert "This field is required." in response.content.decode()
    assert not StockLot.objects.exists()


def test_money_with_three_decimals_or_thousands_is_refused(owner_client, variant):
    for bad in ("2.505", "1,240"):
        response = owner_client.post(NEW, post(variant, "add", qty="1", unit_cost=bad))
        assert response.status_code == 422, bad


def test_remove_with_reason(owner_client, owner, variant, receive):
    receive(owner, (variant, 5, COST))
    response = owner_client.post(NEW, post(variant, "remove", qty="2", reason="gift"))
    assert response.status_code == 302
    assert on_hand(variant) == 3
    move = StockMovement.objects.get(kind="adjust_out")
    assert move.reason == "gift" and move.note == "Counted on the shelf"


def test_remove_needs_reason_and_note(owner_client, owner, variant, receive):
    receive(owner, (variant, 5, COST))
    no_reason = owner_client.post(NEW, post(variant, "remove", qty="1"))
    assert no_reason.status_code == 422 and "Choose a reason." in no_reason.content.decode()
    no_note = owner_client.post(NEW, post(variant, "remove", qty="1", reason="lost", note="ab"))
    assert no_note.status_code == 422
    assert "Write a note of 3 to 300 characters." in no_note.content.decode()
    assert on_hand(variant) == 5


def test_remove_more_than_free_is_409_with_the_free_count(owner_client, owner, variant, receive):
    receive(owner, (variant, 3, COST))
    hold_stock(variant, 2)
    response = owner_client.post(NEW, post(variant, "remove", qty="2", reason="lost"))
    assert response.status_code == 409
    assert "Only 1 unit is free to take." in response.content.decode()
    assert on_hand(variant) == 3


def test_supplier_mode_is_refused_and_writes_nothing(
    owner_client, owner, variant, supplier, receive
):
    receive(owner, (variant, 4, "3.00"), supplier_id=supplier.pk)
    response = owner_client.post(
        NEW, post(variant, "supplier", qty="2", supplier=str(supplier.pk), credit_amount="5,50")
    )
    assert response.status_code == 422
    assert on_hand(variant) == 4
    assert not SupplierCredit.objects.exists()
    assert not StockMovement.objects.filter(kind="supplier_return").exists()


def test_old_supplier_rows_still_read_in_the_history(
    owner_client, owner, variant, supplier, receive
):
    receive(owner, (variant, 4, "3.00"), supplier_id=supplier.pk)
    lot = StockLot.objects.get(variant=variant)
    credit = SupplierCredit.objects.create(supplier=supplier, amount="6.00")
    StockMovement.objects.create(
        variant=variant,
        kind="supplier_return",
        on_hand_delta=-2,
        damaged_delta=0,
        batch=uuid.uuid4(),
        lot=lot,
        supplier_credit=credit,
        reason="supplier",
        note="old return",
    )
    html = owner_client.get(LIST).content.decode()
    assert "Returned to supplier" in html


# ---- stale / crafted posts ----------------------------------------------------------------------


def test_stale_expected_on_hand_is_409_with_values_kept(owner_client, owner, variant, receive):
    receive(owner, (variant, 5, COST))
    data = post(variant, "remove", qty="1", reason="gift", note="Typed note")
    data["expected_on_hand"] = "9"
    response = owner_client.post(NEW, data)
    assert response.status_code == 409
    html = response.content.decode()
    assert "The stock changed since you opened this." in html
    assert "Nothing was saved." in html and "Reload the latest version" in html
    assert "Typed note" in html
    assert on_hand(variant) == 5


def test_double_post_does_not_adjust_twice(owner_client, owner, variant, receive):
    receive(owner, (variant, 5, COST))
    data = post(variant, "remove", qty="1", reason="gift")
    assert owner_client.post(NEW, data).status_code == 302
    assert owner_client.post(NEW, data).status_code == 409  # same expected_on_hand
    assert on_hand(variant) == 4


def test_crafted_posts_are_422(owner_client, variant):
    assert owner_client.post(NEW, {"mode": "add"}).status_code == 422  # no variant
    bad = post(variant, "bogus")
    assert owner_client.post(NEW, bad).status_code == 422
    junk = post(variant, "add", qty="1e5", unit_cost="1")
    assert owner_client.post(NEW, junk).status_code == 422
    no_stamp = post(variant, "add", qty="1", unit_cost="1")
    no_stamp["expected_on_hand"] = "x"
    assert owner_client.post(NEW, no_stamp).status_code == 422


# ---- list ---------------------------------------------------------------------------------------


def test_list_shows_adjustments_grouped_by_batch(owner_client, owner, variant, receive):
    receive(owner, (variant, 3, COST))
    receive(owner, (variant, 3, "5.00"))
    adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode="remove",
        expected_on_hand=6,
        note="Gift for the florist",
        qty=4,
        reason="gift",
    )  # spans two lots: two movements, ONE row
    html = owner_client.get(LIST).content.decode()
    assert html.count("Gift for the florist") == 1
    assert "-4" in html and "Adjustment (out)" in html and "Gift" in html
    assert "Olga Owner" in html
    assert '<small class="s-now">Stock now 2</small>' in html  # 6 received, 4 given away


CARD = re.compile(r'class="s-stat is-(\w+)[^"]*".*?<strong class="s-stat-n">(\d+)<', re.S)
ROW = '<li class="s-row s-arow">'


def test_cards_count_what_each_filter_lists(owner_client, owner, variant, receive):
    """The cards (one aggregate over the grouped rows) match the list each card opens, a removal
    over two lots counts once, and the search narrows both."""
    receive(owner, (variant, 3, COST))
    receive(owner, (variant, 3, "5.00"))
    adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode="remove",
        expected_on_hand=6,
        note="Gift",
        qty=4,
        reason="gift",
    )  # two lots, one row
    adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode="add",
        expected_on_hand=2,
        note="Found",
        qty=1,
        unit_cost=Decimal(COST),
    )
    cards = dict(CARD.findall(owner_client.get(LIST).content.decode()))
    assert cards == {"all": "2", "added": "1", "removed": "1", "month": "2"}
    for show, n in (("added", 1), ("removed", 1), ("month", 2)):
        assert owner_client.get(LIST, {"show": show}).content.decode().count(ROW) == n, show
    found = owner_client.get(LIST, {"q": "zzz-nothing"}).content.decode()
    assert dict(CARD.findall(found))["all"] == "0" and "Nothing matches" in found
    assert owner_client.get(LIST, {"q": variant.sku}).content.decode().count(ROW) == 2


def test_empty_list(owner_client):
    assert "No adjustments yet" in owner_client.get(LIST).content.decode()


# ---- strict templates, CSP, queries -------------------------------------------------------------


@pytest.mark.usefixtures("strict_templates")
def test_pages_render_without_unresolved_variables(owner_client, owner, variant, supplier, receive):
    receive(owner, (variant, 5, COST), supplier_id=supplier.pk)
    adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode="add",
        expected_on_hand=5,
        note="Found",
        qty=1,
        unit_cost=Decimal("1.00"),
    )
    pages = [LIST, NEW, form_url(variant), PICK + "?to=adjust&q=ro", PICK + "?to=adjust&q="]
    for path in pages:
        response = owner_client.get(path)
        assert response.status_code == 200, path
        html = response.content.decode()
        assert "INVALID" not in html, path
        assert not INLINE_SCRIPT.search(html), path
        assert not STYLE_ATTR.search(html), path
        assert "hx-on" not in html, path
    bad = owner_client.post(NEW, post(variant, "add", qty="x"))
    assert bad.status_code == 422 and "INVALID" not in bad.content.decode()


def test_query_caps_do_not_grow_with_rows(owner_client, owner, variant, receive):
    receive(owner, (variant, 50, COST))

    def snapshot() -> int:
        with CaptureQueriesContext(connection) as ctx:
            assert owner_client.get(LIST).status_code == 200
        return len(ctx)

    on = on_hand(variant)
    adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode="remove",
        expected_on_hand=on,
        note="One",
        qty=1,
        reason="lost",
    )
    small = snapshot()
    for _ in range(12):
        adjust_stock(
            actor=owner,
            variant_id=variant.pk,
            mode="remove",
            expected_on_hand=on_hand(variant),
            note="More",
            qty=1,
            reason="lost",
        )
    assert snapshot() == small <= 12


def test_form_query_cap(owner_client, owner, variant, receive, django_assert_max_num_queries):
    receive(owner, (variant, 5, COST))
    with django_assert_max_num_queries(16):
        assert owner_client.get(form_url(variant)).status_code == 200
    with django_assert_max_num_queries(10):
        assert owner_client.get(NEW).status_code == 200


def test_other_iva_mode_cost_is_neither_shown_nor_prefilled(owner_client, owner, variant, receive):
    from apps.shop.models import ShopSettings

    receive(owner, (variant, 4, COST))
    row = ShopSettings.objects.get(pk=1)
    ShopSettings.objects.filter(pk=1).update(
        purchase_rates_include_vat=not row.purchase_rates_include_vat
    )
    html = owner_client.get(form_url(variant)).content.decode()
    assert f'value="{COST}"' not in html and f"€{COST}" not in html


def test_form_carries_a_batch_and_a_replay_says_already_saved(
    owner_client, owner, variant, receive
):
    import uuid

    from django.contrib.messages import get_messages

    receive(owner, (variant, 5, COST))
    html = owner_client.get(form_url(variant)).content.decode()
    assert re.search(r'name="batch"[^>]*value="[0-9a-f-]{36}"', html) or re.search(
        r'value="[0-9a-f-]{36}"[^>]*name="batch"', html
    )
    batch = str(uuid.uuid4())
    remove = post(variant, "remove", qty="2", reason="lost", batch=batch)
    assert owner_client.post(NEW, remove).status_code == 302
    owner_client.post(NEW, post(variant, "add", qty="2", unit_cost="1.00"))  # back to 5 (ABA)
    replay = owner_client.post(NEW, remove)
    assert replay.status_code == 302
    assert [str(m) for m in get_messages(replay.wsgi_request)][-1] == "Already saved."
    assert on_hand(variant) == 5
    assert StockMovement.objects.filter(batch=batch).count() == 1
