"""OT08: the offer under real threads on PostgreSQL (F3, OF15, A1, OF5)."""

import threading
import time
from datetime import timedelta
from decimal import Decimal

import pytest

from apps.marketing import errors
from apps.marketing.models import OfferLine, OfferUse
from apps.marketing.services import offer_uses, offers
from apps.marketing.tests.offer_helpers import line, make_offer
from apps.marketing.tests.test_offer_services import base, same_as
from apps.orders.errors import OfferChanged
from apps.orders.models import Order, OrderLine
from apps.orders.tests.svc import assert_stock_ok, fingerprint_for, items_of, place, stock_up
from apps.orders.tests.test_races import run_threads

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("shop_ready")]
D = Decimal


def fp_for(variant, qty=1):
    return fingerprint_for(
        items_of((variant, qty)), option="A", delivery="standard", cap="50100", user=None
    )


def buyer(variant, tag, fp):
    return lambda: place(
        (variant, 1), ip=f"ip-{tag}", session=f"s-{tag}", email=f"{tag}@x.test", fingerprint=fp
    )


def test_two_buyers_one_offer_unit_exactly_one_gets_the_offer_price(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=1))
    fp = fp_for(stocked)  # both pages were rendered while the unit was still there
    results = run_threads(buyer(stocked, "a", fp), buyer(stocked, "b", fp))
    placed = [r for r in results if not isinstance(r, Exception)]
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(placed) == 1 and len(failed) == 1 and isinstance(failed[0], OfferChanged)
    assert Order.objects.count() == 1 and OfferUse.objects.filter(state="reserved").count() == 1
    ol = offer.lines.get()
    assert (ol.reserved_qty, ol.sold_qty) == (1, 0)
    assert OrderLine.objects.get().unit_price == D("20.00")
    assert_stock_ok()


def test_many_buyers_never_oversell_the_offer_qty(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=3))
    fps = [fp_for(stocked) for _ in range(6)]
    results = run_threads(*[buyer(stocked, f"t{i}", fps[i]) for i in range(6)])
    placed = [r for r in results if not isinstance(r, Exception)]
    assert 1 <= len(placed) <= 3  # a stale page is refused; nobody got more than the 3 units
    assert all(isinstance(r, OfferChanged) for r in results if isinstance(r, Exception))
    ol = offer.lines.get()
    assert ol.reserved_qty == len(placed) <= 3
    assert OfferUse.objects.filter(state="reserved").count() == len(placed)
    assert_stock_ok()


def test_placement_racing_end_now_never_deadlocks_or_drifts(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=5))
    fp = fp_for(stocked)
    results = run_threads(buyer(stocked, "a", fp), lambda: offers.end_now(offer.pk, actor=owner))
    assert not isinstance(results[1], Exception)
    if isinstance(results[0], Exception):
        assert isinstance(results[0], OfferChanged) and OfferUse.objects.count() == 0
    else:
        assert OfferUse.objects.filter(state="reserved").count() == 1
    assert_stock_ok()


def test_a1_placement_over_two_offers_vs_an_edit_of_one_of_them(owner, stocked, variant2):
    stock_up(owner, variant2, 20)
    x = make_offer(owner, line(stocked, qty=5), title_en="X")
    y = make_offer(owner, line(variant2, qty=5), title_en="Y")
    items = items_of((stocked, 1), (variant2, 1))
    fp = fingerprint_for(items, option="A", delivery="standard", cap="50100", user=None)
    new_end = x.ends_at + timedelta(hours=1)

    def edit():  # adds a variant of Y to X: refused by the overlap check, never locks Y's lines
        return offers.update_offer(
            x.pk, actor=owner, loaded_at=x.updated_at,
            data=same_as(x, line(stocked, qty=5), line(variant2, qty=1), ends_at=new_end),
        )  # fmt: skip

    def order():
        return place(items=items, ip="ip-a", session="s-a", fingerprint=fp)

    results = run_threads(order, edit)
    assert isinstance(results[1], errors.ValidationFailed)
    assert not isinstance(results[0], Exception) or isinstance(results[0], OfferChanged)
    assert_stock_ok()
    assert y.lines.count() == 1 and x.lines.count() == 1


def test_an_edit_racing_a_placement_serialises_on_the_line_lock(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=5))
    fp = fp_for(stocked)

    def edit():
        return offers.update_offer(
            offer.pk, actor=owner, loaded_at=offer.updated_at,
            data=same_as(offer, line(stocked, qty=5, value="50")),
        )  # fmt: skip

    results = run_threads(buyer(stocked, "a", fp), edit)
    assert not isinstance(results[1], Exception)
    if isinstance(results[0], Exception):
        assert isinstance(results[0], OfferChanged)  # the edit moved the stamp first
    else:
        assert OrderLine.objects.get().unit_price == D("20.00")  # the order won, then the edit
    assert_stock_ok()


def test_two_creates_for_the_same_variant_and_window_only_one_wins(owner, stocked):
    data = base(line(stocked))
    results = run_threads(
        lambda: offers.create_offer(actor=owner, data=data),
        lambda: offers.create_offer(
            actor=owner, data=data.__class__(**{**data.__dict__, "title_en": "Other"})
        ),
    )
    ok = [r for r in results if not isinstance(r, Exception)]
    bad = [r for r in results if isinstance(r, Exception)]
    assert len(ok) == 1 and len(bad) == 1 and isinstance(bad[0], errors.ValidationFailed)
    assert OfferLine.objects.count() == 1


def _hold_first_after_lock(monkeypatch, *, wait_for: threading.Event | None, hold: float = 0.0):
    """Wrap `offer_uses._lock_lines`: the first caller keeps its row locks until `wait_for` is
    set (plus `hold` seconds); the second caller announces itself, then blocks on the lock."""
    real = offer_uses._lock_lines
    guard = threading.Lock()
    calls: list[int] = []
    first_locked, second_here = threading.Event(), threading.Event()

    def wrapper(ids):
        with guard:
            calls.append(1)
            mine = len(calls)
        if mine == 1:
            rows = real(ids)
            first_locked.set()
            (wait_for or second_here).wait(10)
            time.sleep(hold)
            return rows
        first_locked.wait(10)
        second_here.set()
        return real(ids)

    monkeypatch.setattr(offer_uses, "_lock_lines", wrapper)
    return first_locked, second_here


def test_the_loser_of_a_real_reserve_race_gets_offer_changed_not_an_integrity_error(
    owner, stocked, monkeypatch
):
    offer = make_offer(owner, line(stocked, qty=1))
    fp = fp_for(stocked)
    _hold_first_after_lock(monkeypatch, wait_for=None)  # both are past their quotes before A saves
    results = run_threads(buyer(stocked, "a", fp), buyer(stocked, "b", fp))
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(failed) == 1 and isinstance(failed[0], OfferChanged)
    ol = offer.lines.get()
    assert (ol.reserved_qty, ol.sold_qty) == (1, 0)
    assert OfferUse.objects.filter(state="reserved").count() == 1 and Order.objects.count() == 1
    assert_stock_ok()


def test_a1_an_edit_that_passes_the_overlap_check_while_a_placement_holds_x_and_y(
    owner, stocked, variant2, monkeypatch
):
    stock_up(owner, variant2, 20)
    x = make_offer(owner, line(stocked, qty=5), title_en="X")
    make_offer(owner, line(variant2, qty=5), title_en="Y")
    items = items_of((stocked, 1), (variant2, 1))
    fp = fingerprint_for(items, option="A", delivery="standard", cap="50100", user=None)
    started = threading.Event()
    first_locked, _second = _hold_first_after_lock(monkeypatch, wait_for=started, hold=0.3)

    def order():
        return place(items=items, ip="ip-a", session="s-a", fingerprint=fp)

    def edit():  # passes the overlap pre-check (a later end), then queues on X's line lock
        first_locked.wait(10)
        started.set()
        return offers.update_offer(
            x.pk, actor=owner, loaded_at=x.updated_at,
            data=same_as(x, line(stocked, qty=5), ends_at=x.ends_at + timedelta(hours=1)),
        )  # fmt: skip

    results = run_threads(order, edit)  # run_threads fails the test when a thread hangs
    for r in results:
        assert not isinstance(r, Exception) or isinstance(
            r, errors.MarketingError | OfferChanged
        ), r
    assert_stock_ok()
