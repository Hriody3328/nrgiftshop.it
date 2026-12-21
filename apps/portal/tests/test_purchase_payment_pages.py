"""Purchase payment screens (plan-018): the payment choice on the new-purchase form, the list's
number, colour and Due card, the detail's payment card, the pay page and the void-payment page.
Amounts follow D3 (owner, or the author for 24 h); other staff see only the Due / Paid mark."""

import re
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.stock.models import PayState, Purchase, PurchasePayment
from apps.stock.services.pay_state import PaymentInput

from .stock_fixtures import *  # noqa: F403
from .stock_fixtures import COST, COST_B, age
from .test_purchase_pages import LIST, NEW, detail, new_post, void

pytestmark = pytest.mark.django_db

REF = "TRX-Q7Z3"  # a unique reference string: staff outside D3 must never see it


def pay_url(p) -> str:
    return f"/portal/purchases/{p.pk}/pay/"


def void_pay_url(p, payment) -> str:
    return f"/portal/purchases/{p.pk}/payments/{payment.pk}/void/"


def pay_post(**over) -> dict:
    data = {
        "entry_key": str(uuid.uuid4()),
        "amount": "10.00",
        "pay_method": "cash",
        "paid_on": timezone.localdate().isoformat(),
        "reference": "",
    }
    data.update(over)
    return data


def row_of(html: str, p) -> str:
    """The list row (li) of one purchase."""
    start = html.index(f'href="{detail(p)}"')
    li = html.rindex("<li", 0, start)
    return html[li : html.index("</li>", start)]


def cell(row: str, name: str) -> str:
    """The shown value of one payment cell of a list row (ptype, ptotal, ppaid, pdue), as text."""
    start = row.index('class="s-pf-v">', row.index(f'class="s-pf s-{name}"')) + len(
        'class="s-pf-v">'
    )
    following = re.compile(r'<span class="s-pf[s ]').search(row, start)
    end = following.start() if following else row.index("</a>", start)
    return " ".join(re.sub(r"<[^>]+>", " ", row[start:end]).split())


def stamp(client, url: str) -> str:
    html = client.get(url).content.decode()
    match = re.search(r'name="loaded_at"[^>]*value="([^"]+)"', html) or re.search(
        r'value="([^"]+)"[^>]*name="loaded_at"', html
    )
    assert match
    return match.group(1)


# ---- the new-purchase form ----------------------------------------------------------------------


def test_new_form_has_a_payment_choice_with_nothing_preselected(owner_client):
    html = owner_client.get(NEW).content.decode()
    for value in ("full", "part", "later"):
        assert f'value="{value}"' in html
    assert not re.search(r'name="pay_mode"[^>]*checked', html)
    assert 'name="pay_method"' in html and 'name="pay_amount"' in html
    assert 'name="bill_total"' in html and 'name="pay_ref"' in html


def test_a_post_without_a_payment_choice_is_422(owner_client, variant):
    data = new_post([(variant, 1, COST)])
    del data["pay_mode"]
    response = owner_client.post(NEW, data)
    assert response.status_code == 422
    assert "Choose how much was paid." in response.content.decode()
    assert not Purchase.objects.exists()


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_paid_in_full_records_one_payment_of_the_total(request, who, variant):
    client = request.getfixturevalue(who)
    response = client.post(
        NEW, new_post([(variant, 2, COST)], pay_mode="full", pay_method="bank_transfer")
    )
    assert response.status_code == 302
    purchase = Purchase.objects.get()
    assert purchase.pay_state == PayState.PAID
    (payment,) = PurchasePayment.objects.filter(purchase=purchase)
    assert payment.amount == Decimal("34.62") and payment.method == "bank_transfer"
    assert payment.paid_on == purchase.date
    assert re.match(r"^ACQ-\d{4}-\d{6,}$", purchase.number)


def test_part_payment_leaves_a_due(owner_client, variant):
    data = new_post([(variant, 2, COST)], pay_mode="part", pay_method="cash", pay_amount="10,00")
    assert owner_client.post(NEW, data).status_code == 302
    purchase = Purchase.objects.get()
    assert purchase.pay_state == PayState.PARTIAL
    assert PurchasePayment.objects.get().amount == Decimal("10.00")


@pytest.mark.parametrize(
    ("over", "field_error"),
    [
        ({"pay_mode": "part", "pay_method": "cash"}, "Enter the amount paid."),
        ({"pay_mode": "full", "pay_method": ""}, "Choose a payment type."),
        ({"pay_mode": "part", "pay_method": "cash", "pay_amount": "999.00"}, "more than"),
        ({"pay_mode": "part", "pay_method": "cash", "pay_amount": "0"}, "above zero"),
    ],
)
def test_payment_errors_are_422_and_save_nothing(owner_client, variant, over, field_error):
    response = owner_client.post(NEW, new_post([(variant, 2, COST)], **over))
    assert response.status_code == 422
    assert field_error in response.content.decode()
    assert not Purchase.objects.exists() and not PurchasePayment.objects.exists()


def test_rates_without_iva_need_the_bill_total(owner_client, variant, shop_settings):
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()
    html = owner_client.get(NEW).content.decode()
    assert "type the bill total with IVA" in html
    data = new_post([(variant, 2, COST)], rates_include_vat="0", pay_mode="full", pay_method="card")
    response = owner_client.post(NEW, data)
    assert response.status_code == 422
    assert "Type the bill total" in response.content.decode()
    data["bill_total"] = "42.24"
    assert owner_client.post(NEW, data).status_code == 302
    assert PurchasePayment.objects.get().amount == Decimal("42.24")


def test_edit_form_keeps_the_bill_total_and_no_payment_choice(
    owner, owner_client, variant, receive
):
    p = receive(owner, (variant, 2, COST), bill_total=Decimal("40.00"))
    html = owner_client.get(f"/portal/purchases/{p.pk}/edit/").content.decode()
    assert 'name="bill_total"' in html and 'value="40.00"' in html
    assert 'name="pay_mode"' not in html
    assert "Later payments are recorded on the purchase page." in html


# ---- the list -----------------------------------------------------------------------------------


def test_list_shows_the_number_colour_and_amounts_to_the_owner(
    owner, owner_client, variant, receive
):
    due = receive(owner, (variant, 2, COST), payment=PaymentInput("cash", Decimal("10.00")))
    paid = receive(owner, (variant, 1, COST_B), payment=PaymentInput("card"))
    html = owner_client.get(LIST).content.decode()
    assert "Transaction no" in html and "Payment type" in html  # the header names the columns
    row = row_of(html, due)
    assert f'<strong class="s-pno">{due.number}</strong>' in row and "is-due" in row
    assert cell(row, "ptype") == "Cash" and cell(row, "ptotal") == "€34.62"
    assert cell(row, "ppaid") == "€10.00" and cell(row, "pdue") == "€24.62"
    assert 'p-pill bad s-due">€24.62<' in row  # the due is red
    row = row_of(html, paid)
    assert "is-due" not in row and cell(row, "ptype") == "Card" and cell(row, "ptotal") == "€23.47"
    assert cell(row, "ppaid") == "€23.47" and cell(row, "pdue") == "Paid" and "s-paid" in row


def test_list_on_phones_labels_each_payment_cell(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST), payment=PaymentInput("cash", Decimal("10.00")))
    row = row_of(owner_client.get(LIST).content.decode(), p)
    for label in ("Total", "Payment type", "Paid", "Due"):
        assert f'<small class="s-pf-l">{label}</small>' in row


def test_list_shows_an_overpaid_purchase_in_amber(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, "5.00"), payment=PaymentInput("cash"))
    PurchasePayment.objects.create(
        purchase=p,
        paid_on=timezone.localdate(),
        method="cash",
        amount=Decimal("2.00"),
        entry_key=uuid.uuid4(),
        created_by=owner,
    )
    row = row_of(owner_client.get(LIST).content.decode(), p)
    assert (
        "is-over" in row and cell(row, "ppaid") == "€7.00" and cell(row, "pdue") == "Overpaid €2.00"
    )


def test_staff_outside_the_window_see_the_mark_but_no_amount(
    owner, staff, staff_client, variant, receive
):
    theirs = receive(owner, (variant, 2, COST), payment=PaymentInput("cash", Decimal("1.00"), REF))
    html = staff_client.get(LIST).content.decode()
    row = row_of(html, theirs)
    assert "is-due" in row and 's-due">Due<' in row
    assert cell(row, "ptype") == cell(row, "ptotal") == cell(row, "ppaid") == "—"
    assert "Cash" not in row
    assert "€" not in row and COST not in html and "34.62" not in html and REF not in html
    html = staff_client.get(detail(theirs)).content.decode()
    assert ">Due<" in html and "€" not in html and REF not in html and "s-paymethod" not in html
    assert pay_url(theirs) not in html


def test_old_untracked_purchase_shows_no_mark(owner, owner_client, staff_client, variant, receive):
    p = receive(owner, (variant, 1, COST))
    Purchase.objects.filter(pk=p.pk).update(pay_state=PayState.UNTRACKED)
    for client in (owner_client, staff_client):
        row = row_of(client.get(LIST).content.decode(), p)
        assert "is-due" not in row and "s-due" not in row and "s-paid" not in row
        assert cell(row, "pdue") == "Not tracked" and cell(row, "ppaid") == "—"
    html = owner_client.get(detail(p)).content.decode()
    assert "Saved before payments were tracked." in html


def test_due_card_counts_and_filters_and_shows_the_owner_the_sum(
    owner, owner_client, staff_client, variant, receive
):
    receive(owner, (variant, 2, COST))  # 34.62 due
    receive(owner, (variant, 1, COST_B), payment=PaymentInput("cash", Decimal("3.47")))  # 20.00
    receive(owner, (variant, 1, "5.00"), payment=PaymentInput("cash"))  # paid
    html = owner_client.get(LIST).content.decode()
    card = re.search(r'<a class="s-stat is-due[^"]*"[^>]*>.*?</a>', html, re.S).group(0)
    assert ">2</strong>" in card and "€54.62" in card
    html = owner_client.get(f"{LIST}?show=due").content.decode()
    assert html.count('class="s-row s-prow') == 2
    card = re.search(r'<a class="s-stat is-due[^"]*"[^>]*>.*?</a>', html, re.S).group(0)
    assert 'aria-current="true"' in card
    staff_card = re.search(
        r'<a class="s-stat is-due[^"]*"[^>]*>.*?</a>', staff_client.get(LIST).content.decode(), re.S
    ).group(0)
    assert ">2</strong>" in staff_card and "€" not in staff_card


def test_search_finds_the_purchase_number(owner, owner_client, variant, receive):
    a = receive(owner, (variant, 1, COST))
    b = receive(owner, (variant, 1, COST))
    html = owner_client.get(LIST, {"q": b.number}).content.decode()
    assert detail(b) in html and detail(a) not in html


# ---- the detail page ----------------------------------------------------------------------------


def test_detail_payment_card_for_the_owner(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST), payment=PaymentInput("cash", Decimal("10.00"), REF))
    html = owner_client.get(detail(p)).content.decode()
    assert p.number in html and REF in html and "Cash" in html
    assert "€10.00" in html and "€24.62" in html and "is-due" in html
    assert pay_url(p) in html
    payment = PurchasePayment.objects.get()
    assert void_pay_url(p, payment) in html


def test_detail_shows_lines_and_bill_totals_when_they_differ(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST), bill_total=Decimal("42.24"))
    html = owner_client.get(detail(p)).content.decode()
    assert "Lines total" in html and "€34.62" in html and "€42.24" in html


# ---- the pay page -------------------------------------------------------------------------------


def test_pay_page_starts_at_the_due_and_saves_a_payment(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST), payment=PaymentInput("card", Decimal("10.00")))
    html = owner_client.get(pay_url(p)).content.decode()
    assert 'value="24.62"' in html and "€24.62" in html
    assert re.search(r'<option value="card" selected>', html)  # the last type used
    response = owner_client.post(pay_url(p), pay_post(amount="24.62", pay_method="bank_transfer"))
    assert response.status_code == 302 and response["Location"] == detail(p)
    p.refresh_from_db()
    assert p.pay_state == PayState.PAID
    html = owner_client.get(detail(p)).content.decode()
    assert "Payment saved." in html and pay_url(p) not in html


def test_pay_page_double_tap_records_one_payment(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST))
    data = pay_post(amount="5.00")
    assert owner_client.post(pay_url(p), data).status_code == 302
    assert owner_client.post(pay_url(p), data).status_code == 302
    assert PurchasePayment.objects.filter(purchase=p).count() == 1
    assert "Already saved." in owner_client.get(detail(p)).content.decode()


def test_pay_page_refuses_more_than_the_due(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST))
    response = owner_client.post(pay_url(p), pay_post(amount="34.63"))
    assert response.status_code == 422
    assert "This is more than what is due." in response.content.decode()
    assert not PurchasePayment.objects.exists()


def test_pay_page_with_nothing_due_goes_back(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, COST), payment=PaymentInput("cash"))
    response = owner_client.get(pay_url(p))
    assert response.status_code == 302 and response["Location"] == detail(p)


def test_pay_page_window_rules(owner, staff, staff_client, staff2_client, variant, receive):
    mine = receive(staff, (variant, 2, COST))
    assert staff_client.get(pay_url(mine)).status_code == 200
    response = staff2_client.get(pay_url(mine))
    assert response.status_code == 403 and COST not in response.content.decode()
    form = pay_post(amount="5.00")
    age(mine, 25)  # the window closes while the form is open
    response = staff_client.post(pay_url(mine), form)
    assert response.status_code == 403
    body = response.content.decode()
    assert "€" not in body and "34.62" not in body
    assert not PurchasePayment.objects.exists()


def test_pay_page_on_a_voided_purchase_goes_back(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, COST))
    owner_client.post(void(p), {"loaded_at": stamp(owner_client, void(p)), "reason": "Wrong one"})
    response = owner_client.get(pay_url(p))
    assert response.status_code == 302 and response["Location"] == detail(p)


def test_pay_page_excl_iva_without_bill_total_sends_to_edit(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, COST))
    Purchase.objects.filter(pk=p.pk).update(rates_include_vat=False, bill_total=None)
    response = owner_client.get(pay_url(p))
    assert response.status_code == 302 and response["Location"].endswith("/edit/")


# ---- voiding -------------------------------------------------------------------------------------


def test_void_payment_page_and_post(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST), payment=PaymentInput("cash", Decimal("10.00")))
    payment = PurchasePayment.objects.get()
    html = owner_client.get(void_pay_url(p, payment)).content.decode()
    assert "€10.00" in html
    assert owner_client.post(void_pay_url(p, payment), {"reason": "x"}).status_code == 422
    response = owner_client.post(void_pay_url(p, payment), {"reason": "Typed twice"})
    assert response.status_code == 302
    p.refresh_from_db()
    payment.refresh_from_db()
    assert payment.voided_at is not None and p.pay_state == PayState.UNPAID
    response = owner_client.get(void_pay_url(p, payment))
    assert response.status_code == 302
    assert "Already voided." in owner_client.get(detail(p)).content.decode()


def test_void_payment_of_another_purchase_is_404(owner, owner_client, variant, receive):
    a = receive(owner, (variant, 1, COST))
    b = receive(owner, (variant, 1, COST_B), payment=PaymentInput("cash", Decimal("1.11")))
    payment = PurchasePayment.objects.get(purchase=b)
    response = owner_client.get(void_pay_url(a, payment))
    assert response.status_code == 404 and "1.11" not in response.content.decode()
    assert owner_client.post(void_pay_url(a, payment), {"reason": "Not this"}).status_code == 404
    payment.refresh_from_db()
    assert payment.voided_at is None


def test_money_pages_are_never_cached(owner, owner_client, variant, receive):
    """Payments, references and the due: no browser cache (a shared shop PC, Back after logout)."""
    p = receive(owner, (variant, 2, COST), payment=PaymentInput("cash", Decimal("1.00")))
    payment = PurchasePayment.objects.get()
    for url in (detail(p), pay_url(p), void_pay_url(p, payment), void(p)):
        response = owner_client.get(url)
        assert response.status_code == 200, url
        assert "no-store" in response["Cache-Control"], url
        assert "private" in response["Cache-Control"], url


def test_money_is_checked_again_when_the_page_is_drawn(
    owner, owner_client, variant, receive, monkeypatch
):
    """R8: the gate let the request in, but the viewer may no longer see money when the page is
    drawn (the window closed in between): a 403 page without any amount."""
    p = receive(owner, (variant, 2, COST), payment=PaymentInput("cash", Decimal("1.23")))
    payment = PurchasePayment.objects.get()
    monkeypatch.setattr("apps.portal.stock.views_payments._may_see_costs", lambda *a: False)
    for url in (pay_url(p), void_pay_url(p, payment)):
        response = owner_client.get(url)
        html = response.content.decode()
        assert response.status_code == 403, url
        assert "€" not in html and "1.23" not in html and COST not in html, url


def test_void_purchase_page_lists_its_payments_and_voids_them(
    owner, owner_client, variant, receive
):
    p = receive(owner, (variant, 2, COST), payment=PaymentInput("cash", Decimal("12.34")))
    html = owner_client.get(void(p)).content.decode()
    assert "Its payments are voided too:" in html and "€12.34" in html
    owner_client.post(void(p), {"loaded_at": stamp(owner_client, void(p)), "reason": "Wrong one"})
    assert PurchasePayment.objects.get().voided_at is not None
    row = row_of(owner_client.get(LIST).content.decode(), p)
    assert "is-due" not in row and "Voided" in row


def test_a_payment_makes_an_open_void_form_stale(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST))
    old = stamp(owner_client, void(p))
    owner_client.post(pay_url(p), pay_post(amount="5.00"))
    response = owner_client.post(void(p), {"loaded_at": old, "reason": "Wrong one"})
    assert response.status_code == 409
    assert PurchasePayment.objects.get().voided_at is None


# ---- strict templates (T10) ---------------------------------------------------------------------


@pytest.mark.usefixtures("strict_templates")
def test_payment_pages_have_no_invalid(owner, staff, owner_client, staff_client, variant, receive):
    p = receive(owner, (variant, 2, COST), payment=PaymentInput("cash", Decimal("1.00"), REF))
    payment = PurchasePayment.objects.get()
    mine = receive(staff, (variant, 1, COST_B))
    for client, path in (
        (owner_client, LIST),
        (owner_client, f"{LIST}?show=due"),
        (owner_client, NEW),
        (owner_client, detail(p)),
        (owner_client, pay_url(p)),
        (owner_client, void_pay_url(p, payment)),
        (owner_client, void(p)),
        (staff_client, LIST),
        (staff_client, detail(p)),
        (staff_client, detail(mine)),
        (staff_client, pay_url(mine)),
    ):
        html = client.get(path).content.decode()
        assert "INVALID" not in html, path
    for data in (pay_post(amount="999.00"), pay_post(amount="x"), pay_post(pay_method="")):
        response = owner_client.post(pay_url(p), data)
        assert response.status_code == 422
        assert "INVALID" not in response.content.decode()
