"""Product parts: photos, options and values, variants. HTMX actions answer with the re-rendered
panel (409 / 422 included); plain form posts get a flash message and a redirect (S3: every nested
id must belong to the product in the URL, else 404)."""

from typing import Any

from django import forms
from django.contrib import messages
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue.errors import CatalogueError, ValidationFailed
from apps.catalogue.models import OptionValue, ProductImage, ProductOption, Variant
from apps.catalogue.services import images, options, variants
from apps.catalogue.services.prices import FROM_PRODUCT
from apps.portal.dialogs import in_modal

from ..forms.products import (
    AltForm,
    ImageForm,
    OptionForm,
    OptionRenameForm,
    ValueForm,
    VariantForm,
    add_service_errors,
)
from ._common import (
    current_user,
    deny_if_forbidden,
    detail_or_404,
    edit_url,
    error_lines,
    is_owner,
    product_or_404,
    respond_panel,
    status_for,
)


def _invalid(form: forms.Form) -> ValidationFailed:
    """A form that failed validation, as the domain error the panels already understand."""
    errors = {k: [str(m) for m in v] for k, v in form.errors.items()}
    return ValidationFailed("Invalid input.", errors=errors)


def _image_of(product_id: int, image_id: int) -> ProductImage:
    return get_object_or_404(ProductImage, pk=image_id, product_id=product_id)


def _option_of(product_id: int, option_id: int) -> ProductOption:
    return get_object_or_404(ProductOption, pk=option_id, product_id=product_id)


def _variant_of(product_id: int, variant_id: int) -> Variant:
    qs = Variant.objects.select_related("value1", "value2")
    return get_object_or_404(qs, pk=variant_id, product_id=product_id)


# --- photos ------------------------------------------------------------


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_image_add(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    product = product_or_404(product_id)
    form = ImageForm(request.POST, request.FILES)
    if not form.is_valid():
        return respond_panel(request, product_id, "images", exc=_invalid(form))
    try:
        images.add_product_image(
            product,
            form.cleaned_data["image"],
            actor=current_user(request),
            alt_it=form.cleaned_data["alt_it"],
            alt_en=form.cleaned_data["alt_en"],
        )
    except CatalogueError as exc:
        return respond_panel(request, product_id, "images", exc=exc)
    return respond_panel(request, product_id, "images", success=_("Photo added."))


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_image_edit(
    request: HttpRequest, product_id: int, image_id: int, **kwargs: int | str
) -> HttpResponse:
    product_or_404(product_id)
    image = _image_of(product_id, image_id)
    actor = current_user(request)
    move = request.POST.get("move")
    try:
        if move:
            if move not in ("up", "down"):
                return HttpResponseBadRequest("Unknown move.")
            images.move_image(image, move, actor=actor)
        else:
            form = AltForm(request.POST)
            if not form.is_valid():
                return respond_panel(request, product_id, "images", exc=_invalid(form))
            images.update_image_alt(image, actor=actor, **form.cleaned_data)
    except CatalogueError as exc:
        return respond_panel(request, product_id, "images", exc=exc)
    return respond_panel(request, product_id, "images", success=_("Photo updated."))


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_image_delete(
    request: HttpRequest, product_id: int, image_id: int, **kwargs: int | str
) -> HttpResponse:
    product_or_404(product_id)
    image = _image_of(product_id, image_id)
    try:
        images.delete_image(image, actor=current_user(request))
    except CatalogueError as exc:
        return respond_panel(request, product_id, "images", exc=exc)
    return respond_panel(request, product_id, "images", success=_("Photo removed."))


# --- options and values ------------------------------------------------


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_option_add(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    product = product_or_404(product_id)
    form = OptionForm(request.POST)
    if not form.is_valid():
        return respond_panel(request, product_id, "variants", exc=_invalid(form))
    try:
        options.add_option(
            product,
            actor=current_user(request),
            name_it=form.cleaned_data["name_it"],
            name_en=form.cleaned_data["name_en"],
            values=form.value_pairs(),
        )
    except CatalogueError as exc:
        return respond_panel(request, product_id, "variants", exc=exc)
    return respond_panel(request, product_id, "variants", success=_("Option added."))


def _value_of(request: HttpRequest, option: ProductOption) -> OptionValue:
    raw = request.POST.get("value_id", "")
    pk = int(raw) if raw.isdigit() and len(raw) < 10 else 0
    return get_object_or_404(OptionValue, pk=pk, option_id=option.pk)


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_option_edit(
    request: HttpRequest, product_id: int, option_id: int, **kwargs: int | str
) -> HttpResponse:
    product_or_404(product_id)
    option = _option_of(product_id, option_id)
    actor = current_user(request)
    op = request.POST.get("op", "")
    try:
        if op == "save":  # the dialog: name, values and order at once
            option_form = OptionForm(request.POST)
            if not option_form.is_valid():
                return respond_panel(request, product_id, "variants", exc=_invalid(option_form))
            options.save_option(
                option,
                actor=actor,
                name_it=option_form.cleaned_data["name_it"],
                name_en=option_form.cleaned_data["name_en"],
                rows=option_form.rows,
                known=option_form.known_ids(),
            )
        elif op == "rename":
            form = OptionRenameForm(request.POST)
            if not form.is_valid():
                return respond_panel(request, product_id, "variants", exc=_invalid(form))
            options.update_option(option, actor=actor, **form.cleaned_data)
        elif op == "add_value":
            value_form = ValueForm(request.POST)
            if not value_form.is_valid():
                return respond_panel(request, product_id, "variants", exc=_invalid(value_form))
            options.add_value(option, actor=actor, **value_form.cleaned_data)
        elif op == "rename_value":
            value = _value_of(request, option)
            value_form = ValueForm(request.POST)
            if not value_form.is_valid():
                return respond_panel(request, product_id, "variants", exc=_invalid(value_form))
            options.update_value(value, actor=actor, **value_form.cleaned_data)
        elif op == "move_value":
            direction = request.POST.get("dir", "")
            if direction not in ("up", "down"):
                return HttpResponseBadRequest("Unknown direction.")
            options.move_value(_value_of(request, option), direction, actor=actor)
        else:
            return HttpResponseBadRequest("Unknown operation.")
    except CatalogueError as exc:
        return respond_panel(request, product_id, "variants", exc=exc)
    return respond_panel(request, product_id, "variants", success=_("Option updated."))


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_option_delete(
    request: HttpRequest, product_id: int, option_id: int, **kwargs: int | str
) -> HttpResponse:
    product_or_404(product_id)
    option = _option_of(product_id, option_id)
    try:
        options.remove_option(option, actor=current_user(request))
    except CatalogueError as exc:
        return respond_panel(request, product_id, "variants", exc=exc)
    return respond_panel(request, product_id, "variants", success=_("Option removed."))


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_value_delete(
    request: HttpRequest, product_id: int, option_id: int, value_id: int, **kwargs: int | str
) -> HttpResponse:
    product_or_404(product_id)
    option = _option_of(product_id, option_id)
    value = get_object_or_404(OptionValue, pk=value_id, option_id=option.pk)
    try:
        options.remove_value(value, actor=current_user(request))
    except CatalogueError as exc:
        return respond_panel(request, product_id, "variants", exc=exc)
    return respond_panel(request, product_id, "variants", success=_("Value removed."))


# --- variants ----------------------------------------------------------


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_variants_generate(
    request: HttpRequest, product_id: int, **kwargs: int | str
) -> HttpResponse:
    product = product_or_404(product_id)
    try:
        created = variants.generate_variants(product, actor=current_user(request))
    except CatalogueError as exc:
        return respond_panel(request, product_id, "variants", exc=exc)
    note = _("%(n)d variants created.") % {"n": len(created)}
    return respond_panel(request, product_id, "variants", success=note)


def _variant_page(
    request: HttpRequest,
    form: VariantForm,
    product_id: int,
    variant: Variant | None,
    *,
    status: int = 200,
    lines: list[str] | None = None,
) -> HttpResponse:
    context: dict[str, Any] = {
        "form": form,
        "product": detail_or_404(product_id),
        "variant": variant,
        "is_owner": is_owner(request),
        "error_lines": lines or [],
    }
    modal = in_modal(request)
    if modal:  # the editor page has its own id_loaded_at, id_price ...: keep the dialog's ids apart
        form.auto_id = "vm_%s"
    template = "portal/products/_variant_modal.html" if modal else "portal/products/variant.html"
    return render(request, template, context, status=status)


def _variant_saved(request: HttpRequest, product_id: int, note: str) -> HttpResponse:
    """Saved from the dialog: the variants panel takes the answer's place and the dialog closes;
    from the full page: a flash message and back to the product."""
    if in_modal(request):
        response = respond_panel(request, product_id, "variants")
        response["HX-Retarget"] = "#panel-variants"
        response["HX-Reswap"] = "outerHTML"
        response["HX-Trigger"] = "peModalClose"
        return response
    messages.success(request, note)
    return redirect(edit_url(product_id, "panel-variants"))


@require_role(Role.OWNER, Role.STAFF)
def product_variant_new(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    product = detail_or_404(product_id)
    owner = is_owner(request)
    if not list(product.options.all()):
        messages.error(request, _("Add an option (like Size) before adding a variant."))
        return redirect(edit_url(product_id, "panel-variants"))
    if request.method != "POST":
        initial = {"weight_g": 0, "low_stock_threshold": 3, **VariantForm.free_values(product)}
        form = VariantForm(product=product, owner=owner, initial=initial)
        return _variant_page(request, form, product_id, None)
    form = VariantForm(request.POST, product=product, owner=owner)
    if not form.is_valid():
        return _variant_page(request, form, product_id, None, status=422)
    actor = current_user(request)
    kwargs_ = form.variant_kwargs()
    kwargs_["active"] = owner and bool(form.cleaned_data.get("active"))
    try:
        variants.add_variant(product, actor=actor, source=FROM_PRODUCT, **kwargs_)
    except ValidationFailed as exc:
        add_service_errors(form, exc.errors, error_lines(exc))
        return _variant_page(request, form, product_id, None, status=422)
    except CatalogueError as exc:
        deny_if_forbidden(exc)
        return _variant_page(
            request, form, product_id, None, status=status_for(exc), lines=error_lines(exc)
        )
    return _variant_saved(request, product_id, _("Variant added."))


@require_role(Role.OWNER, Role.STAFF)
def product_variant_edit(
    request: HttpRequest, product_id: int, variant_id: int, **kwargs: int | str
) -> HttpResponse:
    product = detail_or_404(product_id)
    variant = _variant_of(product_id, variant_id)
    owner = is_owner(request)
    if request.method != "POST":
        form = VariantForm(product=product, owner=owner, initial=VariantForm.initial_for(variant))
        return _variant_page(request, form, product_id, variant)
    form = VariantForm(request.POST, product=product, owner=owner)
    if not form.is_valid():
        return _variant_page(request, form, product_id, variant, status=422)
    changes = form.variant_kwargs()
    changes["active"] = bool(form.cleaned_data.get("active"))
    loaded_at = form.cleaned_data.get("loaded_at")
    if loaded_at is None:  # an edit form always carries it
        form.add_error("loaded_at", _("Reload the page and try again."))
        return _variant_page(request, form, product_id, variant, status=422)
    try:
        variants.update_variant(
            variant,
            actor=current_user(request),
            source=FROM_PRODUCT,
            expected_updated_at=loaded_at,
            **changes,
        )
    except ValidationFailed as exc:
        add_service_errors(form, exc.errors, error_lines(exc))
        return _variant_page(request, form, product_id, variant, status=422)
    except CatalogueError as exc:
        deny_if_forbidden(exc)
        return _variant_page(
            request, form, product_id, variant, status=status_for(exc), lines=error_lines(exc)
        )
    return _variant_saved(request, product_id, _("Variant saved."))


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_variant_default(
    request: HttpRequest, product_id: int, variant_id: int, **kwargs: int | str
) -> HttpResponse:
    product_or_404(product_id)
    variant = _variant_of(product_id, variant_id)
    try:
        variants.set_default_variant(variant, actor=current_user(request))
    except CatalogueError as exc:
        return respond_panel(request, product_id, "variants", exc=exc)
    return respond_panel(request, product_id, "variants", success=_("Default variant changed."))


@require_role(Role.OWNER)
@require_POST
def product_variant_delete(
    request: HttpRequest, product_id: int, variant_id: int, **kwargs: int | str
) -> HttpResponse:
    product_or_404(product_id)
    variant = _variant_of(product_id, variant_id)
    try:
        variants.delete_variant(variant, actor=current_user(request))
    except CatalogueError as exc:
        if in_modal(request):  # from the variant's dialog: it stays open and says why
            deny_if_forbidden(exc)
            owner, initial = is_owner(request), VariantForm.initial_for(variant)
            form = VariantForm(product=detail_or_404(product_id), owner=owner, initial=initial)
            return _variant_page(
                request, form, product_id, variant, status=status_for(exc), lines=error_lines(exc)
            )
        return respond_panel(request, product_id, "variants", exc=exc)
    if in_modal(request):
        return _variant_saved(request, product_id, _("Variant deleted."))
    return respond_panel(request, product_id, "variants", success=_("Variant deleted."))
