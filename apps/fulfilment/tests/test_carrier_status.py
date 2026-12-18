"""The carrier status table (ids partly unconfirmed: see the module docstring)."""

import pytest

from apps.fulfilment.carrier_status import next_status


@pytest.mark.parametrize("status_id", [3, 4, 5, 6])
def test_transit_ids(status_id):
    assert next_status(status_id, "label_created") == "in_transit"


def test_delivered_and_failed_announcement():
    assert next_status(11, "in_transit") == "delivered_by_carrier"
    assert next_status(1002, "label_created") == "problem"


def test_ready_to_send_and_unknown_ids_change_nothing():
    for status_id in (1000, 0, 7, 12, 999, 5000):
        assert next_status(status_id, "label_created") is None


@pytest.mark.parametrize(
    ("current", "expected"),
    [
        ("label_created", "voided"),
        ("label_pending", "voided"),
        ("in_transit", "problem"),
        ("delivered_by_carrier", "problem"),
    ],
)
def test_cancelled_voids_only_an_unused_label(current, expected):
    assert next_status(2000, current) == expected
