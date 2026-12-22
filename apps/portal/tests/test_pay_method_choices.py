"""plan-021: the payment forms offer only real money types; "Return credit" is never a choice, and
the labels follow the portal language (English, D0012), not the language active at import."""

import pytest

from apps.portal.stock.forms import PaymentForm, SupplierPayForm
from apps.stock.models import CASH_PAY_METHODS
from apps.stock.tests.return_helpers import buy

from .stock_fixtures import *  # noqa: F403

ITALIAN = ("Contanti", "Bonifico", "Carta", "Assegno", "Altro")


def test_pay_forms_never_offer_return_credit():
    for form in (PaymentForm, SupplierPayForm):
        offered = {v for v, _ in form().fields["pay_method"].choices if v}
        assert offered == set(CASH_PAY_METHODS)


@pytest.mark.django_db
def test_pay_and_refund_pages_show_english_type_labels(owner_client, owner, supplier, variant):
    purchase, _lot = buy(owner, supplier, variant, qty=2)
    urls = [
        f"/portal/suppliers/{supplier.pk}/pay/",
        f"/portal/purchases/{purchase.pk}/pay/",
        f"/portal/suppliers/{supplier.pk}/refund/",
    ]
    for url in urls:
        response = owner_client.get(url)
        assert response.status_code == 200, url
        html = response.content.decode()
        assert "Cash" in html and "Bank transfer" in html, url
        assert not any(word in html for word in ITALIAN), url
