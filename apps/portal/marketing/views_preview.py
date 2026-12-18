"""The live preview, the code generator and the product picker of the coupon form (plan-011
K28, F1). The owner only; none of them writes anything."""

from dataclasses import replace
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.marketing import preview as preview_mod
from apps.marketing.selectors import product_choices
from apps.marketing.services.coupons import CouponInput, generate_code
from apps.portal.catalogue.forms.products import MoneyField
from apps.portal.orders.views import protect
from apps.portal.stock.forms import clean_q

from .forms import CouponForm, product_labels
from .texts import translate

SAMPLE = Decimal("60.00")
MIN_SAMPLE = Decimal("0.01")
MAX_SAMPLE = Decimal("100000.00")
PREVIEW_CODE = "SAMPLE"


def sample_subtotal(raw: str | None) -> Decimal:
    """The sample cart total typed by the owner; a blank, junk or out-of-range value is 60."""
    try:
        value = MoneyField(required=False).clean(raw or "")
    except ValidationError:
        return SAMPLE
    if value is None or not MIN_SAMPLE <= value <= MAX_SAMPLE:
        return SAMPLE
    return Decimal(value)


def preview_context(data: CouponInput | None, subtotal: Decimal) -> dict[str, Any]:
    """Template context of `_preview.html`. The sample cart is priced as if the coupon were
    usable now: start, end, status, limits and recipients are left out (they are checked at save
    and at checkout), so the owner sees the line the customer will see."""
    if data is None:
        return {"pv": None, "sample": subtotal}
    shown = replace(
        data,
        code=data.code.strip() or PREVIEW_CODE,
        status="active",
        starts_at=None,
        ends_at=None,
        max_uses=None,
        max_uses_per_customer=None,
        personal=False,
        recipients=(),
    )
    result = preview_mod.preview(shown, sample_subtotal=subtotal)
    errors = [translate(m) for msgs in result.errors.values() for m in msgs]
    after = result.quote.subtotal - result.quote.coupon_discount if result.quote else subtotal
    return {"pv": result, "pv_errors": errors, "sample": subtotal, "after": after}


@require_role(Role.OWNER)
@require_POST
def coupon_preview(request: HttpRequest) -> HttpResponse:
    """The form as it stands now, priced on a sample cart. Always 200 (errors are shown inside)."""
    form = CouponForm(request.POST)
    subtotal = sample_subtotal(request.POST.get("sample_subtotal"))
    if form.is_valid():
        context = preview_context(form.to_input(), subtotal)
    else:
        context = {
            "pv": True,
            "pv_errors": [str(m) for msgs in form.errors.values() for m in msgs],
            "sample": subtotal,
        }
    return protect(render(request, "portal/coupons/_preview.html", context))


@require_role(Role.OWNER)
@require_GET
def coupon_generate_code(request: HttpRequest) -> HttpResponse:
    """The code box with a fresh random code (the unique constraint stays the final guard)."""
    context = {"code_value": generate_code(), "code_errors": [], "code_locked": False}
    return protect(render(request, "portal/coupons/_code_field.html", context), form=False)


@require_role(Role.OWNER)
@require_GET
def coupon_products(request: HttpRequest) -> HttpResponse:
    """The product picker of one group (`target` = include / exclude): the products already
    chosen (checked chips) and up to 20 matches of the search (unchecked)."""
    target = "exclude" if request.GET.get("target") == "exclude" else "include"
    name = f"{target}_products"
    chosen = {int(i) for i in request.GET.getlist(name) if i.isdigit()}
    found = [c for c in product_choices(clean_q(request.GET.get("q"))) if c.id not in chosen]
    context = {
        "target": target,
        "field": name,
        "chosen": product_labels(chosen),
        "found": found,
    }
    return protect(render(request, "portal/coupons/_product_picks.html", context), form=False)
