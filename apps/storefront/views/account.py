"""Account home, profile and saved addresses (plan-007 S1).

Thin views (D0008): forms check the shape, `customer_services` owns the rules and the
transactions, `selectors` read. Every page is `harden()`ed (S09); every lookup filters by the
logged-in user, so another customer's id is a plain 404 (S06). Writes are plain POST + 303."""

from typing import Any, cast

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts import customer_services as services
from apps.accounts import selectors
from apps.accounts.models import CustomerProfile, User
from apps.core import ratelimit
from apps.orders.customer_selectors import OrderRow, customer_orders
from apps.storefront.decorators import customer_required
from apps.storefront.forms_account import AddressForm, ProfileForm

from .checkout import harden, too_many
from .tracking import STATUS_LABELS, _label

HOUR = 3600
WRITE_LIMIT = 30  # profile / address writes per hour per account


def page(
    request: HttpRequest, template: str, ctx: dict[str, Any], *, status: int = 200
) -> HttpResponse:
    ctx.setdefault("page_key", "account")
    return harden(render(request, template, ctx, status=status))


def see_other(url: str) -> HttpResponse:
    response = HttpResponseRedirect(url)
    response.status_code = 303
    return harden(response)


def write_limited(request: HttpRequest, scope: str, limit: int, window: int) -> HttpResponse | None:
    """Per-account limit, checked before any transaction. A 429 response, or None."""
    verdict = ratelimit.check_all([ratelimit.Scope(scope, str(request.user.pk), limit, window)])
    return None if verdict.allowed else too_many(verdict)


def _user(request: HttpRequest) -> User:
    return cast(User, request.user)  # customer_required guarantees a customer


def _phone_of(user: User) -> str:
    return (
        CustomerProfile.objects.filter(user_id=user.pk).values_list("phone", flat=True).first()
        or ""
    )


def _apply_service_errors(form: Any, exc: services.InvalidInput) -> None:
    for field, text in exc.errors.items():
        form.add_error(field if field in form.fields else None, _(text))


def order_rows(rows: list[OrderRow]) -> list[dict[str, Any]]:
    """The rows of `account/_order_card.html`: My orders and the account home."""
    return [{"row": r, "status_label": _label(STATUS_LABELS, r.status)} for r in rows]


@customer_required
@require_http_methods(["GET", "HEAD"])
def home(request: HttpRequest) -> HttpResponse:
    user = _user(request)
    mine = customer_orders(user.pk, 1)
    saved = selectors.addresses_of(user.pk)
    ctx = {
        "overview": selectors.customer_overview(user),
        "recent": order_rows(mine.rows[:3]),
        "order_count": mine.total,
        "address": saved[0] if saved else None,  # the default one comes first
        "welcome": request.GET.get("welcome") == "1",
        "nav": "home",
    }
    return page(request, "storefront/account/home.html", ctx)


def _profile_page(
    request: HttpRequest,
    form: ProfileForm,
    address_form: AddressForm | None,
    *,
    status: int = 200,
) -> HttpResponse:
    ctx = {
        "form": form,
        "address_form": address_form,
        "welcome": request.GET.get("welcome") == "1",
        "nav": "profile",
    }
    return page(request, "storefront/account/profile.html", ctx, status=status)


@customer_required
@require_http_methods(["GET", "HEAD", "POST"])
def profile(request: HttpRequest) -> HttpResponse:
    user = _user(request)
    needs_address = "address" in selectors.profile_status(user)[1]
    if request.method != "POST":
        form = ProfileForm(initial={"full_name": user.full_name, "phone": _phone_of(user)})
        address_form = (
            AddressForm(prefix="addr", initial={"recipient_name": user.full_name})
            if needs_address
            else None
        )
        return _profile_page(request, form, address_form)

    form = ProfileForm(request.POST)
    address_form = AddressForm(request.POST, prefix="addr") if needs_address else None
    forms_ok = form.is_valid()
    if address_form is not None:
        forms_ok = address_form.is_valid() and forms_ok
    if not forms_ok:
        return _profile_page(request, form, address_form, status=422)
    limited = write_limited(request, "acct:write", WRITE_LIMIT, HOUR)
    if limited is not None:
        return limited
    try:
        services.complete_profile(
            user,
            full_name=form.cleaned_data["full_name"],
            phone=form.cleaned_data["phone"],
            first_address=address_form.to_data() if address_form is not None else None,
        )
    except services.InvalidInput as exc:
        _apply_service_errors(form, exc)
        if address_form is not None:
            _apply_service_errors(address_form, exc)
        return _profile_page(request, form, address_form, status=422)
    except services.AddressLimit:
        messages.error(request, _("You have reached the limit of saved addresses."))
        return see_other(reverse("storefront:account_profile"))
    except services.NotCustomerError:
        raise Http404 from None
    messages.success(request, _("Your profile has been saved."))
    return see_other(reverse("storefront:account"))


@customer_required
@require_http_methods(["GET", "HEAD"])
def addresses(request: HttpRequest) -> HttpResponse:
    rows = selectors.addresses_of(request.user.pk)
    ctx = {
        "addresses": rows,
        "at_limit": len(rows) >= services.ADDRESS_LIMIT,
        "limit": services.ADDRESS_LIMIT,
        "nav": "addresses",
    }
    return page(request, "storefront/account/addresses.html", ctx)


def _address_page(
    request: HttpRequest, form: AddressForm, *, address_id: int | None, status: int = 200
) -> HttpResponse:
    ctx = {"form": form, "address_id": address_id, "nav": "addresses"}
    return page(request, "storefront/account/address_form.html", ctx, status=status)


@customer_required
@require_http_methods(["GET", "HEAD", "POST"])
def address_new(request: HttpRequest) -> HttpResponse:
    user = _user(request)
    if request.method != "POST":
        if len(selectors.addresses_of(user.pk)) >= services.ADDRESS_LIMIT:
            return _limit_page(request)
        return _address_page(
            request,
            AddressForm(initial={"recipient_name": user.full_name}),
            address_id=None,
        )
    form = AddressForm(request.POST)
    if not form.is_valid():
        return _address_page(request, form, address_id=None, status=422)
    limited = write_limited(request, "acct:write", WRITE_LIMIT, HOUR)
    if limited is not None:
        return limited
    try:
        services.add_address(user, form.to_data(), make_default=form.cleaned_data["make_default"])
    except services.InvalidInput as exc:
        _apply_service_errors(form, exc)
        return _address_page(request, form, address_id=None, status=422)
    except services.AddressLimit:
        return _limit_page(request)
    except services.NotCustomerError:
        raise Http404 from None
    messages.success(request, _("Address saved."))
    return see_other(reverse("storefront:account_addresses"))


def _limit_page(request: HttpRequest) -> HttpResponse:
    """409: the list, with the limit note (the add button is replaced by it)."""
    rows = selectors.addresses_of(request.user.pk)
    messages.error(
        request,
        _("You can save up to %(n)d addresses. Delete one to add another.")
        % {"n": services.ADDRESS_LIMIT},
    )
    ctx = {
        "addresses": rows,
        "at_limit": True,
        "limit": services.ADDRESS_LIMIT,
        "nav": "addresses",
    }
    return page(request, "storefront/account/addresses.html", ctx, status=409)


@customer_required
@require_http_methods(["GET", "HEAD", "POST"])
def address_edit(request: HttpRequest, pk: int) -> HttpResponse:
    user = _user(request)
    address = selectors.address_of(user.pk, pk)
    if address is None:
        raise Http404
    if request.method != "POST":
        return _address_page(request, AddressForm.from_address(address), address_id=pk)
    form = AddressForm(request.POST)
    if not form.is_valid():
        return _address_page(request, form, address_id=pk, status=422)
    limited = write_limited(request, "acct:write", WRITE_LIMIT, HOUR)
    if limited is not None:
        return limited
    try:
        services.update_address(
            user, pk, form.to_data(), make_default=form.cleaned_data["make_default"]
        )
    except services.InvalidInput as exc:
        _apply_service_errors(form, exc)
        return _address_page(request, form, address_id=pk, status=422)
    except (services.AddressNotFound, services.NotCustomerError):
        raise Http404 from None
    messages.success(request, _("Address saved."))
    return see_other(reverse("storefront:account_addresses"))


@customer_required
@require_POST
def address_delete(request: HttpRequest, pk: int) -> HttpResponse:
    limited = write_limited(request, "acct:write", WRITE_LIMIT, HOUR)
    if limited is not None:
        return limited
    try:
        services.delete_address(_user(request), pk)
    except (services.AddressNotFound, services.NotCustomerError):
        raise Http404 from None
    except services.LastAddress:
        messages.error(
            request, _("You need at least one saved address. Add another one before deleting this.")
        )
        return see_other(reverse("storefront:account_addresses"))
    messages.success(request, _("Address deleted."))
    return see_other(reverse("storefront:account_addresses"))


@customer_required
@require_POST
def address_default(request: HttpRequest, pk: int) -> HttpResponse:
    limited = write_limited(request, "acct:write", WRITE_LIMIT, HOUR)
    if limited is not None:
        return limited
    try:
        changed = services.set_default_address(_user(request), pk)
    except (services.AddressNotFound, services.NotCustomerError):
        raise Http404 from None
    if changed:
        messages.success(request, _("Default address updated."))
    return see_other(reverse("storefront:account_addresses"))
