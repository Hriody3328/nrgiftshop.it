"""plan-020 B on the portal: the supplier ledger page, its CSV and the supplier picker. Owner only
(D3); staff get 403 on all three and never see the menu item."""

import csv
import io
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.stock.models import Purchase
from apps.stock.services.purchase_payments import add_payment
from apps.stock.services.supplier_payments import Allocation, pay_supplier
from apps.stock.tests.purchase_helpers import receive as make_purchase

from .stock_fixtures import *  # noqa: F403

pytestmark = pytest.mark.django_db

D = Decimal


def ledger_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/ledger/"


def csv_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/ledger.csv"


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


def rows_of(response) -> list[list[str]]:
    text = response.content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text), delimiter=";"))


# ---- the page -----------------------------------------------------------------------------------


def test_owner_sees_rows_summary_and_credit(owner_client, supplier, data):
    r = owner_client.get(ledger_url(supplier))
    assert r.status_code == 200
    html = r.content.decode()
    p1, p2, _h = data
    assert "Ledger · " + supplier.name in html
    assert p1.number in html and p2.number in html
    assert "€30.00" in html  # purchases
    assert "€20.00" in html  # paid 17 + 3
    assert "€10.00" in html  # still due
    assert "credit now" in html  # the header holds 2.00 of credit
    assert "€2.00" in html
    assert "INV-1" in html
    assert "Purchases paid" in html


def test_credit_balance_is_labelled(owner_client, owner, supplier, variant):
    pay(owner, supplier, "5.00")
    html = owner_client.get(ledger_url(supplier)).content.decode()
    assert 'class="s-ledger-cr"' in html and "Credit €5.00" in html
    assert '<span class="s-ledger-cr">Credit €5.00</span>' in html


def test_staff_gets_403_everywhere(staff_client, supplier, data):
    assert staff_client.get(ledger_url(supplier)).status_code == 403
    assert staff_client.get(csv_url(supplier)).status_code == 403
    assert staff_client.get(PICK).status_code == 403


def test_unknown_supplier_is_404(owner_client):
    assert owner_client.get("/portal/suppliers/999999/ledger/").status_code == 404
    assert owner_client.get("/portal/suppliers/999999/ledger.csv").status_code == 404


def test_menu_item_only_for_the_owner(owner_client, staff_client):
    assert f'href="{PICK}"' in owner_client.get("/portal/").content.decode()
    assert f'href="{PICK}"' not in staff_client.get("/portal/").content.decode()


def test_supplier_page_links_to_the_ledger_for_the_owner(owner_client, staff_client, supplier):
    page = f"/portal/suppliers/{supplier.pk}/"
    assert ledger_url(supplier) in owner_client.get(page).content.decode()
    assert ledger_url(supplier) not in staff_client.get(page).content.decode()


def test_filters_from_to_and_voided(owner_client, supplier, data):
    _p1, p2, _h = data
    html = owner_client.get(ledger_url(supplier), {"from": day(5).isoformat()}).content.decode()
    assert "INV-1" not in html and p2.number in html  # P1 (and its invoice) is before the range
    assert "Opening balance" in html
    html = owner_client.get(ledger_url(supplier), {"to": day(5).isoformat()}).content.decode()
    assert "INV-1" in html and p2.number not in html
    assert (
        'name="voided" value="1" checked'
        not in owner_client.get(ledger_url(supplier)).content.decode()
    )
    shown = owner_client.get(ledger_url(supplier), {"voided": "1"}).content.decode()
    assert 'name="voided" value="1" checked' in shown


def test_voided_rows_only_with_the_toggle(owner_client, owner, supplier, data):
    from apps.stock.services.supplier_payments import void_supplier_payment

    _p1, _p2, header = data
    void_supplier_payment(header.pk, actor=owner, reason="wrong")
    assert "is-voided" not in owner_client.get(ledger_url(supplier)).content.decode()
    shown = owner_client.get(ledger_url(supplier), {"voided": "1"}).content.decode()
    assert "is-voided" in shown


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
    assert owner_client.get(ledger_url(supplier), params).status_code == 200
    assert owner_client.get(csv_url(supplier), params).status_code == 200


def test_bad_dates_show_an_error_and_are_ignored(owner_client, supplier, data):
    html = owner_client.get(ledger_url(supplier), {"from": "nope"}).content.decode()
    assert 'role="alert"' in html and data[0].number in html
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
    last = owner_client.get(ledger_url(supplier), {"page": 3})
    assert last.status_code == 200 and 'rel="prev"' in last.content.decode()
    assert 'rel="next"' not in last.content.decode()


def test_untracked_purchases_are_noted(owner_client, owner, supplier, variant):
    from apps.stock.models import PayState

    p = buy(owner, variant, supplier, "5.00")
    Purchase.objects.filter(pk=p.pk).update(pay_state=PayState.UNTRACKED)
    html = owner_client.get(ledger_url(supplier)).content.decode()
    assert "1 older purchase is not tracked." in html


def test_overpaid_purchases_are_noted(owner_client, owner, supplier, variant):
    p = buy(owner, variant, supplier, "10.00")
    assert "overpaid" not in owner_client.get(ledger_url(supplier)).content.decode()
    from apps.stock.models import PurchasePayment

    PurchasePayment.objects.create(
        purchase=p,
        paid_on=p.date,
        method="cash",
        amount=Decimal("15.00"),
        entry_key=uuid.uuid4(),
        created_by=owner,
    )
    html = owner_client.get(ledger_url(supplier)).content.decode()
    assert "1 purchase is overpaid" in html


def test_empty_ledger_renders(owner_client, supplier):
    r = owner_client.get(ledger_url(supplier))
    assert r.status_code == 200 and "No purchases or payments yet" in r.content.decode()


def test_no_store_on_page_csv_and_picker(owner_client, supplier, data):
    for url in (ledger_url(supplier), csv_url(supplier), PICK):
        cc = owner_client.get(url)["Cache-Control"]
        assert "no-store" in cc and "private" in cc


def test_boosted_request_renders_the_full_page(owner_client, supplier, data):
    r = owner_client.get(ledger_url(supplier), HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true")
    html = r.content.decode()
    assert r.status_code == 200 and "<html" in html and "s-ledger" in html


def test_the_csv_link_is_not_boosted(owner_client, supplier, data):
    html = owner_client.get(ledger_url(supplier)).content.decode()
    link = next(p for p in html.split("<a ") if "ledger.csv" in p)
    assert 'hx-boost="false"' in link.split(">")[0]


def test_constant_query_count(owner_client, owner, supplier, variant, data):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    def count() -> int:
        with CaptureQueriesContext(connection) as ctx:
            assert owner_client.get(ledger_url(supplier)).status_code == 200
        return len(ctx)

    count()  # warm-up (session, preferences)
    before = count()
    for i in range(6):
        buy(owner, variant, supplier, "2.00", i)
        pay(owner, supplier, "1.00", days_ago=i)
    assert count() == before


# ---- the CSV ------------------------------------------------------------------------------------


def test_csv_format_and_rows(owner_client, supplier, data):
    r = owner_client.get(csv_url(supplier))
    assert r.status_code == 200
    assert r["Content-Type"].startswith("text/csv")
    assert r["Content-Disposition"].startswith("attachment;")
    assert r.content.startswith("\ufeff".encode())
    raw = r.content.decode("utf-8-sig")
    assert ";" in raw and "10,00" in raw and "10.00" not in raw
    rows = rows_of(r)
    assert rows[0] == [
        "Date",
        "Type",
        "No. / Ref",
        "Invoice no.",
        "Owed (+)",
        "Paid / returned (\u2212)",
        "Balance",
    ]
    assert rows[-1][1:] == ["Total", "", "", "30,00", "20,00", "10,00"]
    assert len(rows) == 1 + 4 + 1  # header, 2 purchases + header payment + single, total
    assert rows[1][0] == day(10).strftime("%d/%m/%Y")
    assert rows[1][3] == "INV-1" and rows[1][4] == "10,00" and rows[1][5] == ""
    assert not any("Opening" in row[1] for row in rows)


def test_csv_opening_row_when_from_is_set(owner_client, supplier, data):
    rows = rows_of(owner_client.get(csv_url(supplier), {"from": day(5).isoformat()}))
    assert rows[1][1] == "Opening balance" and rows[1][6] == "10,00"
    assert rows[1][0] == day(5).strftime("%d/%m/%Y")


def test_csv_guards_text_but_never_amounts(owner_client, supplier, data):
    rows = rows_of(owner_client.get(csv_url(supplier)))
    refs = [row[2] for row in rows]
    assert "'=SUM(1)" in refs
    assert any(ref.endswith("'+cash") or "+cash" in ref for ref in refs)
    for row in rows[1:]:
        for amount in row[4:]:
            assert not amount.startswith("'")
    assert not any(ref.startswith(("=", "+", "-", "@")) for ref in refs)


def test_csv_negative_balance_is_a_plain_number(owner_client, owner, supplier):
    pay(owner, supplier, "5.00")
    rows = rows_of(owner_client.get(csv_url(supplier)))
    assert rows[1][5] == "5,00" and rows[1][6] == "-5,00"
    assert rows[-1][6] == "-5,00"


def test_csv_has_every_row_not_one_page(owner_client, owner, supplier, variant, monkeypatch):
    from apps.stock.selectors import supplier_ledger as led

    monkeypatch.setattr(led, "PER_PAGE", 2)
    for i in range(5):
        buy(owner, variant, supplier, "1.00", 10 - i)
    assert len(rows_of(owner_client.get(csv_url(supplier)))) == 1 + 5 + 1


def test_csv_carries_the_filters(owner_client, supplier, data):
    rows = rows_of(owner_client.get(csv_url(supplier), {"to": day(5).isoformat()}))
    assert len(rows) == 1 + 1 + 1 and rows[-1][4] == "10,00"


# ---- the picker ---------------------------------------------------------------------------------


def test_picker_lists_active_and_inactive_and_searches(owner_client, owner, supplier):
    from apps.stock.models import Supplier

    gone = Supplier.objects.create(name="Dormant Srl", created_by=owner, active=False)
    html = owner_client.get(PICK).content.decode()
    assert ledger_url(supplier) in html and ledger_url(gone) in html
    found = owner_client.get(PICK, {"q": "Dormant"}).content.decode()
    assert ledger_url(gone) in found and ledger_url(supplier) not in found
    assert owner_client.get(PICK, {"page": "zzz"}).status_code == 200
