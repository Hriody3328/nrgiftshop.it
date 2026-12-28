"""Who may call which catalogue route (plan-002 T09) and nested-id isolation (T10, S3).
Taxonomy routes (categories) are covered by their own tests."""

from dataclasses import dataclass
from decimal import Decimal

import pytest
from django.conf import settings
from django.shortcuts import resolve_url
from django.test import Client
from django.urls import reverse

from apps.catalogue.services import images, options, variants

from .catalogue_fixtures import *  # noqa: F403


@dataclass
class Objs:
    product_id: int
    image_id: int
    option_id: int
    value_id: int
    variant_id: int


@pytest.fixture
def objs(owner, make_product, make_upload) -> Objs:
    product = make_product("Box")
    image = images.add_product_image(product, make_upload(), actor=owner)
    option = options.add_option(product, actor=owner, name_it="Size", values=["S", "L"])
    variants.generate_variants(product, actor=owner)
    return Objs(
        product.pk, image.pk, option.pk, option.values.first().pk, product.variants.first().pk
    )


# (url name, method, owner_only, kwargs from Objs)
P = ("product_id",)
ROUTES = [
    ("product_list", "get", False, ()),
    ("product_view_pref", "post", False, ()),
    ("product_per_page_pref", "post", False, ()),
    ("product_export", "get", False, ()),
    ("product_bulk", "post", False, ()),
    ("product_bulk_price", "get", True, ()),
    ("product_bulk_price", "post", True, ()),
    ("product_new", "get", False, ()),
    ("product_new", "post", False, ()),
    ("product_new_preview", "post", False, ()),
    ("product_preview", "post", False, P),
    ("product_edit", "get", False, P),
    ("product_edit", "post", False, P),
    ("product_active", "post", False, P),
    ("product_duplicate", "post", False, P),
    ("product_delete", "get", True, P),
    ("product_delete", "post", True, P),
    ("product_history", "get", True, P),
    ("product_prices", "get", True, P),
    ("price_changes", "get", True, ()),
    ("price_changes_doc", "get", True, ()),
    ("price_changes_pdf", "get", True, ()),
    ("price_changes_xlsx", "get", True, ()),
    ("product_image_add", "post", False, P),
    ("product_image_edit", "post", False, (*P, "image_id")),
    ("product_image_delete", "post", False, (*P, "image_id")),
    ("product_option_add", "post", False, P),
    ("product_option_edit", "post", False, (*P, "option_id")),
    ("product_option_delete", "post", False, (*P, "option_id")),
    ("product_value_delete", "post", False, (*P, "option_id", "value_id")),
    ("product_variants_generate", "post", False, P),
    ("product_variant_new", "get", False, P),
    ("product_variant_new", "post", False, P),
    ("product_variant_edit", "get", False, (*P, "variant_id")),
    ("product_variant_edit", "post", False, (*P, "variant_id")),
    ("product_variant_default", "post", False, (*P, "variant_id")),
    ("product_variant_delete", "post", True, (*P, "variant_id")),
]
IDS = [f"{name}-{method}" for name, method, *_ in ROUTES]


def call(client: Client, objs: Objs, name: str, method: str, keys: tuple[str, ...]):
    path = reverse(f"portal:{name}", kwargs={k: getattr(objs, k) for k in keys})
    return getattr(client, method)(path)


def is_login_redirect(response) -> bool:
    login = resolve_url(settings.LOGIN_URL)
    return response.status_code == 302 and response["Location"].startswith(login)


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "method", "owner_only", "keys"), ROUTES, ids=IDS)
def test_anonymous_goes_to_login(objs, name, method, owner_only, keys):
    assert is_login_redirect(call(Client(), objs, name, method, keys))


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "method", "owner_only", "keys"), ROUTES, ids=IDS)
def test_customer_is_forbidden(customer, objs, name, method, owner_only, keys):
    client = Client()
    client.force_login(customer)
    assert call(client, objs, name, method, keys).status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "method", "owner_only", "keys"), ROUTES, ids=IDS)
def test_staff_matches_the_api_table(staff_client, objs, name, method, owner_only, keys):
    response = call(staff_client, objs, name, method, keys)
    if owner_only:
        assert response.status_code == 403
    else:
        assert response.status_code in (200, 302, 400, 409, 422)
        assert not is_login_redirect(response)


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "method", "owner_only", "keys"), ROUTES, ids=IDS)
def test_owner_reaches_every_route(owner_client, objs, name, method, owner_only, keys):
    response = call(owner_client, objs, name, method, keys)
    assert response.status_code in (200, 302, 400, 409, 422)
    assert not is_login_redirect(response)


@pytest.mark.django_db
def test_get_on_a_post_only_route_is_405(owner_client, objs):
    path = reverse("portal:product_active", kwargs={"product_id": objs.product_id})
    assert owner_client.get(path).status_code == 405


# --- T10: ids of another product / unknown product -> 404 ---------------


@pytest.fixture
def other_product_id(make_product) -> int:
    return make_product("Other", price=Decimal("3.00")).pk


NESTED = [
    ("product_image_edit", "post", ("image_id",)),
    ("product_image_delete", "post", ("image_id",)),
    ("product_option_edit", "post", ("option_id",)),
    ("product_option_delete", "post", ("option_id",)),
    ("product_value_delete", "post", ("option_id", "value_id")),
    ("product_variant_edit", "get", ("variant_id",)),
    ("product_variant_edit", "post", ("variant_id",)),
    ("product_variant_default", "post", ("variant_id",)),
    ("product_variant_delete", "post", ("variant_id",)),
]


@pytest.mark.django_db
@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
@pytest.mark.parametrize(
    ("name", "method", "keys"), NESTED, ids=[n[0] + "-" + n[1] for n in NESTED]
)
def test_nested_id_of_another_product_is_404(
    request, who, objs, other_product_id, name, method, keys
):
    client = request.getfixturevalue(who)
    if who == "staff_client" and name == "product_variant_delete":
        pytest.skip("owner-only route: staff gets 403 before the lookup")
    kwargs = {"product_id": other_product_id, **{k: getattr(objs, k) for k in keys}}
    response = getattr(client, method)(reverse(f"portal:{name}", kwargs=kwargs))
    assert response.status_code == 404


@pytest.mark.django_db
def test_value_of_another_option_is_404(owner_client, owner, objs, make_product):
    other = make_product("Other", price=Decimal("3.00"))
    other_option = options.add_option(other, actor=owner, name_it="Colour", values=["Red"])
    path = reverse(
        "portal:product_value_delete",
        kwargs={"product_id": other.pk, "option_id": other_option.pk, "value_id": objs.value_id},
    )
    assert owner_client.post(path).status_code == 404
    edit = reverse(
        "portal:product_option_edit", kwargs={"product_id": other.pk, "option_id": other_option.pk}
    )
    response = owner_client.post(
        edit, {"op": "rename_value", "value_id": objs.value_id, "value_it": "X"}
    )
    assert response.status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "method"),
    [
        ("product_edit", "get"),
        ("product_preview", "post"),
        ("product_active", "post"),
        ("product_duplicate", "post"),
        ("product_delete", "get"),
        ("product_history", "get"),
        ("product_image_add", "post"),
        ("product_option_add", "post"),
        ("product_variants_generate", "post"),
        ("product_variant_new", "get"),
    ],
)
def test_unknown_product_is_404(owner_client, name, method):
    path = reverse(f"portal:{name}", kwargs={"product_id": 999999})
    assert getattr(owner_client, method)(path).status_code == 404
