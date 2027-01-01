"""The Excel file of the Home charts: the same figures as the page, one sheet per report."""

from typing import Any

from django.http import HttpRequest, HttpResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.core.xlsx_export import Col, Head, Info, Sheet, Table, workbook_bytes
from apps.portal.reports.http import safe_filename, xlsx_response

from .build import Insights, slow
from .period import CHANNELS, Period, read_period


def _sheets(period: Period, *, owner: bool) -> list[Sheet]:
    data = Insights(period, owner=owner)
    channel = str(dict(CHANNELS)[period.channel]) if period.channel else _("All channels")
    line = f"{period.label} · {channel} · {_('sales before returns')}"
    money = [Col(_("Profit"), "money")] if owner else []

    def sheet(title: str, cols: list[Col], rows: list[list[Any]]) -> Sheet:
        return Sheet(title, [Head(title, line), Table(cols, rows)])

    kpis: list[tuple[str, Any]] = [
        (_("Sales"), data.total),
        (_("Orders"), data.orders),
        (_("Pieces sold"), data.pieces),
    ]
    if owner:
        kpis += [(_("Profit"), data.profit_total), (_("Refunded for returns"), data.refunded)]
    out = [
        Sheet(_("Summary"), [Head(_("Shop figures"), line), Info(kpis)]),
        sheet(
            _("By month") if period.unit == "month" else _("By day"),
            [Col(_("Date"), "date"), Col(_("Orders"), "int"), Col(_("Sales"), "money"), *money],
            [
                [day, *data.sales.get(day, (0, 0)), *([data.profit_on(day)] if owner else [])]
                for day in data.days
            ],
        ),
    ]
    goods = [Col(_("Pieces"), "int"), Col(_("Revenue"), "money"), *money]
    for title, name, rows in (
        (_("Products"), _("Product"), data.products),
        (_("Categories"), _("Category"), data.category_rows()),
    ):
        cells = [
            [r["name"], r["pieces"], r["revenue"], *([r["profit"]] if owner else [])] for r in rows
        ]
        out.append(sheet(title, [Col(name, width=36), *goods], cells))
    kinds = [("method", _("Money received"), _("Method"))]
    if owner:
        kinds.append(("person", _("Money by person"), _("Person")))
    for key, title, name in kinds:
        out.append(
            sheet(
                title,
                [Col(name, width=28), Col(_("Entries"), "int"), Col(_("Amount"), "money")],
                [[r["name"], r["n"], r["amount"]] for r in data.money_rows(key)],
            )
        )
    still = slow(owner=owner, limit=None)
    title = _("Not selling")
    words = _("No sale for %(n)s days, as of today") % {"n": still["days"]}
    out.append(
        Sheet(
            title,
            [
                Head(title, words),
                Table(
                    [
                        Col(_("Product"), width=36),
                        Col(_("Option"), width=18),
                        Col("SKU", width=16),
                        Col(_("Pieces"), "int"),
                        Col(_("Last sold"), "date"),
                        *([Col(_("Value at cost"), "money")] if owner else []),
                    ],
                    [
                        [
                            r["name"],
                            r["label"],
                            r["sku"],
                            r["pieces"],
                            r["last_sold"],
                            *([r["value"]] if owner else []),
                        ]
                        for r in still["rows"]
                    ],
                ),
            ],
        )
    )
    return out


@require_role(Role.OWNER, Role.STAFF)
@require_GET
def insights_xlsx(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    period = read_period(request.GET)
    owner = request.user.role == Role.OWNER  # type: ignore[union-attr]
    data = workbook_bytes(_sheets(period, owner=owner), title=_("Shop figures"))
    name = safe_filename("shop-figures", period.first, period.last, period.channel, ext="xlsx")
    return xlsx_response(data, filename=name)
