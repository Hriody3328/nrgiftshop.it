"""The charts of Home: the period, who sees what, the page and its Excel file."""

# ruff: noqa: F401, F403, F405, F811

import io
import json
import zipfile
from datetime import date, timedelta

import pytest
from django.http import QueryDict
from django.utils import timezone

from apps.orders.models import OrderLineCost
from apps.portal.dashboard.period import preset, read_period
from apps.stock.models import StockLot
from apps.stock.selectors import alerts, insights

from .orders_fixtures import *
from .test_home import COST, HOME, costed

pytestmark = pytest.mark.django_db
XLSX = "/portal/insights.xlsx"
PROFIT = "17.23"


def ask(query: str):
    return read_period(QueryDict(query))


@pytest.mark.parametrize(
    ("key", "today", "first", "before"),
    [
        ("7d", date(2027, 1, 1), date(2026, 12, 26), (date(2026, 12, 19), date(2026, 12, 25))),
        ("month", date(2027, 3, 31), date(2027, 3, 1), (date(2027, 2, 1), date(2027, 2, 28))),
        ("month", date(2027, 1, 1), date(2027, 1, 1), (date(2026, 12, 1), date(2026, 12, 1))),
        ("12m", date(2027, 1, 1), date(2026, 2, 1), (date(2025, 2, 1), date(2026, 1, 1))),
        ("12m", date(2028, 2, 29), date(2027, 3, 1), (date(2026, 3, 1), date(2027, 2, 28))),
        ("12m", date(2026, 12, 31), date(2026, 1, 1), (date(2025, 1, 1), date(2025, 12, 31))),
    ],
)
def test_presets(key, today, first, before):
    p = preset(key, today)
    assert (p.first, p.last) == (first, today)
    assert (p.before_first, p.before_last) == before
    if key == "12m":
        assert p.unit == "month"
        assert len(p.buckets()) == len(p.before_buckets()) == 12


def test_reading_the_query():
    assert ask("").key == "30d" and ask("range=nonsense&ch=nonsense").channel == ""
    own = ask("from=2026-11-10&to=2026-11-12&ch=store")
    assert (own.key, own.channel, own.unit) == ("", "store", "day")
    assert (own.before_first, own.before_last) == (date(2026, 11, 7), date(2026, 11, 9))
    assert own.params == {"from": "2026-11-10", "to": "2026-11-12", "ch": "store"}
    assert ask("from=2025-01-15&to=2026-01-15").before_buckets() == []  # months do not line up
    today = preset("7d", timezone.localdate())
    assert ask(f"from={today.first}&to={today.last}").key == "7d"


@pytest.mark.parametrize(
    "query",
    [
        "from=junk",
        "to=2026-01-01",
        "from=2026-02-02&to=2026-01-01",
        "from=2001-01-01&to=2026-01-01",
        "from=2099-01-01&to=2099-02-01",
        "from=0001-01-01&to=2026-01-01",
        "to=9999-12-31",
    ],
)
def test_dates_that_cannot_be_used_give_the_default(query):
    p = ask(query)
    assert p.key == "30d" and len(p.errors) == 1


def test_owner_sees_profit_and_staff_never_do(staff_client, owner_client, costed):
    for query in ("", "?range=12m", "?ch=store", "?from=2026-01-01"):
        response = staff_client.get(HOME + query)
        html = response.content.decode()
        assert response.status_code == 200
        for text in ("Profit", "Margin", "Refunded", "By person", "value at cost", COST, PROFIT):
            assert text not in html, text
        assert [s["key"] for s in response.context["trend"]["data"]["series"]] == [
            "sales",
            "orders",
        ]
    page = owner_client.get(HOME)
    html = page.content.decode()
    for text in ("Profit", "Margin", "By person", "value at cost", PROFIT):
        assert text in html, text
    data = json.loads(page.context["trend_json"])
    profit = next(s for s in data["series"] if s["key"] == "profit")
    assert profit["now"][-1] == float(PROFIT) and len(profit["now"]) == 30


def test_the_channel_filter_follows_through(owner_client, costed):
    online = owner_client.get(HOME + "?ch=online").context
    store = owner_client.get(HOME + "?ch=store").context
    assert online["kpis"][1]["value"] == "1" and store["kpis"][1]["value"] == "0"
    # the split itself always shows both
    assert online["channels"] == store["channels"]
    assert any("ch=store" in c["url"] and "range=7d" in c["url"] for c in store["presets"])


def test_an_empty_shop_has_no_chart_and_no_error(owner_client):
    html = owner_client.get(HOME).content.decode()
    assert "No sales in this period" in html and "data-chart" not in html
    assert owner_client.get(XLSX).status_code == 200


def test_no_inline_style_or_script(owner_client, costed):
    html = owner_client.get(HOME).content.decode()
    part = html[html.index('id="insights"') : html.index("Latest orders")]
    assert " style=" not in part and "<script" not in part


def _text(response) -> str:
    with zipfile.ZipFile(io.BytesIO(response.content)) as book:
        return " ".join(book.read(n).decode() for n in book.namelist() if n.endswith(".xml"))


def test_excel(client, customer, staff_client, owner_client, costed):
    assert client.get(XLSX).status_code == 302
    client.force_login(customer)
    assert client.get(XLSX).status_code == 403
    owner = owner_client.get(XLSX + "?range=7d")
    assert owner["Content-Disposition"].endswith('.xlsx"') and "no-store" in owner["Cache-Control"]
    assert PROFIT in _text(owner) and "Value at cost" in _text(owner)
    staff = _text(staff_client.get(XLSX))
    for text in (PROFIT, COST, "Profit", "Value at cost", "Money by person", "Refunded for"):
        assert text not in staff, text


def test_today_is_compared_with_the_same_hours():
    """At 10:00 the day before counts until 10:00 too; a period that is over counts in full."""
    now = timezone.localtime()
    month = ask("range=7d")
    assert month.open_today
    assert abs(month.before.end - (now - timedelta(days=7))) < timedelta(hours=1, minutes=1)
    past = ask("from=2026-01-10&to=2026-01-11")
    assert not past.open_today and past.before.end == past.window.start


def test_a_loss_is_said_and_not_hidden(owner_client, costed):
    OrderLineCost.objects.update(profit="-4.00")
    page = owner_client.get(HOME)
    panel = next(p for p in page.context["top_products"] if p["key"] == "profit")
    assert panel["bars"] == [] and "1 sold at a loss" in panel["loss"]
    assert panel["loss"] in page.content.decode()


# --- stock, right now ---
def test_health_agrees_with_the_low_stock_card(owner, variant, variant2):
    stock_up(owner, variant, 40)
    stock_up(owner, variant2, 1)
    counts = insights.stock_health()
    assert counts == {"ok": 1, "low": 1, "out": 0}
    assert counts["low"] + counts["out"] == alerts.low_stock_count()


def test_slow_movers_need_old_stock_without_a_sale(owner, variant, variant2):
    stock_up(owner, variant, 5)
    stock_up(owner, variant2, 9)
    assert list(insights.slow_movers()) == []  # it only just arrived
    old = timezone.localdate() - timedelta(days=61)
    StockLot.objects.filter(variant=variant2).update(received_on=old)
    (row,) = insights.slow_movers()
    assert (row["variant_id"], row["pieces"], row["last_sold"]) == (variant2.pk, 9, None)
