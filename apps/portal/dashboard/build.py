"""Puts the figures of the portal Home together: key figures, charts and lists, ready to draw.

Staff get sales, orders, money received, dues and stock. Profit, cost, refunds and the money per
person are read only when `owner` is true (S02): a staff page never holds them."""

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.money import format_eur
from apps.orders import insight_selectors as read
from apps.orders.models import OrderStatus as S
from apps.portal.payments.selectors import CHOICE_LABELS
from apps.portal.returns import texts as return_texts
from apps.portal.stock.present import dress
from apps.stock.selectors import insights as stock_read

from .period import CHANNELS, PRESETS, Period, query_of

ZERO = Decimal("0.00")
TOP = 7
SLOW_SHOWN = 6
HOURS_PER_CELL = 2
HEAT_STEPS = 5
OUTCOMES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("done", (S.DELIVERED, S.PARTIALLY_RETURNED)),
    ("open", (S.NEW, S.CONFIRMED, S.SHIPPED, S.READY_FOR_PICKUP)),
    ("lost", (S.CANCELLING, S.CANCELLED, S.REJECTED, S.EXPIRED, S.DELIVERY_REFUSED)),
    ("back", (S.RETURNED,)),
)


def _change(now: Decimal | int, before: Decimal | int) -> dict[str, Any]:
    """How a figure moved: the tone, and "+12%" ("" when there was nothing to compare with)."""
    tone = "up" if now > before else "down" if now < before else "same"
    text = ""
    if before > 0:
        percent = round((Decimal(now) - Decimal(before)) / Decimal(before) * 100)
        text = f"{percent:+d}%" if percent else "0%"
        tone = tone if percent else "same"
    return {"tone": tone, "text": text}


def _percent(part: Decimal | int, whole: Decimal | int) -> float:
    """Of a bar's full width, never negative. Display only."""
    return max(0.0, round(float(part) / float(whole) * 100, 1)) if whole and whole > 0 else 0.0


def _shares(parts: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parts of one whole (`n`) for a segmented bar: where each starts and how wide it is."""
    total = sum(p["n"] for p in parts)
    at = 0.0
    out = []
    for p in parts:
        width = float(p["n"]) / float(total) * 100 if total else 0.0
        out.append(p | {"x": f"{at:.2f}", "w": f"{width:.2f}", "share": f"{width:.0f}%"})
        at += width
    return out


def _spark(values: Sequence[Decimal | int]) -> str:
    """Points of a 100 x 24 sparkline; "" when there is nothing to draw."""
    if len(values) < 2 or not any(values):
        return ""
    low, high = float(min(0, *values)), float(max(values))
    span = (high - low) or 1.0
    step = 100 / (len(values) - 1)
    return " ".join(
        f"{i * step:.2f},{22 - (float(v) - low) / span * 20:.2f}" for i, v in enumerate(values)
    )


class Insights:
    """Everything the page, and the Excel file, says about one period."""

    def __init__(self, period: Period, *, owner: bool) -> None:
        self.period = period
        self.owner = owner
        self.days = period.buckets()
        self._sales(period)
        self.products = [dress(r) for r in read.products_sold(period.window)]
        self.pieces = sum(r["pieces"] for r in self.products)
        self.pieces_before = read.pieces_sold(period.before)
        self.money = read.money_received(period.window)
        self.profit: dict[date, Any] = {}
        self.profit_before: dict[date, Any] = {}
        self.refunded = ZERO
        if owner:
            from apps.orders import owner_selectors  # owner branch only (S02)

            self.profit = owner_selectors.profit_by_bucket(period.window, period.unit)
            self.profit_before = owner_selectors.profit_by_bucket(period.before, period.unit)
            by_product = owner_selectors.profit_by_product(period.window)
            for row in self.products:
                row["profit"] = by_product.get(row["product_id"], ZERO)
            self.refunded = owner_selectors.refunded_for_returns(period.window)

    def _sales(self, period: Period) -> None:
        """The channel split always shows both channels; every other figure follows the filter."""
        everything = read.Window(period.window.start, period.window.end)
        self.by_channel: dict[str, Decimal] = defaultdict(lambda: ZERO)
        self.sales: dict[date, tuple[int, Decimal]] = {}
        for row in read.sales(everything, period.unit):
            self.by_channel[row.channel] += row.amount
            if period.channel in ("", row.channel):
                n, amount = self.sales.get(row.bucket, (0, ZERO))
                self.sales[row.bucket] = (n + row.orders, amount + row.amount)
        self.sales_before: dict[date, tuple[int, Decimal]] = {}
        for row in read.sales(period.before, period.unit):
            n, amount = self.sales_before.get(row.bucket, (0, ZERO))
            self.sales_before[row.bucket] = (n + row.orders, amount + row.amount)

    # --- key figures --------------------------------------------------------------------------
    @property
    def total(self) -> Decimal:
        return sum((a for _n, a in self.sales.values()), ZERO)

    @property
    def orders(self) -> int:
        return sum(n for n, _a in self.sales.values())

    @property
    def profit_total(self) -> Decimal:
        return sum((p.profit for p in self.profit.values()), ZERO)

    @property
    def margin(self) -> str:
        revenue = sum((p.revenue for p in self.profit.values()), ZERO)
        return f"{round(self.profit_total / revenue * 100)}%" if revenue > 0 else ""

    def kpis(self) -> list[dict[str, Any]]:
        total_before = sum((a for _n, a in self.sales_before.values()), ZERO)
        orders_before = sum(n for n, _a in self.sales_before.values())
        average = self.total / self.orders if self.orders else ZERO
        average_before = total_before / orders_before if orders_before else ZERO
        amounts = [self.sales.get(d, (0, ZERO))[1] for d in self.days]
        counts = [self.sales.get(d, (0, ZERO))[0] for d in self.days]
        out = [
            {
                "key": "sales",
                "label": _("Sales"),
                "value": format_eur(self.total),
                "change": _change(self.total, total_before),
                "before": format_eur(total_before),
                "spark": _spark(amounts),
            },
            {
                "key": "orders",
                "label": _("Orders"),
                "value": str(self.orders),
                "change": _change(self.orders, orders_before),
                "before": str(orders_before),
                "spark": _spark(counts),
            },
            {
                "key": "average",
                "label": _("Average order"),
                "value": format_eur(average),
                "change": _change(average, average_before),
                "before": format_eur(average_before),
            },
            {
                "key": "pieces",
                "label": _("Pieces sold"),
                "value": str(self.pieces),
                "change": _change(self.pieces, self.pieces_before),
                "before": str(self.pieces_before),
            },
        ]
        if self.owner:
            before = sum((p.profit for p in self.profit_before.values()), ZERO)
            out.append(
                {
                    "key": "profit",
                    "label": _("Profit"),
                    "value": format_eur(self.profit_total),
                    "change": _change(self.profit_total, before),
                    "before": format_eur(before),
                    "note": _("Margin %(p)s") % {"p": self.margin} if self.margin else "",
                    "spark": _spark([self.profit_on(d) for d in self.days]),
                }
            )
        return out

    def profit_on(self, day: date) -> Decimal:
        point = self.profit.get(day)
        return point.profit if point else ZERO

    # --- the line chart -----------------------------------------------------------------------
    def trend(self) -> dict[str, Any]:
        """The data of the line chart (drawn by dashboard.js) and the same rows for its table."""
        month = self.period.unit == "month"
        before_days = self.period.before_buckets()

        def name(day: date) -> str:
            return date_format(day, "M Y" if month else "D j M")

        def series(
            key: str, label: str, now: Mapping[date, Any], before: Mapping[date, Any], pick: Any
        ) -> dict[str, Any]:
            money = key != "orders"
            text = format_eur if money else str
            a = [pick(now.get(d)) for d in self.days]
            b = [pick(before.get(d)) for d in before_days][: len(a)]
            return {
                "key": key,
                "label": label,
                "money": money,
                "now": [float(v) for v in a],
                "nowText": [text(v) for v in a],
                "before": [float(v) for v in b],
                "beforeText": [text(v) for v in b],
            }

        lines = [
            series("sales", _("Sales"), self.sales, self.sales_before, lambda v: v[1] if v else 0),
            series(
                "orders", _("Orders"), self.sales, self.sales_before, lambda v: v[0] if v else 0
            ),
        ]
        if self.owner:
            lines.append(
                series(
                    "profit",
                    _("Profit"),
                    self.profit,
                    self.profit_before,
                    lambda v: v.profit if v else 0,
                )
            )
        rows = [
            {"name": name(day), "cells": [line["nowText"][i] for line in lines]}
            for i, day in enumerate(self.days)
        ]
        return {
            "partial": self._partial_months() if month else "",
            "has": any(any(line["now"]) or any(line["before"]) for line in lines),
            "metrics": [{"key": line["key"], "label": line["label"]} for line in lines],
            "rows": rows,
            "data": {
                "names": [name(d) for d in self.days],
                "short": [date_format(d, "M" if month else "j M") for d in self.days],
                "beforeNames": [name(d) for d in before_days][: len(self.days)],
                "nowLabel": _("This period"),
                "beforeLabel": _("Period before"),
                "series": lines,
            },
        }

    def _partial_months(self) -> str:
        if self.period.key and self.period.open_today:
            return _("This month is not over yet.")
        return "" if self.period.key else _("The first and the last month may be partial.")

    # --- bars ---------------------------------------------------------------------------------
    def _metrics(self) -> list[tuple[str, str]]:
        out = [("revenue", _("Revenue")), ("pieces", _("Pieces"))]
        return [*out, ("profit", _("Profit"))] if self.owner else out

    def _ranked(self, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """The same rows ranked by each figure: one panel per figure, the page shows one."""
        rows = list(rows)
        out = []
        for key, label in self._metrics():
            best = sorted((r for r in rows if r[key] > 0), key=lambda r: -r[key])[:TOP]
            top = best[0][key] if best else 0
            whole = sum(r[key] for r in rows if r[key] > 0)
            losses = [r[key] for r in rows if r[key] < 0]
            out.append(
                {
                    "key": key,
                    "label": label,
                    "loss": _("%(n)s sold at a loss: %(a)s")
                    % {"n": len(losses), "a": format_eur(sum(losses))}
                    if losses
                    else "",
                    "bars": [
                        {
                            "name": r["name"],
                            "url": r.get("url", ""),
                            "value": str(r[key]) if key == "pieces" else format_eur(r[key]),
                            "w": f"{_percent(r[key], top):.1f}",
                            # a share of the winners alone would hide the losses
                            "share": "" if losses else f"{_percent(r[key], whole):.0f}%",
                        }
                        for r in best
                    ],
                }
            )
        return out

    def top_products(self) -> list[dict[str, Any]]:
        for row in self.products:
            row["url"] = reverse("portal:product_edit", kwargs={"product_id": row["product_id"]})
        return self._ranked(self.products)

    def category_rows(self) -> list[dict[str, Any]]:
        out: dict[int, dict[str, Any]] = {}
        for r in self.products:
            row = out.setdefault(
                r["category_id"],
                {
                    "name": dress({"name_it": r["category_it"], "name_en": r["category_en"]})[
                        "name"
                    ],
                    "pieces": 0,
                    "revenue": ZERO,
                    "profit": ZERO,
                },
            )
            for key in ("pieces", "revenue", "profit"):
                row[key] += r.get(key, 0)
        return sorted(out.values(), key=lambda r: -r["revenue"])

    def top_categories(self) -> list[dict[str, Any]]:
        return self._ranked(self.category_rows())

    def channels(self) -> dict[str, Any]:
        names = dict(CHANNELS)
        parts = [
            {"key": key, "label": str(names[key]), "n": self.by_channel[key]}
            for key in ("online", "store")
        ]
        out = [p | {"value": format_eur(p["n"])} for p in _shares(parts)]
        return {"has": any(p["n"] for p in out), "parts": out}

    def money_rows(self, by: str) -> list[dict[str, Any]]:
        """Money received by "method" or by "person" (PayPal has no person)."""
        sums: dict[Any, dict[str, Any]] = {}
        for r in self.money:
            if by == "method":
                key, name = r["method"], str(CHOICE_LABELS["method"][r["method"]])
            else:
                key, name = r["person_id"], r["person"] or _("PayPal (online)")
            row = sums.setdefault(key, {"name": name, "n": 0, "amount": ZERO})
            row["n"] += r["n"]
            row["amount"] += r["amount"]
        return sorted(sums.values(), key=lambda r: -r["amount"])

    def money_panels(self) -> list[dict[str, Any]]:
        kinds = [("method", _("By method"))]
        if self.owner:
            kinds.append(("person", _("By person")))
        out = []
        for key, label in kinds:
            rows = self.money_rows(key)
            top = max((r["amount"] for r in rows), default=ZERO)
            whole = sum((r["amount"] for r in rows if r["amount"] > 0), ZERO)
            bars = [
                {
                    "name": r["name"],
                    "url": "",
                    "value": format_eur(r["amount"]),
                    "w": f"{_percent(r['amount'], top):.1f}",
                    "share": f"{_percent(r['amount'], whole):.0f}%",
                }
                for r in rows
            ]
            out.append({"key": key, "label": label, "bars": bars})
        return out

    # --- orders -------------------------------------------------------------------------------
    def outcomes(self) -> dict[str, Any]:
        counts = read.placed_by_status(self.period.window)
        labels = {
            "done": _("Delivered"),
            "open": _("In progress"),
            "lost": _("Cancelled or expired"),
            "back": _("Returned"),
        }
        parts = [
            {"key": key, "label": labels[key], "n": sum(counts.get(s, 0) for s in states)}
            for key, states in OUTCOMES
        ]
        return {"total": sum(counts.values()), "parts": _shares(parts)}

    def returns(self) -> dict[str, Any]:
        counts = read.returns_by_reason(self.period.window)
        top = max(counts.values(), default=0)
        whole = sum(counts.values())
        bars = [
            {
                "name": return_texts.reason_label(reason),
                "value": str(n),
                "w": f"{_percent(n, top):.1f}",
                "share": f"{_percent(n, whole):.0f}%",
            }
            for reason, n in sorted(counts.items(), key=lambda i: -i[1])
        ]
        return {
            "total": whole,
            "bars": bars,
            "refunded": format_eur(self.refunded) if self.owner else "",
        }

    def busy(self) -> dict[str, Any]:
        """Weekday by two hours. `step` 0 (none) to 5 (the busiest)."""
        counts = read.busy_times(self.period.window)
        cells: dict[tuple[int, int], int] = defaultdict(int)
        for (day, hour), n in counts.items():
            cells[(day, hour // HOURS_PER_CELL)] += n
        top = max(cells.values(), default=0)
        columns = range(24 // HOURS_PER_CELL)
        hours = [f"{c * HOURS_PER_CELL:02d}-{(c + 1) * HOURS_PER_CELL:02d}" for c in columns]
        names = [(date_format(d, "D"), date_format(d, "l")) for d in _week()]
        rows = []
        for day, (short, name) in enumerate(names, start=1):
            row = []
            for c in columns:
                n = cells[(day, c)]
                text = ngettext("%(n)s order", "%(n)s orders", n) % {"n": n}
                step = -(-n * HEAT_STEPS // top) if n else 0
                row.append({"n": n, "step": step, "when": f"{name} {hours[c]}", "text": text})
            rows.append({"short": short, "name": name, "cells": row})
        best = ""
        if top:
            (day, c), _n = max(cells.items(), key=lambda i: i[1])
            best = f"{names[day - 1][1]} {hours[c]}"
        return {
            "best": best,
            "heads": [f"{c * HOURS_PER_CELL:02d}" for c in columns],
            "rows": rows,
        }


def _week() -> list[date]:
    """Monday to Sunday: 1 January 2024 was a Monday."""
    return [date(2024, 1, n) for n in range(1, 8)]


# --- right now (no period) --------------------------------------------------------------------
def dues() -> dict[str, Any]:
    ages = read.dues_by_age()
    top = max((a.amount for a in ages), default=ZERO)
    bars = [
        {
            "name": _("%(a)s to %(b)s days") % {"a": a.days_from, "b": a.days_to}
            if a.days_to is not None
            else _("%(a)s days and more") % {"a": a.days_from},
            "value": format_eur(a.amount),
            "w": f"{_percent(a.amount, top):.1f}",
            "share": ngettext("%(n)s order", "%(n)s orders", a.orders) % {"n": a.orders},
            "late": a.days_to is None and a.orders > 0,
        }
        for a in ages
    ]
    return {
        "orders": sum(a.orders for a in ages),
        "total": format_eur(sum((a.amount for a in ages), ZERO)),
        "bars": bars,
    }


def stock(*, owner: bool) -> dict[str, Any]:
    counts = stock_read.stock_health()
    url = reverse("portal:stock_list")
    parts = [
        {"key": "ok", "label": _("In stock"), "n": counts["ok"], "url": url},
        {"key": "low", "label": _("Low"), "n": counts["low"], "url": f"{url}?show=low"},
        {"key": "out", "label": _("Sold out"), "n": counts["out"], "url": f"{url}?show=out"},
    ]
    out: dict[str, Any] = {"total": sum(counts.values()), "parts": _shares(parts), "value": ""}
    if owner:
        from apps.stock.selectors.stock import stock_totals_with_cost  # owner branch only

        out["value"] = format_eur(stock_totals_with_cost().value)
    return out


def slow(*, owner: bool, limit: int | None = SLOW_SHOWN) -> dict[str, Any]:
    """Nothing sold for 60 days. The owner also sees the money tied up, the most money first."""
    rows = [dress(r) for r in stock_read.slow_movers()]
    if owner:
        from apps.stock.selectors.stock import stock_values_with_cost  # owner branch only

        values = stock_values_with_cost(r["variant_id"] for r in rows) if rows else {}
        for r in rows:
            r["value"] = values.get(r["variant_id"], ZERO)
        rows.sort(key=lambda r: -r["value"])
    for r in rows:
        r["url"] = reverse("portal:stock_card", kwargs={"variant_id": r["variant_id"]})
    return {
        "count": len(rows),
        "days": stock_read.SLOW_DAYS,
        "value": format_eur(sum((r["value"] for r in rows), ZERO)) if owner and rows else "",
        "rows": rows[:limit],
    }


def page_context(period: Period, *, owner: bool) -> dict[str, Any]:
    """Context of `portal/dashboard/_insights.html`."""
    data = Insights(period, owner=owner)
    home = reverse("portal:home")
    other = {"ch": period.channel} if period.channel else {}
    trend = data.trend()
    dates = {k: v for k, v in period.params.items() if k != "ch"}
    return {
        "period": period,
        "presets": [
            {
                "key": key,
                "label": label,
                "url": home + query_of({"range": key} | other),
                "on": period.key == key,
            }
            for key, label in PRESETS
        ],
        "channel_links": [
            {
                "key": key or "all",
                "label": label,
                "url": home + (query_of(dates | ({"ch": key} if key else {}))),
                "on": period.channel == key,
            }
            for key, label in CHANNELS
        ],
        "xlsx_url": reverse("portal:insights_xlsx") + query_of(period.params),
        "kpis": data.kpis(),
        "trend": trend,
        "trend_json": json.dumps(trend["data"]),
        "top_products": data.top_products(),
        "categories": data.top_categories(),
        "channels": data.channels(),
        "money": data.money_panels(),
        "outcomes": data.outcomes(),
        "returns": data.returns(),
        "busy": data.busy(),
        "dues": dues(),
        "stock": stock(owner=owner),
        "slow": slow(owner=owner),
    }
