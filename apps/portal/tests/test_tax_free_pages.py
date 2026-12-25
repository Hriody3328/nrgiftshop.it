"""plan-023 WP3: the Tax Free card on a counter sale, the list filter and badge, the owner's
monthly list (plan-025: viewer, document, PDF, Excel)
and the two Payments settings fields."""

# ruff: noqa: F403, F405

import io
from datetime import date, datetime
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from openpyxl import load_workbook

from apps.orders import portal_selectors as ps
from apps.orders.models import Order, OrderCredit, TaxFreeRecord
from apps.orders.services import tax_free
from apps.orders.tests.factories import make_order, make_payment
from apps.portal.orders import reports
from apps.shop.models import ShopSettings
from integrations.pdf.fake import FakePdfRenderer

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
D = Decimal
LIST = "/portal/orders/"
VIEWER = "/portal/orders/tax-free/"
DOC = "/portal/orders/tax-free/doc/"
PDF = "/portal/orders/tax-free.pdf"
XLSX = "/portal/orders/tax-free.xlsx"
ENDPOINTS = (VIEWER, DOC, PDF, XLSX)
_n = iter(range(1, 10_000))


def sale(total="100.00", paid=True, **kw) -> Order:
    n = next(_n)
    order = make_order(
        **{
            "number": f"NR-2001-{n:06d}",
            "channel": "store",
            "status": "delivered",
            "email": None,
            "delivery_method": None,
            "payment_option": None,
            "subtotal": D(total),
            "shipping_fee": D("0.00"),
            "delivered_at": timezone.now(),
            **kw,
        }
    )
    if paid:
        make_payment(order, amount=order.total)
    return order


def url(order: Order, tail: str = "") -> str:
    return f"/portal/orders/{order.number}/{tail}"


def add_post(**over):
    data = {"operator": "Global Blue", "operator_other": "", "form_number": "TF-1001"}
    data.update(over)
    return data


def messages_of(response) -> list[str]:
    return [str(m) for m in response.context["messages"]]


# --- the detail card ---------------------------------------------------------------------------
def test_card_shows_on_a_counter_sale_with_the_add_form(staff_client):
    order = sale()
    html = staff_client.get(url(order)).content.decode()
    assert 'id="taxfree"' in html
    assert f'action="{url(order, "tax-free/")}"' in html
    assert 'name="form_number"' in html and "Global Blue" in html and ">Other<" in html
    assert "Correct the state" not in html
    assert "passport" in html.lower()  # the privacy help text


def test_no_card_on_an_online_order(staff_client):
    order = make_order()
    assert 'id="taxfree"' not in staff_client.get(url(order)).content.decode()


def test_a_sale_below_the_minimum_explains_why_and_has_no_form(staff_client):
    order = sale("50.00")
    html = staff_client.get(url(order)).content.decode()
    assert "below the Tax Free minimum" in html and 'name="form_number"' not in html


def test_staff_adds_then_validates_in_place(staff_client):
    order = sale()
    r = staff_client.post(url(order, "tax-free/"), add_post())
    assert r.status_code == 303 and r["Location"].endswith("#taxfree")
    rec = TaxFreeRecord.objects.get()
    assert rec.form_number == "TF-1001" and rec.state == "issued"
    page = staff_client.get(url(order)).content.decode()
    assert "TF-1001" in page and "Mark as validated" in page and 'name="form_number"' not in page
    r = staff_client.post(
        url(order, "tax-free/state/"),
        {"record_id": rec.pk, "to_state": "validated", "expected_state": "issued"},
    )
    assert r.status_code == 303
    rec.refresh_from_db()
    assert rec.state == "validated"
    assert "Validated" in staff_client.get(url(order)).content.decode()


def test_a_bad_number_is_a_message_and_writes_nothing(staff_client):
    order = sale()
    r = staff_client.post(url(order, "tax-free/"), add_post(form_number="x"), follow=True)
    assert any("4 to 40" in m for m in messages_of(r))
    assert not TaxFreeRecord.objects.exists()


def test_a_stale_page_is_a_message_not_a_change(staff_client, staff):
    order = sale()
    rec = tax_free.add_tax_free(order, actor=staff, operator="Planet", form_number="TF-5001").record
    tax_free.set_tax_free_state(order, actor=staff, to_state="validated", expected_state="issued")
    r = staff_client.post(
        url(order, "tax-free/state/"),
        {"record_id": rec.pk, "to_state": "cancelled", "expected_state": "issued"},
        follow=True,
    )
    assert any("changed since" in m for m in messages_of(r))
    rec.refresh_from_db()
    assert rec.state == "validated"


def test_staff_cannot_correct_a_final_state_but_the_owner_can(staff_client, owner_client, staff):
    order = sale()
    rec = tax_free.add_tax_free(order, actor=staff, operator="Planet", form_number="TF-5002").record
    tax_free.set_tax_free_state(order, actor=staff, to_state="validated", expected_state="issued")
    data = {
        "record_id": rec.pk,
        "to_state": "cancelled",
        "expected_state": "validated",
        "reason": "other",
    }
    assert staff_client.post(url(order, "tax-free/state/"), data).status_code == 403
    assert "Correct the state" not in staff_client.get(url(order)).content.decode()
    assert "Correct the state" in owner_client.get(url(order)).content.decode()
    assert owner_client.post(url(order, "tax-free/state/"), data).status_code == 303
    rec.refresh_from_db()
    assert rec.state == "cancelled" and rec.reason_choice == "other"


def test_customers_and_anonymous_are_refused(customer_client, client):
    order = sale()
    assert customer_client.post(url(order, "tax-free/"), add_post()).status_code == 403
    assert client.post(url(order, "tax-free/"), add_post()).status_code == 302
    assert not TaxFreeRecord.objects.exists()


def test_get_is_not_allowed_on_the_write_urls(staff_client):
    order = sale()
    assert staff_client.get(url(order, "tax-free/")).status_code == 405
    assert staff_client.get(url(order, "tax-free/state/")).status_code == 405


def test_unknown_order_is_404(staff_client):
    assert (
        staff_client.post("/portal/orders/NR-1999-999999/tax-free/", add_post()).status_code == 404
    )


def test_a_live_record_warns_when_the_sale_stopped_qualifying(staff_client, staff, owner):
    order = sale()
    tax_free.add_tax_free(order, actor=staff, operator="Planet", form_number="TF-5003")
    assert "below the Tax Free minimum" not in staff_client.get(url(order)).content.decode()
    OrderCredit.objects.create(order=order, amount=D("50.00"), reason="x", created_by=owner)
    assert "below the Tax Free minimum" in staff_client.get(url(order)).content.decode()


def test_the_reason_select_is_always_on_the_add_form(staff_client):
    html = staff_client.get(url(sale())).content.decode()
    assert '<select name="reason_choice">' in html


def test_a_form_error_names_its_field(staff_client):
    r = staff_client.post(url(sale(), "tax-free/"), add_post(form_number=""), follow=True)
    assert any(m.startswith("Form number: ") for m in messages_of(r))


def test_the_timeline_shows_the_new_state_and_the_reason_in_words(staff_client, staff):
    order = sale()
    tax_free.add_tax_free(order, actor=staff, operator="Planet", form_number="TF-5004")
    tax_free.set_tax_free_state(
        order, actor=staff, to_state="cancelled", expected_state="issued", reason="customs_refused"
    )
    html = staff_client.get(url(order)).content.decode()
    assert "Tax Free state changed: Cancelled" in html
    assert "Customs refused" in html and "customs_refused</" not in html


# --- the list: filter, badge, query count ------------------------------------------------------
def test_filter_and_badge_on_the_counter_tab(staff_client, staff):
    with_tf = sale()
    without = sale()
    cancelled = sale()
    tax_free.add_tax_free(with_tf, actor=staff, operator="Planet", form_number="TF-6001")
    tax_free.add_tax_free(cancelled, actor=staff, operator="Planet", form_number="TF-6002")
    tax_free.set_tax_free_state(
        cancelled, actor=staff, to_state="cancelled", expected_state="issued"
    )
    r = staff_client.get(LIST + "?ch=store&tf=1")
    assert [row["number"] for row in r.context["rows"]] == [with_tf.number]
    html = r.content.decode()
    assert "TF · Issued" in html and without.number not in html
    assert 'name="tf"' in html and "checked" in html
    # the unfiltered counter list badges only the live record
    full = staff_client.get(LIST + "?ch=store")
    badges = {row["number"]: row["tax_free"] for row in full.context["rows"]}
    assert badges == {with_tf.number: "Issued", without.number: "", cancelled.number: ""}


def test_tf_is_ignored_off_the_counter_tab(staff_client):
    sale()
    make_order(number="NR-2001-900001")
    assert len(staff_client.get(LIST + "?tf=1").context["rows"]) == 2
    assert len(staff_client.get(LIST + "?ch=online&tf=1").context["rows"]) == 1


def test_list_query_count_does_not_grow(staff_client, staff):
    def count() -> int:
        with CaptureQueriesContext(connection) as ctx:
            assert staff_client.get(LIST + "?ch=store").status_code == 200
        return len(ctx)

    for i in range(3):
        order = sale()
        tax_free.add_tax_free(order, actor=staff, operator="Planet", form_number=f"TF-70{i}1")
    staff_client.get(LIST)  # the first visit also creates the badge's marker
    small = count()
    for i in range(12):
        order = sale()
        tax_free.add_tax_free(order, actor=staff, operator="Planet", form_number=f"TF-71{i:02d}")
    assert count() == small


# --- the owner's monthly list --------------------------------------------------------------
def book_of(response):
    return load_workbook(io.BytesIO(response.content))


def sheet_of(response) -> list[list]:
    return [list(row) for row in book_of(response).active.iter_rows(values_only=True)]


@pytest.mark.parametrize("path", ENDPOINTS)
def test_roles_on_every_endpoint(path, client, customer, staff, owner):
    assert client.get(path).status_code == 302
    for user, status in ((customer, 403), (staff, 403), (owner, 200)):
        client.force_login(user)
        response = client.get(path)
        assert response.status_code == status
    assert {"no-store", "private"} <= set(response["Cache-Control"].split(", "))
    assert client.post(path).status_code == 405


def test_the_old_csv_url_is_gone(owner_client):
    assert owner_client.get("/portal/orders/tax-free.csv").status_code == 404


def test_the_viewer_frames_the_month_and_downloads_are_not_boosted(owner_client):
    html = owner_client.get(VIEWER, {"month": "2001-03"}).content.decode()
    assert f'src="{DOC}?month=2001-03"' in html and "March 2001" in html
    for target in (f"{PDF}?month=2001-03", f"{XLSX}?month=2001-03"):
        tag = next(p for p in html.split("<a ") if f'href="{target}"' in p).split(">")[0]
        assert 'hx-boost="false"' in tag and "download" not in tag.replace(target, "")
    assert 'href="?month=2001-02"' in html and 'href="?month=2001-04"' in html


def test_next_is_off_for_the_current_month(owner_client):
    html = owner_client.get(VIEWER).content.decode()
    nav = html.split('class="or-month"')[1].split("</nav>")[0]
    assert nav.count("<a ") == 1 and 'aria-disabled="true"' in nav


def test_doc_headers_and_empty_month(owner_client):
    r = owner_client.get(DOC, {"month": "2001-01"})
    assert r["X-Frame-Options"] == "SAMEORIGIN"
    csp = r["Content-Security-Policy"]
    assert "frame-ancestors 'self'" in csp and "script-src 'none'" in csp
    html = r.content.decode()
    assert "No Tax Free records in January 2001" in html and "r-landscape r-wide" in html


def _record(owner, staff):
    order = sale("100.00")
    tax_free.add_tax_free(
        order, actor=staff, operator="Other", operator_other="=cmd|x", form_number="TF-8001"
    )
    tax_free.set_tax_free_state(order, actor=staff, to_state="validated", expected_state="issued")
    OrderCredit.objects.create(order=order, amount=D("25.50"), reason="x", created_by=owner)
    return order


def test_doc_and_pdf_show_the_same_rows(owner_client, owner, staff):
    order = _record(owner, staff)
    html = owner_client.get(DOC).content.decode()
    assert order.number in html and "TF-8001" in html and "\u20ac74.50" in html
    FakePdfRenderer.reset()
    r = owner_client.get(PDF)
    assert r["Content-Type"] == "application/pdf"
    assert f"tax-free-{timezone.localdate():%Y-%m}.pdf" in r["Content-Disposition"]
    assert FakePdfRenderer.rendered == [html]


def test_the_pdf_holds_at_most_the_cap_and_says_so(owner_client, staff, monkeypatch):
    orders = [sale() for _ in range(3)]
    for i, order in enumerate(orders):
        tax_free.add_tax_free(order, actor=staff, operator="Planet", form_number=f"TF-860{i}")
    monkeypatch.setattr(reports, "PDF_MAX_ROWS", 2)
    FakePdfRenderer.reset()
    assert owner_client.get(PDF).status_code == 200
    (html,) = FakePdfRenderer.rendered
    assert "Showing the first 2 records; download Excel for all." in html
    assert [o.number in html for o in orders] == [True, True, False]
    assert len(sheet_of(owner_client.get(XLSX))) == 1 + 3  # the Excel file has them all
    assert "Showing the first" not in owner_client.get(DOC).content.decode()

    monkeypatch.setattr(reports, "PDF_MAX_ROWS", 3)  # exactly the cap: all of them, no note
    owner_client.get(PDF)
    assert "Showing the first" not in FakePdfRenderer.rendered[-1]
    assert all(o.number in FakePdfRenderer.rendered[-1] for o in orders)


def test_xlsx_headers_money_dates_and_text_that_is_no_formula(owner_client, owner, staff):
    order = _record(owner, staff)
    r = owner_client.get(XLSX)
    assert f"tax-free-{timezone.localdate():%Y-%m}.xlsx" in r["Content-Disposition"]
    rows = sheet_of(r)
    assert rows[0] == [
        "Date",
        "Order",
        "Total",
        "Total after credits",
        "Operator",
        "Form number",
        "State",
        "Validated on",
        "Recorded on",
    ]
    assert rows[1][1:7] == [order.number, 100, 74.5, "=cmd|x", "TF-8001", "Validated"]
    today = timezone.localdate()
    assert all(isinstance(rows[1][i], datetime) and rows[1][i].date() == today for i in (0, 7, 8))
    sheet = book_of(r).active
    assert sheet.title == f"Tax Free {today:%Y-%m}"
    assert "\u20ac" in sheet["C2"].number_format and sheet["E2"].data_type == "s"


def test_month_filter_and_a_bad_month_falls_back(owner_client, staff):
    order = sale()
    tax_free.add_tax_free(order, actor=staff, operator="Planet", form_number="TF-8002")
    assert len(sheet_of(owner_client.get(XLSX, {"month": "2001-01"}))) == 1  # header only
    assert len(sheet_of(owner_client.get(XLSX, {"month": "junk"}))) == 2  # this month


@pytest.mark.parametrize("month", ["0000-01", "9999-12", "\u0662\u0660\u0662\u0666-\u0660\u0661"])
def test_an_impossible_month_is_this_month(owner_client, month):
    today = timezone.localdate()
    assert reports.parse_month(month) == (today.year, today.month)
    r = owner_client.get(XLSX, {"month": month})
    assert r.status_code == 200 and f"tax-free-{today:%Y-%m}.xlsx" in r["Content-Disposition"]


def test_month_nav_stays_inside_the_years():
    today = date(2026, 12, 25)
    assert reports.month_nav(2000, 1, today)["prev"] == ""
    assert reports.month_nav(2026, 11, today)["next"] == "2026-12"
    assert reports.month_nav(2026, 12, today)["next"] == ""
    assert reports.month_nav(2030, 1, today)["next"] == ""


def test_the_month_is_one_query(staff, django_assert_num_queries):
    for i in range(3):
        tax_free.add_tax_free(sale(), actor=staff, operator="Planet", form_number=f"TF-850{i}")
    today = timezone.localdate()
    with django_assert_num_queries(1):
        assert len(ps.tax_free_month(today.year, today.month)) == 3


def test_the_list_links_are_owner_only_and_boosted(owner_client, staff_client):
    html = owner_client.get(LIST + "?ch=store").content.decode()
    block = html.split('class="or-tf"')[1].split("</div>")[0]
    assert f'href="{VIEWER}?month=' in block and "hx-boost" not in block
    assert 'class="or-tf"' not in staff_client.get(LIST + "?ch=store").content.decode()
    assert 'class="or-tf"' not in owner_client.get(LIST).content.decode()


# --- the Payments settings page ----------------------------------------------------------------
PAYMENTS = "/portal/settings-payments/"


def _payments_post(owner_client, **over):
    from .test_settings_pages import loaded_at, payments_data

    reauth(owner_client)
    return owner_client.post(PAYMENTS, payments_data(loaded_at(owner_client, PAYMENTS), **over))


def test_settings_save_the_minimum_and_the_operators(owner_client):
    r = _payments_post(
        owner_client, tax_free_min="90.00", tax_free_operators="Global Blue\n  Tax  Co \n\nPlanet"
    )
    assert r.status_code == 302
    row = ShopSettings.objects.get(pk=1)
    assert row.tax_free_min == D("90.00")
    assert row.tax_free_operators == ["Global Blue", "Tax Co", "Planet"]
    page = owner_client.get(PAYMENTS).content.decode()
    assert "Tax Free minimum" in page and "Tax Co" in page
    history = owner_client.get("/portal/settings-payments/history/").content.decode()
    assert "Tax Free operators" in history and "Tax Free minimum sale" in history


@pytest.mark.parametrize(
    "operators",
    [
        "Planet\nplanet",
        "Other",
        "x" * 41,
        "\n".join(f"Op{i}" for i in range(11)),
    ],
)
def test_settings_refuse_a_bad_operator_list(owner_client, operators):
    r = _payments_post(owner_client, tax_free_operators=operators)
    assert r.status_code == 422
    assert ShopSettings.objects.get(pk=1).tax_free_operators == ["Global Blue", "Planet"]


@pytest.mark.parametrize("name", ["Plan\u200bet", "Ac\u202eme"])
def test_settings_refuse_a_control_character_in_a_name(owner_client, name):
    r = _payments_post(owner_client, tax_free_operators=name)
    assert r.status_code == 422
    assert "Use plain text of up to 40 characters." in r.content.decode()
    assert ShopSettings.objects.get(pk=1).tax_free_operators == ["Global Blue", "Planet"]


def test_settings_refuse_a_negative_minimum(owner_client):
    assert _payments_post(owner_client, tax_free_min="-5").status_code in (200, 422)
    assert ShopSettings.objects.get(pk=1).tax_free_min == D("70.01")
