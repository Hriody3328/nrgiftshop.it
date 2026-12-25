"""Excel export (plan-002 T15, plan-025 WP5a) and query counts of the product screens (T16)."""

import io
import re
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import load_workbook

from apps.catalogue.selectors import EXPORT_HEADER
from apps.catalogue.services import options, products, variants
from apps.core.xlsx_export import MONEY_FORMAT, XLSX_MIME

from .catalogue_fixtures import *  # noqa: F403

EXPORT = "portal:product_export"


def read_sheet(response):
    assert response.status_code == 200
    assert response["Content-Type"] == XLSX_MIME
    return load_workbook(io.BytesIO(response.content)).active


def read_rows(response) -> list[list]:
    return [[c.value for c in row] for row in read_sheet(response).iter_rows()]


# --- T15 ----------------------------------------------------------------


@pytest.mark.django_db
def test_export_one_row_per_variant_with_typed_cells(owner_client, owner, make_product):
    product = make_product("Box", price=Decimal("49.90"))
    options.add_option(product, actor=owner, name_it="Size", values=["S", "L"])
    variants.generate_variants(product, actor=owner)
    make_product("Rosa", price=Decimal("5.00"))
    response = owner_client.get(reverse(EXPORT))
    disposition = response["Content-Disposition"]
    assert re.fullmatch(r'attachment; filename="products-\d{8}\.xlsx"', disposition)
    assert "no-store" in response["Cache-Control"] and "private" in response["Cache-Control"]
    sheet = read_sheet(response)
    assert sheet.title == "Products"
    assert [c.value for c in sheet[1]] == EXPORT_HEADER
    assert not any("cost" in h.lower() for h in EXPORT_HEADER)
    assert sheet.freeze_panes == "A2"
    rows = list(sheet.iter_rows(min_row=2))
    assert len(rows) == 3  # 2 variants of the box + 1 rose
    box_rows = [r for r in rows if r[1].value == "Box"]
    assert {r[3].value for r in box_rows} == {"Size: S", "Size: L"}
    for row in box_rows:
        assert row[5].data_type == "n"
        assert row[5].value == pytest.approx(49.90)
        assert row[5].number_format == MONEY_FORMAT
        assert row[6].value is None  # no compare-at price: a blank cell
        assert {row[i].value for i in (8, 9, 10)} <= {"Yes", "No"}


@pytest.mark.django_db
def test_export_keeps_formulas_as_text(owner_client, owner, category):
    names = {"=1+1", "+1", "-1", "@x"}
    for name in names:
        products.create_product(actor=owner, category=category, name_it=name)
    cells = [r[1] for r in read_sheet(owner_client.get(reverse(EXPORT))).iter_rows(min_row=2)]
    assert {c.value for c in cells} == names
    assert all(c.data_type == "s" and c.quotePrefix for c in cells)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("client_name", "status"),
    [("owner_client", 200), ("staff_client", 200), ("customer_client", 403), ("client", 302)],
)
def test_export_roles(request, client, customer, client_name, status, make_product):
    make_product("Rosa")
    if client_name == "customer_client":
        client.force_login(customer)
        response = client.get(reverse(EXPORT))
    else:
        response = request.getfixturevalue(client_name).get(reverse(EXPORT))
    assert response.status_code == status


@pytest.mark.django_db
def test_the_old_csv_url_is_gone(owner_client):
    assert owner_client.get("/portal/products/export.csv").status_code == 404


@pytest.mark.django_db
def test_filtered_export_equals_the_filtered_list(owner_client, make_product):
    make_product("Rosa rossa")
    make_product("Giglio")
    params = {"q": "rossa"}
    listed = owner_client.get(reverse("portal:product_list"), params).content.decode()
    rows = read_rows(owner_client.get(reverse(EXPORT), params))[1:]
    assert [r[1] for r in rows] == ["Rosa rossa"]
    assert "Rosa rossa" in listed and "Giglio" not in listed


@pytest.mark.django_db
def test_export_of_selected_ids_and_limits(owner_client, make_product, fast_products):
    a, b = make_product("A"), make_product("B")
    rows = read_rows(owner_client.get(reverse(EXPORT), {"ids": f"{a.pk},{b.pk}"}))[1:]
    assert {r[1] for r in rows} == {"A", "B"}
    only = read_rows(owner_client.get(reverse(EXPORT), {"ids": str(a.pk)}))[1:]
    assert [r[1] for r in only] == ["A"]
    assert owner_client.get(reverse(EXPORT), {"ids": "1,x"}).status_code == 400
    too_many = ",".join(str(i) for i in range(1, 502))
    assert owner_client.get(reverse(EXPORT), {"ids": too_many}).status_code == 400
    at_limit = ",".join(str(i) for i in range(1, 501))
    assert owner_client.get(reverse(EXPORT), {"ids": at_limit}).status_code == 200


# --- T16: query counts do not grow with the data ------------------------


def count_queries(client, path, **params) -> int:
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(path, params)
    assert response.status_code == 200
    return len(ctx)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params", [{}, {"view": "site"}, {"q": "Item"}], ids=["table", "site", "search"]
)
def test_list_query_count_is_constant(owner_client, make_product, fast_products, params):
    path = reverse("portal:product_list")
    fast_products(4)
    make_product("Con foto", photo=True)
    count_queries(owner_client, path, **params)  # warm caches (content types, sessions)
    few = count_queries(owner_client, path, **params)
    fast_products(40, prefix="More")
    for i in range(4):
        make_product(f"Foto {i}", photo=True)
    many = count_queries(owner_client, path, **params)
    assert few == many


@pytest.mark.django_db
def test_edit_page_query_count_is_constant(owner_client, owner, make_product, make_upload):
    from apps.catalogue.services import images

    plain = make_product("Plain")
    options.add_option(plain, actor=owner, name_it="Size", values=["S", "M"])
    variants.generate_variants(plain, actor=owner)
    rich = make_product("Rich", photo=True)
    options.add_option(rich, actor=owner, name_it="Size", values=["S", "M", "L"])
    options.add_option(rich, actor=owner, name_it="Colour", values=["Red", "Blue"])
    variants.generate_variants(rich, actor=owner)
    for _ in range(3):
        images.add_product_image(rich, make_upload(), actor=owner)
    a = count_queries(owner_client, reverse("portal:product_edit", kwargs={"product_id": plain.pk}))
    b = count_queries(owner_client, reverse("portal:product_edit", kwargs={"product_id": rich.pk}))
    assert (plain.variants.count(), rich.variants.count()) == (2, 6)
    assert a == b


@pytest.mark.django_db
def test_export_query_count_is_constant(owner_client, make_product, fast_products):
    path = reverse(EXPORT)
    fast_products(3)
    count_queries(owner_client, path)
    few = count_queries(owner_client, path)
    fast_products(40, prefix="More")
    assert count_queries(owner_client, path) == few
