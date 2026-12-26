"""Categories, occasions and recipients (owner only). Thin: forms check shape, the taxonomy
service owns rules, transactions and image processing."""

from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue import selectors
from apps.catalogue.errors import CatalogueError, PermissionDeniedError, ValidationFailed
from apps.catalogue.services import taxonomy as service

from ..forms.taxonomy import TermForm

TABS: dict[str, str] = {
    "categories": "category",
    "occasions": "occasion",
    "recipients": "recipient",
}
KIND_TAB = {kind: tab for tab, kind in TABS.items()}
LABELS = {
    "category": (gettext_lazy("Category"), gettext_lazy("New category")),
    "occasion": (gettext_lazy("Occasion"), gettext_lazy("New occasion")),
    "recipient": (gettext_lazy("Recipient"), gettext_lazy("New recipient")),
}


def _kind(kind: str) -> str:
    if kind not in KIND_TAB:
        raise Http404("Unknown kind")
    return kind


def _term(kind: str, term_id: int) -> Any:
    term = service.model_for(kind).objects.filter(pk=term_id).first()
    if term is None:
        raise Http404("No such term")
    return term


def _list_url(kind: str) -> str:
    return f"{reverse('portal:taxonomy_list')}?tab={KIND_TAB[kind]}"


def _tabs(kind: str) -> list[dict[str, Any]]:
    """The page's tabs as the list pattern's cards: label, icon, how many terms, link."""
    names = {
        "categories": (_("Categories"), "layers"),
        "occasions": (_("Occasions"), "gift"),
        "recipients": (_("Recipients"), "users"),
    }
    counts = selectors.term_counts()
    return [
        {
            "tab": t,
            "label": names[t][0],
            "icon": names[t][1],
            "count": counts[TABS[t]],
            "url": _list_url(TABS[t]),
            "on": TABS[t] == kind,
        }
        for t in TABS
    ]


def _list_context(kind: str) -> dict[str, Any]:
    tabs = _tabs(kind)
    return {
        "kind": kind,
        "tab": KIND_TAB[kind],
        "tabs": tabs,
        "heading": next(t["label"] for t in tabs if t["on"]),
        "terms": list(selectors.term_list(kind)),
        "label": LABELS[kind][0],
        "new_label": LABELS[kind][1],
    }


@require_role(Role.OWNER)
def taxonomy_list(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    kind = TABS.get(request.GET.get("tab", "categories"), "category")
    return render(request, "portal/categories/list.html", _list_context(kind))


def _form_response(
    request: HttpRequest, form: TermForm, kind: str, term: Any, status: int = 200
) -> HttpResponse:
    ctx = {
        "form": form,
        "kind": kind,
        "term": term,
        "title": LABELS[kind][0] if term else LABELS[kind][1],
        "back_url": _list_url(kind),
    }
    return render(request, "portal/categories/form.html", ctx, status=status)


def _save(request: HttpRequest, kind: str, term: Any) -> HttpResponse:
    form = TermForm(request.POST or None, request.FILES or None, kind=kind, term=term)
    if request.method != "POST":
        return _form_response(request, form, kind, term)
    if not form.is_valid():
        return _form_response(request, form, kind, term, status=422)
    data = form.cleaned_data
    try:
        service.save_term(
            kind,
            actor=request.user,  # type: ignore[arg-type]
            instance=term,
            name_it=data["name_it"],
            name_en=data["name_en"],
            slug=data["slug"],
            image=data.get("image") or None,
            clear_image=bool(data.get("clear_image")),
            active=data.get("active"),
        )
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    except ValidationFailed as exc:
        for field, errs in exc.errors.items():
            for err in errs:
                form.add_error(field if field in form.fields else None, _(err))
        return _form_response(request, form, kind, term, status=422)
    messages.success(request, _("Saved."))
    return redirect(_list_url(kind))


@require_role(Role.OWNER)
def taxonomy_new(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    return _save(request, _kind(str(kwargs["kind"])), None)


@require_role(Role.OWNER)
def taxonomy_edit(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    kind = _kind(str(kwargs["kind"]))
    return _save(request, kind, _term(kind, int(kwargs["term_id"])))


@require_role(Role.OWNER)
@require_POST
def taxonomy_move(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    kind = _kind(str(kwargs["kind"]))
    term = _term(kind, int(kwargs["term_id"]))
    direction = request.POST.get("dir", "")
    if direction not in ("up", "down"):
        return HttpResponseBadRequest("dir must be up or down")
    try:
        service.move_term(kind, term, direction, actor=request.user)  # type: ignore[arg-type]
    except PermissionDeniedError as exc:
        raise PermissionDenied from exc
    if request.headers.get("HX-Request"):
        return render(request, "portal/categories/_list.html", _list_context(kind))
    return redirect(_list_url(kind))


@require_role(Role.OWNER)
def taxonomy_delete(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    kind = _kind(str(kwargs["kind"]))
    term = _term(kind, int(kwargs["term_id"]))
    ctx = {
        "kind": kind,
        "term": term,
        "label": LABELS[kind][0],
        "count": term.products.count(),
        "back_url": _list_url(kind),
        "blocked": False,
    }
    if request.method == "POST":
        try:
            service.delete_term(kind, term, actor=request.user)  # type: ignore[arg-type]
        except PermissionDeniedError as exc:
            raise PermissionDenied from exc
        except CatalogueError:
            ctx["blocked"] = True
            return render(request, "portal/categories/delete.html", ctx, status=409)
        messages.success(request, _("Deleted."))
        return redirect(_list_url(kind))
    ctx["blocked"] = kind == "category" and ctx["count"] > 0
    return render(
        request, "portal/categories/delete.html", ctx, status=409 if ctx["blocked"] else 200
    )
