from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.db.models import QuerySet
from django.template import Context, Engine
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.catalogue.models import Product, Variant
from apps.catalogue.services import products
from apps.stock import rules
from apps.stock.models import Purchase
from apps.stock.selectors import purchases as pur
from apps.stock.selectors import stock as stk
from apps.stock.selectors import suppliers as sup
from apps.stock.tests.reservation_helpers import hold_stock

from .purchase_helpers import receive, set_created_at, today

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

COST = "7777.77"  # a unique cost string: it must never reach a staff-facing result


def _live():
    """Make every product and variant with a price active (call it after creating them)."""
    Product.objects.update(active=True)
    Variant.objects.filter(price__isnull=False).update(active=True)


def _set(variant, *, reserved=0, threshold=None):
    if reserved:
        hold_stock(variant, reserved)
    if threshold is not None:
        Variant.objects.filter(pk=variant.pk).update(low_stock_threshold=threshold)


def _sql(qs: QuerySet) -> str:
    return str(qs.query).lower()


def _everything(*results) -> str:
    return " ".join(repr(r) for r in results)


# ---- counters and states ------------------------------------------------------------------------


def test_available_for_is_on_hand_minus_reserved_and_zero_when_unknown(owner, variant, variant2):
    receive(owner, (variant, 5, "1.00"))
    _set(variant, reserved=2)
    assert stk.available_for([variant.pk, variant2.pk, 999999]) == {variant.pk: 3, variant2.pk: 0}
    assert stk.available_for([]) == {}


def test_states_in_the_list_match_the_rules(owner, make_product):
    a, b, c, d = (make_product(n).variants.get() for n in ("A", "B", "C", "D"))
    _live()
    receive(owner, (a, 10, "1.00"), (b, 2, "1.00"), (c, 1, "1.00"))
    _set(c, reserved=1)  # all reserved -> available 0 -> out
    rows = {r["variant_id"]: r for r in stk.add_state(stk.stock_list())}
    assert {k: v["state"] for k, v in rows.items() if k in (a.pk, b.pk, c.pk, d.pk)} == {
        a.pk: "ok",
        b.pk: "low",  # threshold 3
        c.pk: "out",
        d.pk: "never",
    }
    for show, want in (("low", {b.pk}), ("out", {c.pk}), ("never", {d.pk})):
        got = {r["variant_id"] for r in stk.stock_list(show=show)}
        assert got == want, show
        assert all(
            rules.stock_state(r["available"], r["low_stock_threshold"], r["ever_stocked"])
            == (show if show != "low" else "low")
            for r in stk.stock_list(show=show)
        )
    assert rows[a.pk]["available"] == 10 and rows[c.pk]["reserved"] == 1


def test_threshold_zero_means_sold_out_only(owner, variant):
    _live()
    receive(owner, (variant, 1, "1.00"))
    _set(variant, threshold=0)
    assert not stk.low_stock()
    _set(variant, reserved=1)
    assert [r.state for r in stk.low_stock()] == ["out"]


# ---- stock list ---------------------------------------------------------------------------------


def test_list_filters_search_category_and_sort(owner, make_product, category):
    from apps.catalogue.models import Category

    other_cat = Category.objects.create(slug="vasi", name_it="Vasi", name_en="Vases")
    rosa = make_product("Rosa").variants.get()
    vaso = products.create_product(
        actor=owner, category=other_cat, name_it="Vaso blu", price=Decimal("10.00")
    ).variants.get()
    _live()
    receive(owner, (rosa, 5, "1.00"), (vaso, 9, "1.00"))
    names = lambda **kw: [r["name_it"] for r in stk.stock_list(**kw)]  # noqa: E731
    assert names(q="vaso") == ["Vaso blu"]
    assert names(q=rosa.sku.lower()) == ["Rosa"]
    assert names(category=other_cat.pk) == ["Vaso blu"]
    assert names(sort="-available") == ["Vaso blu", "Rosa"]
    assert names(sort="available") == ["Rosa", "Vaso blu"]
    assert names(sort="name") == ["Rosa", "Vaso blu"]
    assert names(sort="-value") == ["Rosa", "Vaso blu"]  # public selector ignores the owner sort


def test_show_counts_match_the_list_for_each_filter(owner, make_product, django_assert_num_queries):
    a, b, c, d = (make_product(n).variants.get() for n in ("Alfa", "Beta", "Gamma", "Delta"))
    _live()
    receive(owner, (a, 10, "1.00"), (b, 2, "1.00"), (c, 1, "1.00"))
    _set(c, reserved=1)  # all reserved -> sold out; Beta is low (threshold 3); Delta never stocked
    with django_assert_num_queries(1):
        counts = stk.stock_show_counts()
    assert counts == {"all": 4, "low": 1, "out": 1, "never": 1}
    for show in ("", "low", "out", "never"):
        assert counts[show or "all"] == len(stk.stock_list(show=show)), show
    # the search and the category narrow every count, like the list
    assert stk.stock_show_counts(q="alfa") == {"all": 1, "low": 0, "out": 0, "never": 0}
    # rate_up appears only when the owner's ids are given; an empty list gives 0 without a query
    assert stk.stock_show_counts(rate_up_ids=[a.pk, d.pk, 999999])["rate_up"] == 2
    assert stk.stock_show_counts(q="beta", rate_up_ids=[a.pk])["rate_up"] == 0
    assert stk.stock_show_counts(rate_up_ids=[])["rate_up"] == 0
    assert "rate_up" not in stk.stock_show_counts()


def test_list_has_no_cost_in_sql_or_rows(owner, variant):
    _live()
    receive(owner, (variant, 3, COST))
    qs = stk.stock_list()
    assert "unit_cost" not in _sql(qs)
    row = qs.get()
    assert isinstance(row, dict) and "value" not in row and "unit_cost" not in row
    assert COST not in _everything(row)


def test_list_with_cost_value_total_and_value_sort(owner, make_product):
    a, b = make_product("A").variants.get(), make_product("B").variants.get()
    _live()
    receive(owner, (a, 3, "10.00"), (b, 1, "50.00"))
    receive(owner, (a, 2, "12.00"))
    rows = list(stk.stock_list_with_cost(sort="-value"))
    assert [(r["variant_id"], r["value"]) for r in rows] == [
        (a.pk, Decimal("54.00")),
        (b.pk, Decimal("50.00")),
    ]
    assert stk.stock_values_with_cost([a.pk, b.pk]) == {
        a.pk: Decimal("54.00"),
        b.pk: Decimal("50.00"),
    }
    totals = stk.stock_totals_with_cost()
    assert (totals.value, totals.units, totals.mixed_vat) == (Decimal("104.00"), 6, False)


def test_totals_flag_mixed_iva_modes(owner, variant, shop_settings):
    receive(owner, (variant, 1, "1.00"))
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()
    receive(owner, (variant, 1, "1.00"), bill_total=Decimal("1.22"))
    assert stk.stock_totals_with_cost().mixed_vat is True


def test_totals_of_an_empty_shop(db):
    t = stk.stock_totals_with_cost()
    assert (t.value, t.units, t.mixed_vat) == (Decimal("0.00"), 0, False)


def test_clean_stock_params_drops_owner_values_for_staff(owner, staff, customer):
    assert stk.clean_stock_params(staff, "rate_up", "-value") == ("", "name")
    assert stk.clean_stock_params(staff, "low", "-available") == ("low", "-available")
    assert stk.clean_stock_params(owner, "rate_up", "-value") == ("rate_up", "-value")
    assert stk.clean_stock_params(owner, "bogus", "bogus") == ("", "name")
    assert stk.clean_stock_params(None, "rate_up", "-value") == ("", "name")


def test_staff_sort_by_value_gives_the_default_rows(owner, staff, make_product):
    a, b = make_product("Alfa").variants.get(), make_product("Beta").variants.get()
    _live()
    receive(owner, (a, 1, "1.00"), (b, 1, "99.00"))
    show, sort = stk.clean_stock_params(staff, "rate_up", "-value")
    assert [r["name_it"] for r in stk.stock_list(show=show, sort=sort)] == ["Alfa", "Beta"]


# ---- stock card, lots, movements ----------------------------------------------------------------


def test_card_numbers_and_siblings(
    owner, make_product, extra_variant, django_assert_max_num_queries
):
    product = make_product("Rosa")
    first = product.variants.get()
    second = extra_variant(product)
    _live()
    receive(owner, (first, 6, "2.00"))
    _set(first, reserved=2)
    with django_assert_max_num_queries(2):
        card = stk.stock_card(first.pk)
    assert card is not None
    assert (card.on_hand, card.reserved, card.available, card.damaged) == (6, 2, 4, 0)
    assert card.state == "ok" and card.price == Decimal("10.00") and card.name_it == "Rosa"
    assert [(s["variant_id"], s["current"]) for s in card.siblings] == [
        (first.pk, True),
        (second.pk, False),
    ]
    assert stk.stock_card(999999) is None


def test_card_of_a_never_stocked_inactive_variant_still_opens(db, variant):
    Variant.objects.filter(pk=variant.pk).update(active=False)
    card = stk.stock_card(variant.pk)
    assert card is not None and card.state == "never"


def test_lots_public_has_no_cost_and_with_cost_has(owner, staff, variant, supplier):
    p = receive(owner, (variant, 3, COST), supplier_id=supplier.pk)
    public = stk.lots_public(variant.pk)
    assert "unit_cost" not in _sql(public)
    (row,) = list(public)
    assert (
        row["supplier_name"] == supplier.name
        and row["purchase_id"] == p.pk
        and row["qty_left"] == 3
    )
    assert COST not in _everything(row) and "unit_cost" not in row
    (costed,) = list(stk.lots_with_cost(variant.pk))
    assert costed["unit_cost"] == Decimal(COST) and costed["cost_includes_vat"] is True


def test_movements_staff_rows_carry_no_note_or_credit(owner, variant):
    receive(owner, (variant, 3, "1.00"))
    (row,) = list(stk.movements(variant.pk))
    assert "note" not in row and "supplier_credit_id" not in row and "unit_cost" not in row
    assert row["kind"] == "purchase_in" and row["on_hand_delta"] == 3 and row["user_name"]
    (noted,) = list(stk.movements_with_notes(variant.pk))
    assert "note" in noted


# ---- purchases ----------------------------------------------------------------------------------


def test_purchase_list_search_matches_only_the_four_fields(owner, make_product, supplier):
    rosa = make_product("Rosa rossa").variants.get()
    tulip = make_product("Tulipano").variants.get()
    p1 = receive(
        owner, (rosa, 2, "1.00"), invoice_ref="FT-77", note="zzznote", supplier_id=supplier.pk
    )
    p2 = receive(owner, (tulip, 3, "1.00"))
    ids = lambda q: [r["id"] for r in pur.purchase_list(q=q)]  # noqa: E731
    assert ids("fiorita") == [p1.pk]  # supplier name
    assert ids("ft-77") == [p1.pk]  # invoice
    assert ids("rossa") == [p1.pk]  # product name
    assert ids(tulip.sku) == [p2.pk]  # sku
    assert ids("zzznote") == []  # notes are not searched
    assert ids("") == [p2.pk, p1.pk]
    assert ids("rosa") == [p1.pk]  # one row, however many lines match


def test_purchase_list_rows_counts_filters_and_no_money(owner, staff, variant, variant2, supplier):
    p1 = receive(owner, (variant, 2, COST), (variant2, 3, "1.00"), supplier_id=supplier.pk)
    p2 = receive(staff, (variant, 1, "1.00"))
    qs = pur.purchase_list()
    assert "unit_cost" not in _sql(qs)
    rows = {r["id"]: r for r in qs}
    assert (rows[p1.pk]["line_count"], rows[p1.pk]["units"]) == (2, 5)
    assert rows[p1.pk]["supplier_name"] == supplier.name and rows[p2.pk]["supplier_name"] is None
    assert COST not in _everything(rows)
    assert [r["id"] for r in pur.purchase_list(supplier_id=supplier.pk)] == [p1.pk]
    assert [r["id"] for r in pur.purchase_list(author_id=staff.pk)] == [p2.pk]
    assert rows[p2.pk]["author"] == staff.email


def test_purchase_list_query_count_does_not_grow(
    owner, make_product, django_assert_max_num_queries
):
    variants = [make_product(f"P{i}").variants.get() for i in range(6)]
    for v in variants:
        receive(owner, (v, 1, "1.00"))
    with django_assert_max_num_queries(1):
        assert len(list(pur.purchase_list()[:20])) == 6
    ids = [r["id"] for r in pur.purchase_list()]
    with django_assert_max_num_queries(1):
        assert len(pur.totals_with_cost(ids)) == 6


def test_purchase_list_filter_cards_and_their_counts(owner, staff, variant, supplier):
    """The cards above the list: all, mine, this month, voided; counts follow search + supplier."""
    from apps.stock.services.purchases import void_purchase

    today = timezone.localdate()
    last_month = today.replace(day=1) - timedelta(days=1)
    mine_now = receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    mine_old = receive(owner, (variant, 1, "1.00"), date=last_month)
    theirs = receive(staff, (variant, 1, "1.00"))
    theirs.refresh_from_db()
    void_purchase(theirs.pk, actor=staff, loaded_at=theirs.updated_at, reason="duplicate entry")

    def ids(show: str, **kw: object) -> list[int]:
        rows = pur.purchase_list(show=show, author_id=owner.pk, today=today, **kw)  # type: ignore[arg-type]
        return sorted(r["id"] for r in rows)

    assert ids("mine") == sorted([mine_now.pk, mine_old.pk])
    assert ids("month") == sorted([mine_now.pk, theirs.pk])
    assert ids("voided") == [theirs.pk]
    assert ids("mine", supplier_id=supplier.pk) == [mine_now.pk]
    assert pur.purchase_show_counts(author_id=owner.pk, today=today) == {
        "all": 3,
        "mine": 2,
        "month": 2,
        "due": 2,  # plan-018: new purchases with no payment are due; a voided one never is
        "voided": 1,
    }
    counts = pur.purchase_show_counts(supplier_id=supplier.pk, author_id=staff.pk, today=today)
    assert counts == {"all": 1, "mine": 0, "month": 1, "due": 1, "voided": 0}
    with CaptureQueriesContext(connection) as ctx:
        pur.purchase_show_counts(q="x", author_id=owner.pk, today=today)
    assert len(ctx.captured_queries) == 1 and "unit_cost" not in ctx.captured_queries[0]["sql"]


def test_month_spend_leaves_out_voided_and_other_months(owner, variant, variant2):
    from apps.stock.services.purchases import void_purchase

    today = timezone.localdate()
    receive(owner, (variant, 3, "10.00"), (variant2, 2, "12.00"))  # 54.00, 5 pcs
    receive(owner, (variant, 1, "99.00"), date=today.replace(day=1) - timedelta(days=1))
    gone = receive(owner, (variant, 1, "50.00"))
    gone.refresh_from_db()
    void_purchase(gone.pk, actor=owner, loaded_at=gone.updated_at, reason="duplicate entry")
    spend = pur.month_spend_with_cost(today)
    assert spend == {"value": Decimal("54.00"), "units": 5, "count": 1, "mixed_vat": False}
    other = receive(owner, (variant, 1, "1.00"))
    Purchase.objects.filter(pk=other.pk).update(rates_include_vat=not other.rates_include_vat)
    assert pur.month_spend_with_cost(today)["mixed_vat"] is True
    empty = pur.month_spend_with_cost(today.replace(year=today.year - 2))
    assert empty == {"value": Decimal("0.00"), "units": 0, "count": 0, "mixed_vat": False}


def test_month_bounds_cover_the_whole_month():
    assert pur.month_bounds(date(2026, 12, 20)) == (date(2026, 12, 1), date(2027, 1, 1))
    assert pur.month_bounds(date(2027, 2, 28)) == (date(2027, 2, 1), date(2027, 3, 1))
    assert pur.month_bounds(date(2027, 1, 31)) == (date(2027, 1, 1), date(2027, 2, 1))


def test_totals_with_cost_and_detail(owner, variant, variant2):
    p = receive(owner, (variant, 3, "10.00"), (variant2, 2, "12.00"))
    assert pur.totals_with_cost([p.pk]) == {p.pk: Decimal("54.00")}
    detail = pur.purchase_detail(p.pk)
    assert detail is not None and "total" not in detail and "unit_cost" not in detail
    assert pur.purchase_detail(999999) is None


def test_voided_purchase_keeps_its_size_in_the_list(owner, variant):
    from apps.stock.services.purchases import void_purchase

    p = receive(owner, (variant, 4, "1.00"))
    p.refresh_from_db()
    void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="duplicate entry")
    (row,) = list(pur.purchase_list())
    assert (row["line_count"], row["units"], row["voided_at"] is not None) == (1, 4, True)


def test_voided_purchase_counts_only_the_lines_its_void_took_out(
    owner, supplier, variant, variant2, make_product
):
    from apps.stock.services.purchase_edit import LineEdit, update_purchase
    from apps.stock.services.purchases import void_purchase

    third = make_product("Tulipano").variants.get()
    p = receive(
        owner,
        (variant, 1, "1.00"),
        (variant2, 2, "2.00"),
        (third, 5, "10.00"),
        supplier_id=supplier.pk,
    )
    p.refresh_from_db()
    c = p.lines.get(variant=third)
    lines = [
        LineEdit(ln.pk, ln.variant_id, ln.qty, ln.unit_cost, remove=ln.pk == c.pk)
        for ln in p.lines.order_by("position")
    ]
    update_purchase(
        p.pk,
        actor=owner,
        loaded_at=p.updated_at,
        supplier_id=supplier.pk,
        date=p.date,
        invoice_ref="",
        note="",
        lines=lines,
    )
    p.refresh_from_db()
    void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="duplicate entry")
    p.refresh_from_db()
    assert not p.lines.filter(voided_at__isnull=True).exists()
    assert set(p.lines.filter(voided_at=p.voided_at).values_list("pk", flat=True)) == {
        ln.pk for ln in p.lines.exclude(pk=c.pk)
    }
    (row,) = list(pur.purchase_list())
    assert (row["line_count"], row["units"]) == (2, 3)
    assert pur.totals_with_cost([p.pk]) == {p.pk: Decimal("5.00")}
    detail = sup.supplier_detail(supplier.pk, viewer=owner)
    assert detail is not None
    (card,) = detail.recent
    assert (card["line_count"], card["units"], card["total"]) == (2, 3, Decimal("5.00"))


def test_lines_public_vs_with_cost(owner, variant):
    p = receive(owner, (variant, 3, COST))
    public = pur.lines_public(p.pk)
    assert "unit_cost" not in _sql(public)
    (row,) = list(public)
    assert row["qty"] == 3 and row["sku"] == variant.sku and row["used_qty"] == 0
    assert COST not in _everything(row)
    (costed,) = list(pur.lines_with_cost(p.pk))
    assert costed["unit_cost"] == Decimal(COST) and costed["line_total"] == Decimal(COST) * 3


def test_used_line_ids(owner, variant, variant2):
    from django.db import transaction

    from apps.stock.services.fifo import take_fifo
    from apps.stock.services.locks import lock_stock

    p = receive(owner, (variant, 3, "1.00"), (variant2, 2, "1.00"))
    assert pur.used_line_ids(p.pk) == set()
    with transaction.atomic():
        take_fifo(lock_stock([variant.pk])[variant.pk], 1)
    used = pur.used_line_ids(p.pk)
    assert used == {p.lines.get(variant=variant).pk}


def test_history_lists_the_log_rows_of_that_purchase(owner, variant):
    p = receive(owner, (variant, 1, "1.00"))
    receive(owner, (variant, 1, "1.00"))
    rows = list(pur.history(p.pk))
    assert [r["action"] for r in rows] == ["stock.purchase_created"] and rows[0]["actor_name"]


def test_find_variants_rules(owner, make_product, extra_variant):
    product = make_product("Rosa rossa")
    extra_variant(product)
    make_product("Rosmarino")
    assert list(pur.find_variants("r")) == [] and list(pur.find_variants(" ")) == []
    rows = list(pur.find_variants("ros"))
    assert len(rows) == 3
    by_name = {r["name_it"]: r["variants_in_product"] for r in rows}
    assert by_name == {"Rosa rossa": 2, "Rosmarino": 1}
    assert len(list(pur.find_variants("ros", limit=2))) == 2
    assert [r["sku"] for r in pur.find_variants(product.variants.first().sku.lower())]


def test_recent_variants_last_supplier_last_cost(owner, staff, make_product, supplier):
    a, b = make_product("A").variants.get(), make_product("B").variants.get()
    receive(owner, (a, 1, "3.00"), supplier_id=supplier.pk)
    receive(owner, (b, 1, "4.00"))
    receive(staff, (a, 1, "9.00"))
    assert [r["variant_id"] for r in pur.recent_variants(owner)] == [b.pk, a.pk]
    assert [r["variant_id"] for r in pur.recent_variants(staff)] == [a.pk]
    assert list(pur.recent_variants(None)) == []
    assert pur.last_supplier_for(owner) == {"id": supplier.pk, "name": supplier.name}
    assert pur.last_supplier_for(staff) is None
    last = pur.last_unit_cost(a.pk)
    assert (
        last is not None
        and last.unit_cost == Decimal("9.00")
        and pur.last_unit_cost(999999) is None
    )


def test_last_supplier_ignores_inactive_and_voided(owner, variant, supplier):
    from apps.stock.services.purchases import void_purchase

    p = receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    type(supplier).objects.filter(pk=supplier.pk).update(active=False)
    assert pur.last_supplier_for(owner) is None
    type(supplier).objects.filter(pk=supplier.pk).update(active=True)
    p.refresh_from_db()
    void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="entered twice")
    assert pur.last_supplier_for(owner) is None


# ---- suppliers ----------------------------------------------------------------------------------


def test_supplier_list(owner, variant, supplier):
    other = type(supplier).objects.create(name="Zeta", active=False)
    receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    rows = list(sup.supplier_list())
    assert [(r["name"], r["purchase_count"]) for r in rows] == [(supplier.name, 1)]
    assert rows[0]["last_purchase"] == today()
    assert [r["id"] for r in sup.supplier_list(include_inactive=True)] == [supplier.pk, other.pk]
    assert [r["id"] for r in sup.supplier_list(q="fior")] == [supplier.pk]


def test_supplier_detail_shows_totals_only_where_the_viewer_may(
    owner, staff, make_user, variant, supplier, django_assert_max_num_queries
):
    other = make_user("staff2@example.test", "staff")
    now = timezone.make_aware(datetime(2026, 12, 12, 12, 0))
    mine = receive(staff, (variant, 2, "5.00"), supplier_id=supplier.pk)
    old = receive(staff, (variant, 1, "5.00"), supplier_id=supplier.pk)
    theirs = receive(other, (variant, 1, "6.00"), supplier_id=supplier.pk)
    set_created_at(mine, now - timedelta(hours=1))
    set_created_at(old, now - timedelta(hours=30))
    set_created_at(theirs, now - timedelta(hours=1))
    with django_assert_max_num_queries(3):
        as_staff = sup.supplier_detail(supplier.pk, viewer=staff, now=now)
    assert as_staff is not None
    totals = {p["id"]: p["total"] for p in as_staff.recent}
    assert totals == {mine.pk: Decimal("10.00"), old.pk: None, theirs.pk: None}
    as_owner = sup.supplier_detail(supplier.pk, viewer=owner, now=now)
    assert {p["id"]: p["total"] for p in as_owner.recent} == {  # type: ignore[union-attr]
        mine.pk: Decimal("10.00"),
        old.pk: Decimal("5.00"),
        theirs.pk: Decimal("6.00"),
    }
    assert sup.supplier_detail(999999, viewer=owner) is None


def test_supplier_detail_last_five_only(owner, variant, supplier):
    for _ in range(7):
        receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    detail = sup.supplier_detail(supplier.pk, viewer=owner)
    assert detail is not None and len(detail.recent) == 5
    assert detail.updated_at == type(supplier).objects.get(pk=supplier.pk).updated_at


# ---- low stock, product column ------------------------------------------------------------------


def test_low_stock_rules_and_count(owner, make_product):
    low, ok, never, inactive = (
        make_product(n).variants.get() for n in ("Low", "Ok", "Never", "Inactive")
    )
    _live()
    receive(owner, (low, 2, "1.00"), (ok, 10, "1.00"), (inactive, 1, "1.00"))
    Variant.objects.filter(pk=inactive.pk).update(active=False)
    rows = stk.low_stock()
    assert [(r.variant_id, r.state, r.available) for r in rows] == [(low.pk, "low", 2)]
    assert stk.low_stock_count() == len(rows) == 1
    assert never.pk not in {r.variant_id for r in rows}
    assert stk.low_stock(limit=0) == []
    Product.objects.filter(pk=low.product_id).update(active=False)
    assert stk.low_stock() == [] and stk.low_stock_count() == 0


def test_annotate_product_stock(owner, make_product, extra_variant, django_assert_max_num_queries):
    product = make_product("Rosa")
    first = product.variants.get()
    second = extra_variant(product)
    Variant.objects.filter(pk=second.pk).update(active=True, price=Decimal("5.00"))
    _live()
    plain = make_product("Plain").variants.get()
    receive(owner, (first, 5, "1.00"), (second, 1, "1.00"))
    _set(first, reserved=1)
    with django_assert_max_num_queries(1):
        rows = {p.name_it: p for p in stk.annotate_product_stock(Product.objects.all())}
    assert rows["Rosa"].stock_available == 5  # (5 - 1) + 1
    assert rows["Rosa"].stock_low is True  # the second variant: 1 <= 3
    assert rows["Rosa"].stock_ever is True
    assert (rows["Plain"].stock_available, rows["Plain"].stock_low, rows["Plain"].stock_ever) == (
        0,
        False,
        False,
    )
    assert plain.pk


def test_product_available_falls_back_to_all_variants_when_none_is_active(owner, make_product):
    v = make_product("Rosa").variants.get()
    receive(owner, (v, 4, "1.00"))
    Product.objects.update(active=True)
    Variant.objects.update(active=False)
    (p,) = stk.annotate_product_stock(Product.objects.all())
    assert p.stock_available == 4


# ---- S2 by construction -------------------------------------------------------------------------


def test_every_staff_selector_result_is_free_of_cost(owner, staff, variant, supplier):
    _live()
    p = receive(staff, (variant, 2, COST), supplier_id=supplier.pk)
    results = [
        list(stk.stock_list()),
        stk.add_state(stk.stock_list()),
        stk.stock_card(variant.pk),
        list(stk.lots_public(variant.pk)),
        list(stk.movements(variant.pk)),
        stk.low_stock(),
        list(pur.purchase_list()),
        pur.purchase_detail(p.pk),
        list(pur.lines_public(p.pk)),
        list(pur.find_variants("ros")),
        list(pur.recent_variants(staff)),
        pur.last_supplier_for(staff),
        list(sup.supplier_list()),
        sup.supplier_detail(supplier.pk, viewer=staff, now=timezone.now() + timedelta(days=3)),
    ]
    text = _everything(*results)
    assert COST not in text and "7777" not in text
    for qs in (
        stk.stock_list(),
        stk.lots_public(variant.pk),
        stk.movements(variant.pk),
        pur.purchase_list(),
        pur.lines_public(p.pk),
        pur.find_variants("ros"),
        sup.supplier_list(),
    ):
        assert "unit_cost" not in _sql(qs)


def test_cost_keys_render_as_invalid_for_staff_templates(owner, variant):
    """A template that asks a public row for money gets the invalid marker, never a number."""
    _live()
    p = receive(owner, (variant, 2, COST))
    engine = Engine(string_if_invalid="INVALID%s")
    tpl = engine.from_string(
        "{% for r in rows %}"
        "{{ r.unit_cost }}|{{ r.value }}|{{ r.line_total }}|{{ r.total }}|{{ r.note }};"
        "{% endfor %}"
    )
    for rows in (
        list(stk.stock_list()),
        list(pur.lines_public(p.pk)),
        list(pur.purchase_list()),
        list(stk.lots_public(variant.pk)),
        list(stk.movements(variant.pk)),
    ):
        out = tpl.render(Context({"rows": rows}))
        assert "INVALID" in out and COST not in out
