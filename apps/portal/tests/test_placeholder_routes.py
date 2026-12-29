"""Every Build A route of plan-008 exists, keeps its name / path / kwargs, and is a real page now
(A0 created them as stubs; A3 and A4 replaced every stub). The go-live gap reads the same marker
(`orders/checks._portal_gap`, T13)."""

import pytest
from django.urls import NoReverseMatch, resolve, reverse

from apps.portal.converters import OWNER_ACTIONS
from apps.portal.placeholder import placeholder_view

NUMBER = "NR-2000-000001"
RETURN = "RES-2000-000001"
RET = f"/portal/returns/{RETURN}/"
POST_ONLY = {
    "orders_per_page_pref",
    "order_act",
    "deliveries_out",
    "counter_quote",
    "return_approve",
    "return_part_retry",
}

ROUTES = [
    ("orders", {}, "/portal/orders/"),
    ("orders_per_page_pref", {}, "/portal/orders/per-page/"),
    ("order_detail", {"number": NUMBER}, f"/portal/orders/{NUMBER}/"),
    ("order_act", {"number": NUMBER}, f"/portal/orders/{NUMBER}/act/"),
    (
        "order_owner_action",
        {"number": NUMBER, "action": "cancel"},
        f"/portal/orders/{NUMBER}/owner/cancel/",
    ),
    ("order_slip", {"number": NUMBER}, f"/portal/orders/{NUMBER}/slip/"),
    ("order_receipt", {"number": NUMBER}, f"/portal/orders/{NUMBER}/receipt/"),
    ("order_slip_doc", {"number": NUMBER}, f"/portal/orders/{NUMBER}/slip/doc/"),
    ("order_slip_pdf", {"number": NUMBER}, f"/portal/orders/{NUMBER}/slip.pdf"),
    ("order_slip_xlsx", {"number": NUMBER}, f"/portal/orders/{NUMBER}/slip.xlsx"),
    ("order_receipt_doc", {"number": NUMBER}, f"/portal/orders/{NUMBER}/receipt/doc/"),
    ("order_receipt_pdf", {"number": NUMBER}, f"/portal/orders/{NUMBER}/receipt.pdf"),
    ("order_receipt_xlsx", {"number": NUMBER}, f"/portal/orders/{NUMBER}/receipt.xlsx"),
    ("tax_free_report", {}, "/portal/orders/tax-free/"),
    ("tax_free_doc", {}, "/portal/orders/tax-free/doc/"),
    ("tax_free_pdf", {}, "/portal/orders/tax-free.pdf"),
    ("tax_free_xlsx", {}, "/portal/orders/tax-free.xlsx"),
    ("deliveries", {}, "/portal/deliveries/"),
    ("deliveries_out", {}, "/portal/deliveries/out/"),
    ("record_payment", {}, "/portal/record-payment/"),
    ("counter_sale", {}, "/portal/counter-sale/"),
    ("counter_find", {}, "/portal/counter-sale/find/"),
    ("counter_quote", {}, "/portal/counter-sale/quote/"),
    ("counter_customers", {}, "/portal/counter-sale/customers/"),
    ("counter_extras", {}, "/portal/counter-sale/extras/"),
    ("counter_extras_link", {}, "/portal/counter-sale/extras/link/"),
    ("counter_done", {"number": NUMBER}, f"/portal/counter-sale/done/{NUMBER}/"),
    ("return_list", {}, "/portal/returns/"),
    ("return_new", {}, "/portal/returns/new/"),
    ("return_order_lines", {}, "/portal/returns/new/lines/"),
    ("return_detail", {"number": RETURN}, RET),
    ("return_approve", {"number": RETURN}, f"{RET}approve/"),
    ("return_reject", {"number": RETURN}, f"{RET}reject/"),
    ("return_receive", {"number": RETURN}, f"{RET}receive/"),
    ("return_close", {"number": RETURN}, f"{RET}close/"),
    ("return_refund", {"number": RETURN}, f"{RET}refund/"),
    ("return_part_retry", {"number": RETURN, "part_id": 1}, f"{RET}parts/1/retry/"),
    ("return_part_drop", {"number": RETURN, "part_id": 1}, f"{RET}parts/1/drop/"),
]
IDS = [r[0] for r in ROUTES]


def _call(client, name, path):
    return client.post(path) if name in POST_ONLY else client.get(path)


def test_the_stub_view_is_still_marked():
    assert placeholder_view.placeholder is True  # type: ignore[attr-defined]


@pytest.mark.parametrize(("name", "kwargs", "path"), ROUTES, ids=IDS)
def test_route_reverses_and_is_a_real_page(name, kwargs, path):
    assert reverse(f"portal:{name}", kwargs=kwargs) == path
    match = resolve(path)
    assert match.view_name == f"portal:{name}"
    assert not getattr(match.func, "placeholder", False)


def test_per_page_route_is_not_swallowed_by_the_number_route():
    assert resolve("/portal/orders/per-page/").url_name == "orders_per_page_pref"


@pytest.mark.parametrize("action", OWNER_ACTIONS)
def test_every_owner_action_reverses_to_a_real_page(action):
    url = reverse("portal:order_owner_action", kwargs={"number": NUMBER, "action": action})
    assert not getattr(resolve(url).func, "placeholder", False)


def test_order_numbers_past_six_digits_reverse():
    # one global sequence, never reset (orders/models.py): numbers grow past six digits
    url = reverse("portal:order_detail", kwargs={"number": "NR-2031-1234567"})
    assert url == "/portal/orders/NR-2031-1234567/"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    [
        "/portal/orders/NR-20-1/",
        "/portal/orders/nr-2000-000001/",
        "/portal/orders/NR-2000-12345/",
        f"/portal/orders/{NUMBER}/owner/explode/",
        "/portal/counter-sale/done/NR-2000-1/",
    ],
)
def test_invalid_number_or_action_is_404(client, make_user, path):
    client.force_login(make_user("owner@example.it", "owner"))
    assert client.get(path).status_code == 404


def test_invalid_kwargs_do_not_reverse():
    with pytest.raises(NoReverseMatch):
        reverse("portal:order_detail", kwargs={"number": "42"})
    with pytest.raises(NoReverseMatch):
        reverse("portal:order_owner_action", kwargs={"number": NUMBER, "action": "explode"})


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "kwargs", "path"), ROUTES, ids=IDS)
def test_anonymous_goes_to_login(client, name, kwargs, path):
    response = _call(client, name, path)
    assert response.status_code == 302
    assert response["Location"].startswith(reverse("account_login"))


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "kwargs", "path"), ROUTES, ids=IDS)
def test_customer_gets_403(client, make_user, name, kwargs, path):
    client.force_login(make_user("customer@example.it", "customer"))
    assert _call(client, name, path).status_code == 403
