"""Shop info, Shipping, Payments and their History (owner only). Thin: forms check shape,
`apps.shop` services own the rules, the lock and the audit row (plan-017)."""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from allauth.account.decorators import reauthentication_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.shop import selectors
from apps.shop.errors import PermissionDeniedError, StaleEditError, ValidationFailed
from apps.shop.models import ShopSettings
from apps.shop.services import settings as settings_service
from apps.shop.services import shipping as shipping_service

from .. import menu
from ..dialogs import in_modal
from . import history, texts
from .forms import PaymentsForm, ShippingForm, ShopInfoForm, StampedForm

REAUTH_STATE_KEY = "account_reauthentication_state"
TAB_KEYS = ("settings-shop", "settings-shipping", "settings-payments", "users")
SECTION_PAGES = {
    "shop": ("portal:settings_shop", gettext_lazy("Shop info")),
    "shipping": ("portal:settings_shipping", gettext_lazy("Shipping")),
    "payments": ("portal:settings_payments", gettext_lazy("Payments")),
}

# Pages with a written guide (owner 2026-12-29): portal/settings/help/<section>_<lang>.html
HELP_SECTIONS = ("shipping", "payments")
HELP_LANGS = (("en", "EN", "English"), ("bn", "BN", "বাংলা"), ("it", "IT", "Italiano"))


def _tabs(current: str) -> list[dict[str, Any]]:
    """Chips row. Users comes from the menu item so its URL is never reversed here."""
    items = {i.key: i for i in menu.all_items()}
    return [
        {
            "label": items[k].label,
            "url": items[k].url,
            "icon": items[k].icon_name,
            "on": k == current,
        }
        for k in TAB_KEYS
    ]


def _context(
    request: HttpRequest, section: str, form: StampedForm, row: ShopSettings, **extra: Any
) -> dict[str, Any]:
    return {
        "section": section,
        "form": form,
        "tabs": _tabs(f"settings-{section}"),
        "history_url": reverse("portal:settings_history", kwargs={"section": section}),
        "help_url": (
            reverse("portal:settings_help", kwargs={"section": section})
            if section in HELP_SECTIONS
            else ""
        ),
        "form_action": reverse(SECTION_PAGES[section][0]),
        "back_url": reverse("portal:home"),
        "warnings": [
            texts.translate(w)
            for w in selectors.warnings_for(section, row=row, methods=extra.get("methods"))
        ],
        "error_lines": [],
        "stale": False,
        **extra,
    }


def _apply_errors(form: StampedForm, errors: dict[str, list[str]]) -> list[str]:
    """Put service errors next to their fields; the rest become banner lines."""
    lines: list[str] = []
    for key, messages_ in errors.items():
        name = key.replace(".", "-")
        for message in messages_:
            text = texts.translate(message)
            if name in form.fields:
                form.add_error(name, text)
            else:
                lines.append(text)
    return lines


def _page(
    request: HttpRequest,
    *,
    section: str,
    template: str,
    form_class: type[StampedForm],
    form_kwargs: Callable[[], dict[str, Any]],
    save: Callable[[Any, datetime], ShopSettings],
) -> HttpResponse:
    row = selectors.get_settings()
    kwargs = form_kwargs()
    if request.method != "POST":
        # A page that was only looked at must not keep an older POST for replay after re-auth.
        request.session.pop(REAUTH_STATE_KEY, None)
        form = form_class(row=row, **kwargs)
        return render(request, template, _context(request, section, form, row, **kwargs))
    form = form_class(request.POST, request.FILES, row=row, **kwargs)
    if not form.is_valid():
        return render(
            request, template, _context(request, section, form, row, **kwargs), status=422
        )
    loaded_at = form.cleaned_data["loaded_at"]
    try:
        saved = save(form, loaded_at)
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except StaleEditError:
        ctx = _context(request, section, form, row, **kwargs)
        ctx["stale"] = True
        return render(request, template, ctx, status=409)
    except ValidationFailed as exc:
        lines = _apply_errors(form, exc.errors)
        ctx = _context(request, section, form, row, error_lines=lines, **kwargs)
        return render(request, template, ctx, status=422)
    changed = getattr(saved, form.stamp_field) != loaded_at
    messages.success(request, _("Saved.") if changed else _("Nothing changed."))
    return redirect(SECTION_PAGES[section][0])


@require_role(Role.OWNER)
def settings_shop(request: HttpRequest) -> HttpResponse:
    # No re-authentication here: the logo upload would be lost when the POST is replayed.
    return _page(
        request,
        section="shop",
        template="portal/settings/shop_info.html",
        form_class=ShopInfoForm,
        form_kwargs=dict,
        save=lambda form, loaded_at: settings_service.update_shop_info(
            actor=request.user,  # type: ignore[arg-type]
            loaded_at=loaded_at,
            **form.service_kwargs(),
        ),
    )


@require_role(Role.OWNER)
@reauthentication_required(allow_get=True)
def settings_payments(request: HttpRequest) -> HttpResponse:
    return _page(
        request,
        section="payments",
        template="portal/settings/payments.html",
        form_class=PaymentsForm,
        form_kwargs=dict,
        save=lambda form, loaded_at: settings_service.update_payments(
            actor=request.user,  # type: ignore[arg-type]
            loaded_at=loaded_at,
            data=settings_service.PaymentsInput(
                option_a_enabled=True,
                **{k: form.cleaned_data[k] for k in form.FIELDS},
                cod_caps=form.cleaned_data["cod_caps"],
                tax_free_operators=form.cleaned_data["tax_free_operators"],
            ),
        ),
    )


def _shipping_save(request: HttpRequest, form: ShippingForm, loaded_at: datetime) -> ShopSettings:
    methods = {}
    for m in form.methods:
        get = form.cleaned_data.get
        methods[m.code] = shipping_service.MethodInput(
            name_it=get(f"{m.code}-name_it", ""),
            name_en=get(f"{m.code}-name_en", ""),
            fee=get(f"{m.code}-fee"),  # type: ignore[arg-type]
            active=bool(get(f"{m.code}-active")),
            cutoff_time=get(f"{m.code}-cutoff_time"),
            cost_to_shop=get(f"{m.code}-cost_to_shop"),
            carrier=get(f"{m.code}-carrier"),
        )
    return shipping_service.update_shipping(
        actor=request.user,  # type: ignore[arg-type]
        loaded_at=loaded_at,
        free_shipping_threshold=form.cleaned_data["free_shipping_threshold"],
        methods=methods,
        express_caps=form.cleaned_data["express_caps"],
    )


@require_role(Role.OWNER)
@reauthentication_required(allow_get=True)
def settings_shipping(request: HttpRequest) -> HttpResponse:
    return _page(
        request,
        section="shipping",
        template="portal/settings/shipping.html",
        form_class=ShippingForm,
        form_kwargs=lambda: {"methods": selectors.shipping_methods()},
        save=lambda form, loaded_at: _shipping_save(request, form, loaded_at),
    )


@require_role(Role.OWNER)
@require_GET
def settings_history(request: HttpRequest, section: str) -> HttpResponse:
    if section not in SECTION_PAGES:
        raise Http404("Unknown section")
    page = Paginator(selectors.settings_history(section), 50).get_page(request.GET.get("page"))
    # the product history's timeline (products/_timeline.html): one card per day, newest first
    entries = []
    for e in page.object_list:
        lines = history.lines_for(e)
        entries.append(
            {
                "at": e.at,
                "who": history.actor_name(e),
                "lines": lines,
                "fields": lines,
                "title": _("Settings changed"),
                "icon": "pencil",
                "tone": "edit",
            }
        )
    context = {
        "section": section,
        "title": SECTION_PAGES[section][1],
        "tabs": _tabs(f"settings-{section}"),
        "back_url": reverse(SECTION_PAGES[section][0]),
        "entries": entries,
        "page": page,
        "empty_text": _("No changes yet."),
    }
    if in_modal(request):
        return render(request, "portal/settings/_history_modal.html", context)
    return render(request, "portal/settings/history.html", context)


@require_role(Role.OWNER)
@require_GET
def settings_help(request: HttpRequest, section: str) -> HttpResponse:
    """The written guide of a settings page, in English, Bangla and Italian (a switch picks one);
    the dialog from the page's Help button, or a full page on a direct load."""
    if section not in HELP_SECTIONS:
        raise Http404("No guide for this section")
    context = {
        "section": section,
        "title": SECTION_PAGES[section][1],
        "tabs": _tabs(f"settings-{section}"),
        "back_url": reverse(SECTION_PAGES[section][0]),
        "langs": [
            {
                "code": code,
                "short": short,
                "name": name,
                "template": f"portal/settings/help/{section}_{code}.html",
            }
            for code, short, name in HELP_LANGS
        ],
    }
    if in_modal(request):
        return render(request, "portal/settings/_help_modal.html", context)
    return render(request, "portal/settings/help.html", context)
