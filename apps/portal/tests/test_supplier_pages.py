"""Supplier screens: list, new, edit, owner deactivate, quick add in the purchase form
(plan-004 Build A: V1, V13, F2, T10)."""

import json
import re
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.stock.models import Supplier

from .stock_fixtures import *  # noqa: F403
from .stock_fixtures import COST, age

pytestmark = pytest.mark.django_db

LIST = "/portal/suppliers/"
NEW = "/portal/suppliers/new/"
QUICK = "/portal/suppliers/quick/"


def page(s) -> str:
    return f"/portal/suppliers/{s.pk}/"


def stamp(client, url) -> str:
    html = client.get(url).content.decode()
    match = re.search(r'name="loaded_at"[^>]*value="([^"]+)"', html) or re.search(
        r'value="([^"]+)"[^>]*name="loaded_at"', html
    )
    assert match
    return match.group(1)


def fields(s, **over) -> dict:
    data = {
        "name": s.name,
        "phone": s.phone,
        "email": s.email,
        "vat_no": s.vat_no,
        "notes": s.notes,
    }
    data.update(over)
    return data


# ---- V1 role matrix -----------------------------------------------------------------------------


@pytest.mark.parametrize("path", [LIST, NEW, "/portal/suppliers/1/"])
def test_anonymous_redirects_and_customer_refused(client, customer_client, path):
    response = client.get(path)
    assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    assert customer_client.get(path).status_code == 403


def test_post_routes_gate_roles(client, customer_client, staff_client, supplier):
    for url in (NEW, QUICK, f"/portal/suppliers/{supplier.pk}/active/"):
        assert client.post(url, {}).status_code == 302
        assert customer_client.post(url, {}).status_code == 403
    assert (
        staff_client.post(f"/portal/suppliers/{supplier.pk}/active/", {"active": "0"}).status_code
        == 403
    )
    supplier.refresh_from_db()
    assert supplier.active is True
    assert staff_client.get(QUICK).status_code == 405


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_list_opens_for_both_roles(request, who, supplier):
    client = request.getfixturevalue(who)
    html = client.get(LIST).content.decode()
    assert "Fiorita Srl" in html and "0 purchases" in html
    assert client.get(NEW).status_code == 200


def test_list_empty_state(owner_client):
    assert "No suppliers yet" in owner_client.get(LIST).content.decode()


# ---- list ---------------------------------------------------------------------------------------


def test_inactive_filter_is_owner_only(owner, owner_client, staff_client, supplier):
    Supplier.objects.create(name="Vecchio", active=False, created_by=owner)
    assert "Vecchio" not in owner_client.get(LIST).content.decode()
    mine = owner_client.get(LIST, {"show": "inactive"}).content.decode()
    assert "Vecchio" in mine and "Inactive" in mine and "Fiorita Srl" not in mine
    assert "Vecchio" in owner_client.get(LIST, {"inactive": "1"}).content.decode()  # old link
    theirs = staff_client.get(LIST, {"show": "inactive"}).content.decode()
    assert "Vecchio" not in theirs and "Fiorita Srl" in theirs  # unknown value: the default list


def test_list_search_counts_and_last_purchase(owner, owner_client, supplier, variant, receive):
    receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    html = owner_client.get(LIST, {"q": "fior"}).content.decode()
    assert "1 purchase" in html and "last " in html
    assert "Nothing matches" in owner_client.get(LIST, {"q": "zzzz"}).content.decode()
    assert "tel:" not in html  # the phone is shown as text on the list


def test_list_pager_and_scroll_window(owner, owner_client):
    for i in range(23):
        Supplier.objects.create(name=f"Fornitore {i:02d}", created_by=owner)
    html = owner_client.get(LIST).content.decode()
    assert (
        "1\u201320 of 23" in html
        and "data-scroll-window" in html
        and 'data-items="#s-rows"' in html
    )
    owner_client.post(
        "/portal/stock/per-page/", {"key": "suppliers", "per_page": "30", "next": LIST}
    )
    assert "1\u201323 of 23" in owner_client.get(LIST).content.decode()


# ---- new ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_create_supplier(request, who):
    client = request.getfixturevalue(who)
    response = client.post(
        NEW, {"name": "Nuovo Srl", "phone": "+39 06 555", "email": "A@B.IT", "vat_no": "it 123.45"}
    )
    assert response.status_code == 302 and response["Location"] == LIST
    s = Supplier.objects.get()
    assert (s.name, s.email, s.vat_no) == ("Nuovo Srl", "a@b.it", "IT12345")
    assert "Supplier added." in client.get(LIST).content.decode()
    assert ActivityLog.objects.filter(action="stock.supplier_created").count() == 1


def test_create_duplicate_name_is_422_next_to_the_field(owner_client, supplier):
    response = owner_client.post(NEW, {"name": "FIORITA srl"})
    assert response.status_code == 422
    html = response.content.decode()
    assert "already exists" in html and 'value="FIORITA srl"' in html and "has-error" in html
    assert Supplier.objects.count() == 1


def test_create_blank_and_bad_fields(owner_client):
    assert owner_client.post(NEW, {"name": ""}).status_code == 422
    assert owner_client.post(NEW, {"name": "X", "email": "nope"}).status_code == 422
    assert owner_client.post(NEW, {"name": "X", "vat_no": "!!"}).status_code == 422
    assert not Supplier.objects.exists()


# ---- new, in the dialog on the list (owner 2026-12-22) ------------------------------------------

HX = {"HTTP_HX_REQUEST": "true"}


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_list_holds_the_new_supplier_dialog(request, who):
    html = request.getfixturevalue(who).get(LIST).content.decode()
    # the button opens the dialog in place (not boosted); its href is the page (new tab, no JS)
    assert 'data-dialog="supplier-new"' in html and 'hx-boost="false"' in html
    assert f'href="{NEW}"' in html
    box = html[html.index('id="supplier-new"') :]
    assert "data-dialog-box" in box[:400] and " hidden" in box[:400]
    assert 'name="in_dialog" value="1"' in box and 'id="sn_name"' in box
    assert "data-dialog-focus" in box


def test_dialog_error_comes_back_as_the_open_dialog(owner_client, supplier):
    response = owner_client.post(NEW, {"in_dialog": "1", "name": "FIORITA srl"}, **HX)
    assert response.status_code == 422
    html = response.content.decode()
    assert "<html" not in html and html.count('id="supplier-new"') == 1
    assert "already exists" in html and 'value="FIORITA srl"' in html and "is-again" in html
    assert " hidden" not in html[: html.index("data-dialog-box") + 40]
    assert "autofocus" in html  # the box to fix takes the focus
    assert Supplier.objects.count() == 1
    blank = owner_client.post(NEW, {"in_dialog": "1", "name": ""}, **HX)
    assert blank.status_code == 422 and "This field is required." in blank.content.decode()


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_dialog_save_moves_to_the_list_without_a_reload(request, who):
    client = request.getfixturevalue(who)
    data = {"in_dialog": "1", "name": "Nuovo Srl", "phone": "+39 06 555"}
    response = client.post(NEW, data, **HX)
    assert response.status_code == 204
    assert json.loads(response["HX-Location"]) == {"path": LIST, "target": "body"}
    assert Supplier.objects.get().name == "Nuovo Srl"
    assert "Supplier added." in client.get(LIST).content.decode()


def test_dialog_field_without_htmx_falls_back_to_the_page(owner_client):
    # no HX-Request header (no JS): the plain page flow, whatever the hidden field says
    page = owner_client.post(NEW, {"in_dialog": "1", "name": ""})
    assert page.status_code == 422 and page.content.decode().count("<html") == 1
    response = owner_client.post(NEW, {"in_dialog": "1", "name": "Altro Srl"})
    assert response.status_code == 302 and response["Location"] == LIST


# ---- edit ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_edit_supplier(request, who, supplier):
    client = request.getfixturevalue(who)
    data = fields(supplier, phone="+39 02 999", loaded_at=stamp(client, page(supplier)))
    response = client.post(page(supplier), data)
    assert response.status_code == 302
    supplier.refresh_from_db()
    assert supplier.phone == "+3902999"
    log = ActivityLog.objects.get(action="stock.supplier_updated")
    assert log.data == {"fields": ["phone"]}  # field names only, never values


def test_edit_nothing_changed(owner_client, supplier):
    data = fields(supplier, loaded_at=stamp(owner_client, page(supplier)))
    response = owner_client.post(page(supplier), data)
    assert response.status_code == 302 and response["Location"] == page(supplier)
    assert "Nothing changed." in owner_client.get(page(supplier)).content.decode()
    assert not ActivityLog.objects.filter(action="stock.supplier_updated").exists()


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_supplier_page_opens_in_view_mode(request, who, owner, supplier):
    """Owner 2026-12-22: the data is shown; the header's Edit opens the form in place."""
    Supplier.objects.filter(pk=supplier.pk).update(phone="+390655512", email="ordini@fiorita.it")
    html = request.getfixturevalue(who).get(page(supplier)).content.decode()
    assert "data-sup-page" in html and "is-editing" not in html
    assert "data-sup-edit" in html and 'class="s-supinfo"' in html
    assert 'href="tel:+390655512"' in html and 'href="mailto:ordini@fiorita.it"' in html
    assert "data-sup-cancel" in html  # Cancel puts the saved values back without a request
    # the form is in the page, hidden until Edit
    assert re.search(r'<div class="s-supfields" data-edit-only>', html)
    assert 'name="name"' in html


def test_edit_save_returns_to_the_supplier_page(owner_client, supplier):
    loaded = stamp(owner_client, page(supplier))
    data = fields(supplier, notes="Consegna il lunedì", loaded_at=loaded)
    response = owner_client.post(page(supplier), data)
    assert response.status_code == 302 and response["Location"] == page(supplier)
    html = owner_client.get(page(supplier)).content.decode()
    assert "Saved." in html and "Consegna il lunedì" in html and "is-editing" not in html


def test_edit_error_comes_back_open_with_a_cancel_link(owner_client, owner, supplier):
    other = Supplier.objects.create(name="Altro", created_by=owner)
    data = fields(other, name="fiorita srl", loaded_at=stamp(owner_client, page(other)))
    response = owner_client.post(page(other), data)
    assert response.status_code == 422
    html = response.content.decode()
    assert "s-supedit is-editing" in html
    # Cancel loads the saved values again (the typed ones are in the boxes)
    acts = html.split('class="s-supnew-acts s-supedit-acts"')[1].split("</div>")[0]
    assert f'href="{page(other)}"' in acts and "data-sup-cancel" not in acts


def test_edit_stale_is_409_and_keeps_typed_values(owner_client, supplier):
    data = fields(supplier, notes="typed note", loaded_at=stamp(owner_client, page(supplier)))
    Supplier.objects.get(pk=supplier.pk).save()
    response = owner_client.post(page(supplier), data)
    assert response.status_code == 409
    html = response.content.decode()
    assert "changed by someone else" in html and "typed note" in html
    assert "Reload the latest version" in html


def test_edit_duplicate_422_and_unknown_404(owner_client, owner, supplier):
    other = Supplier.objects.create(name="Altro", created_by=owner)
    data = fields(other, name="fiorita srl", loaded_at=stamp(owner_client, page(other)))
    assert owner_client.post(page(other), data).status_code == 422
    assert owner_client.get("/portal/suppliers/999999/").status_code == 404
    assert owner_client.post(
        "/portal/suppliers/999999/", {"name": "x", "loaded_at": "x"}
    ).status_code in (
        404,
        422,
    )


def test_edit_bad_stamp_is_422(owner_client, supplier):
    data = fields(supplier, name="Changed", loaded_at="garbage")
    assert owner_client.post(page(supplier), data).status_code == 422


def test_owner_sees_status_section_staff_does_not(owner_client, staff_client, supplier):
    assert "Deactivate supplier" in owner_client.get(page(supplier)).content.decode()
    assert "Deactivate supplier" not in staff_client.get(page(supplier)).content.decode()


def test_owner_deactivates_and_reactivates(owner_client, supplier):
    url = f"/portal/suppliers/{supplier.pk}/active/"
    assert owner_client.post(url, {"active": "0"}).status_code == 302
    supplier.refresh_from_db()
    assert supplier.active is False
    html = owner_client.get(page(supplier)).content.decode()
    assert "Reactivate supplier" in html and "Inactive" in html
    owner_client.post(url, {"active": "1"})
    supplier.refresh_from_db()
    assert supplier.active is True
    assert owner_client.post("/portal/suppliers/999999/active/", {"active": "0"}).status_code == 404


def test_recent_purchases_money_follows_the_d3_rule(
    owner, staff, owner_client, staff_client, supplier, variant, receive
):
    mine = receive(staff, (variant, 2, COST), supplier_id=supplier.pk)
    receive(owner, (variant, 1, "88.88"), supplier_id=supplier.pk)
    html = owner_client.get(page(supplier)).content.decode()
    assert "€34.62" in html and "€88.88" in html
    html = staff_client.get(page(supplier)).content.decode()
    assert "€34.62" in html and "88.88" not in html
    age(mine, 30)
    html = staff_client.get(page(supplier)).content.decode()
    assert "€" not in html and "2 pcs" in html


# ---- quick add ----------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_quick_add_returns_the_field_with_the_new_supplier_selected(request, who, supplier):
    client = request.getfixturevalue(who)
    response = client.post(QUICK, {"name": "Rapido Srl", "supplier": str(supplier.pk)})
    assert response.status_code == 200
    html = response.content.decode()
    new = Supplier.objects.get(name="Rapido Srl")
    assert re.search(rf'<option value="{new.pk}" selected>Rapido Srl', html)
    assert 'id="supplier-field"' in html
    assert 'id="supplier-quick"' in html and 'hx-swap-oob="true"' in html
    assert re.search(r'id="supplier-quick"[^>]*\shidden', html)


def test_quick_add_is_idempotent_for_an_existing_name(owner_client, supplier):
    response = owner_client.post(QUICK, {"name": "fiorita srl"})
    assert response.status_code == 200
    assert Supplier.objects.count() == 1
    assert re.search(rf'<option value="{supplier.pk}" selected>', response.content.decode())


def test_quick_add_errors_reopen_the_sheet_and_keep_the_selection(owner_client, supplier, owner):
    response = owner_client.post(QUICK, {"name": "", "supplier": str(supplier.pk)})
    assert response.status_code == 422
    html = response.content.decode()
    assert not re.search(r'id="supplier-quick"[^>]*\shidden', html)
    assert re.search(rf'<option value="{supplier.pk}" selected>', html)
    Supplier.objects.create(name="Spento", active=False, created_by=owner)
    response = owner_client.post(QUICK, {"name": "spento"})
    assert response.status_code == 422 and "deactivated supplier" in response.content.decode()
    assert Supplier.objects.count() == 2


def test_failed_quick_add_keeps_the_deactivated_supplier_of_the_purchase(
    owner, owner_client, staff_client, variant, receive, supplier
):
    from apps.stock.services.suppliers import set_supplier_active

    receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    set_supplier_active(supplier.pk, False, actor=owner)
    for client in (owner_client, staff_client):
        response = client.post(QUICK, {"name": "", "supplier": str(supplier.pk)})
        assert response.status_code == 422
        assert re.search(rf'<option value="{supplier.pk}" selected>', response.content.decode())
    other = Supplier.objects.create(name="Mai usato", active=False, created_by=owner)
    html = staff_client.post(QUICK, {"name": "", "supplier": str(other.pk)}).content.decode()
    assert "Mai usato" not in html  # an inactive supplier with no purchase is never offered


def test_staff_cannot_open_or_edit_an_inactive_supplier(
    owner, owner_client, staff_client, supplier
):
    from apps.stock.services.suppliers import set_supplier_active

    stamp_value = stamp(owner_client, page(supplier))
    set_supplier_active(supplier.pk, False, actor=owner)
    assert staff_client.get(page(supplier)).status_code == 404
    response = staff_client.post(
        page(supplier), {**fields(supplier, name="Changed"), "loaded_at": stamp_value}
    )
    assert response.status_code == 404
    assert owner_client.get(page(supplier)).status_code == 200
    supplier.refresh_from_db()
    assert supplier.name == "Fiorita Srl"


def test_quick_add_form_posts_with_htmx_and_includes_the_choice(owner_client):
    html = owner_client.get("/portal/purchases/new/").content.decode()
    assert 'hx-post="/portal/suppliers/quick/"' in html
    assert 'hx-target="#supplier-field"' in html and 'hx-include="#supplier-select"' in html


# ---- T10, CSP, query caps -----------------------------------------------------------------------


@pytest.mark.usefixtures("strict_templates")
def test_pages_have_no_invalid(owner_client, staff_client, supplier, variant, owner, receive):
    receive(owner, (variant, 2, COST), supplier_id=supplier.pk)
    for client in (owner_client, staff_client):
        for path in (LIST, NEW, page(supplier)):
            assert "INVALID" not in client.get(path).content.decode(), path
        for response in (
            client.post(NEW, {"name": ""}),
            client.post(QUICK, {"name": ""}),
            client.post(QUICK, {"name": "Zeta"}),
        ):
            assert "INVALID" not in response.content.decode()
    assert COST not in staff_client.get(page(supplier)).content.decode()


def test_no_inline_script_or_style(owner_client, supplier):
    for path in (LIST, NEW, page(supplier)):
        html = owner_client.get(path).content.decode()
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.I), path
        assert not re.search(r"<[a-z][^>]*\sstyle=", html, re.I), path
        assert "hx-on" not in html


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_query_counts_do_not_grow(request, who, owner, supplier, variant, receive):
    client = request.getfixturevalue(who)
    receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)

    def counts():
        out = []
        for path in (LIST, page(supplier), NEW):
            with CaptureQueriesContext(connection) as ctx:
                assert client.get(path).status_code == 200
            out.append(len(ctx))
        return out

    small = counts()
    for i in range(8):
        extra = Supplier.objects.create(name=f"Extra {i}", created_by=owner)
        receive(owner, (variant, 1, "1.00"), supplier_id=extra.pk)
        receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    assert counts() == small
    # plan-020: the owner's supplier page also reads Due, Credit and the payments (3 more queries,
    # constant); the number must stay constant, which `counts() == small` pins
    assert max(small) <= 16


# ---- list cards, filters and the owner's money --------------------------------------------------


def _pay_credit(owner, supplier, amount: str):
    import uuid

    from apps.stock.services.supplier_payments import pay_supplier

    pay_supplier(
        supplier.pk,
        actor=owner,
        amount=Decimal(amount),
        allocations=[],
        entry_key=uuid.uuid4(),
        paid_on=timezone.localdate(),
        method="cash",
        reference="",
    )


@pytest.fixture
def money_suppliers(owner, variant, receive, supplier):
    """Fiorita owes 10.00; Bianchi is paid up with 5.00 credit; Verdi has no purchase."""
    receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)
    bianchi = Supplier.objects.create(name="Bianchi", email="b@x.it", created_by=owner)
    _pay_credit(owner, bianchi, "5.00")
    verdi = Supplier.objects.create(name="Verdi", created_by=owner)
    return supplier, bianchi, verdi


def _chip(html: str, key: str) -> str:
    match = re.search(rf'<a class="s-stat is-{key}\b[^>]*>(.*?)</a>', html, re.S)
    assert match, key
    return " ".join(re.sub(r"<[^>]+>", " ", match.group(1)).split())


def test_owner_cards_count_and_filter(owner_client, money_suppliers):
    html = owner_client.get(LIST).content.decode()
    assert "Owed to suppliers" in html and "€10.00" in html
    assert _chip(html, "all").endswith("3")
    assert _chip(html, "due") == "Due €10.00 1"
    assert _chip(html, "credit") == "Credit €5.00 1"
    assert _chip(html, "month").endswith("1") and _chip(html, "inactive").endswith("0")
    due = owner_client.get(LIST, {"show": "due"}).content.decode()
    assert "Fiorita Srl" in due and "Bianchi" not in due and "Verdi" not in due
    assert "s-suprow is-due" in due and "€10.00" in due
    credit = owner_client.get(LIST, {"show": "credit"}).content.decode()
    assert "Bianchi" in credit and "Fiorita" not in credit and "€5.00" in credit
    month = owner_client.get(LIST, {"show": "month"}).content.decode()
    assert "Fiorita Srl" in month and "Verdi" not in month
    # the cards follow the search
    html = owner_client.get(LIST, {"q": "b@x.it"}).content.decode()
    assert "Bianchi" in html and "Verdi" not in html
    assert _chip(html, "all").endswith("1") and _chip(html, "due").endswith("0")


def test_search_covers_email_and_vat(owner, owner_client):
    Supplier.objects.create(name="Alfa", vat_no="IT999", email="zz@q.it", created_by=owner)
    Supplier.objects.create(name="Beta", created_by=owner)
    assert "Alfa" in owner_client.get(LIST, {"q": "it999"}).content.decode()
    html = owner_client.get(LIST, {"q": "zz@"}).content.decode()
    assert "Alfa" in html and "Beta" not in html


def test_staff_never_get_supplier_money(staff_client, money_suppliers):
    html = staff_client.get(LIST).content.decode()
    assert "€" not in html and "Owed to suppliers" not in html
    assert "s-supdue" not in html and "s-supcred" not in html
    assert "Credit" not in html and "Inactive" not in html
    assert _chip(html, "all").endswith("3") and _chip(html, "month").endswith("1")
    for show in ("due", "credit"):  # owner-only values fall back to the default list
        again = staff_client.get(LIST, {"show": show}).content.decode()
        assert "Verdi" in again and "€" not in again


def test_list_query_count_is_fixed_for_many_suppliers(owner, owner_client, money_suppliers):
    def count() -> int:
        with CaptureQueriesContext(connection) as ctx:
            assert owner_client.get(LIST).status_code == 200
        return len(ctx)

    small = count()
    for i in range(10):
        Supplier.objects.create(name=f"Many {i}", created_by=owner)
    assert count() == small


# ---- the supplier page --------------------------------------------------------------------------


def test_page_owner_balance_card_and_selectors(owner_client, money_suppliers):
    supplier, bianchi, _verdi = money_suppliers
    html = owner_client.get(page(supplier)).content.decode()
    assert 'class="s-supbar-pills"' in html and "Due €10.00" in html
    assert re.search(r'class="[^"]*s-supbar-btn[^"]*" href="[^"]*/pay/"', html)
    assert "Balance" in html and 'id="supplier-form"' in html and 'id="payments"' in html
    assert f"/portal/purchases/new/?supplier={supplier.pk}" in html
    assert "Record refund" not in html  # no credit
    credit = owner_client.get(page(bianchi)).content.decode()
    assert "Credit €5.00" in credit and "/refund/" in credit


def test_page_recent_purchase_shows_number_and_the_due_mark(
    owner, staff, owner_client, staff_client, supplier, variant, receive
):
    p = receive(staff, (variant, 2, COST), supplier_id=supplier.pk)
    for client in (owner_client, staff_client):
        html = client.get(page(supplier)).content.decode()
        assert p.number in html and "s-surow is-due" in html
    age(p, 30)
    html = staff_client.get(page(supplier)).content.decode()
    assert "€" not in html and p.number in html and ">Due<" in html


def test_staff_page_has_no_money_cards(staff_client, money_suppliers):
    supplier = money_suppliers[0]
    html = staff_client.get(page(supplier)).content.decode()
    assert "s-supbar-pills" not in html and "Balance" not in html
    assert 'id="payments"' not in html and "/payments/" not in html
    assert "Deactivate supplier" not in html and 'id="supplier-form"' in html
    assert "€10" not in html and "€" not in html


def test_new_supplier_page_has_only_details(owner_client):
    html = owner_client.get(NEW).content.decode()
    assert "Supplier details" in html and "Balance" not in html and 'id="payments"' not in html
    # the intro badge (initials while typing), icon fields and a Save at the foot of the card
    assert "data-sup-initials" in html and "s-ifld" in html and "s-supnew-save" in html
