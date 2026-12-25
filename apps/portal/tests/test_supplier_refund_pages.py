"""plan-021 R4b on the portal: the refund and refund-void pages, the supplier page (net credit,
refunds, return credits, old notes), Pay supplier never offering "Return credit", the return
credit header's void redirect, the purchase page (Returned, From return) and the ledger report
and its Excel file with returns and refunds.
All of it is money: owner only, except staff quantities."""

import io
import uuid
from datetime import timedelta
from decimal import Decimal

import openpyxl
import pytest
from django.utils import timezone

from apps.stock.models import SupplierCredit, SupplierPayment, SupplierRefund
from apps.stock.selectors.supplier_payments import supplier_credit_with_cost
from apps.stock.services.returns import void_return
from apps.stock.tests.purchase_helpers import receive as make_purchase
from apps.stock.tests.return_helpers import buy, header_of, item, make_return, refund

from .stock_fixtures import *  # noqa: F403
from .test_supplier_pay_pages import follow_toasts

pytestmark = pytest.mark.django_db

D = Decimal


def refund_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/refund/"


def refund_void_url(supplier, row) -> str:
    return f"/portal/suppliers/{supplier.pk}/refunds/{row.pk}/void/"


def supplier_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/"


def pay_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/pay/"


def pay_void_url(supplier, payment) -> str:
    return f"/portal/suppliers/{supplier.pk}/payments/{payment.pk}/void/"


def ledger_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/ledger/"


def doc_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/ledger/doc/"


def xlsx_url(supplier) -> str:
    return f"/portal/suppliers/{supplier.pk}/ledger.xlsx"


def post_data(amount: str = "1.00", **over) -> dict:
    data = {
        "entry_key": str(uuid.uuid4()),
        "amount": amount,
        "pay_method": "cash",
        "paid_on": timezone.localdate().isoformat(),
        "reference": "",
    }
    data.update(over)
    return data


@pytest.fixture
def credited(owner, supplier, variant):
    """5 pcs bought at 4.00 and all sent back: 20.00 of return credit (RET-...)."""
    purchase, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5), credit_ref="NC-1")
    return purchase, ret


# ---- the refund page ----------------------------------------------------------------------------


def test_the_refund_page_is_owner_only(owner, owner_client, staff_client, supplier, credited):
    row = refund(owner, supplier, "1.00")
    assert staff_client.get(refund_url(supplier)).status_code == 403
    assert staff_client.post(refund_url(supplier), post_data("1.00")).status_code == 403
    assert staff_client.get(refund_void_url(supplier, row)).status_code == 403
    assert staff_client.post(refund_void_url(supplier, row), {"reason": "no no"}).status_code == 403
    assert SupplierRefund.objects.count() == 1
    response = owner_client.get(refund_url(supplier))
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    html = response.content.decode()
    assert "Credit €19.00" in html  # the NET credit: 20.00 returned - the 1.00 refund
    assert 'name="entry_key"' in html and "csrfmiddlewaretoken" in html


def test_an_unknown_supplier_is_404(owner_client):
    assert owner_client.get("/portal/suppliers/99999/refund/").status_code == 404


def test_a_refund_is_saved_and_lowers_the_net_credit(owner_client, supplier, credited):
    response = owner_client.post(refund_url(supplier), post_data("7.50", reference=" BON  5 "))
    assert response.status_code == 302
    assert response["Location"] == f"{supplier_url(supplier)}#payments"
    assert "Refund saved." in follow_toasts(owner_client, response)
    row = SupplierRefund.objects.get()
    assert (row.amount, row.method, row.reference) == (D("7.50"), "cash", "BON 5")
    assert supplier_credit_with_cost(supplier.pk) == D("12.50")
    html = owner_client.get(supplier_url(supplier)).content.decode()
    assert "Credit €12.50" in html  # the pill shows the NET credit


def test_a_replayed_refund_says_already_saved(owner_client, supplier, credited):
    data = post_data("5.00")
    first = owner_client.post(refund_url(supplier), data)
    assert first.status_code == 302
    again = owner_client.post(refund_url(supplier), data)
    assert again.status_code == 302
    assert "Already saved." in follow_toasts(owner_client, again)
    assert SupplierRefund.objects.count() == 1
    assert supplier_credit_with_cost(supplier.pk) == D("15.00")


def test_a_refund_above_the_credit_is_422(owner_client, supplier, credited):
    response = owner_client.post(refund_url(supplier), post_data("20.01"))
    assert response.status_code == 422
    assert "This is more than the supplier&#x27;s credit." in response.content.decode()
    assert not SupplierRefund.objects.exists()
    assert supplier_credit_with_cost(supplier.pk) == D("20.00")


def test_a_refund_with_no_credit_is_422(owner_client, supplier):
    assert owner_client.post(refund_url(supplier), post_data("1.00")).status_code == 422
    assert not SupplierRefund.objects.exists()


@pytest.mark.parametrize(
    "over",
    [
        {"amount": ""},
        {"amount": "0"},
        {"amount": "abc"},
        {"pay_method": "return_credit"},
        {"pay_method": "nonsense"},
        {"paid_on": ""},
        {"entry_key": "not-a-uuid"},
    ],
)
def test_bad_input_is_422_and_saves_nothing(owner_client, supplier, credited, over):
    response = owner_client.post(refund_url(supplier), post_data(**over))
    assert response.status_code == 422
    assert not SupplierRefund.objects.exists()


def test_the_refund_form_never_offers_return_credit(owner_client, supplier, credited):
    html = owner_client.get(refund_url(supplier)).content.decode()
    assert 'value="cash"' in html and 'value="return_credit"' not in html


# ---- the refund void page -----------------------------------------------------------------------


def test_a_refund_void_restores_the_credit(owner, owner_client, supplier, credited):
    row = refund(owner, supplier, "8.00")
    assert supplier_credit_with_cost(supplier.pk) == D("12.00")
    page = owner_client.get(refund_void_url(supplier, row))
    assert page.status_code == 200 and "no-store" in page["Cache-Control"]
    assert "Void the refund of €8.00?" in page.content.decode()
    response = owner_client.post(refund_void_url(supplier, row), {"reason": "typed twice"})
    assert response.status_code == 302
    assert response["Location"] == f"{supplier_url(supplier)}#payments"
    assert "Refund voided." in follow_toasts(owner_client, response)
    row.refresh_from_db()
    assert row.voided_at and row.void_reason == "typed twice"
    assert supplier_credit_with_cost(supplier.pk) == D("20.00")


def test_a_refund_void_needs_a_reason(owner, owner_client, supplier, credited):
    row = refund(owner, supplier, "8.00")
    response = owner_client.post(refund_void_url(supplier, row), {"reason": ""})
    assert response.status_code == 422
    row.refresh_from_db()
    assert row.voided_at is None


def test_a_voided_refund_says_already_voided(owner, owner_client, supplier, credited):
    row = refund(owner, supplier, "8.00")
    owner_client.post(refund_void_url(supplier, row), {"reason": "typed twice"})
    response = owner_client.get(refund_void_url(supplier, row))
    assert response.status_code == 302
    assert "Already voided." in follow_toasts(owner_client, response)


def test_another_suppliers_refund_is_404(owner, owner_client, supplier, credited):
    from apps.stock.models import Supplier

    other = Supplier.objects.create(name="Other Srl", created_by=owner)
    row = refund(owner, supplier, "8.00")
    assert owner_client.get(refund_void_url(other, row)).status_code == 404
    assert owner_client.post(refund_void_url(other, row), {"reason": "no no"}).status_code == 404
    row.refresh_from_db()
    assert row.voided_at is None


# ---- the supplier page --------------------------------------------------------------------------


def test_the_supplier_page_offers_refund_only_with_credit(owner_client, supplier, credited):
    html = owner_client.get(supplier_url(supplier)).content.decode()
    assert refund_url(supplier) in html and "Record refund" in html
    assert f"/portal/purchase-returns/new/?supplier={supplier.pk}" in html
    assert "New return" in html


def test_no_refund_button_without_credit(owner_client, supplier, variant, owner):
    html = owner_client.get(supplier_url(supplier)).content.decode()
    assert refund_url(supplier) not in html
    assert "New return" in html


def test_staff_see_no_refund_return_or_credit_on_the_supplier_page(
    staff_client, supplier, credited
):
    html = staff_client.get(supplier_url(supplier)).content.decode()
    for needle in ("Record refund", "New return", "20.00", "Credit", "NC-1", "RET-"):
        assert needle not in html


def test_the_history_lists_refunds_and_return_credits(owner, owner_client, supplier, credited):
    _, ret = credited
    row = refund(owner, supplier, "6.00", reference="BON-9")
    html = owner_client.get(supplier_url(supplier)).content.decode()
    history = html.split('id="payments"', 1)[1]
    assert "Refund received" in history and "BON-9" in history
    assert refund_void_url(supplier, row) in history
    assert f'href="/portal/purchase-returns/{ret.pk}/"' in history
    assert ret.number in history
    # a return credit is voided with the return, never as a payment
    assert f"/portal/purchase-returns/{ret.pk}/void/" in history
    assert pay_void_url(supplier, header_of(ret)) not in history
    assert "Return credit" in history


def test_a_voided_refund_has_no_void_link(owner, owner_client, supplier, credited):
    row = refund(owner, supplier, "6.00")
    owner_client.post(refund_void_url(supplier, row), {"reason": "typed twice"})
    html = owner_client.get(supplier_url(supplier)).content.decode()
    assert refund_void_url(supplier, row) not in html
    assert "is-voided" in html


def test_old_credit_notes_are_a_read_only_block(owner, owner_client, supplier):
    html = owner_client.get(supplier_url(supplier)).content.decode()
    assert "Old credit notes" not in html
    SupplierCredit.objects.create(supplier=supplier, amount=D("11.00"), note="old damage")
    html = owner_client.get(supplier_url(supplier)).content.decode()
    block = html.split("Old credit notes", 1)[1]
    assert "€11.00" in block and "old damage" in block
    assert "<form" not in block.split("</section>")[0]


def test_old_credit_notes_are_not_part_of_the_pill(owner_client, supplier):
    SupplierCredit.objects.create(supplier=supplier, amount=D("11.00"))
    html = owner_client.get(supplier_url(supplier)).content.decode()
    assert "Credit €11.00" not in html


# ---- Pay supplier and the return credit header -------------------------------------------------


def test_pay_supplier_never_offers_return_credit(owner_client, supplier, credited):
    response = owner_client.get(pay_url(supplier))
    html = response.content.decode()
    assert response.status_code == 200
    assert 'value="return_credit"' not in html and "Return credit" not in html
    assert 'value="cash"' in html
    assert "Credit €20.00" in html  # the NET credit


def test_a_crafted_pay_post_with_return_credit_is_422(owner_client, supplier, credited):
    data = {
        "entry_key": str(uuid.uuid4()),
        "amount": "5.00",
        "pay_method": "return_credit",
        "paid_on": timezone.localdate().isoformat(),
        "reference": "",
    }
    before = SupplierPayment.objects.count()
    response = owner_client.post(pay_url(supplier), data)
    assert response.status_code == 422
    assert SupplierPayment.objects.count() == before


def test_voiding_a_return_credit_header_goes_to_the_return(owner_client, supplier, credited):
    _, ret = credited
    header = header_of(ret)
    target = f"/portal/purchase-returns/{ret.pk}/void/"
    got = owner_client.get(pay_void_url(supplier, header))
    assert got.status_code == 302 and got["Location"] == target
    posted = owner_client.post(pay_void_url(supplier, header), {"reason": "sneaky"})
    assert posted.status_code == 302 and posted["Location"] == target
    header.refresh_from_db()
    assert header.voided_at is None


# ---- the purchase page --------------------------------------------------------------------------


def test_the_owner_sees_returned_qty_and_the_ret_link(owner, owner_client, supplier, variant):
    purchase, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 2))
    html = owner_client.get(f"/portal/purchases/{purchase.pk}/").content.decode()
    assert "Returned: 2 pcs" in html
    assert f'href="/portal/purchase-returns/{ret.pk}/"' in html and ret.number in html


def test_a_voided_return_is_struck_and_no_longer_counted(owner, owner_client, supplier, variant):
    purchase, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 2))
    void_return(ret.pk, actor=owner, reason="sent twice")
    html = owner_client.get(f"/portal/purchases/{purchase.pk}/").content.decode()
    assert "Returned:" not in html
    assert ret.number in html and "is-voided" in html


def test_return_credit_on_a_new_purchase_reads_from_return(owner, owner_client, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 3))  # 12.00 credit
    second = make_purchase(owner, (variant, 1, "5.00"), supplier_id=supplier.pk)
    html = owner_client.get(f"/portal/purchases/{second.pk}/").content.decode()
    assert f"From return {ret.number}" in html
    assert f'href="/portal/purchase-returns/{ret.pk}/"' in html
    assert "Part of supplier payment of" not in html


def test_staff_see_quantities_only(owner, staff, staff_client, supplier, variant):
    own = make_purchase(staff, (variant, 5, "4.00"), supplier_id=supplier.pk)
    lot = own.lines.get().lot
    ret = make_return(owner, supplier, item(lot, 2))
    html = staff_client.get(f"/portal/purchases/{own.pk}/").content.decode()
    assert "Returned: 2 pcs" in html
    assert ret.number not in html and "/portal/purchase-returns/" not in html
    assert "8.00" not in html


def test_staff_keep_part_of_a_supplier_payment(owner, staff, staff_client, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    make_return(owner, supplier, item(lot, 3))  # 12.00 credit
    own = make_purchase(staff, (variant, 1, "5.00"), supplier_id=supplier.pk)  # uses 5.00 of it
    html = staff_client.get(f"/portal/purchases/{own.pk}/").content.decode()
    assert "Part of a supplier payment" in html
    assert "From return" not in html and "RET-" not in html


def test_the_confirm_dialog_is_kept_on_the_purchase_page(owner, owner_client, supplier, variant):
    purchase = make_purchase(owner, (variant, 1, "5.00"), supplier_id=supplier.pk)
    response = owner_client.get(f"/portal/purchases/{purchase.pk}/")
    html = response.content.decode()
    assert 'id="confirm-sheet"' in html and 'data-dialog="confirm-sheet"' in html
    assert response["Referrer-Policy"] == "same-origin"


# ---- the ledger document and Excel --------------------------------------------------------------


def rows_of(response) -> list[list]:
    assert response.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(response.content))
    return [[cell.value for cell in row] for row in book.active.iter_rows()]


def test_the_ledger_page_shows_returns_and_refunds(owner, owner_client, supplier, credited):
    _, ret = credited
    refund(owner, supplier, "6.00", reference="BON-9")
    html = owner_client.get(doc_url(supplier)).content.decode()
    assert "Purchase return" in html and "Refund received" in html
    assert ret.number in html and "NC-1" in html
    assert "&minus;€20.00" in html
    assert "+€6.00" in html
    assert "Returns" in html and "Refunds" in html
    # the return's credit header is never a Payment row
    assert "· Payment" not in html


def test_the_ledger_total_has_owed_and_paid_returned(owner, owner_client, supplier, credited):
    refund(owner, supplier, "6.00")
    rows = rows_of(owner_client.get(xlsx_url(supplier)))
    assert rows[0][4:6] == ["Owed (+)", "Paid / returned (\u2212)"]
    types = [r[1] for r in rows[1:-1]]
    assert types == ["Purchase", "Purchase return", "Refund received (Cash)"]
    purchase, ret_row, refund_row = rows[1:-1]
    assert (purchase[4], purchase[5]) == (20, None)
    assert (ret_row[4], ret_row[5], ret_row[2]) == (None, 20, credited[1].number)
    assert (refund_row[4], refund_row[5]) == (6, None)
    total = rows[-1]
    assert total[1] == "Total" and total[4:] == [26, 20, 6]


def test_the_credit_ref_is_text_in_excel(owner, owner_client, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=2, cost="4.00")
    make_return(owner, supplier, item(lot, 1), credit_ref="=HYPERLINK(1)")
    response = owner_client.get(xlsx_url(supplier))
    sheet = openpyxl.load_workbook(io.BytesIO(response.content)).active
    ret_row = next(r for r in sheet.iter_rows() if r[1].value == "Purchase return")
    assert ret_row[3].value == "=HYPERLINK(1)" and ret_row[3].data_type == "s"


def test_voided_return_and_refund_rows_follow_the_toggle(owner, owner_client, supplier, credited):
    row = refund(owner, supplier, "6.00")
    owner_client.post(refund_void_url(supplier, row), {"reason": "typed twice"})
    shown = owner_client.get(f"{doc_url(supplier)}?voided=1").content.decode()
    hidden = owner_client.get(doc_url(supplier)).content.decode()
    assert "Refund received" in shown and "Voided" in shown
    assert "Refund received" not in hidden


def test_staff_get_403_on_the_ledger(staff_client, supplier, credited):
    assert staff_client.get(ledger_url(supplier)).status_code == 403
    assert staff_client.get(doc_url(supplier)).status_code == 403
    assert staff_client.get(xlsx_url(supplier)).status_code == 403


def test_the_ledger_query_count_does_not_grow(owner, owner_client, supplier, variant):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    _, lot = buy(owner, supplier, variant, qty=20, cost="4.00")
    make_return(owner, supplier, item(lot, 1))
    refund(owner, supplier, "1.00")
    with CaptureQueriesContext(connection) as few:
        assert owner_client.get(doc_url(supplier)).status_code == 200
    for _i in range(4):
        make_return(owner, supplier, item(lot, 1), date=timezone.localdate() - timedelta(days=0))
        refund(owner, supplier, "1.00")
    with CaptureQueriesContext(connection) as many:
        assert owner_client.get(doc_url(supplier)).status_code == 200
    assert len(many) == len(few)


# ---- a purchase paid with return credit ----------------------------------------------------------


def _credit_part(owner, supplier, variant, buyer=None, qty=2):
    """A purchase made after a return: the credit pays it (a part of the return's credit header)."""
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))
    new = make_purchase(
        buyer or owner, (variant, qty, "5.00"), supplier_id=supplier.pk, entry_key=uuid.uuid4()
    )
    part = new.payments.get()
    return ret, new, part


def test_staff_never_see_the_ret_number_or_a_void_form_on_a_return_credit_part(
    owner, staff, staff_client, supplier, variant
):
    ret, new, part = _credit_part(owner, supplier, variant, buyer=staff)
    page = staff_client.get(f"/portal/purchases/{new.pk}/").content.decode()
    assert ret.number not in page
    url = f"/portal/purchases/{new.pk}/payments/{part.pk}/void/"
    for response in (staff_client.get(url), staff_client.post(url, {"reason": "mistake"})):
        assert response.status_code == 302
        assert response["Location"] == f"/portal/purchases/{new.pk}/"
        assert ret.number not in response.content.decode()
    assert "Part of a supplier payment." in follow_toasts(staff_client, staff_client.get(url))
    part.refresh_from_db()
    assert part.voided_at is None


def test_the_owner_is_sent_to_the_return_void_page_from_a_return_credit_part(
    owner, owner_client, supplier, variant
):
    ret, new, part = _credit_part(owner, supplier, variant)
    url = f"/portal/purchases/{new.pk}/payments/{part.pk}/void/"
    for response in (owner_client.get(url), owner_client.post(url, {"reason": "mistake"})):
        assert response.status_code == 302
        assert response["Location"] == f"/portal/purchase-returns/{ret.pk}/void/"
    part.refresh_from_db()
    assert part.voided_at is None


def test_the_owner_sees_the_ret_number_once_on_the_purchase_page(
    owner, owner_client, supplier, variant
):
    ret, new, _part = _credit_part(owner, supplier, variant)
    page = owner_client.get(f"/portal/purchases/{new.pk}/").content.decode()
    assert page.count(ret.number) == 1
    assert "From return" in page


def test_the_pay_page_does_not_preselect_return_credit_as_the_method(
    owner, owner_client, supplier, variant
):
    _, new, _part = _credit_part(owner, supplier, variant, qty=10)  # 50.00 - 20.00 credit: due
    pay_page = owner_client.get(f"/portal/purchases/{new.pk}/pay/")
    assert pay_page.status_code == 200
    assert 'value="cash" selected' in pay_page.content.decode()


def test_legacy_credit_notes_are_limited(owner, supplier):
    from apps.stock.selectors.supplier_payments import legacy_credit_notes_with_cost

    for i in range(3):
        SupplierCredit.objects.create(
            supplier=supplier, amount=D("1.00"), note=f"n{i}", created_by=owner
        )
    assert len(legacy_credit_notes_with_cost(supplier.pk, limit=2)) == 2
