"""T13 (part): `_portal_gap()` reports a gap until every named order route is a real page."""

from types import SimpleNamespace
from unittest import mock

import pytest
from django.apps import apps as django_apps

from apps.orders import checks


def test_gap_while_routes_are_stubs_and_closes_when_replaced():
    real = checks._portal_gap()  # A0 stubs (before A3 / A4): the gap names them; later: none
    assert real == [] or "placeholder" in real[0]
    page = SimpleNamespace(func=lambda request: None)
    with mock.patch.object(checks, "resolve", return_value=page):
        assert checks._portal_gap() == []  # no gap once every route is a real view


def test_gap_names_stub_routes():
    stub = SimpleNamespace(func=SimpleNamespace(placeholder=True))
    with mock.patch.object(checks, "resolve", return_value=stub):
        (gap,) = checks._portal_gap()
    assert "plan-008" in gap and "placeholder" in gap
    for name, _ in checks.PORTAL_ROUTES:
        assert name in gap


def test_one_stub_is_enough():
    def fake_resolve(path):
        is_stub = path.endswith("/deliveries/")
        return SimpleNamespace(func=SimpleNamespace(placeholder=is_stub))

    with mock.patch.object(checks, "resolve", side_effect=fake_resolve):
        (gap,) = checks._portal_gap()
    assert "portal:deliveries" in gap and "portal:orders" not in gap


def test_gap_when_a_named_route_is_missing():
    routes = (*checks.PORTAL_ROUTES, ("portal:no_such_route", {}))
    with mock.patch.object(checks, "PORTAL_ROUTES", routes):
        (gap,) = checks._portal_gap()
    assert "plan-008" in gap and "portal:no_such_route" in gap


def test_gap_when_an_app_is_not_installed():
    real = django_apps.is_installed

    def fake(name):
        return False if name == "apps.fulfilment" else real(name)

    with mock.patch.object(checks.apps, "is_installed", side_effect=fake):
        (gap,) = checks._portal_gap()
    assert "plan-008" in gap and "not installed" in gap
    with mock.patch.object(checks.apps, "is_installed", side_effect=lambda n: n != "apps.portal"):
        (gap,) = checks._portal_gap()
    assert "not installed" in gap


@pytest.mark.django_db
def test_go_live_gaps_include_the_portal_gap():
    with mock.patch.object(checks, "_portal_gap", return_value=["the plan-008 order screens: x"]):
        assert "the plan-008 order screens: x" in checks.go_live_gaps()
    with mock.patch.object(checks, "_portal_gap", return_value=[]):
        assert not any(
            "plan-008" in g and "fulfilment privacy" not in g for g in checks.go_live_gaps()
        )
