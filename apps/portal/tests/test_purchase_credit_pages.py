"""plan-020 A2 on the portal: the new-purchase form without "Paid now", the owner's supplier-credit
hint, the save messages, and the supplier refusal on the edit page."""

import re
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.stock.models import Purchase, PurchasePayment, Supplier
from apps.stock.services.supplier_payments import pay_supplier

from .stock_fixtures import *  # noqa: F403
from .stock_fixtures import COST
from .test_purchase_pages import NEW, edit, edit_post, new_post

pytestmark = pytest.mark.django_db

HINT = "/portal/purchases/credit-hint/"
D = Decimal


def credit_for(owner, supplier, amount):
    pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D(amount),
    )


def toasts(response) -> list[str]:
    html = response.content.decode()
    return re.findall(r'<span class="p-toast-text">(.*?)</span>', html, re.S)


# ---- the form ----------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_new_form_has_no_paid_now_section(request, who):
    html = request.getfixturevalue(who).get(NEW).content.decode()
    for needle in ("pay_mode", "pay_method", "pay_amount", "pay_ref", "Paid now", "Paid in full"):
        assert needle not in html
    assert 'name="bill_total"' in html


def test_owner_sees_the_credit_hint_for_the_chosen_supplier(owner, owner_client, supplier):
    assert "will be used" not in owner_client.get(f"{NEW}?supplier={supplier.pk}").content.decode()
    credit_for(owner, supplier, "12.50")
    html = owner_client.get(f"{NEW}?supplier={supplier.pk}").content.decode()
    assert "Supplier credit €12.50 will be used." in html
    assert 'id="supplier-credit"' in html and 'hx-trigger="supplier-changed"' in html
    assert "<script" not in html.split('id="supplier-credit"', 1)[1].split("</section>")[0]


def test_the_hint_fragment_follows_the_supplier_and_is_owner_only(
    owner, owner_client, staff_client, supplier
):
    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    credit_for(owner, supplier, "7.00")
    mine = owner_client.get(HINT, {"supplier": supplier.pk}).content.decode()
    assert "Supplier credit €7.00 will be used." in mine
    for query in ({"supplier": other.pk}, {"supplier": ""}, {"supplier": "x"}, {}):
        assert owner_client.get(HINT, query).content.decode().strip() == ""
    assert staff_client.get(HINT, {"supplier": supplier.pk}).status_code == 403


def test_staff_never_see_the_credit_hint_or_the_suppliers_credit(owner, staff_client, supplier):
    credit_for(owner, supplier, "88.88")
    html = staff_client.get(f"{NEW}?supplier={supplier.pk}").content.decode()
    assert "88.88" not in html and "supplier-credit" not in html and "will be used" not in html


def test_the_form_still_works_after_a_422(owner, owner_client, supplier, variant):
    credit_for(owner, supplier, "5.00")
    data = new_post([(variant, 2, COST)], supplier=str(supplier.pk), date="")
    response = owner_client.post(NEW, data)
    assert response.status_code == 422
    assert "Supplier credit €5.00 will be used." in response.content.decode()


# ---- the save messages -------------------------------------------------------------------------


def test_owner_save_message_says_credit_used_and_what_is_due(
    owner, owner_client, supplier, variant
):
    credit_for(owner, supplier, "10.00")
    data = new_post([(variant, 2, "9.00")], supplier=str(supplier.pk))  # 18.00
    response = owner_client.post(NEW, data, follow=True)
    assert "Credit €10.00 used, €8.00 still due" in toasts(response)
    purchase = Purchase.objects.get()
    assert purchase.pay_state == "partial"
    assert PurchasePayment.objects.get().amount == D("10.00")


def test_staff_author_message_says_paid_from_credit_and_never_the_credit_left(
    owner, staff_client, supplier, variant
):
    credit_for(owner, supplier, "100.00")
    data = new_post([(variant, 2, "9.00")], supplier=str(supplier.pk))
    response = staff_client.post(NEW, data, follow=True)
    texts = toasts(response)
    assert "€18.00 paid from supplier credit, €0.00 still due" in texts
    page = response.content.decode()
    assert "82.00" not in page and "Credit €" not in page and "100.00" not in page


def test_no_credit_no_credit_message(owner, owner_client, staff_client, supplier, variant):
    for client in (owner_client, staff_client):
        data = new_post([(variant, 1, "2.00")], supplier=str(supplier.pk))
        response = client.post(NEW, data, follow=True)
        assert not any("credit" in t.lower() for t in toasts(response))


def test_a_replay_shows_the_same_credit_message_and_adds_no_rows(
    owner, owner_client, supplier, variant
):
    credit_for(owner, supplier, "6.00")
    data = new_post([(variant, 2, "5.00")], supplier=str(supplier.pk))
    first = owner_client.post(NEW, data, follow=True)
    assert "Credit €6.00 used, €4.00 still due" in toasts(first)
    credit_for(owner, supplier, "50.00")  # the supplier's credit changed meanwhile
    again = owner_client.post(NEW, data, follow=True)
    texts = toasts(again)
    assert "Already saved." in texts and "Credit €6.00 used, €4.00 still due" in texts
    assert Purchase.objects.count() == 1 and PurchasePayment.objects.count() == 1


def test_a_purchase_without_a_supplier_uses_no_credit(owner, owner_client, supplier, variant):
    credit_for(owner, supplier, "6.00")
    response = owner_client.post(NEW, new_post([(variant, 2, "5.00")]), follow=True)
    assert not any("credit" in t.lower() for t in toasts(response))
    assert not PurchasePayment.objects.exists()


# ---- the edit page -----------------------------------------------------------------------------


def test_edit_shows_the_supplier_refusal_on_the_supplier_field(
    owner, owner_client, supplier, variant, receive
):
    from apps.stock.services.purchase_payments import add_payment

    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    p = receive(owner, (variant, 2, COST), supplier_id=supplier.pk)
    add_payment(
        p.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("1.00"),
    )
    rows = [(ln.pk, ln.variant_id, ln.qty, ln.unit_cost, False) for ln in p.lines.all()]
    data = edit_post(owner_client, p, rows, supplier=str(other.pk))
    response = owner_client.post(edit(p), data)
    assert response.status_code == 422
    html = response.content.decode()
    field = html.split('id="supplier-field"', 1)[1].split("</div>\n</div>", 1)[0]
    assert "The supplier cannot be changed while this purchase has payments." in field
    assert Purchase.objects.get(pk=p.pk).supplier_id == supplier.pk


def test_staff_edit_message_never_mentions_credit(
    owner, staff, staff_client, supplier, variant, receive
):
    from apps.stock.services.purchase_payments import add_payment

    p = receive(staff, (variant, 2, "5.00"), supplier_id=supplier.pk)
    add_payment(
        p.pk,
        actor=staff,
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        amount=D("10.00"),
    )
    rows = [(ln.pk, ln.variant_id, 1, ln.unit_cost, False) for ln in p.lines.all()]
    response = staff_client.post(edit(p), edit_post(staff_client, p, rows), follow=True)
    assert response.status_code == 200
    assert toasts(response) == ["Saved."]
    assert "credit" not in response.content.decode().lower().split("<main", 1)[-1]
    assert "credit" not in staff_client.get(f"/portal/purchases/{p.pk}/").content.decode().lower()
