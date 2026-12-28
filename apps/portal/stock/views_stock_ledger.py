"""Reports > Stock ledger (plan-029 B): the page, its document, PDF and Excel, and the product
picker. Owner and staff; what staff may not see is left out by the selector they get.

Thin: reads the filters, `stock_ledger_report` builds the rows. The rows are on the page itself
(their numbers are links, which the sandboxed report frame cannot follow); the document, the PDF and
the Excel hold the same rows without links and open in the report modal (plan-025)."""

from typing import Any

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from apps.accounts.models import Role
from apps.accounts.permissions import require_role
from apps.catalogue.selectors import product_name
from apps.core.xlsx_export import workbook_bytes
from apps.portal.orders.views import protect
from apps.portal.reports.http import (
    doc_response,
    pdf_response,
    render_doc_html,
    safe_filename,
    xlsx_response,
)
from apps.portal.reports.ranges import QUICK, DateRange, read_range
from apps.stock.selectors import stock_ledger as selectors

from . import stock_ledger_report as report
from .forms import clean_q, int_or_none
from .pager import numbered_pager, option_page, query_string
from .present import is_owner, label_of

PORTAL_ROLES = (Role.OWNER, Role.STAFF)
_DOC_TEMPLATE = "portal/reports/docs/stock_ledger.html"


class _Asked:
    """What the query string asks for, checked."""

    def __init__(self, request: HttpRequest) -> None:
        query = request.GET
        self.range: DateRange = read_range(query)
        kind = query.get("type", "")
        self.type = kind if kind in selectors.TYPES else ""
        self.number = clean_q(query.get("number"), 40)
        self.party = clean_q(query.get("party"), 100)
        self.variant_id = int_or_none(query.get("variant"))
        product_id = int_or_none(query.get("product"))
        if "product" not in query and self.variant_id is not None:  # a link from a stock card
            product_id = selectors.product_of(self.variant_id)
            if product_id is None:
                raise Http404("No such variant")
        self.product: Any = None
        self.variants: list[dict[str, Any]] = []
        if product_id is not None:
            name = product_name(product_id)
            if name is None:
                raise Http404("No such product")
            self.product = {"id": product_id, "name": name}
            self.variants = [
                {**v, "label": label_of(v) or v["sku"]} for v in selectors.variants_of(product_id)
            ]
        chosen = [v for v in self.variants if v["variant_id"] == self.variant_id]
        self.variant = chosen[0] if chosen else None  # another product's variant is not used
        self.scope = chosen or self.variants

    @property
    def ready(self) -> bool:
        """A product, or something else to look for: the whole shop's movements are no report."""
        return bool(self.product or self.type or self.number or self.party)

    @property
    def params(self) -> dict[str, Any]:
        return {
            "product": self.product["id"] if self.product else "",
            "variant": self.variant["variant_id"] if self.variant else "",
            "type": self.type,
            "number": self.number,
            "party": self.party,
            **self.range.params,
        }

    def filters(self) -> selectors.Filters:
        return selectors.Filters(
            variant_ids=tuple(v["variant_id"] for v in self.scope) if self.product else None,
            date_from=self.range.date_from,
            date_to=self.range.date_to,
            type=self.type,
            number=self.number,
            party=self.party,
            walk_in=_("Walk-in customer"),
        )

    def head(self) -> dict[str, Any]:
        words = []
        if self.type:
            words.append(str(report.TYPE_LABELS[self.type]))
        if self.number:
            words.append(_("transaction “%(q)s”") % {"q": self.number})
        if self.party:
            words.append(_("customer / supplier “%(q)s”") % {"q": self.party})
        title = _("All products")
        if self.product:
            title = self.product["name"]
            if self.variant and len(self.variants) > 1:
                title = f"{title} · {self.variant['label']}"
        today = timezone.localdate()
        current = self.range.date_to is None or self.range.date_to >= today
        return {
            "title": title,
            "range_label": self.range.label,
            "filter_words": " · ".join(words),
            "filtered": bool(words),
            "has_balance": bool(self.product),
            "many_variants": not self.product or len(self.scope) > 1,
            "reserved": sum(v["reserved"] for v in self.scope) if self.product and current else 0,
        }


def _url(name: str, params: dict[str, Any], **extra: Any) -> str:
    query = query_string(params, **extra)
    url = reverse(f"portal:{name}")
    return f"{url}?{query}" if query else url


def _filename(asked: _Asked, ext: str) -> str:
    scope = asked.variant["sku"] if asked.variant else (asked.product["id"] if asked.product else 0)
    stamp = timezone.localdate().strftime("%Y%m%d")
    return safe_filename("stock-ledger", scope, stamp, ext=ext)


@require_role(*PORTAL_ROLES)
@require_GET
def stock_ledger(request: HttpRequest) -> HttpResponse:
    asked, owner = _Asked(request), is_owner(request)
    params = asked.params

    def other_range(key: str) -> str:
        return _url("stock_ledger", {**params, "from": "", "to": "", "range": key})

    context: dict[str, Any] = {
        "asked": asked,
        "product": asked.product,
        "is_owner": owner,
        "page_url": reverse("portal:stock_ledger"),
        "quick": [
            {"label": label, "url": other_range(key), "on": asked.range.key == key}
            for key, label in QUICK
        ],
        "types": [
            {
                "key": key,
                "label": label,
                "icon": report.TYPE_ICONS.get(key, "layers"),
                "url": _url("stock_ledger", params, type=key),
                "on": key == asked.type,
            }
            for key, label in (("", _("All types")), *report.TYPE_LABELS.items())
        ],
        "has_words": bool(asked.number or asked.party),
        "clear_url": _url("stock_ledger", {**params, "type": "", "number": "", "party": ""}),
        "ready": asked.ready,
    }
    if len(asked.variants) > 1:
        context["variant_chips"] = [
            {
                "label": _("All variants"),
                "url": _url("stock_ledger", params, variant=""),
                "on": not asked.variant,
            }
        ] + [
            {
                "label": v["label"],
                "url": _url("stock_ledger", params, variant=v["variant_id"]),
                "on": v is asked.variant,
            }
            for v in asked.variants
        ]
    if asked.ready:
        led = report.read(
            asked.filters(),
            owner=owner,
            page=int_or_none(request.GET.get("page")) or 1,
            per_page=selectors.PER_PAGE,
        )
        context |= report.document(led, asked.head(), owner=owner)
        context |= {
            "pager": numbered_pager(
                Paginator(range(led.count), selectors.PER_PAGE).get_page(led.page),
                lambda n: _url("stock_ledger", params, page=n or ""),
                key="",
                per_page=selectors.PER_PAGE,
                next_url="",
            ),
            "report": {
                "kind": _("Stock ledger"),
                "ref": context["title"],
                "url": _url("stock_ledger_doc", params, page=led.page),
                "doc_url": _url("stock_ledger_doc", params, page=led.page),
                "pdf_url": _url("stock_ledger_pdf", params),
                "xlsx_url": _url("stock_ledger_xlsx", params),
            },
        }
    return protect(render(request, "portal/stock/ledger.html", context), form=False)


def _asked_or_404(request: HttpRequest) -> _Asked:
    asked = _Asked(request)
    if not asked.ready:
        raise Http404("Nothing chosen")
    return asked


@require_role(*PORTAL_ROLES)
@require_GET
def stock_ledger_doc(request: HttpRequest) -> HttpResponse:
    asked, owner = _asked_or_404(request), is_owner(request)
    page = int_or_none(request.GET.get("page")) or 1
    led = report.read(asked.filters(), owner=owner, page=page, per_page=selectors.PER_PAGE)
    return doc_response(
        render_doc_html(_DOC_TEMPLATE, report.document(led, asked.head(), owner=owner))
    )


@require_role(*PORTAL_ROLES)
@require_GET
def stock_ledger_pdf(request: HttpRequest) -> HttpResponse:
    asked, owner = _asked_or_404(request), is_owner(request)

    def build() -> str:
        led = report.read(asked.filters(), owner=owner, per_page=report.PDF_MAX_ROWS, newest=True)
        data = report.document(led, asked.head(), owner=owner, newest=True)
        return render_doc_html(_DOC_TEMPLATE, data)

    return pdf_response(
        request,
        build,
        filename=_filename(asked, "pdf"),
        back_url=_url("stock_ledger", asked.params),
    )


@require_role(*PORTAL_ROLES)
@require_GET
def stock_ledger_xlsx(request: HttpRequest) -> HttpResponse:
    asked, owner = _asked_or_404(request), is_owner(request)
    led = report.read(asked.filters(), owner=owner, per_page=report.XLSX_MAX_ROWS)
    if led.count > report.XLSX_MAX_ROWS:
        messages.error(request, _("Too many rows for one Excel file: choose a shorter period."))
        return redirect(_url("stock_ledger", asked.params))
    data = report.document(led, asked.head(), owner=owner)
    content = workbook_bytes([report.sheet(data)], title=_("Stock ledger"))
    return xlsx_response(content, filename=_filename(asked, "xlsx"))


@require_role(*PORTAL_ROLES)
@require_GET
def stock_ledger_products(request: HttpRequest) -> HttpResponse:
    """The product dropdown (combo.js, `data-combo-src`), 20 at a time. Names only."""
    rows = selectors.product_options(clean_q(request.GET.get("q")))
    return protect(JsonResponse(option_page(rows, request.GET.get("page"))), form=False)
