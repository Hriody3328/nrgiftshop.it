"""OT12 (stock check), OT15 (delete blocker), OT16 (migration constraints), the slot check."""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.catalogue import hooks
from apps.marketing import checks
from apps.marketing.catalogue_hooks import variants_in_offers
from apps.marketing.models import Offer, OfferLine
from apps.marketing.offer_checks import check_offer_counters, check_offer_windows
from apps.marketing.services import offers
from apps.marketing.tests.offer_helpers import line, make_offer
from apps.marketing.tests.test_offer_services import base
from apps.orders.pricing_providers import isolated_registry
from apps.orders.tests.svc import assert_stock_ok, place
from apps.stock.checks import run_checks

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


def test_the_counter_check_is_registered_and_clean_for_real_traffic(owner, stocked):
    make_offer(owner, line(stocked, qty=5))
    place((stocked, 3))
    assert check_offer_counters() == [] and check_offer_windows() == []
    assert_stock_ok()


def test_the_counter_check_detects_a_manual_drift(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=5))
    place((stocked, 2))
    ol = offer.lines.get()
    OfferLine.objects.filter(pk=ol.pk).update(reserved_qty=1)
    [problem] = check_offer_counters()
    assert f"Offer line #{ol.pk}" in problem and "reserved 1 vs reserved uses 2" in problem
    assert any("Offer line" in p for p in run_checks())  # registered with the stock job
    OfferLine.objects.filter(pk=ol.pk).update(reserved_qty=2, sold_qty=1)
    assert "sold 1 vs consumed uses 0" in check_offer_counters()[0]


def test_the_window_check_detects_a_line_that_left_its_offer(owner, stocked):
    offer = offers.create_offer(actor=owner, data=base(line(stocked)))
    ol = offer.lines.get()
    assert check_offer_windows() == []
    OfferLine.objects.filter(pk=ol.pk).update(ends_at=offer.ends_at + timedelta(hours=1))
    assert check_offer_windows() == [f"Offer line #{ol.pk}: window differs from offer #{offer.pk}"]
    OfferLine.objects.filter(pk=ol.pk).update(
        ends_at=offer.ends_at, starts_at=offer.starts_at - timedelta(hours=1)
    )
    assert len(check_offer_windows()) == 1  # starts before the offer
    OfferLine.objects.filter(pk=ol.pk).update(starts_at=offer.starts_at + timedelta(hours=1))
    assert check_offer_windows() == []  # a line added later starts after the offer (A13)


def test_the_slot_check_fails_on_the_noop_provider_and_passes_on_the_real_one():
    assert checks.check_offer_slot() == []
    with isolated_registry(empty=True):
        [err] = checks.check_offer_slot()
    assert err.id == "marketing.E002"


def test_the_blocker_is_registered_with_the_catalogue():
    assert variants_in_offers in hooks.registered_hooks()[1]


def test_a_variant_in_a_running_or_scheduled_offer_cannot_be_deleted(owner, stocked, variant2):
    assert variants_in_offers([stocked.pk]) == []
    offer = offers.create_offer(actor=owner, data=base(line(stocked)))  # scheduled
    [reason] = variants_in_offers([stocked.pk])
    assert "has not ended" in reason
    assert variants_in_offers([variant2.pk]) == []
    assert variants_in_offers([stocked.pk, variant2.pk]) == [reason]
    offers.delete_offer(offer.pk, actor=owner)
    assert variants_in_offers([stocked.pk]) == []


def test_an_ended_offer_keeps_its_variant_for_the_reports(owner, stocked):
    offer = make_offer(owner, line(stocked))
    offers.end_now(offer.pk, actor=owner)
    [reason] = variants_in_offers([stocked.pk])
    assert "kept for the reports" in reason


def constraint_names() -> dict[str, str]:
    with connection.cursor() as cur:
        cur.execute(
            "SELECT conname, contype FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid WHERE t.relname = 'marketing_offerline'"
        )
        return dict(cur.fetchall())


def test_ot16_the_exclusion_constraints_and_checks_exist():
    found = constraint_names()
    assert found["mkt_offerline_no_variant_overlap"] == "x"
    assert found["mkt_offerline_no_product_overlap"] == "x"
    for name in ("mkt_offerline_counters_ok", "mkt_offerline_window_ok", "mkt_offerline_value_ok"):
        assert found[name] == "c"
    with connection.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'btree_gist'")
        assert cur.fetchone() == (1,)
    assert Offer._meta.get_field("slug").unique


@pytest.mark.django_db(transaction=True)
def test_ot16_the_migration_goes_back_and_forward_with_orders_present(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=3))
    place((stocked, 2))
    offer_id = offer.pk
    executor = MigrationExecutor(connection)
    try:
        executor.migrate([("marketing", "0001_initial")])
        assert "marketing_offerline" not in connection.introspection.table_names()
    finally:
        MigrationExecutor(connection).migrate(
            MigrationExecutor(connection).loader.graph.leaf_nodes()
        )
    assert "marketing_offerline" in connection.introspection.table_names()
    assert constraint_names()["mkt_offerline_no_variant_overlap"] == "x"
    assert not Offer.objects.filter(pk=offer_id).exists()  # the offer tables were rebuilt empty
