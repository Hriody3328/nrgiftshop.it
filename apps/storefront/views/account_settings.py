"""Account settings: login methods, language, newsletter, log out everywhere (plan-007 S1)."""

from allauth.socialaccount.models import SocialAccount
from django.contrib import messages
from django.contrib.auth import logout
from django.http import Http404, HttpRequest, HttpResponse
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts import customer_services as services
from apps.accounts.models import CustomerProfile
from apps.storefront.decorators import customer_required
from apps.storefront.forms_account import LanguageForm, NewsletterForm

from .account import HOUR, _user, page, see_other, write_limited

SESSION_LANGUAGE_KEY = "nr_lang"


@customer_required
@require_http_methods(["GET", "HEAD"])
def settings_page(request: HttpRequest) -> HttpResponse:
    user = _user(request)
    newsletter = bool(
        CustomerProfile.objects.filter(user_id=user.pk)
        .values_list("newsletter_opt_in", flat=True)
        .first()
    )
    ctx = {
        "google_connected": SocialAccount.objects.filter(
            user_id=user.pk, provider="google"
        ).exists(),
        "has_password": user.has_usable_password(),
        "newsletter": newsletter,
        "nav": "settings",
    }
    return page(request, "storefront/account/settings.html", ctx)


@customer_required
@require_POST
def language(request: HttpRequest) -> HttpResponse:
    form = LanguageForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Choose a language from the list."))
        return see_other(reverse("storefront:account_settings"))
    limited = write_limited(request, "acct:write", 30, HOUR)
    if limited is not None:
        return limited
    code = form.cleaned_data["language"]
    try:
        services.set_language(_user(request), code)
    except services.InvalidInput:
        messages.error(request, _("Choose a language from the list."))
        return see_other(reverse("storefront:account_settings"))
    except services.NotCustomerError:
        raise Http404 from None
    request.session[SESSION_LANGUAGE_KEY] = code
    with translation.override(code):
        messages.success(request, _("Language saved."))
        url = reverse("storefront:account_settings")
    return see_other(url)


@customer_required
@require_POST
def newsletter(request: HttpRequest) -> HttpResponse:
    form = NewsletterForm(request.POST)
    form.is_valid()
    limited = write_limited(request, "acct:write", 30, HOUR)
    if limited is not None:
        return limited
    on = bool(form.cleaned_data.get("on"))
    try:
        services.set_newsletter(_user(request), on)
    except services.NotCustomerError:
        raise Http404 from None
    messages.success(
        request,
        _("You will receive our newsletter.") if on else _("You will not receive our newsletter."),
    )
    return see_other(reverse("storefront:account_settings"))


@customer_required
@require_POST
def signout_all(request: HttpRequest) -> HttpResponse:
    try:
        services.sign_out_everywhere(_user(request))
    except services.NotCustomerError:
        raise Http404 from None
    logout(request)
    messages.info(request, _("You have been logged out of all devices."))
    return see_other(reverse("storefront:login"))
