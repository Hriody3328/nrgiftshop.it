"""plan-029 C and D: the price change report, the editor's last-change line and its dialog."""

import io
from datetime import timedelta
from decimal import Decimal

import openpyxl
import pytest
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.catalogue import price_history as history
from apps.catalogue.models import Variant
from apps.catalogue.services.prices import (
    FROM_BULK,
    FROM_PRODUCT,
    PRICE_CHANGED,
    PriceSource,
    set_variant_price,
)
from integrations.pdf.fake import FakePdfRenderer

from .stock_fixtures import *  # noqa: F403

pytestmark = pytest.mark.django_db

URL = "/portal/reports/price-changes/"
DOC = "/portal/reports/price-changes/doc/"
PDF = "/portal/reports/price-changes.pdf"
XLSX = "/portal/reports/price-changes.xlsx"


@pytest.fixture(autouse=True)
def fake_pdf():
    FakePdfRenderer.reset()
    yield FakePdfRenderer
    FakePdfRenderer.reset()


def change(owner, variant, price: str, source=FROM_PRODUCT, compare=None, **kw):
    return set_variant_price(variant, price, compare, actor=owner, source=source, **kw)


def old_row(owner, variant, new: str, *, bulk: bool) -> ActivityLog:
    """A row from before the source was recorded."""
    return ActivityLog.objects.create(
        actor=owner,
        action=PRICE_CHANGED,
        object_type="catalogue.product",
        object_id=str(variant.product_id),
        data={
            "variant_id": variant.pk, "sku": variant.sku, "old": "1.00", "new": new,
            "compare_at_old": None, "compare_at_new": None, "bulk": bulk,
        },
    )  # fmt: skip


@pytest.fixture
def purchase(owner, variant, supplier, receive):
    return receive(owner, (variant, 2, "4.00"), supplier_id=supplier.pk)


@pytest.fixture
def data(owner, variant, variant2, purchase):
    """Clean log: product page 11, purchase 12, bulk 13, then an old plain and an old bulk row."""
    with_purchase = PriceSource("purchase", purchase.pk, purchase.number)
    change(owner, variant, "11.00")
    change(owner, variant, "12.00", with_purchase, "15.00")
    change(owner, variant2, "13.00", FROM_BULK, bulk=True)
    old_row(owner, variant, "14.00", bulk=False)
    old_row(owner, variant, "16.00", bulk=True)


def news(**kw) -> list[Decimal | None]:
    kw.setdefault("source", "")
    return [c.new for c in history.describe(history.price_changes(history.Filters(**kw)))]


def page(client, params=None, url=URL) -> str:
    response = client.get(url, params or {})
    assert response.status_code == 200, response
    return response.content.decode()


# ---- the selector -------------------------------------------------------------------------------


def test_every_source_is_found_by_its_own_filter(data, variant):
    assert news(source="purchase") == [12]
    assert news(source="bulk") == [16, 13]  # the old bulk row too
    assert news(source=history.NOT_RECORDED) == [14]  # nothing is guessed
    assert 11 in news(source="product") and 14 not in news(source="product")
    assert sum(len(news(source=s)) for s in history.SOURCES) == len(news())


def test_newest_first_and_the_last_ten(owner, variant):
    for n in range(20, 32):
        change(owner, variant, f"{n}.00")
    assert [c.new for c in history.last_changes(variant.product_id)] == list(range(31, 21, -1))


def test_dates_cut_at_midnight(data):
    today = timezone.localdate()
    assert news(date_from=today, date_to=today) == news()
    assert news(date_to=today - timedelta(days=1)) == []
    assert news(date_from=today + timedelta(days=1)) == []


def test_who_and_the_system(data, owner, variant):
    from apps.accounts.actors import SYSTEM

    set_variant_price(variant, "18.00", None, actor=SYSTEM, source=PriceSource("system"))
    assert news(by_system=True) == [18]
    assert 18 not in news(actor_id=owner.pk) and 12 in news(actor_id=owner.pk)
    assert history.people() == [{"id": owner.pk, "name": "Olga Owner"}]


def test_a_deleted_variant_keeps_its_logged_sku(owner, multi_variants):
    gone = multi_variants[1]
    change(owner, gone, "19.00")
    sku, pk = gone.sku, gone.pk
    Variant.objects.filter(pk=pk).delete()
    row = history.last_changes(gone.product_id, 1)[0]
    assert (row.sku, row.new, set(row.labels.values())) == (sku, 19, {""})


# ---- the page and the files ---------------------------------------------------------------------


def test_the_page_says_where_each_change_came_from(
    strict_templates, owner_client, data, purchase, variant
):
    html = page(owner_client)
    assert "INVALID" not in html
    assert f'<a href="/portal/purchases/{purchase.pk}/">{purchase.number}</a>' in html
    for text in ("Product page", "Bulk price", "Not recorded", "Olga Owner", "€11.00", "€12.00"):
        assert text in html
    assert "Compare-at price: none &rarr; €15.00" in html
    assert reverse("portal:product_edit", args=[variant.product_id]) in html


def test_filters_on_the_page(owner_client, data, owner, variant2):
    html = page(owner_client, {"product": variant2.product_id})
    assert "€13.00" in html and "€12.00" not in html
    html = page(owner_client, {"source": "purchase", "person": owner.pk})
    assert "€12.00" in html and "€13.00" not in html
    assert "No price change recorded" in page(owner_client, {"person": "system"})
    assert owner_client.get(URL, {"product": "999999"}).status_code == 404


@pytest.mark.parametrize("params", [
    {"product": "x"}, {"source": "nope"}, {"person": "1; drop"}, {"person": "9" * 30},
    {"page": "zz"}, {"from": "0001-01-01"}, {"to": "9999-12-31"}, {"from": "31/02/2026"},
])  # fmt: skip
def test_bad_input_never_gives_a_500(owner_client, data, params):
    for url in (URL, DOC, XLSX):
        assert owner_client.get(url, params).status_code == 200


def test_the_document_and_the_pdf_have_no_links(owner_client, data, purchase, monkeypatch):
    from apps.portal.catalogue import price_report

    doc = page(owner_client, url=DOC)
    assert purchase.number in doc and "<a " not in doc and "→" not in doc and "&rarr;" not in doc
    monkeypatch.setattr(price_report, "PDF_MAX_ROWS", 2)
    assert owner_client.get(PDF).status_code == 200
    html = FakePdfRenderer.rendered[-1]
    assert "Showing the newest 2 of" in html and "€16.00" in html and "€11.00" not in html


def test_the_excel_file(owner_client, data, purchase, monkeypatch):
    from apps.portal.catalogue import price_report

    monkeypatch.setattr(price_report, "PAGE_ROWS", 1)
    response = owner_client.get(XLSX)
    book = openpyxl.load_workbook(io.BytesIO(response.content)).active
    rows = [[c.value for c in row] for row in book.iter_rows()]
    top = next(i for i, row in enumerate(rows) if row[0] == "Date")
    head, body = rows[top], rows[top + 1 :]
    bought = next(r for r in body if r[head.index("Purchase")] == purchase.number)
    assert bought[head.index("Changed from")] == "Purchase"
    assert (bought[head.index("Old price")], bought[head.index("New price")]) == (11, 12)
    assert len(body) == len(news())
    monkeypatch.setattr(price_report, "XLSX_MAX_ROWS", 1)
    again = owner_client.get(XLSX, follow=True).content.decode()
    assert "choose a shorter period" in again


def test_pages_keep_the_filters(owner_client, data, variant, monkeypatch):
    from apps.portal.catalogue import price_report

    monkeypatch.setattr(price_report, "PAGE_ROWS", 1)
    html = page(owner_client, {"product": variant.product_id})
    assert f"?product={variant.product_id}&amp;page=2" in html


def test_the_query_count_does_not_grow(owner_client, owner, variant, variant2):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    change(owner, variant, "21.00")
    page(owner_client)
    with CaptureQueriesContext(connection) as few:
        page(owner_client)
    for n in range(22, 27):
        change(owner, variant2, f"{n}.00")
    with CaptureQueriesContext(connection) as many:
        page(owner_client)
    assert len(many) <= len(few)


def test_only_the_owner_has_the_menu_item(owner_client, staff_client):
    assert f'href="{URL}"' in page(owner_client, url="/portal/reports/stock-ledger/")
    assert f'href="{URL}"' not in page(staff_client, url="/portal/reports/stock-ledger/")


# ---- the editor ---------------------------------------------------------------------------------


def test_the_editor_shows_the_last_change_to_the_owner_only(
    strict_templates, owner_client, staff_client, owner, variant, purchase
):
    change(owner, variant, "12.00", PriceSource("purchase", purchase.pk, purchase.number))
    edit = reverse("portal:product_edit", args=[variant.product_id])
    prices = reverse("portal:product_prices", args=[variant.product_id])
    html = page(owner_client, url=edit)
    assert "€10.00 &rarr; €12.00" in html and purchase.number in html
    assert f'hx-get="{prices}?modal=1"' in html
    staff = page(staff_client, url=edit)
    assert purchase.number not in staff and prices not in staff


def test_the_dialog_and_the_full_page(strict_templates, owner_client, owner, variant, purchase):
    change(owner, variant, "12.00", PriceSource("purchase", purchase.pk, purchase.number))
    prices = reverse("portal:product_prices", args=[variant.product_id])
    dialog = owner_client.get(prices, {"modal": 1}, HTTP_HX_REQUEST="true").content.decode()
    assert "<html" not in dialog and purchase.number in dialog and "data-pe-close" in dialog
    full = page(owner_client, url=prices)
    assert "<html" in full and purchase.number in full and "INVALID" not in full + dialog
    assert f"{URL}?product={variant.product_id}&amp;range=all" in full


def test_a_product_without_changes(owner_client, make_product):
    product = make_product("Senza", price=None)
    assert history.last_changes(product.pk) == []
    url = reverse("portal:product_prices", args=[product.pk])
    assert "No price change recorded" in page(owner_client, url=url)
    edit = page(owner_client, url=reverse("portal:product_edit", args=[product.pk]))
    assert "pe-lastprice" not in edit


def test_the_editor_line_names_the_variant_of_several(owner_client, owner, multi_variants):
    for v, price in zip(multi_variants, ("20.00", "22.00"), strict=False):
        change(owner, v, price)
    html = page(
        owner_client, url=reverse("portal:product_edit", args=[multi_variants[0].product_id])
    )
    line = html.split('class="pe-lastprice"')[1].split("</p>")[0]
    assert "Last change: M " in line and "22.00" in line
