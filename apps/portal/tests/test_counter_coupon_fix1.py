"""plan-011 fix round 1 at the counter: a coupon edited between the preview and the sale is a 409
page, not a 500 (fix 1); no linked customer is final, so the preview and the sale agree (K20)."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

from decimal import Decimal

import pytest
from django.utils import timezone

from apps.marketing.models import Coupon
from apps.marketing.services import uses
from apps.marketing.tests.conftest import make_coupon  # noqa: F401  (fixture)
from apps.orders.models import Order
from apps.payments.tests.conftest import (  # noqa: F401
    category,
    customer,
    fake_paypal,
    make_product,
    owner,
    shop_ready,
    staff,
    variant,
    variant2,
)
from apps.portal.tests.test_counter_sale import (  # noqa: F401  (fixtures and builders)
    QUOTE,
    SALE,
    english,
    quote_post,
    sale_post,
    stocked,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def test_a_coupon_edited_between_the_preview_and_the_sale_is_a_409_page(
    client, staff, stocked, make_coupon, monkeypatch
):
    make_coupon("NATALE10", max_uses_per_customer=None)
    real = uses.reserve

    def racing(order, quote):  # the owner's edit commits while the sale waits for the coupon lock
        Coupon.objects.filter(code=quote.coupon_code).update(updated_at=timezone.now())
        return real(order, quote)

    monkeypatch.setattr(uses, "reserve", racing)
    client.force_login(staff)
    response = client.post(
        SALE, sale_post(stocked, 2, expected_total="45.00", coupon_code="NATALE10")
    )
    assert response.status_code == 409
    assert Order.objects.count() == 0


def test_a_personal_code_without_a_customer_is_invalid_in_the_preview_too(
    client, staff, stocked, make_coupon
):
    make_coupon("PERS20", personal=True, recipients=("anna@example.test",))
    client.force_login(staff)
    html = client.post(QUOTE, quote_post(stocked, coupon="PERS20")).content.decode()
    assert "coupon-line--applied" not in html
    assert "Checked at checkout" not in html
    assert "€50.00" in html  # the preview total is the full price, as the sale would charge
    sale = client.post(SALE, sale_post(stocked, 2, expected_total="50.00", coupon_code="PERS20"))
    assert sale.status_code == 409 and Order.objects.count() == 0


def test_a_per_customer_code_without_a_customer_applies_with_no_pending_note(
    client, staff, stocked, make_coupon
):
    make_coupon("ONCE10")  # one use per customer: skipped when nobody is linked (K20)
    client.force_login(staff)
    html = client.post(QUOTE, quote_post(stocked, coupon="ONCE10")).content.decode()
    assert "coupon-line--applied" in html and "Checked at checkout" not in html
    assert 'name="expected_total" value="45.00"' in html
    sale = client.post(SALE, sale_post(stocked, 2, expected_total="45.00", coupon_code="ONCE10"))
    assert sale.status_code == 303
    assert Order.objects.get().total == D("45.00")
