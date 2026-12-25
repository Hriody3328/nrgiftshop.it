"""GDPR data export and account deletion pages (plan-007 S1, F18, F19).

The rules live in `apps.accounts.privacy_services` (plan-007 P1); these views only add the fresh
authentication, the rate limits, the wording of every blocker and the HTTP answers."""

import json
from typing import Any

from django.contrib import messages
from django.contrib.auth import logout
from django.http import HttpRequest, HttpResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_http_methods

from apps.storefront.decorators import customer_required, fresh_auth_required
from apps.storefront.forms_account import DeleteForm

from .account import HOUR, _user, page, see_other, write_limited
from .checkout import harden

DAY = 86400
EXPORT_LIMIT = 3  # per day per account
DELETE_LIMIT = 5  # per hour per account

# blocker code -> (what is open, what to do). Plain sentences; no numbers that can drift.
BLOCKER_TEXT = {
    "open_order": (
        gettext_lazy("You have an order that is not finished yet."),
        gettext_lazy("Wait until it is delivered or cancelled, then try again."),
    ),
    "under_review": (
        gettext_lazy("One of your orders is being checked by our team."),
        gettext_lazy("Try again when the check is finished, or contact us."),
    ),
    "return_window": (
        gettext_lazy("An order was delivered recently and can still be returned."),
        gettext_lazy("You can delete your account once the return period has passed."),
    ),
    "open_return": (
        gettext_lazy("A return of one of your orders is not finished yet."),
        gettext_lazy("Try again when the return is finished, or contact us."),
    ),
    "payment_in_flight": (
        gettext_lazy("A payment or refund is still being processed."),
        gettext_lazy("Try again in a few minutes."),
    ),
    "money_held": (
        gettext_lazy("The shop still owes you a refund or a credit."),
        gettext_lazy("We will settle it with you. Contact us if you have not heard from us."),
    ),
    "money_due": (
        gettext_lazy("A delivered order still has an amount to pay."),
        gettext_lazy("Pay the balance from the order page, then try again."),
    ),
    "paypal_claim_window": (
        gettext_lazy("A recent PayPal payment is still within the dispute period."),
        gettext_lazy("We must keep the delivery data until that period ends. Try again later."),
    ),
    "payment_unresolved": (
        gettext_lazy("A payment could not be confirmed yet."),
        gettext_lazy("Our team is checking it. Contact us if it takes long."),
    ),
    "refund_in_flight": (
        gettext_lazy("A refund is still on its way."),
        gettext_lazy("Wait until it arrives, then try again."),
    ),
    "webhook_pending": (
        gettext_lazy("PayPal has not finished reporting a payment."),
        gettext_lazy("Try again in a little while."),
    ),
    "label_open": (
        gettext_lazy("A parcel for one of your orders is being prepared or is on its way."),
        gettext_lazy("Wait until the order is delivered or cancelled, then try again."),
    ),
}
FALLBACK_TEXT = (
    gettext_lazy("Something on your account is still open."),
    gettext_lazy("Please contact us and we will help you."),
)


def blocker_rows(codes: Any) -> list[dict[str, Any]]:
    """Plain wording for each blocker code (unknown codes get a safe generic line)."""
    return [
        {
            "code": code,
            "what": (BLOCKER_TEXT.get(code) or FALLBACK_TEXT)[0],
            "todo": (BLOCKER_TEXT.get(code) or FALLBACK_TEXT)[1],
        }
        for code in codes
    ]


@customer_required
@fresh_auth_required
@require_http_methods(["GET", "HEAD", "POST"])
def export(request: HttpRequest) -> HttpResponse:
    if request.method != "POST":
        return page(request, "storefront/account/privacy_export.html", {"nav": "settings"})
    limited = write_limited(request, "acct:export", EXPORT_LIMIT, DAY)
    if limited is not None:
        return limited
    from apps.accounts import privacy_services

    try:
        data = privacy_services.export_personal_data(_user(request))
    except privacy_services.PrivacyError as exc:
        return _refused(exc)
    body = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    response = HttpResponse(body, content_type="application/json; charset=utf-8")
    stamp = timezone.localdate().isoformat()
    response["Content-Disposition"] = f'attachment; filename="nrgiftshop-data-{stamp}.json"'
    return harden(response)


def _refused(exc: Any) -> HttpResponse:
    """A privacy error the page guards should have caught (a race): its own status, plain text."""
    response = HttpResponse(
        _("This request cannot be completed for this account."),
        content_type="text/plain; charset=utf-8",
        status=int(exc.status),
    )
    return harden(response)


def _delete_page(
    request: HttpRequest,
    *,
    blockers: list[dict[str, Any]],
    form: DeleteForm | None = None,
    status: int = 200,
) -> HttpResponse:
    ctx = {"blockers": blockers, "form": form or DeleteForm(), "nav": "settings"}
    return page(request, "storefront/account/privacy_delete.html", ctx, status=status)


@customer_required
@fresh_auth_required
@require_http_methods(["GET", "HEAD", "POST"])
def delete(request: HttpRequest) -> HttpResponse:
    from apps.accounts import privacy_services

    user = _user(request)
    try:
        if request.method != "POST":
            rows = blocker_rows(privacy_services.erasure_blockers(user))
            return _delete_page(request, blockers=rows)
        form = DeleteForm(request.POST)
        if not form.is_valid():
            rows = blocker_rows(privacy_services.erasure_blockers(user))
            return _delete_page(request, blockers=rows, form=form, status=422)
    except privacy_services.PrivacyError as exc:
        return _refused(exc)
    limited = write_limited(request, "acct:delete", DELETE_LIMIT, HOUR)
    if limited is not None:
        return limited
    try:
        result = privacy_services.erase_customer(user)
    except privacy_services.PrivacyError as exc:
        return _refused(exc)
    if not result.done:
        return _delete_page(request, blockers=blocker_rows(result.blockers), status=409)
    logout(request)
    messages.success(request, _("Your account has been deleted. Thank you for shopping with us."))
    return see_other(reverse("storefront:home"))
