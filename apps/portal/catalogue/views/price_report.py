"""Reports > Price changes (plan-029 C) and the last changes of one product, in the editor's dialog
(D). Owner only. Thin: reads the filters, `price_history` reads the log, `price_report` puts words
on it. The page holds the rows itself (links); the document, PDF and Excel open in the modal."""

from typing import Any

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue import price_history
from apps.catalogue.selectors import product_name
from apps.core.xlsx_export import workbook_bytes
from apps.portal.dialogs import in_modal
from apps.portal.orders.views import protect
from apps.portal.reports.http import (
    doc_response,
    pdf_response,
    render_doc_html,
    safe_filename,
    xlsx_response,
)
from apps.portal.reports.ranges import QUICK, read_range
from apps.portal.stock.forms import int_or_none
from apps.portal.stock.pager import numbered_pager, query_string

from .. import history
from .. import price_report as report
from ._common import product_or_404

_DOC_TEMPLATE = "portal/reports/docs/price_changes.html"
SYSTEM = "system"
LAST = 10


class _Asked:
    """What the query string asks for, checked."""

    def __init__(self, request: HttpRequest) -> None:
        query = request.GET
        self.range = read_range(query)
        source = query.get("source", "")
        self.source = source if source in report.SOURCE_LABELS else ""
        self.people = price_history.people()
        person = query.get("person", "")
        known = {str(p["id"]): p["name"] for p in self.people} | {SYSTEM: _("System")}
        self.person = person if person in known else ""
        self.person_name = known.get(self.person, "")
        self.product: dict[str, Any] | None = None
        product_id = int_or_none(query.get("product"))
        if product_id is not None:
            name = product_name(product_id)
            if name is None:
                raise Http404("No such product")
            self.product = {"id": product_id, "name": name}

    @property
    def params(self) -> dict[str, Any]:
        return {
            "product": self.product["id"] if self.product else "",
            "source": self.source,
            "person": self.person,
            **self.range.params,
        }

    def rows(self) -> Any:
        return price_history.price_changes(
            price_history.Filters(
                product_id=self.product["id"] if self.product else None,
                date_from=self.range.date_from,
                date_to=self.range.date_to,
                source=self.source,
                actor_id=int(self.person) if self.person.isdigit() else None,
                by_system=self.person == SYSTEM,
            )
        )

    def head(self) -> dict[str, Any]:
        words = []
        if self.source:
            words.append(str(report.SOURCE_LABELS[self.source]))
        if self.person_name:
            words.append(_("by %(name)s") % {"name": self.person_name})
        return {
            "title": self.product["name"] if self.product else _("All products"),
            "range_label": self.range.label,
            "filter_words": " · ".join(words),
        }

    def page(self, request: HttpRequest) -> Any:
        return Paginator(self.rows(), report.PAGE_ROWS).get_page(request.GET.get("page"))

    def newest(self, limit: int) -> dict[str, Any]:
        rows = self.rows()
        return report.document(
            price_history.describe(rows[:limit]), self.head(), count=rows.count()
        )


def _url(name: str, params: dict[str, Any], **extra: Any) -> str:
    query = query_string(params, **extra)
    url = reverse(f"portal:{name}")
    return f"{url}?{query}" if query else url


def _filename(asked: _Asked, ext: str) -> str:
    scope = asked.product["id"] if asked.product else "all"
    return safe_filename("price-changes", scope, timezone.localdate().strftime("%Y%m%d"), ext=ext)


def _paged_document(asked: _Asked, page: Any) -> dict[str, Any]:
    return report.document(
        price_history.describe(page.object_list),
        asked.head(),
        count=page.paginator.count,
        page=page.number,
        pages=page.paginator.num_pages,
    )


@require_role(Role.OWNER)
@require_GET
def price_changes(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    asked = _Asked(request)
    params, page = asked.params, asked.page(request)
    context = _paged_document(asked, page)
    context |= {
        "asked": asked,
        "product": asked.product,
        "page_url": reverse("portal:price_changes"),
        "quick": [
            {
                "label": label,
                "url": _url("price_changes", {**params, "from": "", "to": "", "range": key}),
                "on": asked.range.key == key,
            }
            for key, label in QUICK
        ],
        "sources": [
            {
                "key": key,
                "label": label,
                "icon": report.SOURCE_ICONS.get(key, "history"),
                "url": _url("price_changes", params, source=key),
                "on": key == asked.source,
            }
            for key, label in (("", _("All changes")), *report.SOURCE_LABELS.items())
        ],
        "people": [(str(p["id"]), p["name"]) for p in asked.people] + [(SYSTEM, _("System"))],
        "clear_url": _url("price_changes", asked.range.params),
        "pager": numbered_pager(
            page,
            lambda n: _url("price_changes", params, page=n or ""),
            key="",
            per_page=report.PAGE_ROWS,
            next_url="",
        ),
        "report": {
            "kind": _("Price changes"),
            "ref": context["title"],
            "url": _url("price_changes_doc", params, page=page.number),
            "doc_url": _url("price_changes_doc", params, page=page.number),
            "pdf_url": _url("price_changes_pdf", params),
            "xlsx_url": _url("price_changes_xlsx", params),
        },
    }
    return protect(render(request, "portal/products/price_changes.html", context), form=False)


@require_role(Role.OWNER)
@require_GET
def price_changes_doc(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    asked = _Asked(request)
    return doc_response(render_doc_html(_DOC_TEMPLATE, _paged_document(asked, asked.page(request))))


@require_role(Role.OWNER)
@require_GET
def price_changes_pdf(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    asked = _Asked(request)
    return pdf_response(
        request,
        lambda: render_doc_html(_DOC_TEMPLATE, asked.newest(report.PDF_MAX_ROWS)),
        filename=_filename(asked, "pdf"),
        back_url=_url("price_changes", asked.params),
    )


@require_role(Role.OWNER)
@require_GET
def price_changes_xlsx(request: HttpRequest, **kwargs: int | str) -> HttpResponse:
    asked = _Asked(request)
    data = asked.newest(report.XLSX_MAX_ROWS)
    if data["cut"]:
        messages.error(request, _("Too many rows for one Excel file: choose a shorter period."))
        return redirect(_url("price_changes", asked.params))
    content = workbook_bytes([report.sheet(data)], title=_("Price changes"))
    return xlsx_response(content, filename=_filename(asked, "xlsx"))


@require_role(Role.OWNER)
@require_GET
def product_prices(request: HttpRequest, product_id: int, **kwargs: int | str) -> HttpResponse:
    """The last changes of one product: the editor's dialog, a page on a direct load."""
    product = product_or_404(product_id)
    modal = in_modal(request)
    context = {
        "product": product,
        "entries": history.of_prices(report.present(price_history.last_changes(product_id, LAST))),
        "all_url": _url("price_changes", {"product": product_id, "range": "all"}),
        "modal": modal,
    }
    template = "portal/products/_prices_modal.html" if modal else "portal/products/prices.html"
    return protect(render(request, template, context), form=False)
