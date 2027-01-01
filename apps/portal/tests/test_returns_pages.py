"""plan-012 A5a: the return pages (list, new, detail, approve / reject / receive / close), the
Returns card of the order page and the window setting."""

import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.orders.models import (
    CustomerReturn,
    CustomerReturnLine,
    Order,
    OrderEvent,
    ReturnStatus,
)
from apps.orders.tests.return_helpers import (
    counter_sale,
    delivered_online,
    line_of,
    make_return,
    not_returnable,
    received_return,
)
from apps.shop.models import ShopSettings

from .orders_fixtures import *  # noqa: F403
from .orders_fixtures import reauth

pytestmark = pytest.mark.django_db

D = Decimal
BASE = "/portal/returns/"
NEW = f"{BASE}new/"
LINES = f"{NEW}lines/"
HX = {"HTTP_HX_REQUEST": "true"}
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)
# owner-only words and blocks of a detail page
OWNER_ONLY = ("Goods value", "Refund total", "Value <strong>", "Cost", "At risk", "Profit")


def url(ret, step: str = "") -> str:
    return f"{BASE}{ret.number}/{step}{'/' if step else ''}"


def toasts(response) -> list[str]:
    return re.findall(r'<span class="p-toast-text">(.*?)</span>', response.content.decode(), re.S)


def body(response) -> str:
    """The page's own content (the menu around it has words like "Stock" or "Reports")."""
    html = response.content.decode()
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def new_data(order: Order, qty: int = 1, **over) -> dict:
    data = {
        "entry_key": str(uuid.uuid4()),
        "order": order.number,
        f"qty_{line_of(order).pk}": str(qty),
        "reason": "changed_mind",
        "note": "",
        "exception_reason": "",
    }
    data.update(over)
    return data


@pytest.fixture
def sale(owner, staff, variant) -> Order:
    return delivered_online(owner, staff, variant, qty=3)


def late(order: Order) -> Order:
    Order.objects.filter(pk=order.pk).update(delivered_at=timezone.now() - timedelta(days=45))
    return order


def line_id(ret) -> int:
    return CustomerReturnLine.objects.get(customer_return=ret).pk


def assert_clean(html: str) -> None:
    assert not INLINE_SCRIPT.search(html)
    assert not STYLE_ATTR.search(html)


# ---- who may use it -------------------------------------------------------------------------
@pytest.mark.parametrize("path", [BASE, NEW, LINES])
def test_anonymous_goes_to_login_and_a_customer_is_refused(client, customer_client, path):
    response = client.get(path)
    assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    assert customer_client.get(path).status_code == 403


def test_every_return_route_checks_the_role(
    client, staff_client, customer_client, sale, owner, staff
):
    ret, _ = make_return(sale, staff)
    both = [url(ret), url(ret, "receive")]
    owner_only = [url(ret, s) for s in ("reject", "close", "refund")]
    owner_only.append(f"{url(ret)}parts/1/drop/")
    for path in both + owner_only:
        assert client.get(path).status_code == 302
        assert customer_client.get(path).status_code == 403
    for path in [url(ret, "approve"), *owner_only, f"{url(ret)}parts/1/retry/"]:
        assert client.post(path).status_code == 302
        assert customer_client.post(path).status_code == 403
        assert staff_client.post(path).status_code == 403
    for path in owner_only:
        assert staff_client.get(path).status_code == 403
    ret.refresh_from_db()
    assert ret.status == ReturnStatus.REQUESTED


@pytest.mark.parametrize("step", ["", "approve", "reject", "receive", "close"])
def test_an_unknown_number_is_404(owner_client, step):
    path = f"{BASE}RES-2000-999999/{step}{'/' if step else ''}"
    method = owner_client.post if step == "approve" else owner_client.get
    assert method(path).status_code == 404
    assert owner_client.get(f"{BASE}RES-1/").status_code == 404


# ---- new ------------------------------------------------------------------------------------
def test_find_shows_the_order_lines(staff_client, sale):
    fragment = staff_client.get(f"{LINES}?order={sale.number.lower()}", **HX)
    html = fragment.content.decode()
    assert fragment.status_code == 200 and "<html" not in html
    assert f'name="qty_{line_of(sale).pk}"' in html and "Can return: 3" in html
    assert "Return window ends" in html and "Save return" in html
    assert fragment["HX-Replace-Url"] == f"{NEW}?order={sale.number}"
    assert "no-store" in fragment["Cache-Control"]
    page = staff_client.get(f"{NEW}?order={sale.number}").content.decode()
    assert "<html" in page and "Can return: 3" in page
    assert_clean(page)


def test_find_says_when_there_is_nothing_to_return(owner_client, owner, staff, sale):
    missing = owner_client.get(f"{LINES}?order=NR-2000-999999", **HX).content.decode()
    assert "No delivered order with this number." in missing
    received_return(sale, owner, qty=3)
    done = owner_client.get(f"{LINES}?order={sale.number}", **HX).content.decode()
    assert "Everything is already returned." in done
    plain = owner_client.get(f"{LINES}?order={sale.number}")
    assert plain.status_code == 302 and plain["Location"] == f"{NEW}?order={sale.number}"


def test_staff_create_waits_for_the_owner_and_a_replay_says_already_saved(staff_client, sale):
    data = new_data(sale, qty=2, note="box open")
    response = staff_client.post(NEW, data)
    ret = CustomerReturn.objects.get(order=sale)
    assert response.status_code == 303 and response["Location"] == url(ret)
    assert ret.status == ReturnStatus.REQUESTED and ret.staff_note == "box open"
    again = staff_client.post(NEW, data, follow=True)
    assert again.redirect_chain[-1][0] == url(ret)
    assert "Already saved." in toasts(again)
    assert CustomerReturn.objects.filter(order=sale).count() == 1
    assert "Waiting for the owner." in body(again)


def test_owner_create_starts_approved(owner_client, sale):
    owner_client.post(NEW, new_data(sale))
    assert CustomerReturn.objects.get(order=sale).status == ReturnStatus.APPROVED


def test_staff_are_refused_outside_the_window_and_the_owner_needs_a_reason(
    staff_client, owner_client, sale
):
    late(sale)
    page = staff_client.get(f"{NEW}?order={sale.number}").content.decode()
    assert "Outside the 30-day window" in page and "Only the owner can do this." in page
    assert "Save return" not in page and 'name="exception_reason"' not in page
    response = staff_client.post(NEW, new_data(sale))
    assert response.status_code == 409
    assert "Only the owner can return items outside the return window" in body(response)
    assert response["HX-Replace-Url"] == f"{NEW}?order={sale.number}"
    missing = owner_client.post(NEW, new_data(sale))
    assert missing.status_code == 422 and "Give the reason for the exception." in body(missing)
    assert not CustomerReturn.objects.exists()
    ok = owner_client.post(NEW, new_data(sale, exception_reason="Good customer"))
    assert ok.status_code == 303
    assert CustomerReturn.objects.get().outside_window


def test_a_product_that_cannot_be_returned_is_disabled_for_staff(
    staff_client, owner_client, variant, sale
):
    not_returnable(variant)
    field = f'name="qty_{line_of(sale).pk}"'
    for client, disabled in ((staff_client, True), (owner_client, False)):
        html = client.get(f"{NEW}?order={sale.number}").content.decode()
        tag = re.search(rf"<input[^>]*{field}[^>]*>", html).group(0)
        assert ("disabled" in tag) is disabled and "Not returnable" in html


@pytest.mark.parametrize(
    ("over", "text"),
    [
        ({"reason": ""}, "Choose a reason."),
        ({"reason": "nonsense"}, "Choose a reason."),
        ({"entry_key": "x"}, "The form is incomplete."),
    ],
)
def test_bad_input_is_422_and_nothing_is_saved(staff_client, sale, over, text):
    response = staff_client.post(NEW, new_data(sale, **over))
    assert response.status_code == 422 and text in body(response)
    assert not CustomerReturn.objects.exists()


def test_quantities_are_checked(staff_client, sale):
    line = line_of(sale).pk
    too_many = staff_client.post(NEW, new_data(sale, qty=4))
    assert too_many.status_code == 422 and "Only 3 can still be returned." in body(too_many)
    none = staff_client.post(NEW, new_data(sale, qty=0))
    assert none.status_code == 422 and "Choose at least one item" in body(none)
    junk = staff_client.post(NEW, new_data(sale, **{f"qty_{line}": "two"}))
    assert junk.status_code == 422 and "Enter a whole number." in body(junk)
    assert not CustomerReturn.objects.exists()


def test_a_counter_sale_with_tax_free_can_be_returned(owner_client, owner, staff, variant):
    order = counter_sale(owner, staff, variant)
    response = owner_client.post(NEW, new_data(order))
    assert response.status_code == 303
    assert CustomerReturn.objects.get().order_id == order.pk


# ---- approve, reject, receive, close ----------------------------------------------------------
def test_approve_and_a_stale_approve(owner_client, staff_client, staff, sale):
    ret, _ = make_return(sale, staff)
    html = owner_client.get(url(ret)).content.decode()
    assert f'action="{url(ret, "approve")}"' in html and ">Reject</a>" in html
    staff_html = staff_client.get(url(ret)).content.decode()
    assert "Waiting for the owner." in staff_html and ">Approve<" not in staff_html
    stale = owner_client.post(url(ret, "approve"), {"expected_status": "received"})
    assert stale.status_code == 409 and "This changed meanwhile" in body(stale)
    assert stale["HX-Replace-Url"] == url(ret)
    ok = owner_client.post(url(ret, "approve"), {"expected_status": "requested"})
    assert ok.status_code == 303 and ok["Location"] == url(ret)
    ret.refresh_from_db()
    assert ret.status == ReturnStatus.APPROVED


def test_reject_needs_a_reason(owner_client, staff, sale):
    ret, _ = make_return(sale, staff)
    path = url(ret, "reject")
    assert "The customer will read this." in owner_client.get(path).content.decode()
    empty = owner_client.post(path, {"reason": " ", "expected_status": "requested"})
    assert empty.status_code == 422 and "Give a reason." in empty.content.decode()
    stale = owner_client.post(path, {"reason": "Used", "expected_status": "approved"})
    assert stale.status_code == 409
    ok = owner_client.post(path, {"reason": "Used", "expected_status": "requested"})
    assert ok.status_code == 303
    ret.refresh_from_db()
    assert ret.status == ReturnStatus.REJECTED and ret.decision_reason == "Used"
    detail = body(owner_client.get(url(ret)))
    assert "Used" in detail and "is-bad" in detail and "r-actionbar" not in detail
    gone = owner_client.get(path)
    assert gone.status_code == 303 and gone["Location"] == url(ret)


def test_receive_and_check(staff_client, staff, owner_client, owner, sale):
    ret, _ = make_return(sale, owner, qty=2)
    line = line_id(ret)
    path = url(ret, "receive")
    form = staff_client.get(path).content.decode()
    assert re.search(rf'name="restock_{line}" value="2"', form)
    assert re.search(rf'name="damaged_{line}" value="0"', form)
    assert_clean(form)
    base = {"expected_status": "approved", "note": "one dented"}
    too_many = staff_client.post(path, {**base, f"restock_{line}": "2", f"damaged_{line}": "1"})
    assert too_many.status_code == 422 and "from 0 up to what was asked" in body(too_many)
    nothing = staff_client.post(path, {**base, f"restock_{line}": "0", f"damaged_{line}": "0"})
    assert nothing.status_code == 422 and "Nothing was received" in body(nothing)
    junk = staff_client.post(path, {**base, f"restock_{line}": "x", f"damaged_{line}": "0"})
    assert junk.status_code == 422
    data = {**base, f"restock_{line}": "1", f"damaged_{line}": "1"}
    stale = staff_client.post(path, {**data, "expected_status": "requested"})
    assert stale.status_code == 409 and "This changed meanwhile" in body(stale)
    ok = staff_client.post(path, data)
    assert ok.status_code == 303 and ok["Location"] == url(ret)
    ret.refresh_from_db()
    assert ret.status == ReturnStatus.RECEIVED and ret.staff_note == "one dented"
    again = staff_client.post(path, data, follow=True)
    assert "Already saved." in toasts(again)
    after = staff_client.get(path)
    assert after.status_code == 303


def test_receive_before_approval_is_409(staff_client, staff, sale):
    ret, _ = make_return(sale, staff)
    line = line_id(ret)
    data = {"expected_status": "requested", f"restock_{line}": "1", f"damaged_{line}": "0"}
    response = staff_client.post(url(ret, "receive"), data)
    assert response.status_code == 409
    assert "This status change is not allowed." in body(response)


def test_close_without_refund(owner_client, owner, sale):
    ret = received_return(sale, owner, qty=1)
    path = url(ret, "close")
    empty = owner_client.post(path, {"reason": "", "expected_status": "received"})
    assert empty.status_code == 422
    ok = owner_client.post(path, {"reason": "Exchanged", "expected_status": "received"})
    assert ok.status_code == 303
    ret.refresh_from_db()
    assert ret.status == ReturnStatus.CLOSED
    detail = body(owner_client.get(url(ret)))
    assert "Cost regained" in detail and "Exchanged" in detail
    order_page = body(owner_client.get(f"/portal/orders/{sale.number}/"))
    assert "Profit after returns" in order_page
    assert f"Return closed without refund · {ret.number}" in order_page


# ---- what each role sees ----------------------------------------------------------------------
def test_staff_detail_has_no_money_or_cost_and_the_owner_has_it(
    staff_client, owner_client, owner, sale
):
    ret = received_return(sale, owner, qty=2, damaged=1)
    staff_page = body(staff_client.get(url(ret)))
    assert "Paid €25.00 each" in staff_page and "Damaged 1" in staff_page
    for word in OWNER_ONLY:
        assert word not in staff_page, word
    assert "€50.00" not in staff_page  # the goods value
    assert url(ret, "refund") not in staff_page and url(ret, "close") not in staff_page
    assert "Waiting for the owner." in staff_page
    owner_page = body(owner_client.get(url(ret)))
    for word in ("Goods value", "Value <strong>", "Cost", "At risk (damaged)", "€50.00"):
        assert word in owner_page, word
    refund = re.findall(rf'<a[^>]*href="{url(ret, "refund")}"[^>]*>', owner_page)
    assert len(refund) == 2 and all('hx-boost="false"' in a for a in refund)
    assert_clean(owner_page)


# ---- list -------------------------------------------------------------------------------------
def test_list_filters_search_and_states(owner_client, staff_client, owner, staff, sale, variant2):
    empty = body(owner_client.get(BASE))
    assert "No returns yet" in empty
    waiting, _ = make_return(sale, staff)
    done = received_return(sale, owner, qty=1)
    owner_client.post(url(done, "close"), {"reason": "x", "expected_status": "received"})
    open_rows = body(owner_client.get(BASE))
    assert waiting.number in open_rows and done.number not in open_rows
    # the state cards count with the search: open 1 (to approve 1), done 1, all 2
    card = r'class="s-stat is-(\w+)[^"]*".*?<strong class="s-stat-n">(\d+)<'
    cards = dict(re.findall(card, open_rows, re.S))
    assert cards == {
        "open": "1",
        "approve": "1",
        "receive": "0",
        "refund": "0",
        "done": "1",
        "all": "2",
    }
    assert done.number in body(owner_client.get(f"{BASE}?status=done"))
    assert waiting.number in body(owner_client.get(f"{BASE}?status=approve"))
    assert waiting.number not in body(owner_client.get(f"{BASE}?status=receive"))
    everything = body(owner_client.get(f"{BASE}?status=all&q={sale.number}"))
    assert waiting.number in everything and done.number in everything
    only = body(owner_client.get(f"{BASE}?status=all&q={done.number.lower()}"))
    assert done.number in only and waiting.number not in only
    nothing = body(owner_client.get(f"{BASE}?q=zzz"))
    assert "No returns match" in nothing and ">Clear</a>" in nothing
    assert "Refund</span>" in open_rows
    assert "Refund</span>" not in body(staff_client.get(BASE))


def test_list_channel_tabs_and_customer(staff_client, owner, staff, sale, variant2):
    Order.objects.filter(pk=sale.pk).update(name="Lucia <b>Bianchi", phone="+39 333 444 5566")
    counter = counter_sale(owner, staff, variant2, qty=2)
    online, _ = make_return(sale, staff)
    shop, _ = make_return(counter, staff)
    both = body(staff_client.get(BASE))
    assert online.number in both and shop.number in both
    assert "Lucia &lt;b&gt;Bianchi" in both and "Walk-in customer" in both
    page = body(staff_client.get(f"{BASE}?ch=store"))
    assert shop.number in page and online.number not in page
    # the tab, the search and the state travel together; the cards count the tab only
    assert 'name="ch" value="store"' in page and "status=all&amp;ch=store" in page
    assert re.search(r'is-all.*?s-stat-n">1<', page, re.S)
    page = body(staff_client.get(f"{BASE}?ch=online"))
    assert online.number in page and shop.number not in page
    for q in ("bianchi", "3334445566"):
        page = body(staff_client.get(BASE, {"q": q}))
        assert online.number in page and shop.number not in page, q
    assert "No returns match" in body(staff_client.get(f"{BASE}?ch=store&q=bianchi"))
    assert shop.number in body(staff_client.get(f"{BASE}?ch=zzz"))  # unknown: all


def test_list_pager(owner_client, owner, staff, variant):
    order = counter_sale(owner, staff, variant, qty=30)
    for _ in range(26):
        make_return(order, owner)
    row = 'class="s-link s-plink r-row"'
    first = body(owner_client.get(BASE))
    assert first.count(row) == 25 and "p-pager" in first and "page=2" in first
    assert body(owner_client.get(f"{BASE}?page=2")).count(row) == 1


def test_query_counts_do_not_grow(owner_client, staff_client, owner, staff, variant):
    order = counter_sale(owner, staff, variant, qty=8)

    def count(client, path: str) -> int:
        with CaptureQueriesContext(connection) as ctx:
            assert client.get(path).status_code == 200
        return len(ctx.captured_queries)

    ret = received_return(order, owner, qty=1)
    one = {
        (who, path): count(client, path)
        for who, client in (("owner", owner_client), ("staff", staff_client))
        for path in (BASE, url(ret))
    }
    for _ in range(4):
        received_return(order, owner, qty=1)
    for (who, path), before in one.items():
        client = owner_client if who == "owner" else staff_client
        assert count(client, path) == before, (who, path)
    # session, user, the portal shell's reads, the pager's count, one page query and the state
    # cards' counts (one aggregate)
    assert one["staff", BASE] <= 8 and one["owner", BASE] <= 8
    assert one["staff", url(ret)] <= 8 and one["owner", url(ret)] <= 14


# ---- the order page ---------------------------------------------------------------------------
def test_order_page_card_and_timeline(staff_client, staff, sale):
    before = body(staff_client.get(f"/portal/orders/{sale.number}/"))
    assert 'id="returns"' in before and f'href="{NEW}?order={sale.number}"' in before
    ret, _ = make_return(sale, staff)
    after = body(staff_client.get(f"/portal/orders/{sale.number}/"))
    assert f'href="{url(ret)}"' in after
    assert f"Return requested · {ret.number}" in after
    assert OrderEvent.objects.filter(order=sale, type="return_requested").exists()


def test_activity_log_names_the_return_actions(owner_client, staff, sale):
    make_return(sale, staff)
    assert ActivityLog.objects.filter(action="order.return_created").exists()
    assert "Return recorded" in body(owner_client.get("/portal/activity-log/"))


# ---- the setting ------------------------------------------------------------------------------
def test_return_window_setting_saves_and_shows_in_history(owner_client):
    reauth(owner_client)
    path = "/portal/settings-payments/"
    html = owner_client.get(path).content.decode()
    assert 'name="return_window_days"' in html
    stamp = re.search(r'name="loaded_at"[^>]*value="([^"]*)"', html).group(1)
    row = ShopSettings.objects.get()
    data = {
        "loaded_at": stamp,
        "manual_confirm_enabled": "on" if row.manual_confirm_enabled else "",
        "deposit_pct": str(row.deposit_pct),
        "deposit_min": f"{row.deposit_min:.2f}",
        "deposit_full_below": f"{row.deposit_full_below:.2f}",
        "pay_later_limit": f"{row.pay_later_limit:.2f}",
        "cod_caps": "",
        "ab_expiry_minutes": row.ab_expiry_minutes,
        "c_expiry_hours": row.c_expiry_hours,
        "max_open_unpaid": row.max_open_unpaid,
        "max_line_qty": row.max_line_qty,
        "max_order_units": row.max_order_units,
        "refused_deposit_default": row.refused_deposit_default,
        "tax_free_min": f"{row.tax_free_min:.2f}",
        "tax_free_operators": "\n".join(row.tax_free_operators),
        "return_window_days": "366",
    }
    bad = owner_client.post(path, data)
    assert bad.status_code == 422
    ok = owner_client.post(path, {**data, "return_window_days": "45"})
    assert ok.status_code == 302, ok.content.decode()[-3000:]
    assert ShopSettings.objects.get().return_window_days == 45
    history = owner_client.get("/portal/settings-payments/history/").content.decode()
    assert "Return window (days): 30 → 45" in history


@pytest.mark.parametrize(
    ("reason", "back", "bad"), [("damaged", "0", "2"), ("changed_mind", "2", "0")]
)
def test_receive_defaults_follow_the_reason(owner_client, owner, sale, reason, back, bad):
    ret, _ = make_return(sale, owner, qty=2, reason=reason)
    html = body(owner_client.get(url(ret, "receive")))
    pk = line_id(ret)
    for name, value in ((f"restock_{pk}", back), (f"damaged_{pk}", bad)):
        assert re.search(rf'name="{name}" value="{value}"', html)


# ---- few entries (owner 2026-12-31) -------------------------------------------------------------
def picks(html: str) -> list[str]:
    return re.findall(r'class="r-sale" href="[^"]*order=([^"]+)"', html)


def test_new_return_lists_the_recent_sales(staff_client, owner_client, owner, staff, sale, variant):
    counter = counter_sale(owner, staff, variant, qty=2)
    assert set(picks(body(staff_client.get(NEW)))) == {sale.number, counter.number}
    late(sale)
    assert picks(body(staff_client.get(NEW))) == [counter.number]  # the window is over
    make_return(counter, owner, qty=2)
    page = body(staff_client.get(NEW))
    assert picks(page) == [] and "No recent sale can be returned." in page


def test_typing_finds_a_sale_by_number_name_phone_or_product(staff_client, sale):
    Order.objects.filter(pk=sale.pk).update(name="Lucia Bianchi", phone="+39 333 444 5566")
    late(sale)  # a search also finds what is outside the window, and says so
    for q in (sale.number[-4:], "bianchi", "3334445566", line_of(sale).sku.lower()):
        response = staff_client.get(LINES, {"order": q}, **HX)
        html = response.content.decode()
        assert picks(html) == [sale.number], q
        assert "Late" in html and response["HX-Replace-Url"] == NEW  # no name in the address


def test_a_search_never_offers_an_order_that_is_not_delivered(staff_client, sale):
    Order.objects.filter(pk=sale.pk).update(status="cancelled")
    html = staff_client.get(LINES, {"order": sale.number}, **HX).content.decode()
    assert picks(html) == [] and "No delivered order with this number." in html


def test_one_product_starts_with_one_piece(staff_client, owner, staff, sale, variant):
    field = rf'name="qty_{line_of(sale).pk}" value="(\d+)"'
    assert re.search(field, body(staff_client.get(f"{NEW}?order={sale.number}"))).group(1) == "1"


def test_save_and_check_goes_on_to_the_goods_for_the_owner_only(owner_client, staff_client, sale):
    response = owner_client.post(NEW, new_data(sale, next="receive"))
    ret = CustomerReturn.objects.get()
    assert response["Location"] == url(ret, "receive")
    response = staff_client.post(NEW, new_data(sale, next="receive"))
    assert response["Location"] == url(CustomerReturn.objects.latest("pk"))  # waits for approval


def test_save_and_refund_opens_the_refund_page_for_the_owner_only(
    owner_client, staff_client, owner, sale
):
    for client, step in ((owner_client, "refund"), (staff_client, "")):
        ret, _ = make_return(sale, owner)
        line = line_id(ret)
        data = {"expected_status": "approved", f"restock_{line}": "1", f"damaged_{line}": "0"}
        response = client.post(url(ret, "receive"), {**data, "next": "refund"})
        assert response.status_code == 303 and response["Location"] == url(ret, step)
        ret.refresh_from_db()
        assert ret.status == ReturnStatus.RECEIVED


def test_save_and_refund_from_a_boosted_form_loads_the_money_page_once(owner_client, owner, sale):
    ret, _ = make_return(sale, owner)
    line = line_id(ret)
    data = {"expected_status": "approved", f"restock_{line}": "1", f"damaged_{line}": "0"}
    path = url(ret, "receive")
    response = owner_client.post(path, {**data, "next": "refund"}, **HX, HTTP_HX_BOOSTED="true")
    assert response.status_code == 204 and response["HX-Redirect"] == url(ret, "refund")


def test_reject_in_the_dialog(owner_client, staff, sale):
    ret, _ = make_return(sale, staff)
    path = f"{url(ret, 'reject')}?modal=1"
    form = owner_client.get(path, **HX).content.decode()
    assert "<html" not in form and "pe-dlg-form" in form
    empty = owner_client.post(path, {"reason": "", "expected_status": "requested"}, **HX)
    assert empty.status_code == 422 and "Give a reason." in empty.content.decode()
    ok = owner_client.post(path, {"reason": "Used", "expected_status": "requested"}, **HX)
    assert ok.status_code == 204 and url(ret) in ok["HX-Location"]
    ret.refresh_from_db()
    assert ret.status == ReturnStatus.REJECTED
    late_click = owner_client.post(path, {"reason": "x", "expected_status": "requested"}, **HX)
    assert late_click.status_code == 204 and url(ret) in late_click["HX-Location"]


def test_the_sales_list_costs_the_same_for_one_and_many(staff_client, owner, staff, variant):
    counter_sale(owner, staff, variant)
    with CaptureQueriesContext(connection) as one:
        staff_client.get(NEW)
    for _ in range(4):
        counter_sale(owner, staff, variant)
    with CaptureQueriesContext(connection) as many:
        assert len(picks(body(staff_client.get(NEW)))) == 5
    assert len(many) == len(one)
