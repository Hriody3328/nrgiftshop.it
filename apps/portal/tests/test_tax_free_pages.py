"""plan-023 WP3: the Tax Free card on a counter sale, the list filter and badge, the owner's
monthly CSV and the two Payments settings fields."""

# ruff: noqa: F403, F405

import csv
import io
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.orders import portal_selectors as ps
from apps.orders.models import Order, OrderCredit, TaxFreeRecord
from apps.orders.services import tax_free
from apps.orders.tests.factories import make_order, make_payment
from apps.shop.models import ShopSettings

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
D = Decimal
LIST = "/portal/orders/"
CSV = "/portal/orders/tax-free.csv"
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
    assert client.get(CSV).status_code == 302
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


# --- the owner's CSV ---------------------------------------------------------------------------
def rows_of(response) -> list[list[str]]:
    text = response.content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text), delimiter=";"))


def test_csv_is_owner_only_and_never_cached(owner_client, staff_client):
    assert staff_client.get(CSV).status_code == 403
    r = owner_client.get(CSV)
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv")
    assert "no-store" in r["Cache-Control"] and r["Content-Disposition"].startswith("attachment;")
    assert owner_client.post(CSV).status_code == 405


def test_csv_rows_amount_after_credits_and_formula_guard(owner_client, owner, staff):
    order = sale("100.00")
    tax_free.add_tax_free(
        order, actor=staff, operator="Other", operator_other="=cmd|x", form_number="TF-8001"
    )
    tax_free.set_tax_free_state(order, actor=staff, to_state="validated", expected_state="issued")
    OrderCredit.objects.create(order=order, amount=D("25.50"), reason="x", created_by=owner)
    month = timezone.localdate().strftime("%Y-%m")
    rows = rows_of(owner_client.get(CSV, {"month": month}))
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
    assert rows[1][1:7] == [order.number, "100,00", "74,50", "'=cmd|x", "TF-8001", "Validated"]
    today = timezone.localdate().strftime("%d/%m/%Y")
    assert rows[1][7:] == [today, today]


def test_csv_month_filter_and_a_bad_month_falls_back(owner_client, staff):
    order = sale()
    tax_free.add_tax_free(order, actor=staff, operator="Planet", form_number="TF-8002")
    assert len(rows_of(owner_client.get(CSV, {"month": "2001-01"}))) == 1  # header only
    assert len(rows_of(owner_client.get(CSV, {"month": "junk"}))) == 2  # this month


@pytest.mark.parametrize("month", ["0000-01", "9999-12", "\u0662\u0660\u0662\u0666-\u0660\u0661"])
def test_csv_an_impossible_month_is_this_month(owner_client, month):
    r = owner_client.get(CSV, {"month": month})
    name = f"tax-free-{timezone.localdate():%Y-%m}.csv"
    assert r.status_code == 200 and name in r["Content-Disposition"]


def test_csv_is_one_query(staff, django_assert_num_queries):
    for i in range(3):
        tax_free.add_tax_free(sale(), actor=staff, operator="Planet", form_number=f"TF-850{i}")
    today = timezone.localdate()
    with django_assert_num_queries(1):
        assert len(ps.tax_free_month(today.year, today.month)) == 3


def test_the_csv_links_are_owner_only_and_not_boosted(owner_client, staff_client):
    html = owner_client.get(LIST + "?ch=store").content.decode()
    link = next(p for p in html.split("<a ") if "tax-free.csv" in p)
    assert 'hx-boost="false"' in link.split(">")[0]
    assert "tax-free.csv" not in staff_client.get(LIST + "?ch=store").content.decode()
    assert "tax-free.csv" not in owner_client.get(LIST).content.decode()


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
