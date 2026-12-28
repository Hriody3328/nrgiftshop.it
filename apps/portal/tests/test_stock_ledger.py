"""plan-029 B: the stock ledger. The selector's numbers over every movement kind, and the page, its
document, PDF and Excel. Every movement is made by the real services; only old forms and back-dated
rows are written directly."""

import io
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import openpyxl
import pytest
from django.db import transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from apps.orders.models import Order
from apps.orders.tests.conftest import shop_ready  # noqa: F401
from apps.orders.tests.return_helpers import counter_sale, received_return
from apps.stock.models import (
    DamagedLot,
    LotSource,
    StockLot,
    StockMovement,
    SupplierCredit,
    VariantStock,
)
from apps.stock.selectors import stock_ledger as led
from apps.stock.services.adjustments import adjust_stock
from apps.stock.services.damaged import mark_damaged, repair, write_off
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.returns import void_return
from apps.stock.tests.purchase_helpers import edit_kwargs, lot_of
from apps.stock.tests.purchase_helpers import receive as buy
from apps.stock.tests.return_helpers import item, make_return
from integrations.pdf.fake import FakePdfRenderer

from .stock_fixtures import *  # noqa: F403

pytestmark = pytest.mark.django_db

D = Decimal
URL = "/portal/reports/stock-ledger/"
DOC = "/portal/reports/stock-ledger/doc/"
PDF = "/portal/reports/stock-ledger.pdf"
XLSX = "/portal/reports/stock-ledger.xlsx"
OPTIONS = "/portal/reports/stock-ledger/products/"
COST = "17.31"
NOTE = "SECRET-NOTE"


@pytest.fixture(autouse=True)
def fake_pdf():
    FakePdfRenderer.reset()
    yield FakePdfRenderer
    FakePdfRenderer.reset()


def on_hand(variant) -> int:
    return VariantStock.objects.get(variant=variant).on_hand


def adjust(owner, variant, mode: str, qty: int, **kw) -> None:
    adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode=mode,
        expected_on_hand=on_hand(variant),
        note=NOTE,
        qty=qty,
        **kw,
    )


def of(*variants, **kw) -> led.Filters:
    return led.Filters(variant_ids=tuple(v.pk for v in variants), **kw)


def add_at(variant, qty: int, when: datetime, *, batch=None) -> StockLot:
    """A lot booked at `when` (append-only rows cannot be moved back in time afterwards)."""
    with transaction.atomic():
        lot = StockLot.objects.create(
            variant=variant,
            source=LotSource.ADJUSTMENT,
            received_on=when.date(),
            qty_in=qty,
            qty_left=qty,
            unit_cost=D("1.00"),
            cost_includes_vat=True,
        )
        VariantStock.objects.filter(variant=variant).update(on_hand=F("on_hand") + qty)
        StockMovement.objects.create(
            variant=variant,
            kind="adjust_in",
            on_hand_delta=qty,
            damaged_delta=0,
            lot=lot,
            batch=batch or uuid.uuid4(),
            at=when,
        )
    return lot


def noon(days_ago: int) -> datetime:
    local = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
    return local - timedelta(days=days_ago)


@pytest.fixture
def everything(owner, staff, supplier, variant, shop_ready):  # noqa: F811
    """One action of every kind on `variant`. Returns the things the rows must name."""
    purchase = buy(owner, (variant, 10, COST), supplier_id=supplier.pk)
    line = purchase.lines.get()
    update_purchase(
        purchase.pk,
        actor=owner,
        **edit_kwargs(purchase, lines=[LineEdit(line.pk, variant.pk, 12, D(COST))]),
    )
    ret = make_return(owner, supplier, item(lot_of(purchase, variant), 2))
    void_return(ret.pk, actor=owner, reason=NOTE)
    order = counter_sale(owner, staff, variant, qty=3)  # adjusts +8 first
    customer_return = received_return(order, owner, qty=2, damaged=1)
    adjust(owner, variant, "remove", 1, reason="lost")
    mark_damaged(
        actor=owner, variant_id=variant.pk, qty=2, expected_on_hand=on_hand(variant), note=NOTE
    )
    lot = DamagedLot.objects.get(variant=variant, source="stock")
    write_off(lot.pk, actor=owner, qty=1, expected_qty_left=2, note=NOTE)
    repair(lot.pk, actor=owner, qty=1, expected_qty_left=1, note=NOTE)
    return {
        "purchase": purchase,
        "return": ret,
        "order": order,
        "customer_return": customer_return,
    }


# ---- the numbers --------------------------------------------------------------------------------


def test_every_kind_is_one_row_and_the_balance_ends_at_the_stock(everything, variant):
    result = led.ledger(of(variant))
    assert [(r.type, r.kind, r.qty, r.damaged, r.balance) for r in result.rows] == [
        ("purchase", "purchase_in", 10, 0, 10),
        ("purchase", "purchase_fix", 2, 0, 12),
        ("purchase_return", "supplier_return", -2, 0, 10),
        ("purchase_return", "return_void", 2, 0, 12),
        ("adjustment", "adjust_in", 8, 0, 20),
        ("sale", "sale_out", -3, 0, 17),
        ("sales_return", "customer_return", 1, 0, 18),
        ("sales_return", "return_damaged", 0, 1, 18),
        ("adjustment", "adjust_out", -1, 0, 17),
        ("damaged", "damaged_in", -2, 2, 15),
        ("damaged", "write_off", 0, -1, 15),
        ("damaged", "repair_in", 1, -1, 16),
    ]
    assert {k for kinds in led.TYPES.values() for k in kinds} == {
        str(c) for c in StockMovement._meta.get_field("kind").choices for c in [c[0]]
    }
    assert (result.opening, result.closing) == (0, 16)
    assert result.closing == on_hand(variant)
    assert (result.total_in, result.total_out, result.total_damaged) == (24, 8, 1)
    stock = VariantStock.objects.get(variant=variant)
    assert result.total_damaged == stock.damaged


def test_rows_name_their_transaction_and_party(everything, supplier, variant):
    rows = {r.kind: r for r in led.ledger_with_cost(of(variant)).rows}
    purchase, order = everything["purchase"], everything["order"]
    assert rows["purchase_in"].number == purchase.number
    assert rows["purchase_fix"].purchase_id == purchase.pk
    assert rows["purchase_in"].party == supplier.name
    assert rows["supplier_return"].number == everything["return"].number
    assert rows["supplier_return"].purchase_return_id == everything["return"].pk
    assert rows["sale_out"].number == order.number
    assert rows["sale_out"].party == "Walk-in customer"
    assert rows["sale_out"].sale_price == order.lines.get().unit_price
    assert rows["sale_out"].cost is None
    assert rows["customer_return"].number == everything["customer_return"].number
    assert rows["purchase_in"].cost == D(COST) and rows["purchase_in"].cost_includes_vat is not None


def test_staff_rows_hold_no_cost_note_or_purchase_return(everything, variant):
    result = led.ledger(of(variant))
    assert all(r.cost is None and not r.note and r.purchase_return_id is None for r in result.rows)
    assert all(not r.number for r in result.rows if r.type == "purchase_return")
    number = everything["return"].number
    assert led.ledger(of(variant, number=number)).count == 0  # nor can it be probed
    assert led.ledger_with_cost(of(variant, number=number)).count == 2


@pytest.mark.parametrize(("kind", "count"), [
    ("purchase", 2), ("sale", 1), ("sales_return", 2), ("purchase_return", 2),
    ("adjustment", 2), ("damaged", 3),
])  # fmt: skip
def test_a_filter_never_changes_a_balance(everything, variant, kind, count):
    whole = {r.kind: r.balance for r in led.ledger(of(variant)).rows}
    result = led.ledger(of(variant, type=kind))
    assert result.count == len(result.rows) == count
    assert {r.kind: r.balance for r in result.rows}.items() <= whole.items()
    assert (result.opening, result.closing) == (0, 16)  # every movement, hidden ones too
    assert result.total_in == sum(r.qty_in for r in result.rows)
    assert result.total_out == sum(r.qty_out for r in result.rows)


def test_number_and_party_filters(everything, supplier, variant):
    order = everything["order"]
    assert [r.kind for r in led.ledger(of(variant, number=order.number.lower())).rows] == [
        "sale_out"
    ]
    assert {r.type for r in led.ledger(of(variant, party="fiorita")).rows} == {
        "purchase",
        "purchase_return",
    }
    walk_in = {r.kind for r in led.ledger(of(variant, party="walk-in")).rows}
    assert walk_in == {"sale_out", "customer_return", "return_damaged"}
    assert led.ledger(of(variant, party="%")).count == 0  # a wildcard is only a character


def test_a_named_customer_is_found_and_an_erased_email_is_not(everything, variant):
    Order.objects.filter(pk=everything["order"].pk).update(name="Maria Rossi")
    assert led.ledger(of(variant, party="maria")).count == 3
    assert led.ledger(of(variant, party="walk-in")).count == 0


def test_the_old_supplier_return_forms(owner, supplier, variant):
    """Before plan-021 a return hung on a supplier credit: from a lot, or from the damaged pile."""
    purchase = buy(owner, (variant, 5, "4.00"), supplier_id=supplier.pk)
    lot = lot_of(purchase, variant)
    mark_damaged(actor=owner, variant_id=variant.pk, qty=2, expected_on_hand=5, note=NOTE)
    damaged = DamagedLot.objects.get(variant=variant)
    credit = SupplierCredit.objects.create(supplier=supplier, amount=D("8.00"), created_by=owner)
    with transaction.atomic():
        StockLot.objects.filter(pk=lot.pk).update(qty_left=F("qty_left") - 1)
        DamagedLot.objects.filter(pk=damaged.pk).update(qty_left=F("qty_left") - 1)
        VariantStock.objects.filter(variant=variant).update(
            on_hand=F("on_hand") - 1, damaged=F("damaged") - 1
        )
        common = {"variant": variant, "kind": "supplier_return", "supplier_credit": credit}
        batch = uuid.uuid4()
        StockMovement.objects.create(
            **common, on_hand_delta=-1, damaged_delta=0, lot=lot, batch=batch
        )
        StockMovement.objects.create(
            **common, on_hand_delta=0, damaged_delta=-1, damaged_lot=damaged, batch=batch
        )
    result = led.ledger_with_cost(of(variant, type="purchase_return"))
    assert [(r.qty, r.damaged, r.balance, r.party) for r in result.rows] == [
        (-1, -1, 2, supplier.name)
    ]
    assert result.closing == on_hand(variant) == 2


def test_a_sale_from_two_lots_is_one_row_with_the_sale_price(owner, staff, variant, shop_ready):  # noqa: F811
    buy(owner, (variant, 1, "2.00"))
    order = counter_sale(owner, staff, variant, qty=4)  # 1 from the first lot, 3 from the next
    row = led.ledger_with_cost(of(variant, type="sale")).rows
    assert StockMovement.objects.filter(kind="sale_out").count() == 2
    assert [(r.qty, r.number) for r in row] == [(-4, order.number)]


def test_an_average_cost_and_mixed_iva(owner, variant, shop_settings):
    def iva(included: bool) -> None:
        shop_settings.purchase_rates_include_vat = included
        shop_settings.save(update_fields=["purchase_rates_include_vat"])

    iva(True)
    buy(owner, (variant, 1, "2.00"))
    buy(owner, (variant, 3, "4.00"))
    adjust(owner, variant, "remove", 4, reason="lost")
    row = led.ledger_with_cost(of(variant)).rows[-1]
    assert (row.qty, row.cost, row.cost_is_average) == (-4, D("3.50"), True)
    buy(owner, (variant, 1, "2.00"))
    iva(False)
    buy(owner, (variant, 1, "4.00"), bill_total=D("4.88"))
    adjust(owner, variant, "remove", 2, reason="lost")
    row = led.ledger_with_cost(of(variant)).rows[-1]
    assert (row.cost, row.cost_is_average, row.cost_includes_vat) == (None, True, None)


def test_equal_costs_with_and_without_iva_are_mixed(owner_client, owner, variant, shop_settings):
    buy(owner, (variant, 1, "4.00"))
    shop_settings.purchase_rates_include_vat = not shop_settings.purchase_rates_include_vat
    shop_settings.save(update_fields=["purchase_rates_include_vat"])
    buy(owner, (variant, 1, "4.00"), bill_total=D("4.88"))
    adjust(owner, variant, "remove", 2, reason="lost")
    row = led.ledger_with_cost(of(variant)).rows[-1]
    assert (row.cost, row.cost_includes_vat) == (None, None)
    assert "mixed IVA" in page(owner_client, {"variant": variant.pk, "type": "adjustment"})


def test_the_range_cuts_at_midnight_in_rome(variant):
    midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    add_at(variant, 1, midnight - timedelta(days=2, minutes=1))
    add_at(variant, 2, midnight - timedelta(days=2))
    add_at(variant, 4, midnight - timedelta(days=1, minutes=1))
    add_at(variant, 8, midnight - timedelta(days=1))
    day = (midnight - timedelta(days=2)).date()
    result = led.ledger(of(variant, date_from=day, date_to=day))
    assert [r.qty for r in result.rows] == [2, 4]
    assert (result.opening, result.closing) == (1, 7)


def test_an_action_across_midnight_stays_one_row_on_its_first_day(variant):
    midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    batch = uuid.uuid4()
    add_at(variant, 1, midnight - timedelta(days=1, seconds=1), batch=batch)
    add_at(variant, 2, midnight - timedelta(days=1), batch=batch)
    first, second = (midnight - timedelta(days=2)).date(), (midnight - timedelta(days=1)).date()
    one = led.ledger(of(variant, date_from=first, date_to=first))
    two = led.ledger(of(variant, date_from=second, date_to=second))
    assert [r.qty for r in one.rows] == [3] and one.closing == 3
    assert two.rows == [] and (two.opening, two.closing) == (3, 3)


def test_pages_and_newest(variant):
    for n in range(5):
        add_at(variant, 1, noon(5 - n))
    second = led.ledger(of(variant), page=2, per_page=2)
    assert [r.balance for r in second.rows] == [3, 4] and (second.count, second.pages) == (5, 3)
    assert [r.balance for r in led.ledger(of(variant), page=99, per_page=2).rows] == [5]
    newest = led.ledger(of(variant), per_page=2, newest=True)
    assert [r.balance for r in newest.rows] == [4, 5] and newest.count == 5


def test_a_product_adds_up_its_variants_and_no_product_has_no_balance(multi_variants, variant):
    a, b = multi_variants[:2]
    add_at(a, 2, noon(2))
    add_at(b, 3, noon(1))
    add_at(variant, 7, noon(1))
    assert led.ledger(of(a, b)).closing == 5
    whole = led.ledger(led.Filters(type="adjustment"))
    assert whole.count == 3 and (whole.opening, whole.closing) == (None, None)
    assert all(r.balance is None for r in whole.rows)


# ---- the page -----------------------------------------------------------------------------------


def page(client, params=None, url=URL) -> str:
    response = client.get(url, params or {})
    assert response.status_code == 200, response
    return response.content.decode()


def test_who_may_open_it(client, owner_client, staff_client, customer_client, everything, variant):
    params = {"variant": variant.pk}
    for url in (URL, DOC, PDF, XLSX, OPTIONS):
        assert owner_client.get(url, params).status_code == 200
        assert staff_client.get(url, params).status_code == 200
        assert customer_client.get(url, params).status_code in (302, 403, 404)
        assert client.get(url, params).status_code == 302
        assert owner_client.post(url, params).status_code == 405
        assert "no-store" in owner_client.get(url, params)["Cache-Control"]


def test_staff_never_see_a_cost_a_note_or_the_purchase_return(
    staff_client, owner_client, everything, variant
):
    params = {"variant": variant.pk, "range": "all"}
    book = openpyxl.load_workbook(io.BytesIO(staff_client.get(XLSX, params).content))
    sheet = str([[c.value for c in row] for row in book.active.iter_rows()])
    staff_client.get(PDF, params)
    texts = [page(staff_client, params), page(staff_client, params, DOC), sheet]
    texts.append(FakePdfRenderer.rendered[-1])
    for text in texts:
        assert everything["purchase"].number in text
        for secret in (COST, NOTE, everything["return"].number, "/portal/purchase-returns/"):
            if text is texts[0] and secret.startswith("/portal"):
                assert f"{secret}{everything['return'].pk}/" not in text
            else:
                assert secret not in text
    html = page(owner_client, params)
    assert COST in html and NOTE in html and everything["return"].number in html


def test_the_rows_link_to_their_transaction(owner_client, everything, variant):
    html = page(owner_client, {"variant": variant.pk})
    for url in (
        f"/portal/purchases/{everything['purchase'].pk}/",
        f"/portal/purchase-returns/{everything['return'].pk}/",
        f"/portal/orders/{everything['order'].number}/",
        f"/portal/returns/{everything['customer_return'].number}/",
    ):
        assert f'href="{url}"' in html
    doc = page(owner_client, {"variant": variant.pk}, DOC)
    assert "<a " not in doc and "<script" not in doc


def test_opening_closing_and_the_filter_note(strict_templates, owner_client, everything, variant):
    html = page(owner_client, {"variant": variant.pk})
    assert "Opening stock" in html and "Closing stock" in html and "Walk-in customer" in html
    assert "Hidden rows" not in html and "INVALID" not in html
    html = page(owner_client, {"product": variant.product_id, "type": "sale"})
    assert "Hidden rows also change the balance." in html and "all movements" in html
    assert everything["purchase"].number not in html
    assert "INVALID" not in html
    assert "INVALID" not in page(owner_client, {"variant": variant.pk}, DOC)


def test_nothing_chosen_shows_the_hint_and_has_no_report(owner_client, everything):
    html = page(owner_client)
    assert "Choose a product, or a transaction, customer or supplier." in html
    assert "rx-tb" not in html
    for url in (DOC, PDF, XLSX):
        assert owner_client.get(url).status_code == 404


def test_without_a_product_there_is_no_balance(owner_client, everything, variant):
    html = page(owner_client, {"number": everything["order"].number})
    assert everything["order"].number in html and "Rosa" in html
    assert "Opening stock" not in html and ">Balance<" not in html


@pytest.mark.parametrize("params", [
    {"product": "999999"}, {"variant": "999999"},
])  # fmt: skip
def test_an_unknown_product_is_404(owner_client, params):
    assert owner_client.get(URL, params).status_code == 404


@pytest.mark.parametrize("params", [
    {"product": "x"}, {"product": "9" * 40}, {"variant": "-1"}, {"page": "zz"}, {"type": "nope"},
    {"range": "nope"}, {"from": "0001-01-01", "to": "9999-12-31"}, {"to": "9999-12-31"},
    {"number": "\x00a"}, {"party": "%_\\"}, {"page": "9" * 30},
])  # fmt: skip
def test_bad_input_never_gives_a_500(owner_client, everything, variant, params):
    base = {"product": variant.product_id, "type": "sale"}
    for url in (URL, DOC):
        assert owner_client.get(url, {**base, **params}).status_code in (200, 404)


def test_bad_dates_give_a_message_and_the_default_range(owner_client, variant):
    add_at(variant, 1, noon(0))
    params = {"variant": variant.pk, "from": "2026-05-02", "to": "2026-05-01"}
    html = page(owner_client, params)
    assert "The end date is before the start date." in html and "+1" in html
    assert "The dates were not used." in page(owner_client, {**params, "from": "31/02/2026"})


def test_ranges(owner_client, variant):
    add_at(variant, 5, noon(400))
    today = timezone.localdate()
    base = {"product": variant.product_id}
    assert "No movements in this period." in page(owner_client, base)  # this month
    assert "+5" in page(owner_client, {**base, "range": "all"})
    assert "+5" in page(owner_client, {**base, "from": "", "to": ""})  # emptied fields: all dates
    html = page(
        owner_client,
        {**base, "from": (today - timedelta(days=6)).isoformat(), "to": today.isoformat()},
    )
    assert 'range=7d" class="on"' in html


def test_the_variant_chips_and_another_products_variant(owner_client, multi_variants, variant):
    a, b = multi_variants[:2]
    add_at(a, 2, noon(0))
    add_at(b, 3, noon(0))
    html = page(owner_client, {"product": a.product_id})
    assert "All variants" in html and "+2" in html and "+3" in html
    html = page(owner_client, {"product": a.product_id, "variant": a.pk})
    assert "+2" in html and "+3" not in html
    html = page(owner_client, {"product": a.product_id, "variant": variant.pk})
    assert "+2" in html and "+3" in html
    # the product box emptied: the old variant does not bring its product back
    assert "Choose a product" in page(owner_client, {"product": "", "variant": a.pk})


def test_the_pager_and_the_brought_forward_line(owner_client, variant, monkeypatch):
    monkeypatch.setattr(led, "PER_PAGE", 2)
    for n in range(5):
        add_at(variant, 1, noon(5 - n))
    params = {"product": variant.product_id, "range": "all"}
    first, second = page(owner_client, params), page(owner_client, {**params, "page": 2})
    assert "Balance brought forward" not in first and "page=2" in first
    assert 'Balance brought forward</td><td class="num c-edge">2<' in second
    filtered = page(owner_client, {**params, "page": 2, "type": "adjustment"})
    assert "Balance brought forward" not in filtered


def test_the_filters_reach_the_document_and_the_downloads(owner_client, everything, variant):
    html = page(owner_client, {"product": variant.product_id, "type": "sale", "party": "walk"})
    for name in ("doc/", ".pdf", ".xlsx"):
        assert f"stock-ledger{'/' if name == 'doc/' else ''}{name}?" in html
    assert html.count("type=sale&amp;party=walk") >= 3
    doc = page(owner_client, {"product": variant.product_id, "type": "sale"}, DOC)
    assert everything["order"].number in doc and everything["purchase"].number not in doc


def test_the_pdf_keeps_the_newest_rows(owner_client, variant, monkeypatch):
    from apps.portal.stock import stock_ledger_report as report

    monkeypatch.setattr(report, "PDF_MAX_ROWS", 2)
    for n in range(5):
        add_at(variant, 1, noon(5 - n))
    response = owner_client.get(PDF, {"product": variant.product_id, "range": "all"})
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
    html = FakePdfRenderer.rendered[-1]
    assert "Showing the newest 2 of 5 rows; download Excel for all." in html
    assert "Balance brought forward" in html and 'data-label="Balance">3<' in html


def test_the_excel_file(owner_client, everything, variant, monkeypatch):
    from apps.portal.stock import stock_ledger_report as report

    monkeypatch.setattr(led, "PER_PAGE", 2)  # a page never cuts the file
    params = {"product": variant.product_id, "range": "all"}
    book = openpyxl.load_workbook(io.BytesIO(owner_client.get(XLSX, params).content))
    rows = [[c.value for c in row] for row in book.active.iter_rows()]
    top = next(i for i, row in enumerate(rows) if row[0] == "Date")
    head, body, total = rows[top], rows[top + 1 : -1], rows[-1]
    figures = dict(zip(rows[top - 3], rows[top - 2], strict=True))
    assert (figures["Opening stock"], figures["Closing stock"]) == (0, 16)
    assert rows[0][0] == "Stock ledger" and "All dates" in rows[1][0]
    assert book.active.freeze_panes == f"A{top + 2}" and top < 8  # little of the screen is taken
    assert len(body) == 12 and body[-1][head.index("Balance")] == 16
    assert [total[head.index(c)] for c in ("In", "Out", "Damaged")] == [24, 8, 1]
    assert body[0][head.index("Cost")] == 17.31
    assert not any(c.data_type == "f" for row in book.active.iter_rows() for c in row)
    monkeypatch.setattr(report, "XLSX_MAX_ROWS", 3)
    response = owner_client.get(XLSX, params, follow=True)
    assert "choose a shorter period" in response.content.decode()


def test_the_query_count_does_not_grow(
    owner_client, variant, multi_variants, django_assert_max_num_queries
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    params = {"type": "adjustment", "range": "all"}
    add_at(variant, 1, noon(1))
    page(owner_client, params)
    with CaptureQueriesContext(connection) as few:
        page(owner_client, params)
    for v in (*multi_variants, variant, variant):
        add_at(v, 1, noon(1))
    with django_assert_max_num_queries(len(few)):
        page(owner_client, params)


def test_the_product_options(staff_client, make_product):
    make_product("Vaso blu", name_en="Blue vase")
    rosso = make_product("Vaso rosso")
    data = staff_client.get(OPTIONS, {"q": "vase"}).json()
    assert [r["name"] for r in data["results"]] == ["Blue vase"]
    sku = rosso.variants.get().sku
    assert [r["id"] for r in staff_client.get(OPTIONS, {"q": sku}).json()["results"]] == [rosso.pk]


def test_the_menu_and_the_stock_card_link_to_it(owner_client, staff_client, variant):
    for client in (owner_client, staff_client):
        html = page(client, url=reverse("portal:stock_card", args=[variant.pk]))
        assert f'href="{URL}"' in html
        assert f"{URL}?variant={variant.pk}" in html


def test_reserved_units_are_mentioned_only_up_to_today(owner_client, variant):
    from apps.stock.tests.reservation_helpers import hold_stock

    add_at(variant, 5, noon(3))
    hold_stock(variant, 2)
    params = {"product": variant.product_id, "range": "all"}
    assert "2 pieces are reserved" in page(owner_client, params)
    past = (timezone.localdate() - timedelta(days=1)).isoformat()
    old = {"product": variant.product_id, "from": "2020-01-01", "to": past}
    assert "reserved for open orders" not in page(owner_client, old)
