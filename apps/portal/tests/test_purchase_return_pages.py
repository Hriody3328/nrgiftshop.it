"""plan-021 R4a: the purchase-return pages (list, new, sheet, line, detail, void), owner only."""

import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.stock.models import PurchaseReturn, StockLot, Supplier, SupplierPayment, VariantStock
from apps.stock.tests.reservation_helpers import hold_stock
from apps.stock.tests.return_helpers import buy, item, make_return, refund

from .stock_fixtures import *  # noqa: F403

pytestmark = pytest.mark.django_db

D = Decimal
BASE = "/portal/purchase-returns/"
NEW = f"{BASE}new/"
LOTS = f"{BASE}lots/"
LINE = f"{BASE}line/"
OPTIONS = f"{BASE}suppliers/"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)


def detail(r) -> str:
    return f"{BASE}{r.pk}/"


def void(r) -> str:
    return f"{BASE}{r.pk}/void/"


def toasts(response) -> list[str]:
    return re.findall(r'<span class="p-toast-text">(.*?)</span>', response.content.decode(), re.S)


def post_data(of, lots, **over) -> dict:
    """What the return form posts: `lots` are (lot, qty) pairs; the rate is the lot's own."""
    for lot, _qty in lots:
        lot.refresh_from_db()
    data = {
        "entry_key": str(uuid.uuid4()),
        "supplier": str(of.pk),
        "date": timezone.localdate().isoformat(),
        "credit_ref": "",
        "note": "",
        "credit_total": "",
        "lot[]": [str(lot.pk) for lot, _q in lots],
        "qty[]": [str(q) for _lot, q in lots],
        "rate_seen[]": [f"{lot.unit_cost:.2f}" for lot, _q in lots],
    }
    data.update(over)
    return data


# ---- who may use it -----------------------------------------------------------------------------

ROUTES = [BASE, NEW, LOTS, OPTIONS, f"{LINE}?lot=1&supplier=1", f"{BASE}1/", f"{BASE}1/void/"]


@pytest.mark.parametrize("path", ROUTES)
def test_anonymous_redirects_and_staff_and_customers_are_refused(
    client, staff_client, customer_client, path
):
    response = client.get(path)
    assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    assert staff_client.get(path).status_code == 403
    assert customer_client.get(path).status_code == 403


def test_post_routes_refuse_staff(staff_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    assert staff_client.post(NEW, post_data(supplier, [(lot, 1)])).status_code == 403
    assert PurchaseReturn.objects.count() == 0
    ret = make_return(owner, supplier, item(lot, 1))
    assert staff_client.post(void(ret), {"reason": "no good"}).status_code == 403
    ret.refresh_from_db()
    assert ret.voided_at is None


def test_the_menu_item_is_for_the_owner_only(owner_client, staff_client):
    owner_html = owner_client.get("/portal/purchases/").content.decode()
    staff_html = staff_client.get("/portal/purchases/").content.decode()
    assert 'href="/portal/purchase-returns/"' in owner_html and "Purchase returns" in owner_html
    assert "purchase-returns" not in staff_html


# ---- the form -----------------------------------------------------------------------------------


def test_the_form_has_the_purchase_form_ids_and_return_markers(
    owner_client, owner, supplier, variant
):
    buy(owner, supplier, variant)
    response = owner_client.get(f"{NEW}?supplier={supplier.pk}")
    html = response.content.decode()
    assert response.status_code == 200
    for needle in (
        'id="purchase-form"',
        'id="pl-lines"',
        'id="pfind"',
        'id="supplier-select"',
        "data-purchase-form",
        "data-return",
        "data-totals",
        "data-credit-total",
        "data-credit-warn",
    ):
        assert needle in html
    assert f'<option value="{supplier.pk}" selected>' in html
    assert 'hx-include="#supplier-select"' in html and "hx-disinherit" in html
    assert "no-store" in response["Cache-Control"] and response["Referrer-Policy"] == "same-origin"
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)
    assert "stock.css" in html


def test_the_supplier_select_lists_only_suppliers_with_stock(
    owner_client, owner, supplier, variant
):
    empty = Supplier.objects.create(name="Vuoto Srl", created_by=owner)
    buy(owner, supplier, variant)
    html = owner_client.get(NEW).content.decode()
    # the page draws no supplier list: the dropdown loads it from the server, 20 at a time
    assert "Fiorita Srl" not in html and f'data-combo-src="{OPTIONS}"' in html
    assert "Choose the supplier first." in html  # nothing chosen: the sheet says so
    response = owner_client.get(OPTIONS)
    assert "no-store" in response["Cache-Control"]
    data = response.json()
    assert [r["name"] for r in data["results"]] == ["Fiorita Srl"]
    assert (data["page"], data["pages"], data["per_page"], data["total"]) == (1, 1, 20, 1)
    assert [r["name"] for r in owner_client.get(OPTIONS, {"q": "FIOR"}).json()["results"]] == [
        "Fiorita Srl"
    ]
    assert owner_client.get(OPTIONS, {"q": "vuoto"}).json()["total"] == 0
    # the supplier a form already chose stays in the list, stock or not
    kept = owner_client.get(OPTIONS, {"keep": str(empty.pk)}).json()
    assert [r["name"] for r in kept["results"]] == ["Fiorita Srl", "Vuoto Srl"]
    html = owner_client.get(NEW, {"supplier": str(supplier.pk)}).content.decode()
    assert f'<option value="{supplier.pk}" selected>Fiorita Srl</option>' in html
    assert f'data-combo-keep="{supplier.pk}"' in html
    html = owner_client.get(NEW, {"supplier": str(empty.pk)}).content.decode()
    assert "Vuoto Srl" not in html  # a supplier with nothing to return is not chosen from the link


def test_the_first_sheet_lists_the_chosen_suppliers_lots(owner_client, owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=6, cost="4.20")
    html = owner_client.get(f"{NEW}?supplier={supplier.pk}").content.decode()
    assert p.number in html and "€4.20" in html and "6 in stock" in html
    assert f'data-lot="{lot.pk}"' in html


# ---- the sheet and the line ---------------------------------------------------------------------


def test_the_sheet_fragment_lists_lots_under_each_product(owner_client, owner, supplier, variant):
    p1, lot1 = buy(owner, supplier, variant, qty=6, cost="4.20")
    p2, lot2 = buy(owner, supplier, variant, qty=3, cost="5.10")
    response = owner_client.get(LOTS, {"supplier": supplier.pk})
    html = response.content.decode()
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert html.count("Rosa") == 1  # one product, two lots under it
    assert p1.number in html and p2.number in html and "€5.10" in html and "3 in stock" in html
    assert f'data-lot="{lot1.pk}"' in html and f'data-lot="{lot2.pk}"' in html
    assert 'hx-target="#pl-lines"' in html


def test_the_sheet_fragment_searches_and_says_what_is_missing(
    owner_client, owner, supplier, variant, make_product
):
    tulip = make_product("Tulipano").variants.get()
    p1, _ = buy(owner, supplier, variant)
    buy(owner, supplier, tulip)
    by_name = owner_client.get(LOTS, {"supplier": supplier.pk, "q": "tulip"}).content.decode()
    assert "Tulipano" in by_name and "Rosa" not in by_name
    by_acq = owner_client.get(LOTS, {"supplier": supplier.pk, "q": p1.number}).content.decode()
    assert "Rosa" in by_acq and "Tulipano" not in by_acq
    assert (
        "No stock found."
        in owner_client.get(LOTS, {"supplier": supplier.pk, "q": "zzzz"}).content.decode()
    )
    assert (
        "Type 2 or more letters."
        in owner_client.get(LOTS, {"supplier": supplier.pk, "q": "r"}).content.decode()
    )
    assert "Choose the supplier first." in owner_client.get(LOTS, {"q": "ro"}).content.decode()
    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    empty = owner_client.get(LOTS, {"supplier": other.pk}).content.decode()
    assert "Nothing from this supplier is in stock." in empty and "data-lot=" not in empty


def test_the_line_fragment_posts_the_lot_and_its_rate(owner_client, owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=6, cost="4.20")
    response = owner_client.get(LINE, {"lot": lot.pk, "supplier": supplier.pk})
    html = response.content.decode()
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert f'name="lot[]" value="{lot.pk}"' in html and 'name="rate_seen[]" value="4.20"' in html
    assert "readonly" in html and 'data-lot-max="6"' in html and 'data-variant-free="6"' in html
    assert 'name="qty[]" value="1"' in html and p.number in html
    assert not INLINE_SCRIPT.search(html)


def test_the_line_fragment_is_404_for_a_lot_that_cannot_be_returned(
    owner_client, owner, supplier, variant
):
    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    _, lot = buy(owner, supplier, variant)
    assert owner_client.get(LINE, {"lot": lot.pk, "supplier": other.pk}).status_code == 404
    assert owner_client.get(LINE, {"lot": 999999, "supplier": supplier.pk}).status_code == 404
    assert owner_client.get(LINE, {"lot": lot.pk}).status_code == 404
    assert owner_client.get(LINE, {"supplier": supplier.pk}).status_code == 404
    hold_stock(variant, 5)  # every unit is reserved: nothing is free to return
    assert owner_client.get(LINE, {"lot": lot.pk, "supplier": supplier.pk}).status_code == 404


# ---- saving -------------------------------------------------------------------------------------


def test_saving_takes_stock_makes_credit_and_redirects_to_the_detail(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    response = owner_client.post(
        NEW, post_data(supplier, [(lot, 2)], credit_ref="CN-9"), follow=True
    )
    ret = PurchaseReturn.objects.get()
    assert response.redirect_chain[0][0] == detail(ret) and response.status_code == 200
    assert any(t.startswith(f"Saved {ret.number}: 1 line, 2 pcs") for t in toasts(response))
    lot.refresh_from_db()
    assert lot.qty_left == 3 and VariantStock.objects.get(variant=variant).on_hand == 3
    assert ret.credit_total == D("8.00") and ret.credit_ref == "CN-9"
    assert SupplierPayment.objects.get(purchase_return=ret).amount == D("8.00")
    assert ActivityLog.objects.filter(action="stock.return_created").count() == 1


def test_a_replayed_post_saves_nothing_twice(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    data = post_data(supplier, [(lot, 2)])
    owner_client.post(NEW, data)
    response = owner_client.post(NEW, data, follow=True)
    assert PurchaseReturn.objects.count() == 1
    assert "Already saved." in toasts(response)
    lot.refresh_from_db()
    assert lot.qty_left == 3


def test_a_typed_credit_total_far_above_the_lines_gets_a_warning(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    response = owner_client.post(
        NEW, post_data(supplier, [(lot, 2)], credit_total="20.00"), follow=True
    )
    assert PurchaseReturn.objects.get().credit_total == D("20.00")
    assert any("much more than the goods cost" in t for t in toasts(response))
    _, lot2 = buy(owner, supplier, variant, qty=5, cost="4.00")
    ok = owner_client.post(NEW, post_data(supplier, [(lot2, 2)], credit_total="9.00"), follow=True)
    assert not any("much more than the goods cost" in t for t in toasts(ok))


def test_an_excl_iva_lot_needs_the_credit_total(
    owner_client, owner, supplier, variant, shop_settings
):
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00", bill_total=D("24.40"))
    response = owner_client.post(NEW, post_data(supplier, [(lot, 2)]))
    assert response.status_code == 422
    html = response.content.decode()
    assert "Type the credit total" in html and 'id="supplier-select"' in html
    assert PurchaseReturn.objects.count() == 0
    done = owner_client.post(NEW, post_data(supplier, [(lot, 2)], credit_total="9.76"))
    assert done.status_code == 302


def test_a_422_keeps_the_lines_and_marks_the_fields(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    response = owner_client.post(NEW, post_data(supplier, [(lot, 0)], date=""))
    html = response.content.decode()
    assert response.status_code == 422
    assert f'name="lot[]" value="{lot.pk}"' in html and "Enter a quantity from 1 to 99,999." in html
    assert "Please check the fields marked in red." in html
    assert "no-store" in response["Cache-Control"] and response["Referrer-Policy"] == "same-origin"
    assert PurchaseReturn.objects.count() == 0


def test_more_than_the_lot_holds_is_a_line_error(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    response = owner_client.post(NEW, post_data(supplier, [(lot, 6)]))
    assert response.status_code == 422
    assert "Only 5 left in this lot." in response.content.decode()
    lot.refresh_from_db()
    assert lot.qty_left == 5


def test_no_lines_and_malformed_lists_are_422(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    assert owner_client.post(NEW, post_data(supplier, [])).status_code == 422
    broken = post_data(supplier, [(lot, 1)], **{"qty[]": ["1", "2"]})
    response = owner_client.post(NEW, broken)
    assert response.status_code == 422 and "The form is incomplete" in response.content.decode()
    no_supplier = owner_client.post(NEW, post_data(supplier, [(lot, 1)], supplier=""))
    assert no_supplier.status_code == 422 and "Choose a supplier." in no_supplier.content.decode()


def test_another_suppliers_lot_and_an_unknown_supplier(owner_client, owner, supplier, variant):
    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    _, lot = buy(owner, other, variant)
    mixed = owner_client.post(NEW, post_data(supplier, [(lot, 1)]))
    assert mixed.status_code == 422 and "Choose stock of this supplier." in mixed.content.decode()
    assert (
        owner_client.post(NEW, post_data(supplier, [(lot, 1)], supplier="999999")).status_code
        == 404
    )


def test_a_stale_rate_is_409_with_a_new_key_and_the_current_rate(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    data = post_data(supplier, [(lot, 2)], **{"rate_seen[]": ["3.00"]})
    response = owner_client.post(NEW, data)
    html = response.content.decode()
    assert response.status_code == 409
    assert "A rate changed: check the marked lines, then save." in html
    assert "Rate changed: was €3.00, now €4.00." in html  # the line says what moved
    assert 'name="rate_seen[]" value="4.00"' in html  # what the lot really costs
    assert data["entry_key"] not in html  # a new key: the refused one is not reused
    assert PurchaseReturn.objects.count() == 0


def test_reserved_units_are_409(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    hold_stock(variant, 4)
    response = owner_client.post(NEW, post_data(supplier, [(lot, 3)]))
    assert response.status_code == 409 and "units are reserved" in response.content.decode()
    assert PurchaseReturn.objects.count() == 0


def test_another_users_entry_key_is_409(owner_client, owner, supplier, variant, make_user):
    _, lot = buy(owner, supplier, variant, qty=5)
    other = make_user("owner2@example.test", "owner")
    mine = make_return(other, supplier, item(lot, 1))
    taken = owner_client.post(NEW, post_data(supplier, [(lot, 1)], entry_key=str(mine.entry_key)))
    assert taken.status_code == 409 and "This entry was already used." in taken.content.decode()
    assert PurchaseReturn.objects.count() == 1


def test_a_lot_used_up_meanwhile_shows_the_line_as_unavailable(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=2)
    data = post_data(supplier, [(lot, 2)])
    make_return(owner, supplier, item(lot, 2))
    response = owner_client.post(NEW, data)
    assert response.status_code == 422
    assert "Stock not available" in response.content.decode()


# ---- list ---------------------------------------------------------------------------------------


def test_the_list_shows_returns_and_filters(owner_client, owner, supplier, variant):
    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    _, a = buy(owner, supplier, variant, qty=5)
    _, b = buy(owner, other, variant, qty=5, date=timezone.localdate() - timedelta(days=3))
    first = make_return(owner, supplier, item(a, 2), credit_ref="CN-AAA")
    second = make_return(owner, other, item(b, 1), date=timezone.localdate() - timedelta(days=1))
    from apps.stock.services.returns import void_return

    void_return(second.pk, actor=owner, reason="entered twice")
    response = owner_client.get(BASE)
    html = response.content.decode()
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert first.number in html and second.number in html and "CN-AAA" in html
    assert "1 line · 2 pcs" in html and "Voided" in html and "€8.00" in html
    only = owner_client.get(BASE, {"supplier": other.pk}).content.decode()
    assert second.number in only and first.number not in only
    live = owner_client.get(BASE, {"voided": "0"}).content.decode()
    assert first.number in live and second.number not in live
    gone = owner_client.get(BASE, {"voided": "1"}).content.decode()
    assert second.number in gone and first.number not in gone
    by_q = owner_client.get(BASE, {"q": first.number}).content.decode()
    assert first.number in by_q and second.number not in by_q
    assert "Nothing matches" in owner_client.get(BASE, {"q": "zzzz"}).content.decode()
    assert not INLINE_SCRIPT.search(html)


def test_the_empty_list_invites_a_first_return(owner_client):
    html = owner_client.get(BASE).content.decode()
    assert "No returns yet" in html and NEW in html


def test_the_list_query_count_does_not_grow_with_the_rows(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=20)
    make_return(owner, supplier, item(lot, 1))
    owner_client.get(BASE)  # warm caches (preferences, content types)
    with CaptureQueriesContext(connection) as one:
        owner_client.get(BASE)
    for _ in range(5):
        make_return(owner, supplier, item(lot, 1))
    with CaptureQueriesContext(connection) as many:
        owner_client.get(BASE)
    assert len(many) == len(one)


# ---- detail -------------------------------------------------------------------------------------


def test_the_detail_page_shows_lines_credit_and_history(owner_client, owner, supplier, variant):
    from apps.stock.tests.purchase_helpers import receive

    p, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 3), credit_ref="CN-1", note="damaged")
    new = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk, entry_key=uuid.uuid4())
    response = owner_client.get(detail(ret))
    html = response.content.decode()
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert ret.number in html and "Fiorita Srl" in html and "CN-1" in html and "damaged" in html
    assert p.number in html and "€4.00" in html and "€12.00" in html and "3 pcs" in html
    assert "Credit used on" in html and new.number in html and "€2.00" in html
    assert "Created: 1 line, 3 pcs" in html
    # each returned line is named with its pcs and rate (owner 2026-12-23)
    returned = re.search(r'<li class="s-hc is-return">(.*?)</li>', html, re.S)
    assert returned, html
    text = " ".join(re.sub(r"<[^>]+>", " ", returned.group(1)).split())
    assert text == f"Returned Rosa {variant.sku} 3 pcs at €4.00", text
    assert f"{BASE}{ret.pk}/void/" in html
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)


def test_a_boosted_request_gets_the_same_page(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    ret = make_return(owner, supplier, item(lot, 1))
    boosted = owner_client.get(detail(ret), HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true")
    assert boosted.status_code == 200 and ret.number in boosted.content.decode()


def test_a_voided_return_has_no_void_button_and_shows_the_reason(
    owner_client, owner, supplier, variant
):
    from apps.stock.services.returns import void_return

    _, lot = buy(owner, supplier, variant)
    ret = make_return(owner, supplier, item(lot, 1))
    void_return(ret.pk, actor=owner, reason="wrong lot chosen")
    html = owner_client.get(detail(ret)).content.decode()
    assert "wrong lot chosen" in html and "Voided" in html and "/void/" not in html
    assert owner_client.get(f"{BASE}999999/").status_code == 404


# ---- void ---------------------------------------------------------------------------------------


def test_the_void_page_lists_the_stock_back_and_the_purchases_due_again(
    owner_client, owner, supplier, variant
):
    from apps.stock.tests.purchase_helpers import receive

    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))
    new = receive(owner, (variant, 2, "6.00"), supplier_id=supplier.pk, entry_key=uuid.uuid4())
    response = owner_client.get(void(ret))
    html = response.content.decode()
    assert response.status_code == 200 and response["Referrer-Policy"] == "same-origin"
    assert "5 pcs back in" in html and "These purchases owe money again" in html
    assert new.number in html and "€12.00" in html
    assert 'name="reason"' in html


def test_voiding_puts_the_stock_back_and_reopens_the_purchases(
    owner_client, owner, supplier, variant
):
    from apps.stock.tests.purchase_helpers import receive

    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))
    new = receive(owner, (variant, 2, "6.00"), supplier_id=supplier.pk, entry_key=uuid.uuid4())
    assert new.pay_state == "paid"
    response = owner_client.post(void(ret), {"reason": "entered by mistake"}, follow=True)
    assert response.redirect_chain[0][0] == detail(ret)
    texts_ = toasts(response)
    assert "Return voided." in texts_ and "1 purchase owes money again." in texts_
    ret.refresh_from_db()
    new.refresh_from_db()
    lot.refresh_from_db()
    assert ret.voided_at and lot.qty_left == 5 and new.pay_state == "unpaid"
    assert ActivityLog.objects.filter(action="stock.return_voided").count() == 1
    again = owner_client.get(void(ret), follow=True)
    assert "This return was voided." in toasts(again)


def test_a_void_needs_a_reason(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    ret = make_return(owner, supplier, item(lot, 1))
    response = owner_client.post(void(ret), {"reason": ""})
    assert response.status_code == 422 and "This field is required." in response.content.decode()
    ret.refresh_from_db()
    assert ret.voided_at is None


def test_a_refund_that_needs_the_credit_blocks_the_void_with_a_link_to_the_supplier(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))
    refund(owner, supplier, "20.00")
    response = owner_client.post(void(ret), {"reason": "entered by mistake"})
    html = response.content.decode()
    assert response.status_code == 409 and "Void the refund first." in html
    assert f"/portal/suppliers/{supplier.pk}/#payments" in html
    ret.refresh_from_db()
    assert ret.voided_at is None
    assert StockLot.objects.get(pk=lot.pk).qty_left == 0


def test_the_four_events_have_labels_and_the_return_links_to_its_page(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant)
    ret = make_return(owner, supplier, item(lot, 1))
    from apps.stock.services.returns import void_return

    void_return(ret.pk, actor=owner, reason="by mistake")
    refund_row = None
    _, lot2 = buy(owner, supplier, variant, qty=3)
    make_return(owner, supplier, item(lot2, 1))
    refund_row = refund(owner, supplier, "1.00")
    from apps.stock.services.refunds import void_refund

    void_refund(refund_row.pk, actor=owner, reason="typed twice")
    html = owner_client.get("/portal/activity-log/").content.decode()
    for label in (
        "Purchase return recorded",
        "Purchase return voided",
        "Supplier refund recorded",
        "Supplier refund voided",
    ):
        assert label in html
    assert f'href="{detail(ret)}"' in html


def test_a_stale_rate_is_marked_on_the_line_in_a_422_too(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    data = post_data(supplier, [(lot, 2)], **{"rate_seen[]": ["3.00"], "credit_ref": "x" * 61})
    response = owner_client.post(NEW, data)
    html = response.content.decode()
    assert response.status_code == 422
    assert "Rate changed: was €3.00, now €4.00." in html
    assert PurchaseReturn.objects.count() == 0


def test_a_422_with_only_line_errors_has_a_top_banner(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=2)
    response = owner_client.post(NEW, post_data(supplier, [(lot, 9)]))
    html = response.content.decode()
    assert response.status_code == 422 and "Check the marked lines." in html


def test_a_chosen_supplier_without_lots_says_so_on_the_first_sheet(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=1)
    make_return(owner, supplier, item(lot, 1))
    html = owner_client.post(NEW, post_data(supplier, [(lot, 1)])).content.decode()
    assert "Nothing from this supplier is in stock." in html
    assert f'<option value="{supplier.pk}" selected>' in html  # the chosen supplier is kept


def test_the_sheet_says_when_it_shows_only_the_first_lots(
    owner_client, owner, supplier, variant, monkeypatch
):
    monkeypatch.setattr("apps.stock.selectors.returns.PICKER_LIMIT", 1)
    buy(owner, supplier, variant, qty=1)
    buy(owner, supplier, variant, qty=1)
    html = owner_client.get(f"{LOTS}?supplier={supplier.pk}").content.decode()
    assert "Showing 1. Search to find more." in html
    first = owner_client.get(f"{NEW}?supplier={supplier.pk}").content.decode()
    assert "Showing 1. Search to find more." in first


def test_the_list_filter_keeps_an_inactive_supplier_that_has_returns(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=2)
    make_return(owner, supplier, item(lot, 1))
    supplier.active = False
    supplier.save()
    html = owner_client.get(f"{BASE}?supplier={supplier.pk}").content.decode()
    assert f'<option value="{supplier.pk}" selected>' in html


def test_the_void_page_names_the_supplier(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=2)
    ret = make_return(owner, supplier, item(lot, 1))
    html = owner_client.get(void(ret)).content.decode()
    assert "with Fiorita Srl is taken back" in html


def test_posting_a_void_for_a_voided_return_goes_back_to_the_detail(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=2)
    ret = make_return(owner, supplier, item(lot, 1))
    assert owner_client.post(void(ret), {"reason": "one"}).status_code == 302
    again = owner_client.post(void(ret), {"reason": "two"})
    assert again.status_code == 302 and again["Location"] == detail(ret)


def test_a_refused_form_keeps_a_supplier_that_has_no_stock_left(
    owner_client, owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=1)
    data = post_data(supplier, [(lot, 1)], date="not a date")
    make_return(owner, supplier, item(lot, 1))
    html = owner_client.post(NEW, data).content.decode()
    assert f'<option value="{supplier.pk}" selected>' in html


def test_crafted_lists_keep_what_pairs_and_never_print_none(owner_client, owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=3)
    uneven = post_data(supplier, [(lot, 1)], **{"qty[]": ["1", "2"]})
    response = owner_client.post(NEW, uneven)
    html = response.content.decode()
    assert response.status_code == 422 and "The form is incomplete" in html
    assert f'name="lot[]" value="{lot.pk}"' in html
    bad = owner_client.post(NEW, post_data(supplier, [(lot, 1)], **{"lot[]": ["abc"]}))
    assert 'name="lot[]" value="None"' not in bad.content.decode()
