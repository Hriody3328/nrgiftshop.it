"""Purchase screens: list, new, find / line fragments, detail, edit, void (plan-004 Build A:
V1-V6, V10, V13, T10, M4)."""

import re
import uuid
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.portal.stock import texts
from apps.stock.errors import Msg
from apps.stock.models import Purchase, StockLot, StockMovement, Supplier, VariantStock

from .stock_fixtures import *  # noqa: F403
from .stock_fixtures import COST, COST_B, age

pytestmark = pytest.mark.django_db

NEW = "/portal/purchases/new/"
LIST = "/portal/purchases/"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)


def detail(p) -> str:
    return f"/portal/purchases/{p.pk}/"


def edit(p) -> str:
    return f"/portal/purchases/{p.pk}/edit/"


def void(p) -> str:
    return f"/portal/purchases/{p.pk}/void/"


def new_post(rows, **over) -> dict:
    """What the new-purchase form posts: rows are (variant, qty, rate) triples."""
    data = {
        "entry_key": str(uuid.uuid4()),
        "rates_include_vat": "1",
        "supplier": "",
        "date": timezone.localdate().isoformat(),
        "invoice_ref": "",
        "note": "",
        "variant[]": [str(v.pk) for v, _q, _c in rows],
        "qty[]": [str(q) for _v, q, _c in rows],
        "unit_cost[]": [str(c) for _v, _q, c in rows],
    }
    data.update(over)
    return data


def loaded_at(client, url) -> str:
    html = client.get(url).content.decode()
    match = re.search(r'name="loaded_at"[^>]*value="([^"]+)"', html) or re.search(
        r'value="([^"]+)"[^>]*name="loaded_at"', html
    )
    assert match, html[:500]
    return match.group(1)


def edit_post(client, p, rows, **over) -> dict:
    """The edit form as posted: rows are (line_id | '', variant, qty, rate, remove) tuples."""
    data = {
        "loaded_at": loaded_at(client, edit(p)),
        "supplier": str(p.supplier_id or ""),
        "date": p.date.isoformat(),
        "invoice_ref": p.invoice_ref,
        "note": p.note,
        "line_id[]": [str(r[0]) for r in rows],
        "variant[]": [str(r[1].pk if hasattr(r[1], "pk") else r[1]) for r in rows],
        "qty[]": [str(r[2]) for r in rows],
        "unit_cost[]": [str(r[3]) for r in rows],
        "remove[]": [("1" if r[4] else "0") for r in rows],
    }
    data.update(over)
    return data


def line_rows(p):
    out = []
    for ln in p.lines.filter(voided_at__isnull=True).order_by("position", "id"):
        out.append((ln.pk, ln.variant_id, ln.qty, f"{ln.unit_cost:.2f}", False))
    return out


# ---- V1 role matrix -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        LIST,
        NEW,
        "/portal/purchases/find/",
        "/portal/purchases/line/?variant=1",
        "/portal/purchases/1/",
        "/portal/purchases/1/edit/",
        "/portal/purchases/1/void/",
    ],
)
def test_anonymous_redirects_and_customer_is_refused(client, customer_client, path):
    response = client.get(path)
    assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    assert customer_client.get(path).status_code == 403


def test_post_routes_refuse_anonymous_and_customer(client, customer_client):
    for who in (client, customer_client):
        assert who.post(NEW, {}).status_code in (302, 403)
        assert who.post("/portal/purchases/1/void/", {}).status_code in (302, 403)
    assert customer_client.post(NEW, {}).status_code == 403


# ---- new: GET -----------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_new_form_defaults(request, who, supplier):
    client = request.getfixturevalue(who)
    html = client.get(NEW).content.decode()
    assert f'value="{timezone.localdate().isoformat()}"' in html
    assert re.search(r'name="entry_key"[^>]*value="[0-9a-f-]{36}"', html) or re.search(
        r'value="[0-9a-f-]{36}"[^>]*name="entry_key"', html
    )
    assert "Type rates incl. IVA" in html
    assert 'name="rates_include_vat" value="1"' in html
    assert "data-pfind-open" in html and 'role="dialog"' in html and 'aria-modal="true"' in html
    assert 'type="submit" class="btn btn-primary s-save" form="purchase-form"' in html
    assert ("data-totals" in html) is (who == "owner_client")


def test_new_form_preselects_the_last_supplier_and_the_param(
    owner, owner_client, supplier, variant, receive
):
    receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    html = owner_client.get(NEW).content.decode()
    assert re.search(rf'<option value="{supplier.pk}" selected>', html)
    other = Supplier.objects.create(name="Altro", created_by=owner)
    html = owner_client.get(NEW, {"supplier": other.pk}).content.decode()
    assert re.search(rf'<option value="{other.pk}" selected>', html)


# ---- the supplier dropdown: the chosen supplier on the page, the rest from the server (20 a page)


OPTIONS = "/portal/purchases/suppliers/"


def test_the_form_draws_only_the_chosen_supplier(owner, owner_client, supplier, variant, receive):
    Supplier.objects.create(name="Altro Srl", created_by=owner)
    receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    html = owner_client.get(NEW).content.decode()
    assert re.search(rf'<option value="{supplier.pk}" selected>Fiorita Srl</option>', html)
    assert "Altro Srl" not in html and f'data-combo-src="{OPTIONS}"' in html
    assert "data-combo-keep" not in html  # a new purchase offers active suppliers only


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_supplier_options_come_20_a_page_by_name(request, who, owner):
    client = request.getfixturevalue(who)
    for n in range(45, 0, -1):
        Supplier.objects.create(name=f"Fornitore {n:02d}", created_by=owner)
    Supplier.objects.create(name="Fornitore spento", active=False, created_by=owner)
    response = client.get(OPTIONS)
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    data = response.json()
    assert (data["page"], data["pages"], data["per_page"], data["total"]) == (1, 3, 20, 45)
    assert [r["name"] for r in data["results"]] == [f"Fornitore {n:02d}" for n in range(1, 21)]
    assert all(set(r) == {"id", "name"} for r in data["results"])  # names only, no money (D3)
    third = client.get(OPTIONS, {"page": "3"}).json()
    assert [r["name"] for r in third["results"]] == [f"Fornitore {n}" for n in range(41, 46)]
    assert client.get(OPTIONS, {"page": "x"}).json()["page"] == 1
    past = client.get(OPTIONS, {"page": "9"}).json()
    assert past["results"] == [] and past["total"] == 45
    found = client.get(OPTIONS, {"q": "  fornitore   1"}).json()
    assert [r["name"] for r in found["results"]] == [f"Fornitore {n}" for n in range(10, 20)]
    assert client.get(OPTIONS, {"q": "spento"}).json()["total"] == 0  # inactive: not offered


def test_supplier_options_keep_an_edits_inactive_supplier(
    owner, owner_client, staff_client, supplier, variant, receive
):
    purchase = receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    supplier.active = False
    supplier.save()
    unused = Supplier.objects.create(name="Mai usato", active=False, created_by=owner)
    for client in (owner_client, staff_client):
        assert client.get(OPTIONS).json()["total"] == 0
        kept = client.get(OPTIONS, {"keep": str(supplier.pk)}).json()
        assert [r["id"] for r in kept["results"]] == [supplier.pk]
        assert client.get(OPTIONS, {"keep": str(unused.pk)}).json()["total"] == 0  # no purchase
    html = owner_client.get(edit(purchase)).content.decode()
    assert re.search(rf'<option value="{supplier.pk}" selected>Fiorita Srl</option>', html)
    assert f'data-combo-keep="{supplier.pk}"' in html


def test_supplier_options_need_a_portal_login(client, customer_client, staff_client):
    response = client.get(OPTIONS)
    assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    assert customer_client.get(OPTIONS).status_code == 403
    assert staff_client.post(OPTIONS).status_code == 405


def test_new_form_chip_follows_the_setting(owner_client, shop_settings):
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()
    html = owner_client.get(NEW).content.decode()
    assert "Type rates excl. IVA" in html and 'name="rates_include_vat" value="0"' in html


def test_new_form_buttons_are_typed_and_icons_labelled(owner_client):
    html = owner_client.get(NEW).content.decode()
    for tag in re.findall(r"<button[^>]*>", html):
        if 'type="submit"' in tag:
            continue
        assert 'type="button"' in tag, tag
    assert 'aria-label="Close"' in html


def test_find_sheet_shows_recent_products(owner, owner_client, variant, receive):
    receive(owner, (variant, 1, "1.00"))
    html = owner_client.get(NEW).content.decode()
    assert "Recent" in html and f'data-variant="{variant.pk}"' in html


# ---- new: POST (V2, V3) -------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_valid_post_creates_the_purchase(request, who, variant, variant2, supplier):
    client = request.getfixturevalue(who)
    data = new_post([(variant, 3, "10,50"), (variant2, 2, "4.00")], supplier=str(supplier.pk))
    response = client.post(NEW, data)
    assert response.status_code == 302
    purchase = Purchase.objects.get()
    assert response["Location"] == detail(purchase)
    assert purchase.supplier_id == supplier.pk and purchase.rates_include_vat is True
    assert [(ln.qty, str(ln.unit_cost)) for ln in purchase.lines.order_by("position")] == [
        (3, "10.50"),
        (2, "4.00"),
    ]
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 3
    assert StockLot.objects.count() == 2
    assert ActivityLog.objects.filter(action="stock.purchase_created").count() == 1
    page = client.get(response["Location"]).content.decode()
    assert "Saved: 2 lines, 5 pcs" in page


def test_replay_with_the_same_key_shows_already_saved(owner_client, variant):
    data = new_post([(variant, 3, "10.00")])
    first = owner_client.post(NEW, data)
    second = owner_client.post(NEW, data)
    assert first["Location"] == second["Location"]
    assert Purchase.objects.count() == 1 and StockLot.objects.count() == 1
    assert "Already saved" in owner_client.get(second["Location"]).content.decode()


def test_another_users_entry_key_is_a_409_that_reveals_nothing(
    owner_client, staff_client, variant, variant2
):
    key = str(uuid.uuid4())
    owner_client.post(NEW, new_post([(variant, 1, COST)], entry_key=key))
    response = staff_client.post(NEW, new_post([(variant2, 1, "2.00")], entry_key=key))
    assert response.status_code == 409
    html = response.content.decode()
    assert COST not in html and "Olga" not in html
    assert Purchase.objects.count() == 1
    assert key not in html  # the form got a fresh key


def test_iva_mismatch_is_409_and_the_chip_updates(owner_client, variant, shop_settings):
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()
    response = owner_client.post(NEW, new_post([(variant, 1, "5.00")], rates_include_vat="1"))
    assert response.status_code == 409
    html = response.content.decode()
    assert "The IVA setting changed" in html and "Type rates excl. IVA" in html
    assert 'name="rates_include_vat" value="0"' in html
    assert not Purchase.objects.exists()


def test_line_errors_sit_next_to_their_line_and_lines_are_kept(owner_client, variant, variant2):
    data = new_post([(variant, 0, "10.00"), (variant2, 2, "1,240")])
    response = owner_client.post(NEW, data)
    assert response.status_code == 422
    html = response.content.decode()
    items = re.split(r'<li class="s-line', html)[1:]
    assert len(items) == 2
    assert "Enter a quantity from 1 to 99,999." in items[0]
    assert "Write decimals with a point" in items[1]
    assert f'value="{variant.pk}"' in items[0] and f'value="{variant2.pk}"' in items[1]
    assert 'value="0"' in items[0] and 'value="1,240"' in items[1]
    assert not Purchase.objects.exists()


def test_service_line_errors_map_to_the_line(owner_client, variant):
    response = owner_client.post(NEW, new_post([(variant, 1, "99999.99"), (variant, 1, "1.00")]))
    assert response.status_code == 422
    items = re.split(r'<li class="s-line', response.content.decode())[1:]
    assert "already in the list" in items[1]


def test_duplicate_variant_is_flagged_on_the_second_line(owner_client, variant):
    response = owner_client.post(NEW, new_post([(variant, 1, "1.00"), (variant, 2, "1.00")]))
    assert response.status_code == 422
    items = re.split(r'<li class="s-line', response.content.decode())[1:]
    assert "already in the list" in items[1] and "already in the list" not in items[0]


def test_no_lines_and_bad_header_fields(owner_client, variant):
    response = owner_client.post(NEW, new_post([]))
    assert response.status_code == 422 and "Add from 1 to 100 products" in response.content.decode()
    tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
    response = owner_client.post(NEW, new_post([(variant, 1, "1.00")], date=tomorrow))
    assert response.status_code == 422 and "cannot be in the future" in response.content.decode()
    response = owner_client.post(NEW, new_post([(variant, 1, "1.00")], date="garbage"))
    assert response.status_code == 422
    response = owner_client.post(NEW, new_post([(variant, 1, "1.00")], supplier="999999"))
    assert response.status_code == 422 and "active supplier" in response.content.decode()
    assert not Purchase.objects.exists()


def test_unequal_lists_are_form_incomplete(owner_client, variant):
    data = new_post([(variant, 1, "1.00")])
    data["qty[]"] = ["1", "2"]
    response = owner_client.post(NEW, data)
    assert response.status_code == 422 and "form is incomplete" in response.content.decode()


def test_missing_entry_key_or_chip_is_422(owner_client, variant):
    data = new_post([(variant, 1, "1.00")])
    del data["entry_key"]
    assert owner_client.post(NEW, data).status_code == 422
    data = new_post([(variant, 1, "1.00")])
    del data["rates_include_vat"]
    assert owner_client.post(NEW, data).status_code == 422


def test_inactive_supplier_is_refused(owner_client, variant, supplier):
    supplier.active = False
    supplier.save()
    response = owner_client.post(NEW, new_post([(variant, 1, "1.00")], supplier=str(supplier.pk)))
    assert response.status_code == 422


def test_a_deactivated_staff_account_cannot_post(staff, staff_client, variant):
    staff.is_active = False
    staff.save()
    assert staff_client.post(NEW, new_post([(variant, 1, "1.00")])).status_code in (302, 403)
    assert not Purchase.objects.exists()


# ---- find and line fragments (V4, V5) -----------------------------------------------------------


def test_find_short_none_results_recent(owner, owner_client, variant, multi_variants, receive):
    url = "/portal/purchases/find/"
    assert "Type 2 or more letters." in owner_client.get(url, {"q": "r"}).content.decode()
    assert "No product found" in owner_client.get(url, {"q": "zzzzz"}).content.decode()
    html = owner_client.get(url, {"q": "ros"}).content.decode()
    assert f'data-variant="{variant.pk}"' in html and "s-pick-multi" not in html
    assert f"/portal/purchases/line/?variant={variant.pk}" in html
    html = owner_client.get(url, {"q": "scat"}).content.decode()
    assert "s-pick-multi" in html and html.count('class="s-vchip"') == 2
    assert "Type 2 or more letters to find a product." in owner_client.get(url).content.decode()
    receive(owner, (variant, 1, "1.00"))
    assert "Recent" in owner_client.get(url).content.decode()


def test_find_returns_at_most_20(owner_client, make_product):
    for i in range(25):
        make_product(f"Candela {i:02d}")
    html = owner_client.get("/portal/purchases/find/", {"q": "cande"}).content.decode()
    assert html.count("data-pfind-pick") == 20


def test_find_edit_mode_carries_the_flag(owner_client, variant):
    html = owner_client.get("/portal/purchases/find/", {"q": "ros", "edit": "1"}).content.decode()
    assert "&amp;edit=1" in html


def test_line_fragment_hint_is_owner_only(owner, owner_client, staff_client, variant, receive):
    receive(owner, (variant, 1, COST))
    url = f"/portal/purchases/line/?variant={variant.pk}&vat=1"
    mine = owner_client.get(url).content.decode()
    assert "Last €17.31" in mine and "data-line-total" in mine
    # owner 2026-12-20: the last rate and the current selling price are typed in already
    assert re.search(r'name="unit_cost\[\]" value="17\.31"', mine)
    assert re.search(r'name="sale\[\]" value="10\.00"', mine)
    assert 'name="sale_was[]" value="10.00"' in mine
    theirs = staff_client.get(url).content.decode()
    assert COST not in theirs and "Last " not in theirs and "data-line-total" not in theirs
    assert 'name="variant[]"' in theirs and 'name="qty[]"' in theirs
    assert 'name="sale[]"' not in theirs and 'name="sale_was[]"' not in theirs
    assert re.search(r'name="unit_cost\[\]" value=""', theirs)


def test_line_fragment_types_in_only_a_rate_of_the_same_iva_mode(
    owner, owner_client, variant, receive
):
    receive(owner, (variant, 1, COST))  # the shop setting: rates incl. IVA
    html = owner_client.get(f"/portal/purchases/line/?variant={variant.pk}&vat=0").content.decode()
    assert re.search(r'name="unit_cost\[\]" value=""', html)  # not comparable: shown only
    assert "Last €17.31" in html and "incl. IVA" in html


def test_find_carries_the_iva_mode_to_the_line(owner_client, variant):
    html = owner_client.get("/portal/purchases/find/", {"q": "ros", "vat": "0"}).content.decode()
    assert "&amp;vat=0" in html


def _price(v) -> str:
    from apps.catalogue.models import Variant

    return f"{Variant.objects.get(pk=v.pk).price:.2f}"


def test_new_purchase_sets_the_selling_price(owner_client, variant, variant2):
    data = new_post(
        [(variant, 2, "4.00"), (variant2, 1, "3.00")],
        **{"sale[]": ["12.50", "10.00"], "sale_was[]": ["10.00", "10.00"]},
    )
    response = owner_client.post(NEW, data, follow=True)
    assert response.status_code == 200
    assert _price(variant) == "12.50" and _price(variant2) == "10.00"  # unchanged one: untouched
    assert "Selling price updated: 1 product." in response.content.decode()
    row = ActivityLog.objects.get(action="catalogue.price_changed", data__new="12.50")
    assert row.data["old"] == "10.00" and row.data["new"] == "12.50"
    p = Purchase.objects.get()
    assert row.data["source"] == {"kind": "purchase", "ref_id": p.pk, "ref": p.number}


def test_a_selling_price_changed_meanwhile_is_left_alone(owner_client, variant):
    from apps.catalogue.models import Variant

    Variant.objects.filter(pk=variant.pk).update(price="11.00")  # someone else, after the form
    data = new_post([(variant, 1, "4.00")], **{"sale[]": ["12.50"], "sale_was[]": ["10.00"]})
    response = owner_client.post(NEW, data, follow=True)
    assert Purchase.objects.count() == 1  # the purchase is saved all the same
    assert _price(variant) == "11.00"
    assert "changed by someone else" in response.content.decode()


def test_a_refused_selling_price_stops_the_form_and_saves_nothing(owner_client, variant):
    from apps.catalogue.models import Variant

    Variant.objects.filter(pk=variant.pk).update(compare_at_price="12.00")
    for sale in ("12.00", "0", "1,5x", "9.999"):
        data = new_post([(variant, 1, "4.00")], **{"sale[]": [sale], "sale_was[]": ["10.00"]})
        response = owner_client.post(NEW, data)
        assert response.status_code == 422, sale
        assert 'class="err"' in response.content.decode()
    assert not Purchase.objects.exists() and _price(variant) == "10.00"


def test_staff_cannot_set_a_selling_price(staff_client, variant):
    data = new_post([(variant, 1, "4.00")], **{"sale[]": ["99.00"], "sale_was[]": ["10.00"]})
    assert staff_client.post(NEW, data).status_code == 302
    assert _price(variant) == "10.00"
    assert not ActivityLog.objects.filter(
        action="catalogue.price_changed", data__new="99.00"
    ).exists()


def test_a_malformed_sale_was_is_an_incomplete_form(owner_client, variant):
    data = new_post([(variant, 1, "4.00")], **{"sale[]": ["12.50"], "sale_was[]": ["abc"]})
    assert owner_client.post(NEW, data).status_code == 422
    data = new_post([(variant, 1, "4.00")], **{"sale[]": ["12.50", "1"], "sale_was[]": ["10.00"]})
    assert owner_client.post(NEW, data).status_code == 422
    assert not Purchase.objects.exists()


def test_edit_shows_the_selling_price_and_a_price_only_change_is_saved(
    owner, owner_client, variant, receive
):
    p = receive(owner, (variant, 2, COST))
    html = owner_client.get(edit(p)).content.decode()
    assert re.search(r'name="sale\[\]" value="10\.00"', html)
    rows = [(r[0], r[1], r[2], r[3], False) for r in line_rows(p)]
    data = edit_post(owner_client, p, rows, **{"sale[]": ["14.00"], "sale_was[]": ["10.00"]})
    response = owner_client.post(edit(p), data, follow=True)
    page = response.content.decode()
    assert _price(variant) == "14.00"
    assert "Selling price updated: 1 product." in page and "Nothing changed." not in page
    # plan-029: the purchase itself did not change, it is still where the price came from
    source = {"kind": "purchase", "ref_id": p.pk, "ref": p.number}
    row = ActivityLog.objects.get(action="catalogue.price_changed", data__new="14.00")
    assert row.data["source"] == source

    # a price changed together with the purchase
    rows = [(r[0], r[1], 3, r[3], False) for r in line_rows(p)]
    data = edit_post(owner_client, p, rows, **{"sale[]": ["15.00"], "sale_was[]": ["14.00"]})
    assert owner_client.post(edit(p), data).status_code == 302
    row = ActivityLog.objects.get(action="catalogue.price_changed", data__new="15.00")
    assert row.data["source"] == source
    history = owner_client.get(f"/portal/products/{variant.product_id}/history/").content.decode()
    assert history.count(f"from purchase {p.number}") == 2


def test_line_fragment_unknown_variant_is_404(owner_client):
    assert owner_client.get("/portal/purchases/line/?variant=999999").status_code == 404
    assert owner_client.get("/portal/purchases/line/").status_code == 404
    assert owner_client.get("/portal/purchases/line/?variant=abc").status_code == 404


def test_line_fragment_edit_mode_has_line_id_and_remove(owner_client, variant):
    html = owner_client.get(f"/portal/purchases/line/?variant={variant.pk}&edit=1").content.decode()
    assert 'name="line_id[]"' in html and 'name="remove[]"' in html
    plain = owner_client.get(f"/portal/purchases/line/?variant={variant.pk}").content.decode()
    assert 'name="line_id[]"' not in plain


def test_line_fragment_has_stepper_attributes(owner_client, variant):
    html = owner_client.get(f"/portal/purchases/line/?variant={variant.pk}").content.decode()
    assert 'inputmode="numeric"' in html and 'inputmode="decimal"' in html
    assert html.count("data-step=") == 2 and html.count('type="button"') >= 3


# ---- detail: V6 / D3 ----------------------------------------------------------------------------


def test_detail_owner_sees_money(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST))
    html = owner_client.get(detail(p)).content.decode()
    assert "€17.31" in html and "€34.62" in html and "incl. IVA" in html and "History" in html


def test_staff_sees_rates_of_their_own_purchase_for_24_hours(staff, staff_client, variant, receive):
    p = receive(staff, (variant, 2, COST))
    age(p, 23)
    html = staff_client.get(detail(p)).content.decode()
    assert "€17.31" in html and "€34.62" in html
    assert "You can edit this until" in html
    assert "History" not in html
    age(p, 25)
    html = staff_client.get(detail(p)).content.decode()
    assert COST not in html and "€" not in html and "34.62" not in html
    assert "2 pcs" in html and ">Edit<" not in html


def test_staff_never_sees_rates_of_another_persons_purchase(
    owner, staff, staff2_client, staff_client, variant, receive
):
    mine = receive(staff, (variant, 2, COST))
    theirs = receive(owner, (variant, 2, COST_B))
    assert COST not in staff2_client.get(detail(mine)).content.decode()
    assert COST_B not in staff_client.get(detail(theirs)).content.decode()
    assert ">Edit<" not in staff2_client.get(detail(mine)).content.decode()


def test_detail_404_and_voided_banner(owner, owner_client, variant, receive):
    assert owner_client.get("/portal/purchases/999999/").status_code == 404
    p = receive(owner, (variant, 1, "5.00"))
    stamp = loaded_at(owner_client, void(p))
    owner_client.post(void(p), {"loaded_at": stamp, "reason": "Wrong entry"})
    html = owner_client.get(detail(p)).content.decode()
    assert "Voided" in html and "Wrong entry" in html
    assert ">Edit<" not in html


# ---- list ---------------------------------------------------------------------------------------


def test_list_totals_owner_and_own_recent_rows_only(
    owner, staff, owner_client, staff_client, variant, receive
):
    mine = receive(staff, (variant, 2, COST))
    receive(owner, (variant, 1, COST_B))
    html = owner_client.get(LIST).content.decode()
    assert "€34.62" in html and "€23.47" in html
    html = staff_client.get(LIST).content.decode()
    assert "€34.62" in html and COST_B not in html and "23.47" not in html
    age(mine, 30)
    html = staff_client.get(LIST).content.decode()
    assert "€" not in html and "34.62" not in html
    assert detail(mine) in html


def test_list_search_mine_supplier_and_empty(
    owner, staff, owner_client, variant, supplier, receive
):
    receive(owner, (variant, 2, "1.00"), supplier_id=supplier.pk, invoice_ref="FT-77")
    receive(staff, (variant, 1, "1.00"))

    def rows(**params):
        return owner_client.get(LIST, params).content.decode().count("data-select-item")

    assert rows(q="Fiorita") == 1
    assert rows(q="FT-77") == 1
    assert rows(q="ros") == 2
    assert rows(supplier=supplier.pk) == 1
    assert rows(mine="1") == 1
    assert "Nothing matches" in owner_client.get(LIST, {"q": "zzzzz"}).content.decode()


STAT_CARD = re.compile(
    r'<a class="s-stat is-(\w+)[^"]*" href="([^"]+)"[^>]*>.*?'
    r'<strong class="s-stat-n">(\d+)</strong>',
    re.S,
)


def _cards(html: str) -> dict[str, tuple[str, int]]:
    return {key: (href.replace("&amp;", "&"), int(n)) for key, href, n in STAT_CARD.findall(html)}


def test_list_filter_cards_count_and_filter(owner, staff, owner_client, variant, supplier, receive):
    """Small cards above the list, as on the stock list: All, Mine, This month, Voided."""
    from apps.stock.services.purchases import void_purchase

    receive(owner, (variant, 2, "1.00"), supplier_id=supplier.pk)
    receive(owner, (variant, 1, "1.00"), date=timezone.localdate().replace(day=1) - timedelta(1))
    theirs = receive(staff, (variant, 1, "1.00"))
    theirs.refresh_from_db()
    void_purchase(theirs.pk, actor=staff, loaded_at=theirs.updated_at, reason="duplicate entry")

    html = owner_client.get(LIST).content.decode()
    cards = _cards(html)
    assert {k: n for k, (_, n) in cards.items()} == {
        "all": 3,
        "mine": 2,
        "month": 2,
        "due": 2,
        "voided": 1,
    }
    assert cards["mine"][0] == f"{LIST}?show=mine" and cards["all"][0] == LIST
    assert 'class="s-stat is-all on"' in html

    def rows(**params):
        return owner_client.get(LIST, params).content.decode().count("data-select-item")

    assert rows(show="mine") == 2
    assert rows(show="month") == 2
    assert rows(show="voided") == 1
    assert rows(show="bogus") == 3  # an unknown filter is ignored
    filtered = owner_client.get(LIST, {"show": "month", "supplier": supplier.pk}).content.decode()
    cards = _cards(filtered)
    assert {k: n for k, (_, n) in cards.items()} == {
        "all": 1,
        "mine": 1,
        "month": 1,
        "due": 1,
        "voided": 0,
    }
    assert cards["voided"][0] == f"{LIST}?supplier={supplier.pk}&show=voided"
    assert 'class="s-stat is-month on"' in filtered and 'aria-current="true"' in filtered


def test_month_spend_card_is_for_the_owner_only(
    owner, staff, owner_client, staff_client, variant, receive
):
    """S2: the month's spend is money; staff never get it (not even their own recent rows)."""
    receive(staff, (variant, 2, "10.00"))
    receive(owner, (variant, 1, "5.50"))
    html = owner_client.get(LIST).content.decode()
    assert "s-stat is-value" in html and "€25.50" in html
    staff_html = staff_client.get(LIST).content.decode()
    assert "s-stat is-value" not in staff_html and "25.50" not in staff_html
    assert "s-stats" in staff_html  # the filter cards are for everyone


def test_list_empty_state_and_pager(owner, owner_client, variant, receive):
    assert "No purchases yet" in owner_client.get(LIST).content.decode()
    for _ in range(22):
        receive(owner, (variant, 1, "1.00"))
    html = owner_client.get(LIST).content.decode()
    assert "1\u201320 of 22" in html and 'data-items="#s-rows"' in html
    owner_client.post(
        "/portal/stock/per-page/", {"key": "purchases", "per_page": "30", "next": LIST}
    )
    assert "1\u201322 of 22" in owner_client.get(LIST).content.decode()


# ---- edit: S3, M4, M6 ---------------------------------------------------------------------------


def test_edit_form_has_hidden_ids_and_remove_flags(owner, owner_client, variant, variant2, receive):
    p = receive(owner, (variant, 3, "5.00"), (variant2, 1, "2.00"))
    html = owner_client.get(edit(p)).content.decode()
    assert html.count('name="line_id[]"') == 2 and html.count('name="remove[]" value="0"') == 2
    assert 'type="checkbox"' not in html.split('id="pl-lines"')[1].split("</ul>")[0]
    assert 'name="rates_include_vat"' not in html
    assert "Type rates incl. IVA" in html


def test_edit_changes_qty_and_rate_and_logs_it(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    (line_id, v, *_rest) = line_rows(p)[0]
    data = edit_post(owner_client, p, [(line_id, v, 5, "6.50", False)])
    response = owner_client.post(edit(p), data)
    assert response.status_code == 302 and response["Location"] == detail(p)
    line = p.lines.get()
    assert (line.qty, str(line.unit_cost)) == (5, "6.50")
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 5
    assert ActivityLog.objects.filter(action="stock.purchase_updated").count() == 1
    assert "Saved." in owner_client.get(detail(p)).content.decode()


def test_edit_adds_a_line_and_removes_an_unused_one(
    owner, owner_client, variant, variant2, receive
):
    p = receive(owner, (variant, 3, "5.00"))
    (line_id, v, *_rest) = line_rows(p)[0]
    rows = [(line_id, v, 3, "5.00", True), ("", variant2.pk, 2, "1.50", False)]
    response = owner_client.post(edit(p), edit_post(owner_client, p, rows))
    assert response.status_code == 302
    live_lines = p.lines.filter(voided_at__isnull=True)
    assert [ln.variant_id for ln in live_lines] == [variant2.pk]
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 0


def test_edit_nothing_changed(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    response = owner_client.post(edit(p), edit_post(owner_client, p, line_rows(p)))
    assert response.status_code == 302
    assert "Nothing changed." in owner_client.get(detail(p)).content.decode()
    assert not ActivityLog.objects.filter(action="stock.purchase_updated").exists()


def test_edit_line_errors_422_keep_values(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    (line_id, v, *_rest) = line_rows(p)[0]
    data = edit_post(owner_client, p, [(line_id, v, "x", "5.00", False)])
    response = owner_client.post(edit(p), data)
    assert response.status_code == 422
    html = response.content.decode()
    assert "Enter a quantity" in html and 'value="x"' in html


def test_edit_qty_below_used_is_a_line_error_and_locked_line_note(
    owner, owner_client, variant, receive
):
    p = receive(owner, (variant, 5, "5.00"))
    StockLot.objects.filter(purchase_line__purchase=p).update(qty_left=3)  # 2 sold
    VariantStock.objects.filter(pk=variant.pk).update(on_hand=3)
    html = owner_client.get(edit(p)).content.decode()
    assert "2 used: minimum 2" in html and "readonly" in html
    (line_id, v, *_rest) = line_rows(p)[0]
    low = edit_post(owner_client, p, [(line_id, v, 1, "5.00", False)])
    response = owner_client.post(edit(p), low)
    assert response.status_code == 422 and "already used" in response.content.decode()
    drop = edit_post(owner_client, p, [(line_id, v, 5, "5.00", True)])
    gone = owner_client.post(edit(p), drop)
    assert gone.status_code == 409 and "already used" in gone.content.decode()


def test_edit_stale_is_409_and_keeps_typed_values(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    (line_id, v, *_rest) = line_rows(p)[0]
    data = edit_post(owner_client, p, [(line_id, v, 4, "5.55", False)], note="my typed note")
    Purchase.objects.get(pk=p.pk).save()  # someone else saved meanwhile
    response = owner_client.post(edit(p), data)
    assert response.status_code == 409
    html = response.content.decode()
    assert "changed by someone else" in html and "Reload the latest version" in html
    assert 'value="5.55"' in html and "my typed note" in html
    assert p.lines.get().qty == 3


def test_staff_author_edits_within_the_window(staff, staff_client, variant, receive):
    p = receive(staff, (variant, 3, COST))
    age(p, 2)
    html = staff_client.get(edit(p)).content.decode()
    assert "17.31" in html and "You can edit this until" in html
    (line_id, v, *_rest) = line_rows(p)[0]
    response = staff_client.post(
        edit(p), edit_post(staff_client, p, [(line_id, v, 4, COST, False)])
    )
    assert response.status_code == 302 and p.lines.get().qty == 4


def test_staff_edit_after_24h_is_403_on_get_and_409_echo_only_on_post(
    staff, staff_client, variant, receive
):
    p = receive(staff, (variant, 3, COST))
    data = edit_post(staff_client, p, [(line_rows(p)[0][0], variant.pk, 4, "9.99", False)])
    age(p, 25)
    response = staff_client.get(edit(p))
    assert response.status_code == 403
    assert "24-hour edit window has closed" in response.content.decode()
    assert COST not in response.content.decode()
    response = staff_client.post(edit(p), data)
    assert response.status_code == 409
    html = response.content.decode()
    assert "24-hour edit window has closed" in html
    assert COST not in html and "17.31" not in html  # only what the person typed comes back
    assert 'value="9.99"' in html
    assert p.lines.get().qty == 3


def test_staff_cannot_edit_another_persons_purchase(staff2_client, owner, variant, receive):
    p = receive(owner, (variant, 3, COST))
    response = staff2_client.get(edit(p))
    assert response.status_code == 403
    assert "only change your own" in response.content.decode()
    assert COST not in response.content.decode()
    data = {
        "loaded_at": p.updated_at.isoformat(),
        "date": p.date.isoformat(),
        "line_id[]": [str(p.lines.get().pk)],
        "variant[]": [str(variant.pk)],
        "qty[]": ["9"],
        "unit_cost[]": ["1.00"],
        "remove[]": ["0"],
    }
    assert staff2_client.post(edit(p), data).status_code == 403
    assert p.lines.get().qty == 3


def test_owner_edits_after_30_days(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    age(p, 30 * 24)
    assert owner_client.get(edit(p)).status_code == 200


def test_edit_voided_redirects_with_a_message(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    owner_client.post(void(p), {"loaded_at": loaded_at(owner_client, void(p)), "reason": "Mistake"})
    response = owner_client.get(edit(p))
    assert response.status_code == 302 and response["Location"] == detail(p)


def test_edit_foreign_line_id_is_422_and_other_purchase_untouched(
    owner, owner_client, variant, variant2, receive
):
    p = receive(owner, (variant, 3, "5.00"))
    other = receive(owner, (variant2, 4, "2.00"))
    data = edit_post(owner_client, p, [(other.lines.get().pk, variant.pk, 9, "1.00", False)])
    response = owner_client.post(edit(p), data)
    assert response.status_code == 422 and "form is incomplete" in response.content.decode()
    assert other.lines.get().qty == 4 and p.lines.get().qty == 3


def test_edit_post_with_malformed_ids_is_422(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    data = edit_post(owner_client, p, line_rows(p))
    data["line_id[]"] = ["abc"]
    assert owner_client.post(edit(p), data).status_code == 422


def test_edit_date_change_and_future_date(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    new_day = (timezone.localdate() - timedelta(days=3)).isoformat()
    response = owner_client.post(edit(p), edit_post(owner_client, p, line_rows(p), date=new_day))
    assert response.status_code == 302 and Purchase.objects.get().date.isoformat() == new_day
    tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
    response = owner_client.post(edit(p), edit_post(owner_client, p, line_rows(p), date=tomorrow))
    assert response.status_code == 422


def history_text(html: str) -> list[str]:
    """The History box: one plain-text string per change row (tags dropped, spaces folded)."""
    box = html[
        html.index('class="p-histlist"') : html.index("</details>", html.index("p-histlist"))
    ]
    rows = re.findall(r'<li class="s-hc is-[a-z]+">(.*?)</li>', box, re.S)
    return [" ".join(re.sub(r"<[^>]+>", " ", row).split()) for row in rows]


def test_history_says_what_changed_old_to_new(
    owner, owner_client, variant, variant2, make_product, supplier, receive
):
    """Owner 2026-12-23: the history names each change, old -> new; unchanged fields stay out."""
    third = make_product("Girasole").variants.get()
    p = receive(owner, (variant, 3, "5.00"), (variant2, 2, "1.50"), invoice_ref="A-1", note="n1")
    rose, tulip = line_rows(p)
    new_day = timezone.localdate() - timedelta(days=2)
    rows = [
        (rose[0], variant, 7, "6.50", False),  # qty 3 -> 7, rate 5.00 -> 6.50
        (tulip[0], variant2, 2, "1.50", True),  # removed
        ("", third.pk, 4, "2.00", False),  # added
    ]
    data = edit_post(
        owner_client,
        p,
        rows,
        supplier=str(supplier.pk),
        date=new_day.isoformat(),
        invoice_ref="A-2",
    )
    assert owner_client.post(edit(p), data).status_code == 302
    items = history_text(owner_client.get(detail(p)).content.decode())
    assert items[-1] == "Created with 2 lines", items  # newest first: the creation is last
    changes = items[:-1]
    assert "Supplier No supplier → to Fiorita Srl" in changes, changes
    day = new_day.strftime("%d/%m/%Y")
    assert f"Date {timezone.localdate():%d/%m/%Y} → to {day}" in changes, changes
    assert "Invoice no. changed" in changes, changes
    rose_sku, tulip_sku, third_sku = variant.sku, variant2.sku, third.sku
    assert f"Rosa {rose_sku} Qty 3 → to 7 Rate €5.00 → to €6.50" in changes, changes
    assert f"Removed Tulipano {tulip_sku} 2 pcs at €1.50" in changes, changes
    assert f"Added Girasole {third_sku} 4 pcs at €2.00" in changes, changes
    assert len(changes) == 6, changes  # the note did not change: not listed
    # free text stays out of the log (plan-004 S7): the page shows only that it changed
    assert "A-1" not in str(ActivityLog.objects.get(action="stock.purchase_updated").data)


def test_history_of_a_rate_only_edit_lists_only_the_rate(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    (line_id, v, *_rest) = line_rows(p)[0]
    owner_client.post(edit(p), edit_post(owner_client, p, [(line_id, v, 3, "5.25", False)]))
    items = history_text(owner_client.get(detail(p)).content.decode())
    assert items == [f"Rosa {variant.sku} Rate €5.00 → to €5.25", "Created with 1 line"], items


@pytest.mark.usefixtures("strict_templates")
def test_history_renders_old_rows_and_unknown_ids(owner, owner_client, variant, receive):
    """Rows written before this change (field names only) and ids that no longer resolve still
    read; nothing is left unresolved in the template."""
    p = receive(owner, (variant, 3, "5.00"))
    ActivityLog.objects.create(
        actor=owner,
        action="stock.purchase_updated",
        object_type="stock.purchase",
        object_id=str(p.pk),
        data={
            "changes": {"supplier_id": [999999, None], "bill_total": [None, "12.00"]},
            "text_fields": ["note"],
            "lines": {"added": [], "removed": [888888], "changed": {"777777": {"qty": [1, 2]}}},
            "credit": {"trimmed": "1.00", "converted": "2.50"},
        },
    )
    html = owner_client.get(detail(p)).content.decode()
    assert "INVALID" not in html
    items = history_text(html)
    assert "Supplier Supplier #999999 → to No supplier" in items, items
    assert "Bill total not set → to €12.00" in items, items
    assert "Note changed" in items, items
    assert "Removed A product" in items and "A product Qty 1 → to 2" in items, items
    assert "€3.50 paid above the new total moved to supplier credit" in items, items


# ---- void ---------------------------------------------------------------------------------------


def test_void_confirm_page_and_post(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    html = owner_client.get(void(p)).content.decode()
    assert "Void the purchase" in html and "3 pcs" in html and 'name="reason"' in html
    stamp = loaded_at(owner_client, void(p))
    response = owner_client.post(void(p), {"loaded_at": stamp, "reason": "Entered twice"})
    assert response.status_code == 302 and response["Location"] == detail(p)
    assert Purchase.objects.get().voided_at is not None
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 0
    assert StockMovement.objects.filter(kind="purchase_fix").count() == 1
    assert "Purchase voided." in owner_client.get(detail(p)).content.decode()


def test_void_needs_a_reason_and_used_stock_blocks_it(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    stamp = loaded_at(owner_client, void(p))
    response = owner_client.post(void(p), {"loaded_at": stamp, "reason": ""})
    assert response.status_code == 422 and "has-error" in response.content.decode()
    StockLot.objects.filter(purchase_line__purchase=p).update(qty_left=1)
    VariantStock.objects.filter(pk=variant.pk).update(on_hand=1)
    response = owner_client.post(void(p), {"loaded_at": stamp, "reason": "Typo in the entry"})
    assert response.status_code == 409 and "already used" in response.content.decode()
    assert Purchase.objects.get().voided_at is None


def test_void_stale_is_409(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, "5.00"))
    stamp = loaded_at(owner_client, void(p))
    Purchase.objects.get(pk=p.pk).save()
    response = owner_client.post(void(p), {"loaded_at": stamp, "reason": "Typo in the entry"})
    assert response.status_code == 409 and "changed by someone else" in response.content.decode()


def test_staff_void_window(staff, staff_client, staff2_client, owner, variant, receive):
    mine = receive(staff, (variant, 3, COST))
    stamp = loaded_at(staff_client, void(mine))
    age(mine, 25)
    gone = staff_client.get(void(mine))
    assert gone.status_code == 403 and COST not in gone.content.decode()
    post = staff_client.post(void(mine), {"loaded_at": stamp, "reason": "Entered twice"})
    assert post.status_code == 409 and COST not in post.content.decode()
    assert Purchase.objects.get(pk=mine.pk).voided_at is None
    other = receive(owner, (variant, 1, "1.00"))
    assert staff2_client.get(void(other)).status_code == 403
    stale = {"loaded_at": other.updated_at.isoformat(), "reason": "xxxx"}
    assert staff2_client.post(void(other), stale).status_code == 403


def test_staff_void_in_window_works(staff, staff_client, variant, receive):
    p = receive(staff, (variant, 3, "5.00"))
    stamp = loaded_at(staff_client, void(p))
    response = staff_client.post(void(p), {"loaded_at": stamp, "reason": "Entered twice"})
    assert response.status_code == 302 and Purchase.objects.get().voided_at is not None


# ---- T10 staff pages and fragments never show cost ----------------------------------------------


@pytest.mark.usefixtures("strict_templates")
def test_staff_pages_have_no_invalid_and_no_other_cost(
    owner, staff, staff_client, variant, multi_variants, supplier, receive
):
    theirs = receive(
        owner, (variant, 3, COST), (multi_variants[0], 2, COST), supplier_id=supplier.pk
    )
    mine = receive(staff, (variant, 1, COST_B), supplier_id=supplier.pk)
    age(mine, 25)
    paths = [
        LIST,
        NEW,
        detail(theirs),
        detail(mine),
        "/portal/purchases/find/",
        "/portal/purchases/find/?q=ros",
        "/portal/purchases/find/?q=scat",
        f"/portal/purchases/line/?variant={variant.pk}",
        f"/portal/purchases/line/?variant={variant.pk}&edit=1",
        "/portal/suppliers/",
        f"/portal/suppliers/{supplier.pk}/",
        "/portal/stock/",
        f"/portal/stock/v/{variant.pk}/",
    ]
    for path in paths:
        html = staff_client.get(path).content.decode()
        assert "INVALID" not in html, path
        assert COST not in html and COST_B not in html, path
    for path in (edit(theirs), void(theirs), edit(mine), void(mine)):
        response = staff_client.get(path)
        assert response.status_code == 403
        assert COST not in response.content.decode() and COST_B not in response.content.decode()


@pytest.mark.usefixtures("strict_templates")
def test_owner_pages_have_no_invalid(
    owner, owner_client, variant, multi_variants, supplier, receive
):
    p = receive(owner, (variant, 3, COST), supplier_id=supplier.pk)
    for path in (
        LIST,
        NEW,
        detail(p),
        edit(p),
        void(p),
        "/portal/purchases/find/?q=ros",
        "/portal/purchases/find/?q=scat",
        f"/portal/purchases/line/?variant={variant.pk}",
        f"/portal/purchases/line/?variant={variant.pk}&edit=1",
    ):
        assert "INVALID" not in owner_client.get(path).content.decode(), path


@pytest.mark.usefixtures("strict_templates")
def test_error_pages_have_no_invalid(owner_client, staff_client, variant):
    for client in (owner_client, staff_client):
        for data in (
            new_post([(variant, 0, "x")]),
            new_post([(variant, 1, "1.00")], rates_include_vat="0"),
            new_post([]),
        ):
            response = client.post(NEW, data)
            assert response.status_code in (409, 422)
            assert "INVALID" not in response.content.decode()


# ---- V9 CSP, V10 query caps ---------------------------------------------------------------------


def test_no_inline_script_style_or_hx_on(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 3, COST))
    for path in (LIST, NEW, detail(p), edit(p), void(p), "/portal/purchases/find/"):
        html = owner_client.get(path).content.decode()
        assert not INLINE_SCRIPT.search(html), path
        assert not STYLE_ATTR.search(html), path
        assert "hx-on" not in html, path
    assert 'src="/static/portal/stock.js"' in owner_client.get(NEW).content.decode()


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_get_query_caps_do_not_grow(
    request, who, owner, staff, variant, supplier, receive, django_assert_max_num_queries
):
    client = request.getfixturevalue(who)
    author = staff if who == "staff_client" else owner
    first = receive(author, (variant, 1, "1.00"), supplier_id=supplier.pk)
    paths = [LIST, NEW, detail(first), edit(first), void(first), "/portal/purchases/find/"]

    def counts():
        out = {}
        for path in paths:
            with CaptureQueriesContext(connection) as ctx:
                assert client.get(path).status_code == 200, path
            out[path] = len(ctx)
        return out

    small = counts()
    for _ in range(8):
        receive(author, (variant, 1, "1.00"), supplier_id=supplier.pk)
    assert counts() == small
    assert max(small.values()) <= 18
    with django_assert_max_num_queries(18):
        client.get(LIST)


# ---- fix round 1 --------------------------------------------------------------------------------


def test_voided_purchase_page_shows_only_the_lines_the_void_took_out(
    owner, owner_client, variant, variant2, make_product, receive
):
    third = make_product("Giglio").variants.get()
    p = receive(owner, (variant, 1, "1.00"), (variant2, 2, "2.00"), (third, 5, "10.00"))
    rows = line_rows(p)
    posted = [(r[0], r[1], r[2], r[3], r[1] == third.pk) for r in rows]
    response = owner_client.post(edit(p), edit_post(owner_client, p, posted))
    assert response.status_code == 302
    stamp = loaded_at(owner_client, void(p))
    owner_client.post(void(p), {"loaded_at": stamp, "reason": "Wrong entry"})
    html = owner_client.get(detail(p)).content.decode()
    assert "2 lines · 3 pcs" in html and "€5.00" in html and "€55.00" not in html
    lines_part, history_part = html.split('class="p-section s-card s-hist"')
    assert third.sku not in lines_part
    # the owner's history still names the line removed by the edit
    assert f"Removed Giglio {third.sku} 5 pcs at €10.00" in history_text(history_part)
    row = owner_client.get(LIST).content.decode()
    assert "€5.00" in row and "€55.00" not in row


def test_note_and_void_reason_follow_the_cost_rule(staff, staff_client, owner, variant, receive):
    p = receive(staff, (variant, 2, COST), note="paid cash")
    html = staff_client.get(detail(p)).content.decode()
    assert "paid cash" in html
    age(p, 25)
    html = staff_client.get(detail(p)).content.decode()
    assert "paid cash" not in html
    q = receive(owner, (variant, 1, COST_B), note="owner note")
    assert "owner note" not in staff_client.get(detail(q)).content.decode()


def test_void_reason_hidden_from_staff_after_the_window(
    owner, staff_client, owner_client, variant, receive
):
    p = receive(owner, (variant, 1, "5.00"))
    stamp = loaded_at(owner_client, void(p))
    owner_client.post(void(p), {"loaded_at": stamp, "reason": "Secret reason 42"})
    assert "Secret reason 42" in owner_client.get(detail(p)).content.decode()
    assert "Secret reason 42" not in staff_client.get(detail(p)).content.decode()


def test_note_field_warns_against_amounts(owner_client):
    assert "Do not type amounts or prices" in owner_client.get(NEW).content.decode()


@pytest.mark.parametrize("rate", ["10.0051", "10,9999", "1.234,567"])
def test_a_rate_with_more_than_two_decimals_is_refused_not_rounded(owner_client, variant, rate):
    response = owner_client.post(NEW, new_post([(variant, 1, rate)]))
    assert response.status_code == 422
    assert "at most 2 decimals" in response.content.decode()
    assert not Purchase.objects.exists()


@pytest.mark.parametrize("rate", ["10.5", "1,240,500.00", "12,50", "7"])
def test_rates_up_to_two_decimals_are_kept(owner_client, variant, rate):
    response = owner_client.post(NEW, new_post([(variant, 1, rate)]))
    assert response.status_code == 302 or "at most 2 decimals" not in response.content.decode()


def test_huge_rate_is_a_form_error_not_a_500(owner_client, variant):
    response = owner_client.post(NEW, new_post([(variant, 1, "99999999999999999999999")]))
    assert response.status_code == 422 and not Purchase.objects.exists()


def test_translate_formats_after_the_lookup(monkeypatch):
    seen = []
    monkeypatch.setattr(texts, "gettext", lambda m: seen.append(m) or "%(n)d pezzi riservati")
    out = texts.translate(Msg("%(n)d units are reserved by open orders.", n=3))
    assert out == "3 pezzi riservati"
    assert seen == ["%(n)d units are reserved by open orders."]
    assert texts.translate("Nothing changed.") == "%(n)d pezzi riservati"  # no params: as is


def test_a_replayed_new_purchase_sets_no_selling_price(owner_client, variant, variant2):
    data = new_post([(variant, 1, "4.00")], **{"sale[]": ["12.00"], "sale_was[]": ["10.00"]})
    assert owner_client.post(NEW, data).status_code == 302
    # Back + Save with the same entry key, but another line and price: nothing of it is applied
    again = new_post(
        [(variant, 1, "4.00"), (variant2, 1, "3.00")],
        entry_key=data["entry_key"],
        **{"sale[]": ["13.00", "15.00"], "sale_was[]": ["10.00", "10.00"]},
    )
    page = owner_client.post(NEW, again, follow=True).content.decode()
    assert "Already saved." in page and "changed by someone else" not in page
    assert _price(variant) == "12.00" and _price(variant2) == "10.00"


def test_two_lines_of_one_product_with_two_selling_prices_are_refused(owner_client, variant):
    data = new_post(
        [(variant, 1, "4.00"), (variant, 2, "4.00")],
        **{"sale[]": ["12.00", "13.00"], "sale_was[]": ["10.00", "10.00"]},
    )
    response = owner_client.post(NEW, data)
    assert response.status_code == 422
    assert "another selling price on an earlier line" in response.content.decode()
    assert not Purchase.objects.exists() and _price(variant) == "10.00"


def test_edit_saves_the_purchase_and_the_selling_price(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST))
    rows = [(r[0], r[1], 3, r[3], False) for r in line_rows(p)]
    data = edit_post(owner_client, p, rows, **{"sale[]": ["14.00"], "sale_was[]": ["10.00"]})
    page = owner_client.post(edit(p), data, follow=True).content.decode()
    assert "Saved." in page and "Selling price updated: 1 product." in page
    assert _price(variant) == "14.00" and p.lines.get(voided_at__isnull=True).qty == 3


def test_a_stale_edit_sets_no_selling_price(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST))
    rows = [(r[0], r[1], r[2], r[3], False) for r in line_rows(p)]
    data = edit_post(owner_client, p, rows, **{"sale[]": ["14.00"], "sale_was[]": ["10.00"]})
    Purchase.objects.filter(pk=p.pk).update(updated_at=timezone.now())  # saved meanwhile
    assert owner_client.post(edit(p), data).status_code == 409
    assert _price(variant) == "10.00"


def test_a_repeated_price_only_edit_says_nothing_changed(owner, owner_client, variant, receive):
    p = receive(owner, (variant, 2, COST))
    rows = [(r[0], r[1], r[2], r[3], False) for r in line_rows(p)]
    data = edit_post(owner_client, p, rows, **{"sale[]": ["14.00"], "sale_was[]": ["10.00"]})
    owner_client.post(edit(p), data)
    page = owner_client.post(edit(p), data, follow=True).content.decode()  # the same post again
    assert "Nothing changed." in page and "changed by someone else" not in page
    assert _price(variant) == "14.00"


def test_staff_cannot_set_a_selling_price_on_the_edit_page(staff, staff_client, variant, receive):
    p = receive(staff, (variant, 2, COST))
    rows = [(r[0], r[1], r[2], r[3], False) for r in line_rows(p)]
    html = staff_client.get(edit(p)).content.decode()
    assert 'name="sale[]"' not in html and "10.00" not in html
    data = edit_post(staff_client, p, rows, **{"sale[]": ["99.00"], "sale_was[]": ["10.00"]})
    staff_client.post(edit(p), data)
    assert _price(variant) == "10.00"
