"""plan-029 A: the words for where a price change came from (product history, activity log)."""

import pytest
from django.utils.translation import override

from apps.audit.models import ActivityLog
from apps.portal.catalogue.tables import describe_activity

BASE = {"sku": "NR-1", "old": "10.00", "new": "12.00", "bulk": False}


@pytest.mark.parametrize(
    ("extra", "end"),
    [
        ({"source": {"kind": "product", "ref_id": None, "ref": ""}}, " · from product page"),
        (
            {"source": {"kind": "purchase", "ref_id": 5, "ref": "ACQ-2026-000005"}},
            " · from purchase ACQ-2026-000005",
        ),
        ({"source": {"kind": "stock_card", "ref_id": None, "ref": ""}}, " · from stock card"),
        ({"source": {"kind": "copy", "ref_id": None, "ref": ""}}, " · from copied product"),
        ({"source": {"kind": "bulk", "ref_id": None, "ref": ""}, "bulk": True}, " (bulk)"),
        ({"source": {"kind": "system", "ref_id": None, "ref": ""}}, ""),
        ({}, ""),  # logged before plan-029
        ({"bulk": True}, " (bulk)"),
        ({"source": {"kind": "later", "ref": "X"}}, ""),
        ({"source": "broken"}, ""),
        ({"source": {"kind": []}}, ""),
    ],
)
def test_the_line_says_where_the_price_came_from(extra, end):
    entry = ActivityLog(action="catalogue.price_changed", data={**BASE, **extra})
    with override("en"):  # the portal is English only (D0012)
        text = describe_activity(entry)
    assert text == f"Price NR-1: €10.00 → €12.00{end}"
