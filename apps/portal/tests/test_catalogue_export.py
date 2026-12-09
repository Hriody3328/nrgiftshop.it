"""CSV export (plan-002 T15) and constant query counts of the product screens (T16)."""

import csv
import io
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.catalogue.services import options, variants

from .catalogue_fixtures import *  # noqa: F403

EXPORT = "portal:product_export"


def read_csv(response) -> list[list[str]]:
    text = response.content.decode("utf-8")
    assert text.startswith("\ufeff")
    return list(csv.reader(io.StringIO(text[1:], newline=""), delimiter=";"))


# --- T15 ----------------------------------------------------------------


@pytest.mark.django_db
def test_export_one_row_per_variant_with_excel_format(owner_client, owner, make_product):
    product = make_product("Box", price=Decimal("49.90"))
    options.add_option(product, actor=owner, name_it="Size", values=["S", "L"])
    variants.generate_variants(product, actor=owner)
    make_product("Rosa", price=Decimal("5.00"))
    response = owner_client.get(reverse(EXPORT))
    assert response.status_code == 200
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"].startswith('attachment; filename="products-')
    rows = read_csv(response)
    assert rows[0][0] == "SKU" and rows[0][5] == "Price"
    assert len(rows) == 1 + 3  # 2 variants of the box + 1 rose
    box_rows = [r for r in rows[1:] if r[1] == "Box"]
    assert {r[3] for r in box_rows} == {"Size: S", "Size: L"}
    assert all(r[5] == "49,90" for r in box_rows)


@pytest.mark.django_db
def test_export_neutralises_formulas(owner_client, owner, category):
    from apps.catalogue.services import products

    for name in ("=SUM(A1)", "+1", "-1", "@x"):
        products.create_product(actor=owner, category=category, name_it=name)
    names = {r[1] for r in read_csv(owner_client.get(reverse(EXPORT)))[1:]}
    assert names == {"'=SUM(A1)", "'+1", "'-1", "'@x"}


@pytest.mark.django_db
def test_staff_may_export(staff_client, make_product):
    make_product("Rosa")
    assert staff_client.get(reverse(EXPORT)).status_code == 200


@pytest.mark.django_db
def test_filtered_export_equals_the_filtered_list(owner_client, make_product):
    make_product("Rosa rossa")
    make_product("Giglio")
    params = {"q": "rossa"}
    listed = owner_client.get(reverse("portal:product_list"), params).content.decode()
    rows = read_csv(owner_client.get(reverse(EXPORT), params))[1:]
    assert [r[1] for r in rows] == ["Rosa rossa"]
    assert "Rosa rossa" in listed and "Giglio" not in listed


@pytest.mark.django_db
def test_export_of_selected_ids_and_limits(owner_client, make_product, fast_products):
    a, b = make_product("A"), make_product("B")
    rows = read_csv(owner_client.get(reverse(EXPORT), {"ids": f"{a.pk},{b.pk}"}))[1:]
    assert {r[1] for r in rows} == {"A", "B"}
    only = read_csv(owner_client.get(reverse(EXPORT), {"ids": str(a.pk)}))[1:]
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
def test_csv_query_count_is_constant(owner_client, make_product, fast_products):
    path = reverse(EXPORT)
    fast_products(3)
    count_queries(owner_client, path)
    few = count_queries(owner_client, path)
    fast_products(40, prefix="More")
    assert count_queries(owner_client, path) == few
