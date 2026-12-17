"""The owner's Activity log (plan-008 F20). Thin: parse the filters, call the audit selector,
turn the rows into words (`labels`), render. Read-only, owner only (staff get a 403)."""

import re
from typing import Any
from urllib.parse import urlencode

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from apps.accounts.models import Role, User
from apps.accounts.permissions import require_role
from apps.audit.selectors import activity_page
from apps.orders.models import Order
from apps.portal.orders.views import protect

from . import labels

PAGE_SIZE = 50
_ID = re.compile(r"[0-9]{1,17}")
ORDER_NUMBER = re.compile(r"NR-\d{4}-\d{6,}")


def _positive_int(raw: str) -> int | None:
    return int(raw) if _ID.fullmatch(raw) else None


@require_role(Role.OWNER)
@require_GET
def activity_list(request: HttpRequest) -> HttpResponse:
    actor_raw = request.GET.get("actor", "").strip()
    area = request.GET.get("area", "").strip()
    number = request.GET.get("order", "").strip().upper()
    before_id = _positive_int(request.GET.get("before", "").strip())
    actor_id = _positive_int(actor_raw)
    if area not in labels.AREA_KEYS:
        area = ""

    people = {
        u.pk: u
        for u in User.objects.filter(role__in=[Role.OWNER, Role.STAFF]).order_by(
            "full_name", "email"
        )
    }
    order_error = ""
    object_id: int | None = None
    no_match = False
    if number:
        if not ORDER_NUMBER.fullmatch(number):
            order_error = _("Enter an order number like NR-2026-000123.")
            no_match = True
        else:
            object_id = Order.objects.filter(number=number).values_list("pk", flat=True).first()
            if object_id is None:
                order_error = _("No order with this number.")
                no_match = True

    rows: list[dict[str, Any]] = []
    next_url = ""
    if not no_match:
        page = activity_page(
            actor_id=actor_id,
            area=area or None,
            order_id=object_id,
            before_id=before_id,
            limit=PAGE_SIZE,
        )
        refs = labels.object_refs(page.rows, people)
        rows = [
            {
                "at": r.at,
                "who": labels.actor_label(r),
                "what": labels.action_label(r),
                "object": refs.get(r.pk),
            }
            for r in page.rows
        ]
        if page.next_before_id is not None:
            next_url = _url(actor_raw if actor_id else "", area, number, page.next_before_id)

    filters_on = bool(actor_id or area or number)
    response = render(
        request,
        "portal/activity/list.html",
        {
            "rows": rows,
            "next_url": next_url,
            "order_error": order_error,
            "filters_on": filters_on,
            "list_url": reverse("portal:activity_log"),
            "actor_id": actor_id,
            "area": area,
            "number": number,
            "people": [
                {"id": p.pk, "name": p.full_name or p.email, "on": p.pk == actor_id}
                for p in people.values()
            ],
            "areas": [(key, label, key == area) for key, label in labels.AREAS],
        },
    )
    return protect(response, form=False)


def _url(actor: str, area: str, number: str, before: int) -> str:
    params = {k: v for k, v in (("actor", actor), ("area", area), ("order", number)) if v}
    params["before"] = str(before)
    return f"{reverse('portal:activity_log')}?{urlencode(params)}"
