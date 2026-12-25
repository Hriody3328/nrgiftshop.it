"""plan-020 B / plan-025 on the portal: the supplier ledger (viewer, document, PDF, Excel) and the
supplier picker. Owner only (D3); staff get 403 on all of them and never see the menu item."""

import io
import re
import uuid
from datetime import timedelta
from decimal import Decimal

import openpyxl
import pytest
from django.utils import timezone

from apps.stock.models import Purchase
from apps.stock.services.purchase_payments import add_payment
from apps.stock.services.supplier_payments import Allocation, pay_supplier
from apps.stock.tests.purchase_helpers import receive as make_purchase
from integrations.pdf.fake import FakePdfRenderer

from .stock_fixtures import *  # noqa: F403

pytestmark = pytest.mark.django_db

D = Decimal


def ledger_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/ledger/"


def doc_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/ledger/doc/"


def pdf_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/ledger.pdf"


def xlsx_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/ledger.xlsx"


def all_urls(supplier) -> list[str]:
    return [ledger_url(supplier), doc_url(supplier), pdf_url(supplier), xlsx_url(supplier)]


PICK = "/portal/reports/supplier-ledger/"


def day(days_ago: int):
    return timezone.localdate() - timedelta(days=days_ago)


def buy(owner, variant, supplier, cost: str, days_ago: int = 0, **kw) -> Purchase:
    return make_purchase(
        owner, (variant, 1, cost), supplier_id=supplier.pk, date=day(days_ago), **kw
    )


def pay(owner, supplier, amount: str, rows=(), days_ago: int = 0, reference: str = ""):
    header, _ = pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=day(days_ago),
        method="bank_transfer",
        amount=D(amount),
        reference=reference,
        allocations=[Allocation(p.pk, D(a), D(due)) for p, a, due in rows],
    )
    return header


@pytest.fixture
def data(owner, supplier, variant):
    """P1 10 (-10 d, invoice INV-1), P2 20 (-4 d). Header 17 (-3 d, ref `=SUM(1)`) = 10 on P1 +
    5 on P2, 2 kept as credit. A single payment 3 on P2 (-1 d, ref `+cash`). Due 10.00."""
    p1 = buy(owner, variant, supplier, "10.00", 10, invoice_ref="INV-1")
    p2 = buy(owner, variant, supplier, "20.00", 4)
    header = pay(
        owner, supplier, "17.00", [(p1, "10.00", "10.00"), (p2, "5.00", "20.00")], 3, "=SUM(1)"
    )
    add_payment(
        p2.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=day(1),
        method="cash",
        amount=D("3.00"),
        reference="+cash",
    )
    return p1, p2, header


def doc_of(client, supplier, params=None) -> str:
    response = client.get(doc_url(supplier), params or {})
    assert response.status_code == 200
    return response.content.decode()


def rows_of(response) -> list[list]:
    assert response.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(response.content))
    return [[cell.value for cell in row] for row in book.active.iter_rows()]


@pytest.fixture(autouse=True)
def fake_pdf():
    FakePdfRenderer.reset()
    yield FakePdfRenderer
    FakePdfRenderer.reset()


# ---- the page -----------------------------------------------------------------------------------


def test_owner_sees_rows_summary_and_credit(owner_client, supplier, data):
    r = owner_client.get(ledger_url(supplier))
    assert r.status_code == 200
    viewer = r.content.decode()
    assert supplier.name in viewer and "data-report-frame" in viewer
    assert f'src="{doc_url(supplier)}"' in viewer
    html = doc_of(owner_client, supplier)
    p1, p2, _h = data
    assert supplier.name in html
    assert p1.number in html and p2.number in html
    assert "€30.00" in html  # purchases
    assert "€20.00" in html  # paid 17 + 3
    assert "€10.00" in html  # still due
    assert "credit now" in html  # the header holds 2.00 of credit
    assert "€2.00" in html
    assert "INV-1" in html
    assert "Purchases paid" in html
    assert "<a " not in html and "<script" not in html and "style=" not in html


def test_every_cell_of_the_document_table_names_itself(owner_client, supplier, data):
    html = doc_of(owner_client, supplier)
    body = html.split('<table class="r-table">')[1].split("<tbody>")[1].split("</tbody>")[0]
    cells = re.findall(r"<td[^>]*>", body)
    assert cells and all('data-label="' in c or 'class="r-main"' in c for c in cells)


def test_credit_balance_is_labelled(owner_client, owner, supplier, variant):
    pay(owner, supplier, "5.00")
    assert "Credit €5.00" in doc_of(owner_client, supplier)


@pytest.mark.parametrize("who", ["anon", "customer", "staff", "owner"])
def test_every_endpoint_is_owner_only(client, owner, staff, customer, supplier, data, who):
    if who != "anon":
        client.force_login({"owner": owner, "staff": staff, "customer": customer}[who])
    expected = {"anon": 302, "customer": 403, "staff": 403, "owner": 200}[who]
    for url in [*all_urls(supplier), PICK]:
        assert client.get(url).status_code == expected, url
    if who != "owner":
        assert FakePdfRenderer.rendered == []


def test_unknown_supplier_is_404(owner_client):
    for tail in ("ledger/", "ledger/doc/", "ledger.pdf", "ledger.xlsx"):
        assert owner_client.get(f"/portal/suppliers/999999/{tail}").status_code == 404, tail


def test_the_csv_route_is_gone(owner_client, supplier):
    assert owner_client.get(f"/portal/suppliers/{supplier.pk}/ledger.csv").status_code == 404


def test_the_document_may_be_framed_and_runs_nothing(owner_client, supplier, data):
    response = owner_client.get(doc_url(supplier))
    assert response["X-Frame-Options"] == "SAMEORIGIN"
    csp = response["Content-Security-Policy"]
    assert "frame-ancestors 'self'" in csp and "script-src 'none'" in csp
    assert owner_client.get(ledger_url(supplier))["X-Frame-Options"] == "DENY"


def test_menu_item_only_for_the_owner(owner_client, staff_client):
    assert f'href="{PICK}"' in owner_client.get("/portal/").content.decode()
    assert f'href="{PICK}"' not in staff_client.get("/portal/").content.decode()


def test_supplier_page_links_to_the_ledger_for_the_owner(owner_client, staff_client, supplier):
    page = f"/portal/suppliers/{supplier.pk}/"
    assert ledger_url(supplier) in owner_client.get(page).content.decode()
    assert ledger_url(supplier) not in staff_client.get(page).content.decode()


def test_filters_from_to_and_voided(owner_client, supplier, data):
    _p1, p2, _h = data
    html = doc_of(owner_client, supplier, {"from": day(5).isoformat()})
    assert "INV-1" not in html and p2.number in html  # P1 (and its invoice) is before the range
    assert "Opening balance" in html
    html = doc_of(owner_client, supplier, {"to": day(5).isoformat()})
    assert "INV-1" in html and p2.number not in html
    assert (
        'name="voided" value="1" checked'
        not in owner_client.get(ledger_url(supplier)).content.decode()
    )
    shown = owner_client.get(ledger_url(supplier), {"voided": "1"}).content.decode()
    assert 'name="voided" value="1" checked' in shown


def test_the_filters_are_carried_to_the_document_and_downloads(owner_client, supplier, data):
    params = {"from": day(5).strftime("%d/%m/%Y"), "to": day(0).isoformat(), "voided": "1"}
    html = owner_client.get(ledger_url(supplier), params).content.decode()
    query = f"from={day(5).isoformat()}&amp;to={day(0).isoformat()}&amp;voided=1"
    for url in (doc_url(supplier), pdf_url(supplier), xlsx_url(supplier)):
        assert f'"{url}?{query}"' in html, url
    # a bad date is dropped, not passed on
    html = owner_client.get(ledger_url(supplier), {"from": "nope"}).content.decode()
    assert f'"{xlsx_url(supplier)}"' in html and f'src="{doc_url(supplier)}"' in html


def test_voided_rows_only_with_the_toggle(owner_client, owner, supplier, data):
    from apps.stock.services.supplier_payments import void_supplier_payment

    _p1, _p2, header = data
    void_supplier_payment(header.pk, actor=owner, reason="wrong")
    assert 'class="r-void"' not in doc_of(owner_client, supplier)
    assert 'class="r-void"' in doc_of(owner_client, supplier, {"voided": "1"})


@pytest.mark.parametrize(
    "params",
    [
        {"from": "nope"},
        {"to": "2026-13-45"},
        {"from": "2026-12-20", "to": "2026-01-01"},
        {"page": "abc"},
        {"page": "-4"},
        {"page": "99999"},
        {"voided": "maybe"},
        {"from": "\x00"},
    ],
)
def test_bad_input_never_gives_a_500(owner_client, supplier, data, params):
    for url in all_urls(supplier):
        assert owner_client.get(url, params).status_code == 200, url


def test_bad_dates_show_an_error_and_are_ignored(owner_client, supplier, data):
    html = owner_client.get(ledger_url(supplier), {"from": "nope"}).content.decode()
    assert 'role="alert"' in html and "The dates were not used." in html
    assert data[0].number in doc_of(owner_client, supplier, {"from": "nope"})
    html = owner_client.get(
        ledger_url(supplier), {"from": day(1).isoformat(), "to": day(5).isoformat()}
    ).content.decode()
    assert "The end date is before the start date." in html


def test_paging_and_pager(owner_client, owner, supplier, variant, monkeypatch):
    from apps.stock.selectors import supplier_ledger as led

    monkeypatch.setattr(led, "PER_PAGE", 2)
    for i in range(5):
        buy(owner, variant, supplier, "1.00", 10 - i)
    first = owner_client.get(ledger_url(supplier)).content.decode()
    assert 'class="p-pager"' in first and "?page=2" in first
    last = owner_client.get(ledger_url(supplier), {"page": 3}).content.decode()
    assert 'rel="prev"' in last and 'rel="next"' not in last
    assert f'src="{doc_url(supplier)}?page=3"' in last
    assert f'"{pdf_url(supplier)}"' in last  # the downloads are the whole range
    html = doc_of(owner_client, supplier, {"page": 3})
    assert "Page 3 of 3" in html
    assert "Balance brought forward" in html and "€4.00" in html


def test_untracked_purchases_are_noted(owner_client, owner, supplier, variant):
    from apps.stock.models import PayState

    p = buy(owner, variant, supplier, "5.00")
    Purchase.objects.filter(pk=p.pk).update(pay_state=PayState.UNTRACKED)
    html = doc_of(owner_client, supplier)
    assert "1 older purchase is not tracked." in html


def test_overpaid_purchases_are_noted(owner_client, owner, supplier, variant):
    p = buy(owner, variant, supplier, "10.00")
    assert "overpaid" not in doc_of(owner_client, supplier)
    from apps.stock.models import PurchasePayment

    PurchasePayment.objects.create(
        purchase=p,
        paid_on=p.date,
        method="cash",
        amount=Decimal("15.00"),
        entry_key=uuid.uuid4(),
        created_by=owner,
    )
    html = doc_of(owner_client, supplier)
    assert "1 purchase is overpaid" in html


def test_empty_ledger_renders(owner_client, supplier):
    assert "No purchases or payments yet" in doc_of(owner_client, supplier)
    for url in all_urls(supplier):
        assert owner_client.get(url).status_code == 200, url


def test_no_store_everywhere(owner_client, supplier, data):
    for url in [*all_urls(supplier), PICK]:
        cc = owner_client.get(url)["Cache-Control"]
        assert "no-store" in cc and "private" in cc, url


def test_boosted_request_renders_the_full_page(owner_client, supplier, data):
    r = owner_client.get(ledger_url(supplier), HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true")
    html = r.content.decode()
    assert r.status_code == 200 and "<html" in html and "data-report" in html


def test_the_download_links_are_plain_loads(owner_client, supplier, data):
    html = owner_client.get(ledger_url(supplier)).content.decode()
    for href in (pdf_url(supplier), xlsx_url(supplier)):
        tag = re.search(rf'<a [^>]*href="{re.escape(href)}"[^>]*>', html).group(0)
        assert 'hx-boost="false"' in tag and "download=" not in tag and " download" not in tag


def test_the_header_keeps_the_back_link(owner_client, supplier):
    html = owner_client.get(ledger_url(supplier)).content.decode()
    tag = re.search(r'<a class="[^"]*p-back[^"]*"[^>]*>', html).group(0)
    assert f'href="/portal/suppliers/{supplier.pk}/"' in tag and 'aria-label="Back"' in tag


def test_constant_query_count(owner_client, owner, supplier, variant, data):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    def count() -> list[int]:
        out = []
        for url in (ledger_url(supplier), doc_url(supplier), xlsx_url(supplier)):
            with CaptureQueriesContext(connection) as ctx:
                assert owner_client.get(url).status_code == 200
            out.append(len(ctx))
        return out

    count()  # warm-up (session, preferences)
    before = count()
    for i in range(6):
        buy(owner, variant, supplier, "2.00", i)
        pay(owner, supplier, "1.00", days_ago=i)
    assert count() == before


def _start_row(html: str) -> str:
    return re.search(r'<tr class="r-start">.*?</tr>', html, re.S).group(0)


def _four_rows(owner, variant, supplier):
    """P 10 (-10 d), P 5 (-8 d), a payment 4 kept as credit (-6 d), P 1 (-2 d): 15 before the
    payment, 11 after it, 12 at the end."""
    buy(owner, variant, supplier, "10.00", 10)
    buy(owner, variant, supplier, "5.00", 8)
    header = pay(owner, supplier, "4.00", days_ago=6)
    buy(owner, variant, supplier, "1.00", 2)
    return header


def test_brought_forward_when_the_page_starts_with_a_payment(
    owner_client, owner, supplier, variant, monkeypatch
):
    from apps.stock.selectors import supplier_ledger as led

    monkeypatch.setattr(led, "PER_PAGE", 2)
    _four_rows(owner, variant, supplier)
    start = _start_row(doc_of(owner_client, supplier, {"page": 2}))
    assert "Balance brought forward" in start and "\u20ac15.00" in start


def test_brought_forward_when_the_page_starts_with_a_voided_row(
    owner_client, owner, supplier, variant, monkeypatch
):
    from apps.stock.selectors import supplier_ledger as led
    from apps.stock.services.supplier_payments import void_supplier_payment

    monkeypatch.setattr(led, "PER_PAGE", 2)
    header = _four_rows(owner, variant, supplier)
    void_supplier_payment(header.pk, actor=owner, reason="wrong")
    html = doc_of(owner_client, supplier, {"page": 2, "voided": "1"})
    assert 'class="r-void"' in html
    assert "\u20ac15.00" in _start_row(html)  # a voided row adds 0


def test_the_viewer_reads_the_count_not_the_rows(owner_client, supplier, data):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as ctx:
        assert owner_client.get(ledger_url(supplier)).status_code == 200
    assert not any("OVER (ORDER BY" in q["sql"] for q in ctx.captured_queries)


def test_newest_reads_only_the_newest_rows(owner, supplier, variant):
    from apps.stock.selectors import supplier_ledger as led

    bought = [buy(owner, variant, supplier, "1.00", 10 - i) for i in range(5)]
    ledger = led.ledger_with_cost(supplier.pk, newest=2)
    assert [r.number for r in ledger.rows] == [p.number for p in bought[-2:]]
    assert [r.balance for r in ledger.rows] == [D("4.00"), D("5.00")]
    assert (ledger.row_count, ledger.page, ledger.pages, ledger.closing) == (5, 1, 1, D("5.00"))
    assert len(led.ledger_with_cost(supplier.pk, newest=10).rows) == 5
    empty = led.ledger_with_cost(supplier.pk, newest=2, date_to=day(20))
    assert empty.rows == [] and empty.row_count == 0
    assert led.ledger_row_count(supplier.pk) == 5
    assert led.ledger_row_count(supplier.pk, date_to=day(8)) == 3


# ---- the PDF -------------------------------------------------------------------------------------


def test_pdf_is_the_whole_range(owner_client, owner, supplier, variant, monkeypatch):
    from apps.stock.selectors import supplier_ledger as led

    monkeypatch.setattr(led, "PER_PAGE", 2)
    bought = [buy(owner, variant, supplier, "1.00", 10 - i) for i in range(5)]
    response = owner_client.get(pdf_url(supplier), {"page": 3})
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
    stamp = timezone.localdate().strftime("%Y%m%d")
    assert response["Content-Disposition"] == (
        f'attachment; filename="supplier-ledger-{supplier.pk}-{stamp}.pdf"'
    )
    html = FakePdfRenderer.rendered[-1]
    assert all(p.number in html for p in bought)
    assert "Showing the newest" not in html and "Balance brought forward" not in html


def test_pdf_over_the_cap_keeps_the_newest_rows(
    owner_client, owner, supplier, variant, monkeypatch
):
    from apps.portal.stock import ledger_report

    monkeypatch.setattr(ledger_report, "PDF_MAX_ROWS", 2)
    bought = [buy(owner, variant, supplier, "1.00", 10 - i) for i in range(5)]
    assert owner_client.get(pdf_url(supplier)).status_code == 200
    html = FakePdfRenderer.rendered[-1]
    assert "Showing the newest 2 of 5 rows; download Excel for all." in html
    assert [p.number in html for p in bought] == [False, False, False, True, True]
    assert "Balance brought forward" in html and "€3.00" in html
    assert "€5.00" in html  # the totals still cover the range


def test_capped_pdf_brought_forward_after_a_payment(
    owner_client, owner, supplier, variant, monkeypatch
):
    from apps.portal.stock import ledger_report

    monkeypatch.setattr(ledger_report, "PDF_MAX_ROWS", 2)
    _four_rows(owner, variant, supplier)
    assert owner_client.get(pdf_url(supplier)).status_code == 200
    html = FakePdfRenderer.rendered[-1]
    assert "Showing the newest 2 of 4 rows" in html
    assert "\u20ac15.00" in _start_row(html)


# ---- the Excel file ------------------------------------------------------------------------------


def test_xlsx_format_and_rows(owner_client, supplier, data):
    response = owner_client.get(xlsx_url(supplier))
    stamp = timezone.localdate().strftime("%Y%m%d")
    assert response["Content-Disposition"] == (
        f'attachment; filename="supplier-ledger-{supplier.pk}-{stamp}.xlsx"'
    )
    rows = rows_of(response)
    assert rows[0] == [
        "Date",
        "Type",
        "No. / Ref",
        "Invoice no.",
        "Owed (+)",
        "Paid / returned (\u2212)",
        "Balance",
    ]
    assert rows[-1][1] == "Total" and rows[-1][4:] == [30, 20, 10]
    assert len(rows) == 1 + 4 + 1  # header, 2 purchases + header payment + single, total
    assert rows[1][0].date() == day(10)
    assert rows[1][3] == "INV-1" and rows[1][4] == 10 and rows[1][5] is None
    assert not any("Opening" in str(row[1]) for row in rows)
    sheet = openpyxl.load_workbook(io.BytesIO(response.content)).active
    assert sheet["E2"].number_format.startswith("€") and sheet["A2"].is_date
    assert sheet.cell(sheet.max_row, 7).font.bold


def test_xlsx_opening_balance_sits_above_the_table_when_from_is_set(owner_client, supplier, data):
    response = owner_client.get(xlsx_url(supplier), {"from": day(5).isoformat()})
    rows = rows_of(response)
    assert rows[0][0] == "From" and rows[0][1].date() == day(5)
    assert rows[1][:2] == ["Opening balance", 10]
    assert rows[3][0] == "Date"  # the table's head, after a blank row
    assert not any("Opening" in str(row[1]) for row in rows[4:])
    sheet = openpyxl.load_workbook(io.BytesIO(response.content)).active
    assert sheet.auto_filter.ref.startswith("A4:")  # sorting the table never moves the opening


def test_xlsx_text_is_never_a_formula(owner_client, supplier, data):
    response = owner_client.get(xlsx_url(supplier))
    sheet = openpyxl.load_workbook(io.BytesIO(response.content)).active
    cells = [cell for row in sheet.iter_rows() for cell in row]
    assert not any(cell.data_type == "f" for cell in cells)
    refs = [str(row[2]) for row in rows_of(response)]
    assert "=SUM(1)" in refs and any(ref.endswith("+cash") for ref in refs)


def test_xlsx_negative_balance_is_a_number(owner_client, owner, supplier):
    pay(owner, supplier, "5.00")
    rows = rows_of(owner_client.get(xlsx_url(supplier)))
    assert rows[1][5] == 5 and rows[1][6] == -5
    assert rows[-1][6] == -5


def test_xlsx_has_every_row_not_one_page(owner_client, owner, supplier, variant, monkeypatch):
    from apps.portal.stock import ledger_report
    from apps.stock.selectors import supplier_ledger as led

    monkeypatch.setattr(ledger_report, "PDF_MAX_ROWS", 2)
    monkeypatch.setattr(led, "PER_PAGE", 100)
    for i in range(105):
        pay(owner, supplier, "1.00", days_ago=i)
    assert len(rows_of(owner_client.get(xlsx_url(supplier), {"page": 2}))) == 1 + 105 + 1


def test_xlsx_carries_the_filters(owner_client, supplier, data):
    rows = rows_of(owner_client.get(xlsx_url(supplier), {"to": day(5).isoformat()}))
    assert len(rows) == 1 + 1 + 1 and rows[-1][4] == 10


# ---- the picker ---------------------------------------------------------------------------------


def test_picker_lists_active_and_inactive_and_searches(owner_client, owner, supplier):
    from apps.stock.models import Supplier

    gone = Supplier.objects.create(name="Dormant Srl", created_by=owner, active=False)
    html = owner_client.get(PICK).content.decode()
    assert ledger_url(supplier) in html and ledger_url(gone) in html
    found = owner_client.get(PICK, {"q": "Dormant"}).content.decode()
    assert ledger_url(gone) in found and ledger_url(supplier) not in found
    assert owner_client.get(PICK, {"page": "zzz"}).status_code == 200
