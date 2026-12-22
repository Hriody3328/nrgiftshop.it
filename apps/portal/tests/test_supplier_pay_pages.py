"""plan-020 C on the portal: Pay supplier, the supplier payment void page, the supplier page (Due,
Credit, payments), the purchase page (Add payment target, parts of supplier payments) and the
purchase void wording. The owner sees all of it; staff see no supplier money (D3)."""

import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.stock.models import Purchase, PurchasePayment, SupplierPayment
from apps.stock.selectors.supplier_payments import supplier_credit_with_cost
from apps.stock.services.purchase_payments import add_payment
from apps.stock.services.supplier_payments import Allocation, pay_supplier
from apps.stock.tests.purchase_helpers import receive as make_purchase

from .stock_fixtures import *  # noqa: F403
from .test_purchase_pages import detail, void

pytestmark = pytest.mark.django_db

D = Decimal


def pay_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/pay/"


def supplier_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/"


def void_url(supplier, payment) -> str:
    return f"/portal/suppliers/{supplier.pk}/payments/{payment.pk}/void/"


def buy(actor, variant, supplier, cost: str, days_ago: int = 0, qty: int = 1) -> Purchase:
    """A purchase of `qty` x `cost`, dated `days_ago` days back (older ones are paid first)."""
    return make_purchase(
        actor,
        (variant, qty, cost),
        supplier_id=supplier.pk if supplier else None,
        date=timezone.localdate() - timedelta(days=days_ago),
    )


def post_data(rows, amount: str, **over) -> dict:
    """What the form posts: `rows` are (purchase, typed amount, ticked, due_seen) tuples."""
    data = {
        "entry_key": str(uuid.uuid4()),
        "amount": amount,
        "pay_method": "cash",
        "paid_on": timezone.localdate().isoformat(),
        "reference": "",
        "purchase[]": [str(p.pk) for p, _a, _t, _d in rows],
        "amount[]": [a for _p, a, _t, _d in rows],
        "due_seen[]": [d for _p, _a, _t, d in rows],
        "tick[]": [str(p.pk) for p, _a, t, _d in rows if t],
    }
    data.update(over)
    return data


def toasts(response) -> list[str]:
    html = response.content.decode()
    return re.findall(r'<span class="p-toast-text">(.*?)</span>', html, re.S)


def follow_toasts(client, response) -> list[str]:
    assert response.status_code == 302
    return toasts(client.get(response["Location"]))


def row_html(html: str, purchase) -> str:
    start = html.index(f'value="{purchase.pk}" data-spay-tick')
    li = html.rindex("<li", 0, start)
    return html[li : html.index("</li>", start)]


@pytest.fixture
def two(owner, supplier, variant):
    """An older purchase of 20.00 and a newer one of 30.00 of one supplier."""
    return buy(owner, variant, supplier, "20.00", days_ago=5), buy(
        owner, variant, supplier, "30.00", days_ago=1
    )


# ---- who may ------------------------------------------------------------------------------------


def test_staff_are_refused_on_pay_and_void(owner, staff_client, supplier, two):
    older, _newer = two
    header, _ = pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("20.00"),
        allocations=[Allocation(older.pk, D("20.00"), D("20.00"))],
    )
    assert staff_client.get(pay_url(supplier)).status_code == 403
    assert staff_client.post(pay_url(supplier), post_data([], "1.00")).status_code == 403
    assert staff_client.get(void_url(supplier, header)).status_code == 403
    assert staff_client.post(void_url(supplier, header), {"reason": "mistake"}).status_code == 403
    assert not SupplierPayment.objects.filter(voided_at__isnull=False).exists()


def test_the_pages_are_never_cached(owner_client, owner, supplier, two):
    _older, _ = two
    header, _ = pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("5.00"),
    )
    new_url, edit_url = "/portal/purchases/new/", f"/portal/purchases/{_older.pk}/edit/"
    for url in (
        pay_url(supplier),
        void_url(supplier, header),
        supplier_url(supplier),
        new_url,
        edit_url,
    ):
        cache = owner_client.get(url)["Cache-Control"]
        assert "no-store" in cache and "private" in cache, url
    # a re-drawn form (a POST error) carries the owner's credit too
    bad = owner_client.post(new_url, {"entry_key": str(uuid.uuid4())})
    assert bad.status_code == 422 and "no-store" in bad["Cache-Control"]


def test_a_boosted_request_gets_the_whole_page(owner_client, supplier, two):
    response = owner_client.get(pay_url(supplier), HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true")
    html = response.content.decode()
    assert response.status_code == 200
    assert "<html" in html and "data-spay" in html and "supplier-pay.js" in html


def test_unknown_supplier_is_404(owner_client):
    assert owner_client.get("/portal/suppliers/99999/pay/").status_code == 404


# ---- the page ---------------------------------------------------------------------------------


def test_rows_are_oldest_first_and_the_default_draw_is_empty(owner_client, supplier, two):
    older, newer = two
    html = owner_client.get(pay_url(supplier)).content.decode()
    assert html.index(older.number) < html.index(newer.number)
    amount = re.search(r'<input[^>]*name="amount"[^>]*>', html).group(0)
    assert 'value="' not in amount  # no amount typed yet
    for purchase, due in ((older, "20.00"), (newer, "30.00")):
        row = row_html(html, purchase)
        assert " checked" not in row and 'name="amount[]" value=""' in row
        assert f'name="due_seen[]" value="{due}"' in row
    assert "Due €50.00" in html


def test_saving_with_no_amount_is_refused_on_the_amount_field(owner_client, supplier, two):
    older, _ = two
    response = owner_client.post(
        pay_url(supplier), post_data([(older, "20.00", True, "20.00")], "")
    )
    assert response.status_code == 422
    assert "This field is required." in response.content.decode()
    assert not SupplierPayment.objects.exists()


def test_purchase_query_pre_ticks_only_that_purchase(owner_client, supplier, two):
    older, newer = two
    html = owner_client.get(f"{pay_url(supplier)}?purchase={newer.pk}").content.decode()
    assert " checked" in row_html(html, newer) and 'value="30.00"' in row_html(html, newer)
    assert " checked" not in row_html(html, older)
    assert 'name="from_purchase"' in html and f'value="{newer.pk}"' in html
    assert re.search(r'value="30.00"[^>]*data-spay-amount|data-spay-amount[^>]*value="30.00"', html)


def test_a_purchase_of_another_supplier_is_ignored_in_the_query(
    owner, owner_client, supplier, two, variant
):
    from apps.stock.models import Supplier

    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    stranger = buy(owner, variant, other, "7.00")
    html = owner_client.get(f"{pay_url(supplier)}?purchase={stranger.pk}").content.decode()
    assert stranger.number not in html
    assert 'name="from_purchase"' in html and f'value="{stranger.pk}"' not in html


def test_the_form_has_no_inline_script_and_the_row_markup(owner_client, supplier, two):
    html = owner_client.get(pay_url(supplier)).content.decode()
    assert "<script" not in html.split('id="spay-form"', 1)[1].split("</form>")[0]
    assert 'name="purchase[]"' in html and 'name="tick[]"' in html and 'name="pay_method"' in html
    assert 'inputmode="decimal"' in html and "data-spay-line" in html


def test_excl_iva_without_a_bill_total_cannot_be_ticked(owner_client, supplier, two):
    older, newer = two
    Purchase.objects.filter(pk=older.pk).update(rates_include_vat=False, bill_total=None)
    html = owner_client.get(pay_url(supplier)).content.decode()
    row = row_html(html, older)
    assert "is-off" in row and "disabled" in row and "Set the bill total first" in row
    assert 'name="purchase[]"' not in row and 'name="amount[]"' not in row
    assert " checked" not in row_html(html, newer)


def test_a_long_list_says_newer_ones_are_hidden(monkeypatch, owner_client, supplier, two):
    from apps.portal.stock import views_supplier_pay as views

    real = views.selectors.due_purchases_with_cost
    monkeypatch.setattr(views.selectors, "due_purchases_with_cost", lambda sid: real(sid, limit=1))
    html = owner_client.get(pay_url(supplier)).content.decode()
    assert "Newer ones are hidden" in html
    assert two[0].number in html and two[1].number not in html


def test_nothing_due_still_opens_for_credit(owner_client, supplier):
    html = owner_client.get(pay_url(supplier)).content.decode()
    assert "Nothing is due" in html and "data-spay-save" in html


def test_an_inactive_supplier_can_be_paid(owner_client, supplier, two):
    older, _newer = two
    supplier.active = False
    supplier.save(update_fields=["active"])
    assert owner_client.get(pay_url(supplier)).status_code == 200
    data = post_data([(older, "20.00", True, "20.00")], "20.00")
    response = owner_client.post(pay_url(supplier), data)
    assert response.status_code == 302
    assert PurchasePayment.objects.filter(supplier_payment__isnull=False).count() == 1


# ---- saving -----------------------------------------------------------------------------------


def test_save_writes_one_header_and_the_parts_then_goes_to_the_supplier(
    owner_client, supplier, two
):
    older, newer = two
    data = post_data([(older, "20.00", True, "20.00"), (newer, "30.00", True, "30.00")], "50.00")
    response = owner_client.post(pay_url(supplier), data)
    assert response["Location"] == supplier_url(supplier)
    assert "Payment saved." in follow_toasts(owner_client, response)
    (header,) = SupplierPayment.objects.all()
    assert header.amount == D("50.00") and header.supplier_id == supplier.pk
    parts = PurchasePayment.objects.filter(supplier_payment=header)
    assert sorted(p.amount for p in parts) == [D("20.00"), D("30.00")]
    older.refresh_from_db()
    assert older.pay_state == "paid"


def test_an_unticked_row_with_an_amount_is_422_on_that_row(owner_client, supplier, two):
    older, newer = two
    data = post_data([(older, "20.00", True, "20.00"), (newer, "99.00", False, "30.00")], "20.00")
    response = owner_client.post(pay_url(supplier), data)
    html = response.content.decode()
    assert response.status_code == 422
    assert "Tick the purchase or clear its amount." in row_html(html, newer)
    assert 'value="99.00"' in row_html(html, newer) and " checked" in row_html(html, older)
    assert not SupplierPayment.objects.exists() and not PurchasePayment.objects.exists()


def test_save_from_a_purchase_goes_back_to_that_purchase(owner_client, supplier, two):
    older, _ = two
    data = post_data([(older, "20.00", True, "20.00")], "20.00", from_purchase=str(older.pk))
    assert owner_client.post(pay_url(supplier), data)["Location"] == detail(older)


def test_a_bad_back_link_goes_to_the_supplier_page(owner_client, supplier, two):
    older, _ = two
    data = post_data([(older, "20.00", True, "20.00")], "20.00", from_purchase="987654")
    assert owner_client.post(pay_url(supplier), data)["Location"] == supplier_url(supplier)


def test_an_amount_above_the_placed_sum_becomes_credit(owner_client, supplier, two):
    older, _ = two
    data = post_data([(older, "20.00", True, "20.00")], "50.00")
    response = owner_client.post(pay_url(supplier), data)
    assert any("€30.00 is kept as credit" in t for t in follow_toasts(owner_client, response))
    assert supplier_credit_with_cost(supplier.pk) == D("30.00")


def test_a_payment_with_no_purchase_is_all_credit(owner_client, supplier):
    response = owner_client.post(pay_url(supplier), post_data([], "12.50"))
    assert response.status_code == 302
    assert supplier_credit_with_cost(supplier.pk) == D("12.50")


def test_a_replay_adds_nothing(owner_client, supplier, two):
    older, _ = two
    data = post_data([(older, "20.00", True, "20.00")], "20.00")
    first = owner_client.post(pay_url(supplier), data)
    second = owner_client.post(pay_url(supplier), data)
    assert first.status_code == second.status_code == 302
    assert "Already saved." in follow_toasts(owner_client, second)
    assert SupplierPayment.objects.count() == 1 and PurchasePayment.objects.count() == 1


def test_another_users_key_is_a_409_with_a_fresh_key(owner, owner_client, supplier, two):
    older, _ = two
    key = uuid.uuid4()
    pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=key,
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("1.00"),
    )
    from apps.accounts.models import User

    owner2 = User.objects.create_user(
        email="owner2@example.test", password="x-Pa55word!", role="owner"
    )
    from django.test import Client

    other = Client()
    other.force_login(owner2)
    data = post_data([(older, "20.00", True, "20.00")], "20.00", entry_key=str(key))
    response = other.post(pay_url(supplier), data)
    assert response.status_code == 409
    assert str(key) not in response.content.decode()


def test_a_stale_due_is_a_409_with_fresh_dues_and_the_ticks_kept(
    owner, owner_client, supplier, two
):
    older, newer = two
    stale = post_data([(older, "20.00", True, "20.00"), (newer, "30.00", True, "30.00")], "50.00")
    add_payment(
        newer.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("10.00"),
    )
    response = owner_client.post(pay_url(supplier), stale)
    html = response.content.decode()
    assert response.status_code == 409
    assert "The amounts changed since you opened this." in html
    older_row, newer_row = row_html(html, older), row_html(html, newer)
    assert " checked" in older_row and 'value="20.00"' in older_row
    # the newer one is ticked, its typed 30.00 is cut to the fresh due, nothing is re-spread
    assert " checked" in newer_row and 'name="due_seen[]" value="20.00"' in newer_row
    assert 'value="20.00"' in newer_row
    assert re.search(r'name="amount"[^>]*value="50.00"|value="50.00"[^>]*name="amount"', html)
    assert not SupplierPayment.objects.exists()
    # saving that page works
    fresh = post_data(
        [(older, "20.00", True, "20.00"), (newer, "20.00", True, "20.00")],
        "50.00",
        entry_key=re.search(r'name="entry_key" value="([^"]+)"', html).group(1),
    )
    assert owner_client.post(pay_url(supplier), fresh).status_code == 302


def test_a_purchase_paid_meanwhile_leaves_the_page(owner, owner_client, supplier, two):
    older, _newer = two
    stale = post_data([(older, "20.00", True, "20.00")], "20.00")
    add_payment(
        older.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("20.00"),
    )
    response = owner_client.post(pay_url(supplier), stale)
    assert response.status_code == 409
    assert older.number not in response.content.decode()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update({"amount[]": d["amount[]"][:1]}),
        lambda d: d.update({"due_seen[]": d["due_seen[]"] + ["1.00"]}),
        lambda d: d.update({"purchase[]": ["x", d["purchase[]"][1]]}),
        lambda d: d.update({"due_seen[]": ["20", d["due_seen[]"][1]]}),
        lambda d: d.update({"tick[]": ["424242"]}),
        lambda d: d.update({"purchase[]": [d["purchase[]"][0]] * 2}),
        lambda d: d.update({"tick[]": ["abc"]}),
    ],
)
def test_malformed_rows_are_422_incomplete(owner_client, supplier, two, mutate):
    older, newer = two
    data = post_data([(older, "20.00", True, "20.00"), (newer, "30.00", True, "30.00")], "50.00")
    mutate(data)
    response = owner_client.post(pay_url(supplier), data)
    assert response.status_code == 422
    assert "The form is incomplete" in response.content.decode()
    assert not SupplierPayment.objects.exists()


def test_a_ticked_row_with_no_amount_is_422_on_that_row(owner_client, supplier, two):
    older, newer = two
    data = post_data([(older, "20.00", True, "20.00"), (newer, "", True, "30.00")], "20.00")
    response = owner_client.post(pay_url(supplier), data)
    html = response.content.decode()
    assert response.status_code == 422
    assert "Enter an amount above zero." in row_html(html, newer)
    assert " checked" in row_html(html, older)
    assert not SupplierPayment.objects.exists()


def test_a_part_above_the_due_is_422(owner_client, supplier, two):
    older, _ = two
    data = post_data([(older, "25.00", True, "20.00")], "25.00")
    response = owner_client.post(pay_url(supplier), data)
    assert response.status_code == 422
    assert "This is more than what is due." in response.content.decode()


def test_an_amount_below_the_placed_sum_is_422(owner_client, supplier, two):
    older, newer = two
    data = post_data([(older, "20.00", True, "20.00"), (newer, "30.00", True, "30.00")], "40.00")
    response = owner_client.post(pay_url(supplier), data)
    assert response.status_code == 422
    assert "less than what is placed" in response.content.decode()


def test_a_bad_form_keeps_what_was_typed(owner_client, supplier, two):
    older, _ = two
    data = post_data([(older, "7.00", True, "20.00")], "7.00", paid_on="", reference="TRX-1")
    response = owner_client.post(pay_url(supplier), data)
    html = response.content.decode()
    assert response.status_code == 422
    assert 'value="TRX-1"' in html and 'value="7.00"' in row_html(html, older)
    assert " checked" in row_html(html, older)


# ---- void a supplier payment ---------------------------------------------------------------------


@pytest.fixture
def paid(owner, supplier, two):
    older, newer = two
    header, _ = pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="bank_transfer",
        amount=D("55.00"),
        reference="TRX-77",
        allocations=[
            Allocation(older.pk, D("20.00"), D("20.00")),
            Allocation(newer.pk, D("30.00"), D("30.00")),
        ],
    )
    return header


def test_the_void_page_lists_what_owes_again_and_needs_a_reason(owner_client, supplier, two, paid):
    older, newer = two
    html = owner_client.get(void_url(supplier, paid)).content.decode()
    assert "These purchases owe again" in html
    assert older.number in html and newer.number in html
    assert "€20.00" in html and "€30.00" in html and "TRX-77" in html
    assert "unused credit of €5.00" in html
    response = owner_client.post(void_url(supplier, paid), {"reason": ""})
    assert response.status_code == 422
    paid.refresh_from_db()
    assert paid.voided_at is None


def test_void_voids_every_part_and_reopens_the_purchases(owner_client, supplier, two, paid):
    older, _newer = two
    response = owner_client.post(void_url(supplier, paid), {"reason": "wrong amount"})
    assert response["Location"] == f"{supplier_url(supplier)}#payments"
    assert "Payment voided. 2 purchases are due again." in follow_toasts(owner_client, response)
    paid.refresh_from_db()
    assert paid.voided_at is not None
    assert not PurchasePayment.objects.filter(
        supplier_payment=paid, voided_at__isnull=True
    ).exists()
    older.refresh_from_db()
    assert older.pay_state != "paid"
    assert supplier_credit_with_cost(supplier.pk) == D("0")


def test_a_voided_payment_is_not_voided_twice(owner_client, supplier, paid):
    assert owner_client.post(void_url(supplier, paid), {"reason": "oops"}).status_code == 302
    again = owner_client.get(void_url(supplier, paid))
    assert again.status_code == 302
    assert "Already voided." in follow_toasts(owner_client, again)


def test_another_suppliers_payment_is_404(owner, owner_client, paid):
    from apps.stock.models import Supplier

    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    assert owner_client.get(void_url(other, paid)).status_code == 404


def test_the_void_page_of_a_cut_credit_says_it_was_a_refund_correction(
    owner, owner_client, supplier, variant
):
    purchase = buy(owner, variant, supplier, "40.00")
    add_payment(
        purchase.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("40.00"),
    )
    from apps.stock.services.credit import release_excess  # noqa: F401  (the edit path uses it)

    # an overpaid header as an edit that lowers the total would make it
    header = SupplierPayment.objects.create(
        supplier=supplier,
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("5.00"),
        origin="overpaid",
        source_purchase=purchase,
        entry_key=uuid.uuid4(),
        created_by=owner,
    )
    html = owner_client.get(void_url(supplier, header)).content.decode()
    assert "refund-type correction" in html and purchase.number in html


# ---- the supplier page --------------------------------------------------------------------------


def test_the_owner_sees_due_credit_pay_button_and_the_payments(owner_client, supplier, two, paid):
    older, newer = two
    html = owner_client.get(supplier_url(supplier)).content.decode()
    assert "Due €0.00" in html and "Credit €5.00" in html
    assert f'href="{pay_url(supplier)}"' in html and "Pay supplier" in html
    assert 'id="payments"' in html and "€55.00" in html and "TRX-77" in html
    assert "credit now €5.00" in html and "2 purchases" in html
    assert "<details" in html and older.number in html and newer.number in html
    assert f'href="{void_url(supplier, paid)}"' in html


def test_single_payments_show_as_one_purchase_entries_and_voided_are_struck(
    owner, owner_client, supplier, two
):
    older, _ = two
    _payment, _ = add_payment(
        older.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="card",
        amount=D("8.00"),
    )
    html = owner_client.get(supplier_url(supplier)).content.decode()
    item = html[html.index("€8.00") - 120 : html.index("€8.00") + 400]
    assert detail(older) in item and "is-voided" not in item.split("<li")[-1][:80]
    assert "payments/" not in item.split("</li>")[0] or "void" not in item.split("</li>")[0]
    header, _ = pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("3.00"),
    )
    assert owner_client.post(void_url(supplier, header), {"reason": "typo"}).status_code == 302
    html = owner_client.get(supplier_url(supplier)).content.decode()
    assert "is-voided" in html and "typo" in html
    assert f'href="{void_url(supplier, header)}"' not in html


def test_staff_see_no_supplier_money(owner, staff_client, supplier, two, paid):
    html = staff_client.get(supplier_url(supplier)).content.decode()
    for needle in ("Pay supplier", "Credit", "Due €", 'id="payments"', "TRX-77", "€55.00"):
        assert needle not in html
    assert "/pay/" not in html


# ---- the purchase page ---------------------------------------------------------------------------


def test_add_payment_goes_to_pay_supplier_for_the_owner(owner_client, supplier, two):
    older, _ = two
    html = owner_client.get(detail(older)).content.decode()
    assert f'href="{pay_url(supplier)}?purchase={older.pk}"' in html
    assert f"/portal/purchases/{older.pk}/pay/" not in html


def test_a_purchase_with_no_supplier_keeps_the_single_form_for_the_owner(
    owner, owner_client, variant
):
    loose = buy(owner, variant, None, "9.00")
    html = owner_client.get(detail(loose)).content.decode()
    assert (
        f'href="/portal/purchases/{loose.pk}/pay/"' in html
        and "/suppliers/" not in html.split("s-paybox", 1)[1].split("</section>")[0]
    )


def test_staff_keep_the_single_form_on_their_own_purchase(staff, staff_client, supplier, variant):
    own = buy(staff, variant, supplier, "9.00")
    html = staff_client.get(detail(own)).content.decode()
    assert f'href="/portal/purchases/{own.pk}/pay/"' in html
    assert pay_url(supplier) not in html


def test_the_owner_reads_whose_payment_a_part_belongs_to(owner_client, supplier, two, paid):
    older, _ = two
    html = owner_client.get(detail(older)).content.decode()
    day = paid.paid_on.strftime("%d/%m/%Y")
    assert f"Part of supplier payment of {day} (€55.00, 2 purchases)" in html
    assert f'href="{supplier_url(supplier)}#payments"' in html
    assert "Void payment" not in html


def test_staff_see_only_that_it_is_part_of_a_supplier_payment(
    owner, staff, staff_client, supplier, variant
):
    own = buy(staff, variant, supplier, "9.00")
    other = buy(owner, variant, supplier, "6.00")
    pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("77.77"),
        allocations=[
            Allocation(own.pk, D("9.00"), D("9.00")),
            Allocation(other.pk, D("6.00"), D("6.00")),
        ],
    )
    html = staff_client.get(detail(own)).content.decode()
    assert "Part of a supplier payment" in html
    for needle in (
        "77.77",
        "Part of supplier payment of",
        "#payments",
        "Void payment",
        "2 purchases",
    ):
        assert needle not in html


def test_a_part_is_never_voided_on_its_own_the_owner_is_sent_to_the_whole_payment(
    owner, owner_client, supplier, two, paid
):
    older, _ = two
    part = PurchasePayment.objects.get(supplier_payment=paid, purchase=older)
    url = f"/portal/purchases/{older.pk}/payments/{part.pk}/void/"
    for response in (owner_client.get(url), owner_client.post(url, {"reason": "just this one"})):
        assert response.status_code == 302
        assert response["Location"] == void_url(supplier, paid)
    part.refresh_from_db()
    assert part.voided_at is None


def test_staff_are_told_it_is_part_of_a_supplier_payment(
    owner, staff, staff_client, supplier, variant
):
    mine = buy(staff, variant, supplier, "10.00")
    header, _ = pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("10.00"),
        allocations=[Allocation(mine.pk, D("10.00"), D("10.00"))],
    )
    part = PurchasePayment.objects.get(supplier_payment=header, purchase=mine)
    url = f"/portal/purchases/{mine.pk}/payments/{part.pk}/void/"
    for response in (staff_client.get(url), staff_client.post(url, {"reason": "oops"})):
        assert response.status_code == 302 and response["Location"] == detail(mine)
    assert "Part of a supplier payment." in follow_toasts(staff_client, staff_client.get(url))
    part.refresh_from_db()
    assert part.voided_at is None


def test_the_payment_void_page_is_refused_while_a_refund_needs_the_credit(
    owner, owner_client, supplier, paid
):
    from apps.stock.tests.return_helpers import refund

    refund(owner, supplier, "5.00")  # the 5.00 left over from the payment is now refunded
    response = owner_client.post(void_url(supplier, paid), {"reason": "wrong amount"})
    assert response.status_code == 409
    assert "Void the refund first." in response.content.decode()
    paid.refresh_from_db()
    assert paid.voided_at is None


# ---- void a purchase: the wording by role -----


def test_void_purchase_tells_the_owner_the_money_becomes_credit(owner_client, owner, supplier, two):
    older, _ = two
    add_payment(
        older.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("12.00"),
    )
    html = owner_client.get(void(older)).content.decode()
    assert "kept as supplier credit" in html and "€12.00" in html
    assert "voided too" not in html


def test_void_purchase_gives_staff_a_neutral_line(staff, staff_client, supplier, variant):
    own = buy(staff, variant, supplier, "9.00")
    add_payment(
        own.pk,
        actor=staff,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("4.00"),
    )
    html = staff_client.get(void(own)).content.decode()
    assert "kept on the supplier's account" in html.replace("&#x27;", "'")
    assert "credit" not in html.lower().split("p-confirm", 1)[1].split("<form")[0]
    assert "voided too" not in html


def test_void_purchase_without_a_supplier_keeps_the_old_words(owner, owner_client, variant):
    loose = buy(owner, variant, None, "9.00")
    add_payment(
        loose.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("4.00"),
    )
    html = owner_client.get(void(loose)).content.decode()
    assert "Its payments are voided too" in html and "supplier credit" not in html


# ---- the activity log ---------------------------------------------------------------------------


def test_the_overpaid_conversion_has_a_label():
    from apps.portal.activity.labels import ACTION_LABELS

    assert str(ACTION_LABELS["stock.overpaid_converted"])


# ---- fix round 1 (plan-020) ---------------------------------------------------------------------


def one_row_only(monkeypatch) -> None:
    """The Pay supplier list holds one purchase only (the oldest), like the 200 cap does."""
    from apps.portal.stock import views_supplier_pay as views

    real = views.selectors.due_purchases_with_cost
    monkeypatch.setattr(views.selectors, "due_purchases_with_cost", lambda sid: real(sid, limit=1))


def test_an_untracked_purchase_is_paid_on_its_own_page(owner_client, supplier, two):
    older, _ = two
    Purchase.objects.filter(pk=older.pk).update(pay_state="untracked")
    html = owner_client.get(detail(older)).content.decode()
    assert f'href="/portal/purchases/{older.pk}/pay/"' in html and "?purchase=" not in html
    response = owner_client.get(f"{pay_url(supplier)}?purchase={older.pk}")
    assert response.status_code == 302 and response["Location"] == (
        f"/portal/purchases/{older.pk}/pay/"
    )


def test_a_purchase_beyond_the_listed_rows_goes_to_its_own_pay_page(
    monkeypatch, owner_client, supplier, two
):
    _older, newer = two
    one_row_only(monkeypatch)
    response = owner_client.get(f"{pay_url(supplier)}?purchase={newer.pk}")
    assert response.status_code == 302
    assert response["Location"] == f"/portal/purchases/{newer.pk}/pay/"


def test_a_purchase_with_nothing_due_goes_back_to_its_page_with_a_note(
    owner, owner_client, supplier, two
):
    older, _ = two
    add_payment(
        older.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("20.00"),
    )
    response = owner_client.get(f"{pay_url(supplier)}?purchase={older.pk}")
    assert response["Location"] == detail(older)
    assert "Nothing is due on this purchase." in follow_toasts(owner_client, response)


def test_the_supplier_link_of_a_part_follows_the_payment_not_the_purchase(
    owner, owner_client, supplier, two
):
    from apps.stock.services.purchase_edit import update_purchase
    from apps.stock.tests.purchase_helpers import edit_kwargs

    older, _ = two
    header, _ = pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("20.00"),
        allocations=[Allocation(older.pk, D("20.00"), D("20.00"))],
    )
    assert owner_client.post(void_url(supplier, header), {"reason": "typo"}).status_code == 302
    update_purchase(older.pk, actor=owner, **edit_kwargs(older, supplier_id=None))
    response = owner_client.get(detail(older))
    assert response.status_code == 200
    assert f'href="{supplier_url(supplier)}#payments"' in response.content.decode()


def test_a_purchase_pre_tick_is_kept_when_the_amount_is_retyped(owner_client, supplier, two):
    _older, newer = two
    opened = owner_client.get(f"{pay_url(supplier)}?purchase={newer.pk}").content.decode()
    assert "data-spay-keep" in opened
    assert "data-spay-keep" not in owner_client.get(pay_url(supplier)).content.decode()


def test_an_amount_above_the_listed_purchases_is_refused_when_more_are_hidden(
    monkeypatch, owner_client, supplier, two
):
    older, _ = two
    one_row_only(monkeypatch)
    over = owner_client.post(
        pay_url(supplier), post_data([(older, "20.00", True, "20.00")], "25.00")
    )
    assert over.status_code == 422 and "pay these first" in over.content.decode()
    assert not SupplierPayment.objects.exists()
    exact = owner_client.post(
        pay_url(supplier), post_data([(older, "20.00", True, "20.00")], "20.00")
    )
    assert exact.status_code == 302


def test_the_owner_edit_page_does_not_read_the_supplier_credit(
    monkeypatch, owner_client, supplier, two
):
    from apps.portal.stock import views_purchases

    older, _ = two

    def boom(_supplier_id):
        raise AssertionError("credit is not read on the edit page")

    monkeypatch.setattr(views_purchases.credit_selectors, "supplier_credit_with_cost", boom)
    assert owner_client.get(f"/portal/purchases/{older.pk}/edit/").status_code == 200
