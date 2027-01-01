"""The line that says what the money of an order still needs, and the most each manual refund can
be (review of 2027-01-01). It must never say "no money is open" while the shop holds money."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.orders.selectors import Balance
from apps.orders.services import ledger, lifecycle
from apps.orders.tests.svc import confirmed_c
from apps.portal.payments import selectors
from apps.portal.payments.present import manual_limits, next_step
from apps.portal.tests.test_money_panel_manual import (  # noqa: F401  (fixtures)
    cancelling_cash,
    category,
    customer,
    english,
    fake_paypal,
    make_product,
    owner,
    owner_page,
    shop_ready,
    staff,
    stocked,
    variant,
    variant2,
)

D = Decimal


def panel(status, *, paid="0", credits="0", deposit="", refunds=(), attempts=(), **kw):
    return SimpleNamespace(
        order=SimpleNamespace(status=status),
        balance=Balance(total=D("50"), credits=D(credits), paid=D(paid), paypal_net=D(paid)),
        refused_deposit=deposit,
        refund_attempts=[SimpleNamespace(status=s, amount=D(a), reason=r) for s, a, r in refunds],
        attempts=[SimpleNamespace(status=s, amount=D(a)) for s, a in attempts],
        unclassified=kw.get("unclassified", []),
        refund_codes=kw.get("codes", ()),
    )


@pytest.mark.parametrize(
    ("given", "kind", "amount"),
    [
        (panel("cancelling", paid="50"), "back", "50"),
        (panel("cancelling"), "none", "0"),
        # an order that ended while it held money, balance closed by a credit
        (panel("expired", paid="50"), "back", "50"),
        (panel("cancelled", paid="20", credits="30"), "back", "20"),
        (panel("rejected", paid="20", credits="30"), "back", "20"),
        (panel("expired"), "none", "0"),
        (panel("delivery_refused", paid="15", credits="35", deposit="refund"), "back", "15"),
        (panel("delivery_refused", paid="15", credits="35", deposit="keep"), "kept", "15"),
        (panel("delivery_refused", paid="60", credits="0", deposit="keep"), "over", "10"),
        (panel("delivered", paid="60"), "over", "10"),
        (panel("delivered", paid="50"), "none", "0"),
        (panel("shipped", paid="20"), "due", "30"),
        # after the delivery a gap is a chargeback, never a payment to ask for
        (panel("delivered", paid="20"), "taken", "30"),
        (panel("returned", paid="0"), "taken", "50"),
        (panel("delivered", paid="30", unclassified=[1]), "classify", "0"),
        # PayPal already has (part of) it
        (panel("cancelling", paid="50", refunds=[("pending", "50", "cancel")]), "wait", "0"),
        (panel("cancelling", paid="50", refunds=[("unknown", "50", "cancel")]), "wait", "0"),
        (panel("cancelling", paid="50", refunds=[("pending", "20", "cancel")]), "back", "30"),
        (panel("cancelling", paid="50", refunds=[("failed", "50", "cancel")]), "back", "50"),
        (panel("delivered", paid="60", refunds=[("pending", "10", "correction")]), "wait", "0"),
        # a return's refund brings its own credit: the overpaid part stays
        (panel("delivered", paid="60", refunds=[("pending", "10", "return")]), "over", "10"),
        (panel("new", attempts=[("capturing", "50")]), "wait", "0"),
        (panel("new", attempts=[("pending", "15")]), "due", "35"),
        (panel("new", attempts=[("created", "50")]), "due", "50"),
    ],
)
def test_what_the_money_needs(given, kind, amount):
    step = next_step(given)
    assert (step.kind, step.amount) == (kind, D(amount))
    assert step.gives_back is (kind in ("back", "over"))


def test_a_refund_paypal_has_not_confirmed_opens_the_history():
    mixed = [("pending", "20", "cancel"), ("unknown", "10", "cancel")]
    step = next_step(panel("cancelling", paid="50", refunds=mixed))
    assert (step.amount, step.refunding, step.unsure) == (D("20"), D("20"), D("10"))
    assert step.show_history and step.busy
    assert not next_step(panel("cancelling", paid="50", refunds=[mixed[1]])).busy
    assert next_step(panel("delivered", paid="20")).show_history
    assert next_step(panel("new", attempts=[("needs_owner", "50")])).show_history
    assert not next_step(panel("delivered", paid="50", attempts=[("captured", "50")])).show_history


def test_a_correction_is_never_offered_for_more_than_the_overpaid_part():
    over = panel("cancelled", paid="60", codes=("late", "correction"))
    assert manual_limits(over, D("40")) == {"late": D("40"), "correction": D("10")}
    assert manual_limits(over, D("5")) == {"late": D("5"), "correction": D("5")}
    assert manual_limits(panel("cancelled", codes=("late",)), D("5")) == {}


# --- on the page -------------------------------------------------------------------------------
@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready", "english")
@pytest.mark.parametrize("choice", ["keep", "refund"])
def test_a_refused_delivery_says_what_was_decided(client, owner, staff, stocked, choice):
    order = confirmed_c(owner, staff, stocked)
    ledger.record_staff_payment(order, method="cash", amount=D("15.00"), actor=staff)
    lifecycle.ready(order, actor=staff)
    lifecycle.refuse_delivery(order, actor=owner, reason="not home", deposit=choice)
    order.refresh_from_db()
    assert selectors.refused_deposit(order) == choice
    page = " ".join(owner_page(client, owner, order).split())
    assert "No money is open on this order." not in page
    if choice == "keep":
        assert "the shop keeps <strong>€15.00</strong>" in page
        assert '<details class="pm-more" open>' not in page
    else:
        assert "<strong>€15.00</strong> still has to go back to the customer." in page
        assert '<details class="pm-more" open>' in page


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready", "english")
def test_every_reason_carries_its_own_most(client, owner, staff, cancelling_cash):
    # 10.00 too much on an order that is being cancelled: two reasons, two limits
    ledger.Payment.objects.create(
        order=cancelling_cash, kind="payment", method="cash", amount=D("10.00"), recorded_by=staff
    )
    page = owner_page(client, owner, cancelling_cash)
    assert 'value="cancel" data-limit="50.00"' in page
    assert 'value="correction" data-limit="10.00"' in page
