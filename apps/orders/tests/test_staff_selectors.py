"""T37 (service level): staff reads carry no cost; the owner view does (V24, V29)."""

import ast
import importlib
from pathlib import Path

import pytest

from apps.orders import owner_selectors, selectors
from apps.orders.services import ledger, lifecycle
from apps.orders.tests.svc import confirmed_c, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]

COST_MODELS = {"OrderCost", "OrderLineCost"}
UNIQUE_COST = "7.77"


def imported_names(module) -> set[str]:
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom | ast.Import):
            names |= {a.asname or a.name for a in node.names}
    return names


@pytest.mark.parametrize(
    "module_name",
    [
        "apps.orders.selectors",
        "apps.orders.pricing",
        "apps.orders.fingerprint",
        "apps.orders.rules",
        "apps.orders.portal_selectors",
        "apps.orders.actions",
    ],
)
def test_staff_modules_do_not_import_or_expose_the_cost_models(module_name):
    module = importlib.import_module(module_name)
    assert not COST_MODELS & imported_names(module)
    assert not any(hasattr(module, name) for name in COST_MODELS)


def test_owner_selectors_are_the_only_reader_of_the_cost_models():
    assert imported_names(owner_selectors) >= COST_MODELS


@pytest.fixture
def delivered(owner, staff, variant):
    stock_up(owner, variant, 10, cost=UNIQUE_COST)
    order = confirmed_c(owner, staff, variant)
    ledger.record_staff_payment(order, method="cash", amount=order.total, actor=staff)
    lifecycle.ready(order, actor=staff)
    from apps.orders.pin import pin_for

    order.refresh_from_db()
    lifecycle.deliver(order, actor=staff, pin=pin_for(order.pk, order.pin_version))
    return order


def test_staff_view_has_explicit_keys_and_no_cost(delivered):
    view = selectors.staff_order_view(delivered.pk)
    assert view is not None
    assert not {k for k in view.order if "cost" in k or "profit" in k}
    for rows in (view.lines, view.payments, view.credits, view.events):
        assert not {k for row in rows for k in row if "cost" in k or "profit" in k}
    assert UNIQUE_COST not in repr(view) and "15.54" not in repr(view)
    assert view.ledger["balance"] == 0 and view.ledger["payment_status"] == "paid"
    assert selectors.staff_order_view(10**9) is None


def test_tracking_view_shows_money_and_pin_but_never_cost(owner, staff, variant):
    stock_up(owner, variant, 10, cost=UNIQUE_COST)
    order = confirmed_c(owner, staff, variant)
    data = selectors.tracking_view(order)
    assert data["pickup_pin"] and len(data["pickup_pin"]) == 6
    assert UNIQUE_COST not in repr(data)
    assert data["ledger"]["paid"] == 0 and data["number"] == order.number


def test_events_activity_log_and_notifications_never_hold_cost(delivered):
    from apps.audit.models import ActivityLog
    from apps.notify.models import NotificationOutbox
    from apps.orders.models import OrderEvent

    blob = repr(list(OrderEvent.objects.values("data", "reason")))
    blob += repr(list(ActivityLog.objects.values("data", "action")))
    blob += repr(list(NotificationOutbox.objects.values("context")))
    assert UNIQUE_COST not in blob and "15.54" not in blob and "profit" not in blob


def test_owner_view_adds_the_cost_rows(delivered):
    result = owner_selectors.owner_order_view(delivered.pk)
    assert result is not None
    view, costs = result
    assert str(costs["lines"][0]["cost_total"]) == "15.54"
    assert str(costs["profit_total"]) == "34.46"
    assert costs["shipping_cost_to_shop"] == 0
    assert view.order["id"] == delivered.pk
    assert owner_selectors.owner_order_view(10**9) is None
