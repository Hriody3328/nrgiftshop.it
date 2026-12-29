"""Product screens: list (table / site), view toggle, Excel export, new, edit, preview, status,
copy, delete, history. Views parse input, call catalogue services / selectors and render (D0008)."""

from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Page, Paginator
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue import price_history, selectors
from apps.catalogue.errors import CatalogueError, StaleEditError, ValidationFailed
from apps.catalogue.models import Product
from apps.catalogue.services import products as product_services
from apps.core.xlsx_export import workbook_bytes
from apps.marketing import offer_selectors
from apps.portal import services as portal_services
from apps.portal.dialogs import go_to, in_modal
from apps.portal.reports.http import safe_filename, xlsx_response
from apps.portal.selectors import PER_PAGE_CHOICES
from apps.portal.services import InvalidPreferenceError

from .. import history, price_report, tables
from ..export import SHEET_NAME, products_sheet
from ..forms.products import (
    MAX_EXPORT_IDS,
    PreviewForm,
    ProductFilterForm,
    ProductForm,
    add_service_errors,
    parse_ids,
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
    safe_next,
    status_for,
)

# the list's status cards: (status, label, icon); "" is All
STATUS_CARDS = (
    ("", _lazy("All"), "layers"),
    ("active", _lazy("Online"), "globe"),
    ("inactive", _lazy("Offline"), "pause"),
    ("no_price", _lazy("Needs a price"), "alert"),
    ("demo", _lazy("Demo"), "star"),
)
TAG_CHOICES = [("", _lazy("All tags")), ("new", _lazy("New")), ("pin", _lazy("Bestseller pin"))]
SORT_CHOICES = [
    ("name", _lazy("Name A-Z")),
    ("-name", _lazy("Name Z-A")),
    ("price", _lazy("Price, low first")),
    ("-price", _lazy("Price, high first")),
    ("-created", _lazy("Newest first")),
]
VIEW_KEY = "products.view"
PER_PAGE_KEY = "products.per_page"  # rows per page (20 / 30 / 50 / 100 / 500), saved per user
LIST_URL_NAME = "portal:product_list"


# --- list ---------------------------------------------------------------


def _query(form: ProductFilterForm, **extra: Any) -> str:
    """Query string of the current filters (raw GET values that are valid), plus overrides."""
    values = form.values()
    keep = {k: values[k] for k in ("q", "cat", "status", "tag") if k in values}
    if "sort" in form.data and "sort" in values:
        keep["sort"] = values["sort"]
    if "view" in form.data and "view" in values:
        keep["view"] = values["view"]
    keep.update({k: v for k, v in extra.items() if v not in (None, "")})
    for key in [k for k, v in extra.items() if v in (None, "")]:
        keep.pop(key, None)
    return urlencode(keep)


@require_role(Role.OWNER, Role.STAFF)
@require_GET
def product_list(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    user = current_user(request)
    form = ProductFilterForm(request.GET)
    values = form.values()
    view = values.get("view") or portal_services.get_preference(user, VIEW_KEY)
    columns = tables.columns_for(user.role)
    queryset = selectors.product_list(sort=values["sort"], **form.selector_kwargs())
    per_page = int(portal_services.get_preference(user, PER_PAGE_KEY))
    paginator = Paginator(tables.annotate(queryset, columns), per_page)
    page = paginator.get_page(request.GET.get("page"))  # junk or past the end -> a valid page
    products = list(page.object_list)
    rows = tables.build_rows(products, selectors.product_cards(products, lang="en"), columns)
    list_url = reverse(LIST_URL_NAME)
    context: dict[str, Any] = {
        "rows": rows,
        "page": page,
        "view": view,
        "columns": columns,
        "pager": _pager(page, list_url, form),
        "per_page": str(per_page),
        "per_page_choices": PER_PAGE_CHOICES,
        "chips": _status_cards(list_url, form),
        "tag_choices": TAG_CHOICES,
        "sort_choices": SORT_CHOICES,
        "form": form,
        "values": values,
        "has_filters": form.has_filters(),
        "categories": selectors.term_list("category"),
        "is_owner": is_owner(request),
        "headers": _headers(columns, values["sort"], form),
        "base_query": _query(form),
        "view_next": f"{list_url}?{_query(form, view=None, page=None)}",
        "query_for_export": _query(form, sort=None, view=None, page=None),
        "list_url": list_url,
    }
    return render(request, "portal/products/list.html", context)


def _status_cards(list_url: str, form: ProductFilterForm) -> list[dict[str, Any]]:
    """One card per status with its count for the current search, category and tag; a tap keeps
    those (and the sort and view) and goes back to page 1."""
    filters = form.selector_kwargs()
    current = filters.pop("status")
    counts = selectors.product_status_counts(**filters)
    cards = []
    for value, label, icon in STATUS_CARDS:
        key = value or "all"
        query = _query(form, status=value, page=None)
        cards.append(
            {
                "key": key,
                "label": label,
                "icon": icon,
                "count": counts[key],
                "url": f"{list_url}?{query}" if query else list_url,
                "on": current == value,
            }
        )
    return cards


def _pager(page: Page, list_url: str, form: ProductFilterForm) -> dict[str, Any]:
    """Numbered pager: prev / next links and the page numbers with "…" gaps (1 2 3 … 9)."""

    def link(number: int) -> str:
        return f"{list_url}?{_query(form, page=number if number > 1 else None)}"

    numbers = page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
    return {
        "show": page.paginator.num_pages > 1,
        "prev": link(page.previous_page_number()) if page.has_previous() else "",
        "next": link(page.next_page_number()) if page.has_next() else "",
        "items": [
            {
                "number": n,
                "url": "" if n == page.paginator.ELLIPSIS else link(int(n)),
                "current": n == page.number,
            }
            for n in numbers
        ],
        "first": page.start_index(),
        "last": page.end_index(),
        "total": page.paginator.count,
        # phones (scroll loading, see _more.html): list URL without a page, and this page
        "page_url": f"{list_url}?{_query(form, page=None)}",
        "number": page.number,
        "pages": page.paginator.num_pages,
    }


def _headers(columns: list[tables.Column], sort: str, form: ProductFilterForm) -> list[dict]:
    headers = []
    for column in columns:
        next_sort, state = tables.sort_links(sort, column)
        href = f"?{_query(form, sort=next_sort, page=None)}" if next_sort else ""
        headers.append({"column": column, "href": href, "state": state})
    return headers


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_per_page_pref(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    """Remember how many rows the list shows; back to page 1 of the same filters."""
    try:
        portal_services.set_preference(
            current_user(request), PER_PAGE_KEY, request.POST.get("per_page", "")
        )
    except InvalidPreferenceError:
        return HttpResponseBadRequest("Unknown page size.")
    return redirect(safe_next(request, reverse(LIST_URL_NAME)))


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_view_pref(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    try:
        portal_services.set_preference(
            current_user(request), VIEW_KEY, request.POST.get("view", "")
        )
    except InvalidPreferenceError:
        return HttpResponseBadRequest("Unknown view.")
    return redirect(safe_next(request, reverse(LIST_URL_NAME)))


@require_role(Role.OWNER, Role.STAFF)
@require_GET
def product_export(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    form = ProductFilterForm(request.GET)
    ids: list[int] | None = None
    if request.GET.get("ids"):
        try:
            ids = parse_ids(request.GET.getlist("ids"), limit=MAX_EXPORT_IDS)
        except (ValueError, OverflowError):
            return HttpResponseBadRequest("Invalid or too many ids.")
    sheet = products_sheet(selectors.export_rows(ids=ids, **form.selector_kwargs()))
    return xlsx_response(
        workbook_bytes([sheet], title=SHEET_NAME),
        filename=safe_filename("products", f"{timezone.localdate():%Y%m%d}", ext="xlsx"),
    )


# --- new / edit ---------------------------------------------------------


def _preview_card(product: Product | None) -> selectors.ProductCard:
    if product is not None:
        return selectors.product_cards([product])[0]
    return selectors.card_from_values(name_it=_("Product name"), active=True)


def _form_page(
    request: HttpRequest,
    form: ProductForm,
    product: Product | None,
    *,
    status: int = 200,
    error_lines_: list[str] | None = None,
    stale: bool = False,
) -> HttpResponse:
    context: dict[str, Any] = {
        "form": form,
        "product": product,
        "is_owner": is_owner(request),
        "card": _preview_card(product),
        "error_lines": error_lines_ or [],
        "stale": stale and product is not None,
        "single": form.single_variant,
        "has_price": "price" in form.fields,
    }
    if product is not None:
        only = selectors.single_variant(product)
        context["current_price"] = only.price if only else None
        context["problems"] = [_(p) for p in product_services.activation_problems(product)]
        context["max_images"] = int(settings.PRODUCT_IMAGES_MAX)
        context["missing_variants"] = selectors.missing_variant_count(product)
        context["on_offer"] = offer_selectors.offer_for_product(product.pk)
        if is_owner(request):
            last = price_report.present(price_history.last_changes(product.pk, 1))
            context["last_price"] = last[0] if last else None
    return render(request, "portal/products/edit.html", context, status=status)


@require_role(Role.OWNER, Role.STAFF)
def product_new(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    owner = is_owner(request)
    if request.method == "POST":
        form = ProductForm(request.POST, owner=owner, single_variant=True)
        if form.is_valid():
            try:
                product = product_services.create_product(
                    actor=current_user(request), **form.create_kwargs()
                )
            except ValidationFailed as exc:
                add_service_errors(form, exc.errors, error_lines(exc))
                return _form_page(request, form, None, status=422)
            except CatalogueError as exc:
                deny_if_forbidden(exc)
                form.add_error(None, " ".join(error_lines(exc)))
                return _form_page(request, form, None, status=status_for(exc))
            messages.success(
                request, _("Product created. Add photos, then switch it on when it is ready.")
            )
            return redirect(edit_url(product.pk))
        return _form_page(request, form, None, status=422)
    form = ProductForm(owner=owner, single_variant=True, initial={"weight_g": 0})
    return _form_page(request, form, None)


def _save_edit(request: HttpRequest, product: Product, form: ProductForm) -> None:
    """Product fields and (single-variant products) the one variant, all or nothing."""
    data = form.cleaned_data
    product_services.update_product_and_variant(
        product,
        actor=current_user(request),
        loaded_at=data["loaded_at"],
        product_changes=form.product_changes(),
        variant_id=data["variant_id"],
        variant_loaded_at=data["variant_loaded_at"],
        variant_changes=form.variant_changes(),
    )


@require_role(Role.OWNER, Role.STAFF)
def product_edit(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    product = detail_or_404(product_id)
    default = selectors.single_variant(product)
    single = default is not None
    owner = is_owner(request)
    if request.method == "POST":
        form = ProductForm(request.POST, owner=owner, single_variant=single, editing=True)
        if not form.is_valid():
            return _form_page(request, form, product, status=422)
        try:
            _save_edit(request, product, form)
        except ValidationFailed as exc:
            add_service_errors(form, exc.errors, error_lines(exc))
            return _form_page(request, form, product, status=422)
        except StaleEditError as exc:
            return _form_page(
                request, form, product, status=409, error_lines_=error_lines(exc), stale=True
            )
        except CatalogueError as exc:
            deny_if_forbidden(exc)
            return _form_page(
                request, form, product, status=status_for(exc), error_lines_=error_lines(exc)
            )
        messages.success(request, _("Saved."))
        return redirect(edit_url(product_id))
    initial = ProductForm.initial_for(product, default, single_variant=single)
    form = ProductForm(initial=initial, owner=owner, single_variant=single, editing=True)
    return _form_page(request, form, product)


# --- live preview (writes nothing) --------------------------------------


def _render_preview(request: HttpRequest, product: Product | None) -> HttpResponse:
    form = PreviewForm(request.POST)
    form.is_valid()
    data = form.cleaned_data
    has_price = is_owner(request) and "price" in request.POST
    card = selectors.preview_card(
        product,
        name_it=data.get("name_it") or "",
        name_en=data.get("name_en", ""),
        category=data.get("category"),
        is_new=bool(data.get("is_new")),
        is_pin=bool(data.get("is_bestseller_pin")),
        form_prices=(data.get("price"), data.get("compare_at_price")) if has_price else None,
        placeholder=_("Product name"),
    )
    return render(request, "portal/products/_card.html", {"card": card})


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_new_preview(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    return _render_preview(request, None)


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_preview(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    return _render_preview(request, detail_or_404(product_id))


# --- status / copy / delete / history -----------------------------------


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_active(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    product = product_or_404(product_id)
    wanted = request.POST.get("active") == "1"
    try:
        product_services.set_product_active(product, wanted, actor=current_user(request))
    except CatalogueError as exc:
        return respond_panel(request, product_id, "status", exc=exc)
    label = _("Product is online.") if wanted else _("Product is offline.")
    return respond_panel(request, product_id, "status", success=label)


@require_role(Role.OWNER, Role.STAFF)
@require_POST
def product_duplicate(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    product = product_or_404(product_id)
    try:
        copy = product_services.duplicate_product(product, actor=current_user(request))
    except CatalogueError as exc:
        deny_if_forbidden(exc)
        messages.error(request, " ".join(error_lines(exc)))
        return redirect(edit_url(product_id))
    messages.success(request, _("Copied. The copy is offline until you switch it on."))
    return redirect(edit_url(copy.pk))


@require_role(Role.OWNER)
def product_delete(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    product = detail_or_404(product_id)
    context: dict[str, Any] = {
        "product": product,
        "variant_count": len(product.variants.all()),
        "image_count": len(product.images.all()),
        "blockers": [],
    }
    template = f"portal/products/{'_delete_modal' if in_modal(request) else 'delete'}.html"
    if request.method == "POST":
        try:
            product_services.delete_product(product, actor=current_user(request))
        except CatalogueError as exc:
            deny_if_forbidden(exc)
            context["blockers"] = error_lines(exc)
            return render(request, template, context, status=status_for(exc))
        messages.success(request, _("Product deleted."))
        if in_modal(request):  # to the list without a reload; the toast shows there
            return go_to(reverse(LIST_URL_NAME))
        return redirect(reverse(LIST_URL_NAME))
    return render(request, template, context)


@require_role(Role.OWNER)
@require_GET
def product_history(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    product = product_or_404(product_id)
    kind = request.GET.get("kind", "")
    if kind not in selectors.HISTORY_KINDS:
        kind = ""
    rows = selectors.product_history(product_id, kind)
    page = Paginator(rows, 50).get_page(request.GET.get("page"))
    modal = in_modal(request)
    chips = history.filters(product_id, kind)
    context = {
        "product": product,
        "entries": [history.of_log(e) for e in page.object_list],
        "page": page,
        "page_url": next(c["url"] for c in chips if c["on"]),
        "filters": chips,
        "modal": modal,
    }
    template = "portal/products/_history_modal.html" if modal else "portal/products/history.html"
    return render(request, template, context)
