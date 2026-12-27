"""Contact page: parse, rate limit, call the service, render (plan-003 F7, flow §13)."""

import hashlib
import hmac
import math

from allauth.core.internal.httpkit import get_client_ip
from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.audit.context import ip_key as make_ip_key
from apps.catalogue.public_selectors import find_public_product
from apps.content.errors import ContactInvalid
from apps.content.page_selectors import contact_privacy_code_at
from apps.content.services.contact import submit_contact_message
from apps.core import ratelimit
from apps.orders.models import Order
from apps.storefront.forms_contact import ContactForm, make_token, token_issued_at

HOUR, DAY = 3600, 86400


def _lang() -> str:
    return "en" if (translation.get_language() or "it").startswith("en") else "it"


GLOBAL_SCOPE = ratelimit.Scope("contact:all", "all", 200, DAY)


def _email_key(email: str) -> str:
    """Keyed hash, so the bucket table does not hold a plain (guessable) email hash."""
    msg = email.strip().lower().encode()
    return hmac.new(settings.IP_HASH_SALT.encode(), msg, hashlib.sha256).hexdigest()


def _client_scopes(ip: str, email: str) -> list[ratelimit.Scope]:
    return [
        ratelimit.Scope("contact:ip", ip, 5, HOUR),
        ratelimit.Scope("contact:ip-day", ip, 20, DAY),
        ratelimit.Scope("contact:email", _email_key(email), 3, HOUR),
    ]


def _check_limits(ip: str, email: str) -> ratelimit.Result:
    """Per-client limits first; the shop-wide bucket counts only posts those allowed, so one
    client that is already refused cannot fill it and lock the form for everyone."""
    verdict = ratelimit.check_all(_client_scopes(ip, email))
    if not verdict.allowed:
        return verdict
    g = GLOBAL_SCOPE
    return ratelimit.hit(g.scope, g.key, limit=g.limit, window_seconds=g.window_seconds)


def _shown_privacy_code(token: str) -> str:
    """The privacy text in force when the form was rendered (the signed `ts` says when)."""
    return contact_privacy_code_at(token_issued_at(token) or timezone.now())


def _product_prefill(request: HttpRequest) -> str:
    slug = (request.GET.get("product") or "")[:120]
    if not slug:
        return ""
    lang = _lang()
    product, _canonical = find_public_product(slug, lang)
    if product is None:
        return ""
    name = (product.name_en if lang == "en" else product.name_it) or product.name_it
    return _("Product: %(name)s") % {"name": name} + "\n\n"


def _order_prefill(request: HttpRequest) -> str:
    """`?order=<number>` quotes the order only when it belongs to the logged-in customer."""
    number = (request.GET.get("order") or "")[:40]
    user = request.user
    if not number or not user.is_authenticated:
        return ""
    if not Order.objects.filter(number=number, user_id=user.pk).exists():
        return ""
    return _("Order: %(number)s") % {"number": number} + "\n\n"


def _initial(request: HttpRequest) -> dict[str, str]:
    """Customers get name and email filled in; the message starts with the product or order."""
    initial = {"message": _product_prefill(request) or _order_prefill(request)}
    user = request.user
    if user.is_authenticated and getattr(user, "role", "") == "customer" and user.erased_at is None:
        initial["name"] = user.full_name[:100]
        initial["email"] = user.email
    return initial


def _render(
    request: HttpRequest,
    form: ContactForm,
    *,
    status: int = 200,
    retry_minutes: int = 0,
    token: str = "",
) -> HttpResponse:
    response = render(
        request,
        "storefront/contact.html",
        {
            "page_key": "contact",
            "form": form,
            "token": token or make_token(),
            "sent": False,
            "retry_minutes": retry_minutes,
        },
        status=status,
    )
    response["Cache-Control"] = "no-store"
    return response


@require_http_methods(["GET", "HEAD", "POST"])
def contact(request: HttpRequest) -> HttpResponse:
    if request.method != "POST":
        if request.GET.get("sent") == "1":
            response = render(
                request, "storefront/contact.html", {"page_key": "contact", "sent": True}
            )
            response["Cache-Control"] = "no-store"
            return response
        return _render(request, ContactForm(initial=_initial(request)))

    form = ContactForm(request.POST)
    if form.honeypot_filled():
        return HttpResponseRedirect(f"{request.path}?sent=1")  # fake success: nothing saved
    if not form.is_valid():
        return _render(request, form, status=422, token=form.reusable_token())
    if form.too_fast():
        return HttpResponseRedirect(f"{request.path}?sent=1")  # fake success: nothing saved

    data = form.cleaned_data
    ip = make_ip_key(get_client_ip(request))
    verdict = _check_limits(ip, data["email"])  # outside any transaction
    if not verdict.allowed:
        response = _render(
            request,
            form,
            status=429,
            retry_minutes=max(1, math.ceil(verdict.retry_after / 60)),
            token=form.reusable_token(),
        )
        response["Retry-After"] = str(verdict.retry_after)
        return response
    try:
        submit_contact_message(
            name=data["name"],
            email=data["email"],
            phone=data["phone"],
            message=data["message"],
            language=_lang(),
            ip_key=ip,
            privacy_version=_shown_privacy_code(data["ts"]),
        )
    except ContactInvalid:
        form.add_error(None, _("Please check the fields and try again."))
        return _render(request, form, status=422, token=form.reusable_token())
    return HttpResponseRedirect(f"{request.path}?sent=1")
