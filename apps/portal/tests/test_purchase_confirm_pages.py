"""plan-019: the Confirm page and what a confirmed purchase shows and refuses."""

import pytest

from apps.stock.models import Purchase

from .stock_fixtures import *  # noqa: F403
from .test_purchase_pages import (
    INLINE_SCRIPT,
    STYLE_ATTR,
    detail,
    edit,
    edit_post,
    line_rows,
    loaded_at,
    void,
)

pytestmark = pytest.mark.django_db


def confirm(p) -> str:
    return f"/portal/purchases/{p.pk}/confirm/"


def _do_confirm(client, p):
    return client.post(confirm(p), {"loaded_at": loaded_at(client, confirm(p))})


def test_anonymous_and_customer_refused(client, customer_client, owner, variant, receive):
    p = receive(owner, (variant, 1, "5.00"))
    response = client.get(confirm(p))
    assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    assert customer_client.get(confirm(p)).status_code == 403
    assert customer_client.post(confirm(p), {}).status_code == 403


def test_detail_offers_confirm_then_shows_confirmed(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, "5.00"))
    html = owner_client.get(detail(p)).content.decode()
    assert confirm(p) in html and edit(p) in html
    page = owner_client.get(confirm(p)).content.decode()
    assert "Confirm purchase" in page
    assert not INLINE_SCRIPT.search(page) and not STYLE_ATTR.search(page)
    response = _do_confirm(owner_client, p)
    assert response.status_code == 302 and response["Location"] == detail(p)
    assert Purchase.objects.get(pk=p.pk).confirmed_by_id == owner.pk
    html = owner_client.get(detail(p)).content.decode()
    assert "Confirmed" in html and "can no longer be edited" in html
    assert confirm(p) not in html and edit(p) not in html
    assert void(p) in html  # the owner may still void


def test_edit_page_of_confirmed_purchase_redirects(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, "5.00"))
    # a form loaded before the confirm
    posted_data = edit_post(owner_client, p, line_rows(p), invoice_ref="changed")
    _do_confirm(owner_client, p)
    response = owner_client.get(edit(p))
    assert response.status_code == 302 and response["Location"] == detail(p)
    posted = owner_client.post(edit(p), posted_data)
    assert posted.status_code == 409
    assert Purchase.objects.get(pk=p.pk).invoice_ref == ""


def test_staff_author_confirms_then_cannot_void(staff, staff_client, variant, receive):
    p = receive(staff, (variant, 1, "5.00"))
    assert void(p) in staff_client.get(detail(p)).content.decode()
    _do_confirm(staff_client, p)
    html = staff_client.get(detail(p)).content.decode()
    assert void(p) not in html and edit(p) not in html
    response = staff_client.get(void(p))
    assert response.status_code == 302 and response["Location"] == detail(p)


def test_staff_post_void_of_confirmed_purchase_is_403(staff, staff_client, variant, receive):
    p = receive(staff, (variant, 1, "5.00"))
    stamp = loaded_at(staff_client, void(p))
    _do_confirm(staff_client, p)
    response = staff_client.post(void(p), {"loaded_at": stamp, "reason": "mistake"})
    assert response.status_code == 403
    assert Purchase.objects.get(pk=p.pk).voided_at is None


def test_staff_cannot_confirm_others_purchase(owner, staff_client, variant, receive):
    p = receive(owner, (variant, 1, "5.00"))
    assert staff_client.get(confirm(p)).status_code == 403
    assert (
        staff_client.post(confirm(p), {"loaded_at": "2026-01-01T00:00:00+00:00"}).status_code == 403
    )
    assert Purchase.objects.get(pk=p.pk).confirmed_at is None


def test_stale_confirm_is_409(owner, owner_client, variant, receive):
    from apps.stock.services.purchase_edit import update_purchase
    from apps.stock.tests.purchase_helpers import edit_kwargs

    p = receive(owner, (variant, 1, "5.00"))
    stamp = loaded_at(owner_client, confirm(p))
    update_purchase(p.pk, actor=owner, **edit_kwargs(p, invoice_ref="X-9"))
    response = owner_client.post(confirm(p), {"loaded_at": stamp})
    assert response.status_code == 409
    assert Purchase.objects.get(pk=p.pk).confirmed_at is None


def test_confirm_page_of_confirmed_purchase_redirects(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, "5.00"))
    _do_confirm(owner_client, p)
    response = owner_client.get(confirm(p))
    assert response.status_code == 302 and response["Location"] == detail(p)


def test_history_shows_the_confirm(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, "5.00"))
    _do_confirm(owner_client, p)
    assert "Confirmed: it can no longer be edited" in owner_client.get(detail(p)).content.decode()


def test_sale_price_only_post_on_confirmed_purchase_changes_nothing(
    owner, owner_client, variant, receive
):
    from apps.catalogue.models import Variant

    p = receive(owner, (variant, 1, "5.00"))
    before = Variant.objects.get(pk=variant.pk).price
    data = edit_post(
        owner_client, p, line_rows(p), **{"sale[]": ["99.00"], "sale_was[]": [f"{before:.2f}"]}
    )
    _do_confirm(owner_client, p)
    assert owner_client.post(edit(p), data).status_code == 409
    assert Variant.objects.get(pk=variant.pk).price == before


def test_owner_voids_confirmed_purchase_through_the_page(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, "5.00"))
    _do_confirm(owner_client, p)
    stamp = loaded_at(owner_client, void(p))
    response = owner_client.post(void(p), {"loaded_at": stamp, "reason": "Wrong supplier"})
    assert response.status_code == 302
    assert Purchase.objects.get(pk=p.pk).voided_at is not None


def test_excl_vat_without_bill_total_cannot_be_confirmed(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 1, "5.00"))
    Purchase.objects.filter(pk=p.pk).update(rates_include_vat=False, bill_total=None)
    response = _do_confirm(owner_client, p)
    assert response.status_code == 422
    assert "set the bill total" in response.content.decode()
    assert Purchase.objects.get(pk=p.pk).confirmed_at is None


def test_stale_confirm_page_gets_a_fresh_stamp(owner, owner_client, variant, receive):
    from apps.stock.services.purchase_edit import update_purchase
    from apps.stock.tests.purchase_helpers import edit_kwargs

    p = receive(owner, (variant, 1, "5.00"))
    stamp = loaded_at(owner_client, confirm(p))
    update_purchase(p.pk, actor=owner, **edit_kwargs(p, invoice_ref="X-9"))
    html = owner_client.post(confirm(p), {"loaded_at": stamp}).content.decode()
    fresh = Purchase.objects.get(pk=p.pk).updated_at.isoformat()
    assert fresh in html  # a second press now works
    assert owner_client.post(confirm(p), {"loaded_at": fresh}).status_code == 302
