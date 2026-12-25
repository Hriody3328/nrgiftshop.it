"""The Tax Free card of a counter sale's detail page (plan-023): what to show and which forms.
Display only: `apps.orders.services.tax_free` decides every write."""

from datetime import date
from typing import Any

from django.urls import reverse
from django.utils.formats import date_format

from apps.orders import portal_selectors as ps
from apps.orders.models import TAX_FREE_OTHER, Order, TaxFreeState
from apps.orders.selectors import Balance
from apps.orders.services import tax_free as service
from apps.shop import selectors as shop_selectors

from . import texts

S = TaxFreeState


def _record(rec: Any) -> dict[str, Any]:
    return {
        "id": rec.pk,
        "operator": rec.operator_other or rec.operator,
        "number": rec.form_number,
        "state": rec.state,
        "state_label": texts.tax_free_label(rec.state),
        "state_class": texts.TAX_FREE_STATE_CLASS.get(rec.state, ""),
        "created_at": rec.created_at,
        "validated_at": rec.validated_at,
        "cancelled_at": rec.cancelled_at,
        "reason": str(texts.TAX_FREE_REASON_LABELS.get(rec.reason_choice, ""))
        if rec.reason_choice
        else "",
        "live": rec.state != S.CANCELLED,
    }


def card(order: Order, bal: Balance, *, owner: bool) -> dict[str, Any]:
    """The context of `_tax_free.html` for a counter sale (an unlocked read, for display)."""
    settings = shop_selectors.get_settings()
    records = [_record(r) for r in ps.tax_free_records(order.pk)]
    live = next((r for r in records if r["live"]), None)
    latest = records[0] if records else None
    blocked = service.ineligible_reason(order, bal, settings.tax_free_min)
    late = service.is_late(order)
    can_add = live is None and blocked is None and (owner or not late)
    correct = (
        latest
        if ((latest and not latest["live"]) or (latest and latest["state"] == S.VALIDATED))
        else None
    )
    return {
        "records": records,
        "live": live,
        "latest": latest,
        "blocked": blocked if live is None else None,
        "warn": blocked if live else None,  # the live record's sale stopped qualifying
        "late": late,
        "late_staff": late and not owner,
        "can_add": can_add,
        "operators": [*settings.tax_free_operators, TAX_FREE_OTHER],
        "other_value": TAX_FREE_OTHER,
        "reasons": [(k, v) for k, v in texts.TAX_FREE_REASON_LABELS.items() if k],
        "minimum": settings.tax_free_min,
        "correct": correct if owner else None,
        "correct_targets": [
            (s, texts.tax_free_label(s)) for s in S.values if correct and s != correct["state"]
        ],
        "add_url": reverse("portal:order_tax_free_add", kwargs={"number": order.number}),
        "state_url": reverse("portal:order_tax_free_state", kwargs={"number": order.number}),
    }


def month_links(today: date) -> list[tuple[str, str]]:
    """(label, "YYYY-MM") for this month and the one before: the orders list's Tax Free links."""
    prev = date(today.year - 1, 12, 1) if today.month == 1 else date(today.year, today.month - 1, 1)
    # date_format, like the viewer's title: the link and the page it opens name the month alike.
    return [(date_format(d, "F Y"), d.strftime("%Y-%m")) for d in (today, prev)]
