"""Portal product screens over HTTP: list, filters, view toggle, new / edit, status, copy,
delete, preview, history, photos, options and variants (plan-002 T06 to T08, T13, T17, T19, T24)."""

import re
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse
from django.utils.html import escape

from apps.audit.models import ActivityLog
from apps.catalogue import hooks
from apps.catalogue.models import Product, ProductImage, Variant
from apps.catalogue.services import images, options, prices, products
from apps.catalogue.services.prices import FROM_PRODUCT
from apps.portal.models import PortalPreference

from .catalogue_fixtures import *  # noqa: F403
from .catalogue_fixtures import HX


def gt(text: str) -> str:
    """The portal is English only (2026-12-21): a portal string is its msgid."""
    return text


LIST = "portal:product_list"


def url(name, **kw):
    return reverse(f"portal:{name}", kwargs=kw)


def form_data(product, **over):
    """A valid edit-form POST for `product` (owner / single variant)."""
    data = {
        "name_it": product.name_it,
        "category": product.category_id,
        "returnable": "1",
        "loaded_at": product.updated_at.isoformat(),
        "weight_g": "0",
    }
    only = product.variants.all()
    if len(only) == 1 and not product.options.exists():  # the form shows the one variant
        data["variant_id"] = only[0].pk
        data["variant_loaded_at"] = only[0].updated_at.isoformat()
    data.update(over)
    return data


# --- list ---------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_list_renders_table_and_site_view(who, request, make_product):
    client = request.getfixturevalue(who)
    make_product("Rosa rossa", photo=True)
    table = client.get(url("product_list"))
    assert table.status_code == 200
    html = table.content.decode()
    assert "Rosa rossa" in html and 'class="p-table' in html
    site = client.get(url("product_list"), {"view": "site"})
    assert site.status_code == 200
    assert 'class="p-grid"' in site.content.decode() and 'class="pc' in site.content.decode()


@pytest.mark.django_db
def test_empty_states(owner_client, make_product):
    assert gt("No products yet") in owner_client.get(url(LIST.split(":")[1])).content.decode()
    make_product("Rosa")
    html = owner_client.get(url("product_list"), {"q": "zzzz"}).content.decode()
    assert gt("No products match") in html and gt("Clear filters") in html


@pytest.mark.django_db
def test_price_column_shows_from_when_variants_differ(owner_client, owner, make_product):
    product = make_product("Box")
    options.add_option(product, actor=owner, name_it="Size", values=["S", "L"])
    from apps.catalogue.services import variants

    variants.generate_variants(product, actor=owner)
    large = Variant.objects.get(product=product, value1__value_it="L")
    from apps.catalogue.services import prices

    prices.set_variant_price(large, Decimal("30.00"), None, actor=owner, source=FROM_PRODUCT)
    html = owner_client.get(url("product_list")).content.decode()
    assert gt("from") in html and "€10.00" in html


@pytest.mark.django_db
def test_view_toggle_is_saved_per_user_and_query_overrides_once(
    owner_client, staff_client, owner, make_product
):
    make_product("Rosa")
    response = owner_client.post(
        url("product_view_pref"), {"view": "site", "next": "/portal/products/"}
    )
    assert response.status_code == 302 and response["Location"] == "/portal/products/"
    assert 'class="p-grid"' in owner_client.get(url("product_list")).content.decode()
    # the other user keeps the default
    assert 'class="p-table' in staff_client.get(url("product_list")).content.decode()
    # ?view= overrides one request without saving
    assert (
        'class="p-table'
        in owner_client.get(url("product_list"), {"view": "table"}).content.decode()
    )
    assert PortalPreference.objects.get(user=owner).value == "site"


@pytest.mark.django_db
def test_view_pref_rejects_bad_value_and_off_site_next(owner_client):
    assert owner_client.post(url("product_view_pref"), {"view": "grid"}).status_code == 400
    response = owner_client.post(
        url("product_view_pref"), {"view": "table", "next": "https://evil.example/x"}
    )
    assert response.status_code == 302 and response["Location"] == url("product_list")


@pytest.mark.django_db
def test_search_name_it_en_and_sku(owner_client, make_product):
    a = make_product("Rosa rossa")
    b = make_product("Giglio", name_en="Lily")
    sku_b = Variant.objects.get(product=b).sku

    def names(**params):  # the list shows the English name, else the Italian one (D0012)
        html = owner_client.get(url("product_list"), params).content.decode()
        return [n for n in ("Rosa rossa", "Lily") if n in html]

    assert names(q="rossa") == ["Rosa rossa"]
    assert names(q="giglio") == ["Lily"]
    assert names(q=sku_b.lower()) == ["Lily"]
    assert a.pk != b.pk and names() == ["Rosa rossa", "Lily"]


@pytest.mark.django_db
def test_filters_status_tag_category_sort(owner_client, owner, category, make_product):
    from apps.catalogue.models import Category

    other = Category.objects.create(slug="casa", name_it="Casa")
    live = make_product("Online uno", active=True)
    off = make_product("Offline due", is_new=True)
    nop = products.create_product(actor=owner, category=other, name_it="Senza prezzo")
    cheap = make_product("Cheap", price=Decimal("2.00"))

    def names(**params):
        html = owner_client.get(url("product_list"), params).content.decode()
        return {p.name_it for p in Product.objects.all() if f"<strong>{p.name_it}</strong>" in html}

    assert names(status="active") == {live.name_it}
    assert names(status="inactive") == {off.name_it, nop.name_it, cheap.name_it}
    assert names(status="no_price") == {nop.name_it}
    assert names(tag="new") == {off.name_it}
    assert names(cat=other.pk) == {nop.name_it}
    assert names(status="demo") == set()
    html = owner_client.get(url("product_list"), {"sort": "price"}).content.decode()
    assert html.index("Cheap") < html.index("Online uno")


@pytest.mark.django_db
def test_list_has_a_numbered_pager(owner_client, fast_products):
    fast_products(45)
    first = owner_client.get(url("product_list")).content.decode()
    assert first.count('name="ids"') == 20
    assert 'class="p-pager"' in first and "1\u201320" in first
    assert 'aria-current="page">1<' in first and "page=2" in first and "page=3" in first
    assert 'rel="next"' in first and 'rel="prev"' not in first
    assert "Load more" not in first
    last = owner_client.get(url("product_list"), {"page": 3}).content.decode()
    assert last.count('name="ids"') == 5 and "41\u201345" in last
    assert 'rel="prev"' in last and 'rel="next"' not in last


@pytest.mark.django_db
def test_phone_scroll_loader_points_at_the_next_page(owner_client, fast_products):
    """Phones load pages while scrolling (#p-more, hidden from 768 px by CSS; catalogue.js reads its
    data-*): the list URL without a page, this page, the page count, and the window size of 100.
    The last page says that every product is shown."""
    fast_products(45)
    first = owner_client.get(url("product_list"), {"sort": "price"}).content.decode()
    assert 'id="p-rows"' in first and 'id="p-more"' in first and "data-scroll-window" in first
    assert 'data-items="#p-rows"' in first and 'data-keep="100"' in first
    assert 'data-page="1" data-pages="3"' in first
    assert 'data-url="/portal/products/?sort=price"' in first
    site = owner_client.get(url("product_list"), {"view": "site"}).content.decode()
    assert 'data-items="#grid"' in site
    last = owner_client.get(url("product_list"), {"page": 3}).content.decode()
    assert 'class="p-loadmore is-end"' in last and 'data-page="3"' in last
    assert "All 45 products shown" in last  # the portal is English


@pytest.mark.django_db
def test_pager_keeps_filters_and_site_view(owner_client, fast_products):
    fast_products(25)
    html = owner_client.get(url("product_list"), {"view": "site", "sort": "price"}).content.decode()
    assert html.count('<li class="p-gcell"') == 20
    assert "sort=price" in html and "view=site" in html and "page=2" in html


@pytest.mark.django_db
def test_rows_per_page_is_saved_per_user(owner_client, staff_client, owner, fast_products):
    fast_products(45)
    html = owner_client.get(url("product_list")).content.decode()
    assert 'name="per_page"' in html and '<option value="500">' in html
    assert '<option value="20" selected>' in html  # default
    back = "/portal/products/?sort=price"
    response = owner_client.post(url("product_per_page_pref"), {"per_page": "30", "next": back})
    assert response.status_code == 302 and response["Location"] == back  # filters kept, page 1
    html = owner_client.get(url("product_list")).content.decode()
    assert html.count('name="ids"') == 30 and '<option value="30" selected>' in html
    assert "page=2" in html and "page=3" not in html
    owner_client.post(url("product_per_page_pref"), {"per_page": "100"})
    assert owner_client.get(url("product_list")).content.decode().count('name="ids"') == 45
    # the other user keeps the default
    assert staff_client.get(url("product_list")).content.decode().count('name="ids"') == 20
    assert PortalPreference.objects.get(user=owner, key="products.per_page").value == "100"


@pytest.mark.django_db
def test_rows_per_page_rejects_other_values_and_off_site_next(owner_client):
    for bad in ("25", "1000", "0", "-1", "", "abc"):
        response = owner_client.post(url("product_per_page_pref"), {"per_page": bad})
        assert response.status_code == 400, bad
    response = owner_client.post(
        url("product_per_page_pref"), {"per_page": "50", "next": "https://evil.example/x"}
    )
    assert response.status_code == 302 and response["Location"] == url("product_list")
    assert owner_client.get(url("product_per_page_pref")).status_code == 405


@pytest.mark.django_db
def test_pager_and_sort_swap_the_list_in_place(owner_client, fast_products):
    """Pager, page size and sort headers update #p-results by HTMX (no reload, no jump to the top);
    they stay plain links / forms without JS."""
    fast_products(25)
    html = owner_client.get(url("product_list")).content.decode()
    box = re.search(r'<div id="p-results"[^>]*>', html).group(0)
    assert 'hx-select="#p-results"' in box and 'hx-swap="outerHTML show:none"' in box
    # D0011: the rows inside #p-results do not inherit its target (they open their page);
    # the pager and the sort headers name the in-place swap themselves
    assert 'hx-disinherit="hx-target hx-select hx-swap hx-indicator"' in box
    pager = re.search(r'<nav class="p-pager"[^>]*>', html).group(0)
    assert 'hx-boost="true"' in pager and 'hx-target="#p-results"' in pager
    thead = re.search(r"<thead[^>]*>", html).group(0)
    assert 'hx-boost="true"' in thead and 'hx-swap="outerHTML show:none"' in thead
    assert re.search(r'<form class="p-perpage"[^>]*hx-push-url="/portal/products/', html)
    assert '"scrollIntoViewOnBoost":false' in html
    # an HTMX page request still gets the whole page, so hx-select finds #p-results
    page2 = owner_client.get(url("product_list"), {"page": 2}, **HX).content.decode()
    assert 'id="p-results"' in page2 and page2.count('name="ids"') == 5


@pytest.mark.django_db
def test_data_grid_cells(owner_client, make_product):
    make_product("Rosa", price=Decimal("8.00"), active=True)
    html = owner_client.get(url("product_list")).content.decode()
    assert 'class="p-table p-products p-dg"' in html
    assert 'class="p-sku"' in html and 'class="p-cat"' in html and 'class="p-num"' in html
    assert 'class="p-pill p-dot"' in html and "&#9998;" not in html  # svg pencil, no emoji
    assert 'class="p-sort"' in html and 'aria-sort="ascending"' in html


@pytest.mark.django_db
def test_search_box_filters_while_typing(owner_client, fast_products):
    """The search box asks for the list as you type (no Enter); the swapped part always exists, even
    with no match, and the count / export link / view switch come along out of band."""
    fast_products(3)
    html = owner_client.get(url("product_list")).content.decode()
    assert 'hx-trigger="input changed delay:350ms, search"' in html
    assert 'hx-target="#p-list"' in html and 'hx-push-url="true"' in html
    assert 'hx-select-oob="#p-stats,#p-count,#p-export,#p-export-m,#p-view-next"' in html
    for oob_id in ("p-count", "p-export", "p-export-m", "p-view-next"):
        assert f'id="{oob_id}"' in html
    empty = owner_client.get(url("product_list"), {"q": "no-such-thing-xyz"}).content.decode()
    assert 'id="p-list"' in empty and 'id="p-count">0<' in empty


@pytest.mark.django_db
def test_no_pager_on_a_single_page(owner_client, fast_products):
    fast_products(3)
    html = owner_client.get(url("product_list")).content.decode()
    assert "1\u20133" in html and 'class="p-pages"' not in html


# --- new / edit ---------------------------------------------------------


@pytest.mark.django_db
def test_new_owner_with_price_comma(owner_client, category):
    assert owner_client.get(url("product_new")).status_code == 200
    response = owner_client.post(
        url("product_new"),
        {
            "name_it": "Tulipano",
            "category": category.pk,
            "returnable": "0",
            "price": "49,90",
            "weight_g": "300",
        },
    )
    assert response.status_code == 302
    product = Product.objects.get(name_it="Tulipano")
    assert response["Location"] == url("product_edit", product_id=product.pk)
    variant = product.variants.get()
    assert variant.price == Decimal("49.90") and variant.weight_g == 300 and not product.returnable
    assert not product.active


@pytest.mark.django_db
def test_new_staff_cannot_set_a_price(staff_client, category):
    html = staff_client.get(url("product_new")).content.decode()
    assert 'name="price"' not in html and gt("Price set by the owner") in html
    response = staff_client.post(
        url("product_new"),
        {
            "name_it": "Tulipano",
            "category": category.pk,
            "returnable": "1",
            "price": "49,90",
            "compare_at_price": "60",
        },
    )
    assert response.status_code == 302
    variant = Variant.objects.get(product__name_it="Tulipano")
    assert variant.price is None and variant.compare_at_price is None and not variant.active


@pytest.mark.django_db
def test_new_validation_errors_are_422(owner_client, category):
    response = owner_client.post(url("product_new"), {"name_it": "", "category": category.pk})
    assert response.status_code == 422
    assert gt("Please check the fields marked in red.") in response.content.decode()
    bad_price = owner_client.post(
        url("product_new"),
        {"name_it": "X", "category": category.pk, "returnable": "1", "price": "abc"},
    )
    assert bad_price.status_code == 422 and not Product.objects.exists()


@pytest.mark.django_db
def test_edit_saves_texts_flags_and_logs(owner_client, owner, make_product, occasion):
    product = make_product("Rosa")
    response = owner_client.post(
        url("product_edit", product_id=product.pk),
        form_data(
            product,
            name_it="Rosa rossa",
            name_en="Red rose",
            occasions=[occasion.pk],
            is_new="on",
            price="12,50",
        ),
    )
    assert response.status_code == 302
    product.refresh_from_db()
    assert (product.name_it, product.name_en, product.is_new) == ("Rosa rossa", "Red rose", True)
    assert list(product.occasions.all()) == [occasion]
    assert product.variants.get().price == Decimal("12.50")
    assert ActivityLog.objects.filter(action="catalogue.product_updated").exists()
    row = ActivityLog.objects.get(action="catalogue.price_changed", data__new="12.50")
    assert row.data["source"] == {"kind": "product", "ref_id": None, "ref": ""}
    history = owner_client.get(url("product_history", product_id=product.pk)).content.decode()
    assert "<s>€10.00</s> &rarr; <b>€12.50</b>" in history and "Product page" in history


@pytest.mark.django_db
def test_edit_staff_post_with_prices_leaves_prices_unchanged(staff_client, make_product):
    product = make_product("Rosa", price=Decimal("10.00"))
    html = staff_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert 'name="price"' not in html and gt("Price set by the owner") in html and "€10.00" in html
    response = staff_client.post(
        url("product_edit", product_id=product.pk),
        form_data(product, name_it="Rosa 2", price="1,00", compare_at_price="99"),
    )
    assert response.status_code == 302
    variant = product.variants.get()
    assert variant.price == Decimal("10.00") and variant.compare_at_price is None
    product.refresh_from_db()
    assert product.name_it == "Rosa 2"


@pytest.mark.django_db
def test_edit_stale_loaded_at_is_409_and_saves_nothing(owner_client, make_product):
    product = make_product("Rosa")
    data = form_data(product, name_it="Mine")
    Product.objects.get(pk=product.pk).save()  # someone else saved after the form was loaded
    response = owner_client.post(url("product_edit", product_id=product.pk), data)
    assert response.status_code == 409
    assert escape(gt("This product was changed by someone else.")) in response.content.decode()
    product.refresh_from_db()
    assert product.name_it == "Rosa"


@pytest.mark.django_db
def test_edit_invalid_price_pair_is_422_and_atomic(owner_client, make_product):
    product = make_product("Rosa", price=Decimal("10.00"))
    response = owner_client.post(
        url("product_edit", product_id=product.pk),
        form_data(product, name_it="Changed", price="10", compare_at_price="5"),
    )
    assert response.status_code == 422
    product.refresh_from_db()
    assert product.name_it == "Rosa"  # the product part rolled back with the variant part


@pytest.mark.django_db
def test_edit_page_of_several_variants_has_no_price_fields(owner_client, owner, make_product):
    product = make_product("Box")
    options.add_option(product, actor=owner, name_it="Size", values=["S", "L"])
    from apps.catalogue.services import variants

    variants.generate_variants(product, actor=owner)
    html = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert html.count('class="pv-row') == 2
    assert 'name="price"' not in html and 'name="variant_id"' not in html


@pytest.mark.django_db
def test_edit_page_form_carries_full_precision_loaded_at(owner_client, make_product):
    product = make_product("Rosa")
    html = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert product.updated_at.isoformat() in html


# --- status / copy / delete ---------------------------------------------


@pytest.mark.django_db
def test_active_refused_without_photo_then_allowed(owner_client, make_product, make_upload, owner):
    product = make_product("Rosa")
    target = url("product_active", product_id=product.pk)
    refused = owner_client.post(target, {"active": "1"}, **HX)
    assert refused.status_code == 409
    assert escape(gt("At least one photo is needed.")) in refused.content.decode()
    images.add_product_image(product, make_upload(), actor=owner)
    ok = owner_client.post(target, {"active": "1"}, **HX)
    assert ok.status_code == 200
    html = ok.content.decode()
    assert 'hx-swap-oob="true"' in html and gt("Take offline") in html
    assert Product.objects.get(pk=product.pk).active
    plain = owner_client.post(target, {"active": "0"})
    assert plain.status_code == 302 and not Product.objects.get(pk=product.pk).active
    assert ActivityLog.objects.filter(action="catalogue.product_activated").exists()


@pytest.mark.django_db
def test_duplicate_owner_keeps_price_staff_copy_has_none(owner_client, staff_client, make_product):
    product = make_product("Rosa", photo=True, active=True)
    response = owner_client.post(url("product_duplicate", product_id=product.pk))
    copy = Product.objects.exclude(pk=product.pk).get()
    assert response["Location"] == url("product_edit", product_id=copy.pk)
    assert not copy.active and copy.variants.get().price == Decimal("10.00")
    staff_client.post(url("product_duplicate", product_id=product.pk))
    staff_copy = Product.objects.exclude(pk__in=[product.pk, copy.pk]).get()
    assert not staff_copy.active and staff_copy.variants.get().price is None


@pytest.mark.django_db
def test_delete_owner_only_with_confirm_and_blockers(owner_client, staff_client, make_product):
    product = make_product("Rosa")
    target = url("product_delete", product_id=product.pk)
    assert staff_client.get(target).status_code == 403
    assert staff_client.post(target).status_code == 403
    page = owner_client.get(target)
    assert page.status_code == 200 and gt("Delete for good") in page.content.decode()

    hooks.register_delete_blocker(lambda ids: ["Used in order 5."])
    blocked = owner_client.post(target)
    assert blocked.status_code == 409
    assert (
        "Used in order 5." in blocked.content.decode()
        and Product.objects.filter(pk=product.pk).exists()
    )

    hooks.clear_hooks()
    gone = owner_client.post(target)
    assert gone.status_code == 302 and not Product.objects.filter(pk=product.pk).exists()


# --- live preview (T19) -------------------------------------------------


@pytest.mark.django_db
def test_preview_renders_unsaved_values_and_writes_nothing(owner_client, category, make_product):
    product = make_product("Rosa", price=Decimal("10.00"))
    logs, rows = ActivityLog.objects.count(), Product.objects.count()
    response = owner_client.post(
        url("product_preview", product_id=product.pk),
        {
            "name_it": "Nome nuovo",
            "category": category.pk,
            "price": "20,00",
            "compare_at_price": "30,00",
            "is_new": "on",
        },
        **HX,
    )
    html = response.content.decode()
    assert response.status_code == 200 and "<html" not in html
    assert "Nome nuovo" in html and "€20.00" in html and "-33%" in html
    new_page = owner_client.post(
        url("product_new_preview"), {"name_it": "Bozza", "category": category.pk}, **HX
    )
    assert "Bozza" in new_page.content.decode() and gt("Price needed") in new_page.content.decode()
    assert (ActivityLog.objects.count(), Product.objects.count()) == (logs, rows)
    product.refresh_from_db()
    assert product.name_it == "Rosa" and product.variants.get().price == Decimal("10.00")


@pytest.mark.django_db
def test_preview_staff_price_is_ignored(staff_client, category, make_product):
    product = make_product("Rosa", price=Decimal("10.00"))
    html = staff_client.post(
        url("product_preview", product_id=product.pk),
        {"name_it": "Rosa", "category": category.pk, "price": "99,00"},
        **HX,
    ).content.decode()
    assert "€10.00" in html and "99.00" not in html and "99,00" not in html


# --- history (T08) ------------------------------------------------------


@pytest.mark.django_db
def test_history_owner_sees_price_changes_staff_forbidden(
    owner_client, staff_client, owner, make_product
):
    from apps.catalogue.services import prices

    product = make_product("Rosa", price=Decimal("49.00"))
    prices.set_variant_price(
        product.variants.get(), Decimal("53.90"), None, actor=owner, source=FROM_PRODUCT
    )
    target = url("product_history", product_id=product.pk)
    assert staff_client.get(target).status_code == 403
    html = owner_client.get(target).content.decode()
    assert "<s>€49.00</s> &rarr; <b>€53.90</b>" in html and "+10%" in html
    assert gt("Product created") in html


@pytest.mark.django_db
def test_history_opens_in_the_editor_dialog_and_filters_by_kind(owner_client, owner, make_product):
    """Owner 2026-12-29: history, price changes and delete open in the editor's dialog."""
    product = make_product("Rosa", price=Decimal("10.00"))
    owner_client.post(url("product_active", product_id=product.pk), {"active": "0"})
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    edit = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    for name in ("product_history", "product_prices", "product_delete"):
        assert f'hx-get="{url(name, product_id=product.pk)}?modal=1"' in edit

    target = url("product_history", product_id=product.pk)
    dialog = owner_client.get(target, {"modal": 1}, **HX).content.decode()
    assert "<html" not in dialog and "data-pe-close" in dialog
    assert "Option added" in dialog and "Product created" in dialog
    variants = owner_client.get(target, {"modal": 1, "kind": "variant"}, **HX).content.decode()
    assert "Option added" in variants and "Product created" not in variants
    assert "No changes yet" in owner_client.get(target, {"kind": "photo"}).content.decode()
    assert "Product created" in owner_client.get(target, {"kind": "nonsense"}).content.decode()


@pytest.mark.django_db
def test_history_names_the_changed_fields(owner_client, owner, make_product):
    product = make_product("Rosa")
    products.update_product(
        product, actor=owner, loaded_at=product.updated_at, short_it="Bella", returnable=False
    )
    html = owner_client.get(url("product_history", product_id=product.pk)).content.decode()
    assert "<li>Short text (IT)</li>" in html and "short_it" not in html


@pytest.mark.django_db
def test_delete_from_the_editor_dialog(owner_client, make_product):
    product = make_product("Rosa")
    target = url("product_delete", product_id=product.pk) + "?modal=1"
    ask = owner_client.get(target, **HX).content.decode()
    assert "<html" not in ask and f'hx-post="{target}"' in ask
    hooks.register_delete_blocker(lambda ids: ["Used in order 5."])
    blocked = owner_client.post(target, **HX)
    html = blocked.content.decode()
    assert blocked.status_code == 409 and "Used in order 5." in html and "<html" not in html
    hooks.clear_hooks()
    gone = owner_client.post(target, **HX)
    assert gone.status_code == 204 and "HX-Location" in gone
    assert not Product.objects.filter(pk=product.pk).exists()


# --- photos, options, variants ------------------------------------------


@pytest.mark.django_db
def test_image_upload_move_alt_delete_and_limit(owner_client, make_product, make_upload, owner):
    product = make_product("Rosa")
    add = url("product_image_add", product_id=product.pk)
    response = owner_client.post(add, {"image": make_upload()}, **HX)
    assert response.status_code == 200 and 'id="panel-images"' in response.content.decode()
    owner_client.post(add, {"image": make_upload()}, **HX)
    first, second = ProductImage.objects.filter(product=product)
    edit = url("product_image_edit", product_id=product.pk, image_id=second.pk)
    assert owner_client.post(edit, {"move": "up"}, **HX).status_code == 200
    assert list(ProductImage.objects.filter(product=product).values_list("pk", flat=True)) == [
        second.pk,
        first.pk,
    ]
    assert (
        owner_client.post(edit, {"alt_it": "Una rosa", "alt_en": "A rose"}, **HX).status_code == 200
    )
    second.refresh_from_db()
    assert second.alt_it == "Una rosa"
    for _ in range(4):
        owner_client.post(add, {"image": make_upload()}, **HX)
    assert ProductImage.objects.filter(product=product).count() == 6
    seventh = owner_client.post(add, {"image": make_upload()}, **HX)
    assert seventh.status_code == 409 and "limit" in seventh.content.decode().lower()
    delete = url("product_image_delete", product_id=product.pk, image_id=first.pk)
    assert owner_client.post(delete, **HX).status_code == 200
    assert ProductImage.objects.filter(product=product).count() == 5


@pytest.mark.django_db
def test_image_upload_rejects_bad_files(owner_client, make_product):
    from django.core.files.uploadedfile import SimpleUploadedFile

    product = make_product("Rosa")
    add = url("product_image_add", product_id=product.pk)
    svg = SimpleUploadedFile("x.jpg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>")
    response = owner_client.post(add, {"image": svg}, **HX)
    assert response.status_code == 422 and not ProductImage.objects.exists()
    assert owner_client.post(add, {}, **HX).status_code == 422


@pytest.mark.django_db
def test_image_actions_without_htmx_redirect_with_message(owner_client, make_product, make_upload):
    product = make_product("Rosa")
    response = owner_client.post(
        url("product_image_add", product_id=product.pk), {"image": make_upload()}
    )
    assert response.status_code == 302 and response["Location"].endswith("#panel-images")
    assert ProductImage.objects.filter(product=product).count() == 1


@pytest.mark.django_db
def test_options_values_generate_and_variant_pages(owner_client, staff_client, make_product):
    product = make_product("Box")
    add = url("product_option_add", product_id=product.pk)
    response = owner_client.post(
        add, {"name_it": "Taglia", "name_en": "Size", "values": "S=Small, L, XL"}, **HX
    )
    assert response.status_code == 200
    option = product.options.get()
    assert [v.value_it for v in option.values.all()] == ["S", "L", "XL"]
    third = owner_client.post(add, {"name_it": "Colore", "values": "Rosso"}, **HX)
    assert third.status_code == 200
    over = owner_client.post(add, {"name_it": "Terzo", "values": "x"}, **HX)
    assert over.status_code == 409
    owner_client.post(
        url(
            "product_option_delete",
            product_id=product.pk,
            option_id=product.options.get(position=2).pk,
        ),
        **HX,
    )

    gen = owner_client.post(url("product_variants_generate", product_id=product.pk), **HX)
    assert gen.status_code == 200 and product.variants.count() == 3
    html = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert gt("Make default") in html
    assert "pv-missing" not in html  # every combination has its variant: no "Create n variants"

    variant = product.variants.exclude(is_default=True).first()
    page = owner_client.get(
        url("product_variant_edit", product_id=product.pk, variant_id=variant.pk)
    )
    assert page.status_code == 200 and 'name="price"' in page.content.decode()
    staff_page = staff_client.get(
        url("product_variant_edit", product_id=product.pk, variant_id=variant.pk)
    )
    assert 'name="price"' not in staff_page.content.decode()
    saved = owner_client.post(
        url("product_variant_edit", product_id=product.pk, variant_id=variant.pk),
        {
            "loaded_at": variant.updated_at.isoformat(),
            "value1": variant.value1_id,
            "sku": "BOX-2",
            "price": "12,00",
            "weight_g": "10",
            "low_stock_threshold": "5",
            "active": "on",
        },
    )
    assert saved.status_code == 302
    variant.refresh_from_db()
    assert (variant.sku, variant.price, variant.active, variant.low_stock_threshold) == (
        "BOX-2",
        Decimal("12.00"),
        True,
        5,
    )

    default = owner_client.post(
        url("product_variant_default", product_id=product.pk, variant_id=variant.pk), **HX
    )
    assert default.status_code == 200 and Variant.objects.get(pk=variant.pk).is_default


@pytest.mark.django_db
def test_missing_combinations_are_counted_and_offered(owner_client, make_product):
    product = make_product("Box")
    owner_client.post(
        url("product_option_add", product_id=product.pk),
        {"name_it": "Colore", "values": "Rosso, Blu, Verde"},
        **HX,
    )
    html = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert "2 combinations have no variant yet." in html and "Create 2 variants" in html
    owner_client.post(url("product_variants_generate", product_id=product.pk), **HX)
    html = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert "pv-missing" not in html and product.variants.count() == 3


@pytest.mark.django_db
def test_variant_form_in_the_editor_dialog(owner_client, make_product):
    """Owner 2026-12-28: a variant opens in the editor's dialog. ?modal=1 on an htmx request gives
    the form alone (own field ids); a good save answers with the variants panel and closes the
    dialog; a bad one comes back into the dialog (422). Without ?modal=1 the full page stays."""
    product = make_product("Box")
    owner_client.post(
        url("product_option_add", product_id=product.pk),
        {"name_it": "Taglia", "values": "S, L"},
        **HX,
    )
    owner_client.post(url("product_variants_generate", product_id=product.pk), **HX)
    variant = product.variants.exclude(is_default=True).get()
    target = url("product_variant_edit", product_id=product.pk, variant_id=variant.pk)
    modal = target + "?modal=1"

    form = owner_client.get(modal, **HX)
    html = form.content.decode()
    assert form.status_code == 200 and "<html" not in html and 'id="vm_price"' in html
    assert 'id="id_loaded_at"' not in html  # the editor page keeps the only id_loaded_at
    assert "<html" in owner_client.get(target, **HX).content.decode()  # boosted link: the page

    data = {
        "loaded_at": variant.updated_at.isoformat(),
        "value1": variant.value1_id,
        "sku": "BOX-L",
        "price": "9,50",
        "weight_g": "10",
        "low_stock_threshold": "3",
        "active": "on",
    }
    bad = owner_client.post(modal, {**data, "price": "1.2.3"}, **HX)
    assert bad.status_code == 422 and 'id="vm_price"' in bad.content.decode()
    assert "HX-Trigger" not in bad
    saved = owner_client.post(modal, data, **HX)
    assert saved.status_code == 200
    assert saved["HX-Trigger"] == "peModalClose" and saved["HX-Retarget"] == "#panel-variants"
    assert 'id="panel-variants"' in saved.content.decode()
    variant.refresh_from_db()
    assert (variant.sku, variant.price) == ("BOX-L", Decimal("9.50"))
    row = ActivityLog.objects.get(action="catalogue.price_changed", data__new="9.50")
    assert row.data["source"]["kind"] == "product"

    new = owner_client.get(url("product_variant_new", product_id=product.pk) + "?modal=1", **HX)
    assert new.status_code == 200 and "<html" not in new.content.decode()


@pytest.mark.django_db
def test_variant_is_deleted_from_its_dialog(owner_client, staff_client, make_product, monkeypatch):
    """Owner 2026-12-29: "Delete variant" sits in the edit dialog too. A refusal comes back into the
    dialog, whose Save still goes to the edit address; staff have no button and are refused."""
    product = make_product("Box")
    owner_client.post(
        url("product_option_add", product_id=product.pk),
        {"name_it": "Taglia", "values": "S, L"},
        **HX,
    )
    ids = {"product_id": product.pk, "variant_id": product.variants.get().pk}
    edit, delete = (url(f"product_variant_{n}", **ids) + "?modal=1" for n in ("edit", "delete"))
    assert "Delete variant" not in owner_client.get(edit, **HX).content.decode()  # the only one

    owner_client.post(url("product_variants_generate", product_id=product.pk), **HX)
    ids["variant_id"] = product.variants.exclude(is_default=True).get().pk
    edit, delete = (url(f"product_variant_{n}", **ids) + "?modal=1" for n in ("edit", "delete"))
    assert f'hx-post="{delete}"' in owner_client.get(edit, **HX).content.decode()
    assert "Delete variant" not in staff_client.get(edit, **HX).content.decode()
    assert staff_client.post(delete, **HX).status_code == 403

    with monkeypatch.context() as patch:
        patch.setattr("apps.catalogue.hooks.delete_blockers", lambda ids: ["Used in an order."])
        refused = owner_client.post(delete, **HX)
    html = refused.content.decode()
    assert refused.status_code == 409 and "HX-Trigger" not in refused
    assert "Used in an order." in html and f'hx-post="{edit}"' in html

    done = owner_client.post(delete, **HX)
    assert done.status_code == 200 and done["HX-Trigger"] == "peModalClose"
    assert product.variants.count() == 1


@pytest.mark.django_db
def test_new_variant_starts_on_the_first_free_combination(owner_client, make_product):
    """The dialog knows which combinations exist (data-taken) and picks one that is still free;
    when all exist nothing is chosen. The edit dialog does not count the variant itself."""
    product = make_product("Box")
    owner_client.post(
        url("product_option_add", product_id=product.pk),
        {"name_it": "Colore", "values": "Rosso, Blu"},
        **HX,
    )
    new = url("product_variant_new", product_id=product.pk) + "?modal=1"
    first = product.variants.get()
    blue = product.options.get().values.get(value_it="Blu")
    html = owner_client.get(new, **HX).content.decode()
    assert f'data-taken="{first.value1_id}-0 "' in html
    assert f'value="{blue.pk}" required checked' in html and html.count("required checked") == 1
    assert "pv-sw-blue" in html

    owner_client.post(url("product_variants_generate", product_id=product.pk), **HX)
    html = owner_client.get(new, **HX).content.decode()
    assert "required checked" not in html and "Every choice has a variant" in html
    edit = url("product_variant_edit", product_id=product.pk, variant_id=first.pk) + "?modal=1"
    html = owner_client.get(edit, **HX).content.decode()
    assert f'data-taken="{blue.pk}-0 "' in html
    assert f'value="{first.value1_id}" required checked' in html


@pytest.mark.django_db
def test_variant_new_needs_an_option_and_staff_variant_has_no_price(
    owner_client, staff_client, make_product
):
    product = make_product("Box")
    new = url("product_variant_new", product_id=product.pk)
    assert owner_client.get(new).status_code == 302  # no option yet
    owner_client.post(
        url("product_option_add", product_id=product.pk),
        {"name_it": "Taglia", "values": "S, L"},
        **HX,
    )
    values = list(product.options.get().values.all())
    response = staff_client.post(
        new, {"value1": values[1].pk, "price": "50", "active": "on", "weight_g": "0"}
    )
    assert response.status_code == 302
    created = Variant.objects.get(product=product, value1=values[1])
    assert created.price is None and not created.active


@pytest.mark.django_db
def test_value_delete_in_use_is_409(owner_client, owner, make_product):
    product = make_product("Box")
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    used = option.values.first()
    response = owner_client.post(
        url("product_value_delete", product_id=product.pk, option_id=option.pk, value_id=used.pk),
        **HX,
    )
    assert response.status_code == 409


@pytest.mark.django_db
def test_variant_delete_owner_only(owner_client, staff_client, owner, make_product):
    from apps.catalogue.services import variants

    product = make_product("Box")
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    variants.generate_variants(product, actor=owner)
    extra = product.variants.exclude(is_default=True).get()
    target = url("product_variant_delete", product_id=product.pk, variant_id=extra.pk)
    assert staff_client.post(target, **HX).status_code == 403
    assert owner_client.post(target, **HX).status_code == 200
    only = product.variants.get()
    last = owner_client.post(
        url("product_variant_delete", product_id=product.pk, variant_id=only.pk), **HX
    )
    assert last.status_code == 409


# --- T24: CSP, inline code, escaping ------------------------------------

SCRIPT_NAME = "<script>alert(1)</script>"


@pytest.mark.django_db
def test_script_in_product_name_is_escaped_everywhere(owner_client, owner, category, make_upload):
    product = products.create_product(
        actor=owner, category=category, name_it=SCRIPT_NAME, price=Decimal("5.00")
    )
    images.add_product_image(product, make_upload(), actor=owner)
    pages = [
        owner_client.get(url("product_list")),
        owner_client.get(url("product_list"), {"view": "site"}),
        owner_client.get(url("product_edit", product_id=product.pk)),
        owner_client.get(url("product_history", product_id=product.pk)),
        owner_client.get(url("product_delete", product_id=product.pk)),
        owner_client.post(url("product_new_preview"), {"name_it": SCRIPT_NAME}, **HX),
    ]
    for page in pages:
        html = page.content.decode()
        assert page.status_code == 200
        assert SCRIPT_NAME not in html
        # Escaped, not dropped: a blank page would pass the line above.
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html, page.request["PATH_INFO"]


@pytest.mark.django_db
def test_pages_have_csp_and_no_inline_code(owner_client, make_product):
    product = make_product("Rosa", photo=True)
    pages = [
        url("product_list"),
        url("product_list") + "?view=site",
        url("product_new"),
        url("product_edit", product_id=product.pk),
        url("product_history", product_id=product.pk),
        url("product_delete", product_id=product.pk),
        url("product_bulk_price") + f"?ids={product.pk}",
    ]
    for path in pages:
        response = owner_client.get(path)
        assert response.status_code == 200, path
        assert "Content-Security-Policy" in response.headers, path
        html = response.content.decode()
        assert not re.search(r"<script(?![^>]*\bsrc=)", html), path
        assert " style=" not in html and "hx-on" not in html and " onclick=" not in html, path


def test_product_templates_have_no_inline_style_script_or_hx_on():
    root = Path(settings.BASE_DIR) / "templates" / "portal" / "products"
    files = list(root.rglob("*.html"))
    assert files
    for file in files:
        text = file.read_text(encoding="utf8")
        assert not re.search(r"\sstyle\s*=", text), file
        assert "hx-on" not in text and "|safe" not in text, file
        assert not re.search(r"<script(?![^>]*\bsrc=)", text), file


# --- review fixes: stale variant, form shape, messages, slugs, paging ----------------


def edit(client, product, **over):
    return client.post(url("product_edit", product_id=product.pk), form_data(product, **over))


@pytest.mark.django_db
def test_stale_variant_price_is_not_undone_by_a_typo_fix(owner_client, owner, make_product):
    """M1 scenario A: a bulk change in another tab must survive a save from an older form."""
    from apps.catalogue.services import bulk

    product = make_product("Rosa", price=Decimal("49.00"))
    old_form = form_data(product, name_it="Rosa (typo fixed)", price="49,00")
    price_logs = ActivityLog.objects.filter(action="catalogue.price_changed").count()
    preview = bulk.preview_price_change([product.pk], mode="pct", value="10", actor=owner)
    bulk.apply_price_change(preview.token, actor=owner)
    assert product.variants.get().price == Decimal("53.90")
    response = owner_client.post(url("product_edit", product_id=product.pk), old_form)
    assert response.status_code == 409
    assert product.variants.get().price == Decimal("53.90")
    product.refresh_from_db()
    assert product.name_it == "Rosa"  # all or nothing
    assert ActivityLog.objects.filter(action="catalogue.price_changed").count() == price_logs + 1


@pytest.mark.django_db
def test_stale_variant_sku_and_weight_are_not_reverted_by_staff(
    staff_client, owner_client, make_product
):
    """M1 scenario B: staff save with an old form must not undo the owner's SKU / weight."""
    product = make_product("Rosa", sku="ROSA-1", weight_g=100)
    old_form = form_data(product, name_it="Rosa 2", sku="ROSA-1", weight_g="100")
    variant = product.variants.get()
    owner_client.post(
        url("product_variant_edit", product_id=product.pk, variant_id=variant.pk),
        {
            "loaded_at": variant.updated_at.isoformat(),
            "sku": "ROSA-9",
            "weight_g": "250",
            "low_stock_threshold": "3",
            "price": "10,00",
        },
    )
    response = staff_client.post(url("product_edit", product_id=product.pk), old_form)
    assert response.status_code == 409
    variant.refresh_from_db()
    assert (variant.sku, variant.weight_g) == ("ROSA-9", 250)


@pytest.mark.django_db
def test_form_without_variant_fields_cannot_write_them_after_option_removed(
    owner_client, owner, make_product
):
    """M2: page rendered for a 1-option product (no price fields); the option is removed, then
    Save. The missing fields must not wipe price / weight; the save is refused as stale."""
    product = make_product("Box", price=Decimal("20.00"), weight_g=500)
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S"])
    page = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert 'name="price"' not in page
    stale_form = form_data(product, name_it="Box 2")  # shape of the page: no variant keys
    stale_form.pop("variant_id", None)
    stale_form.pop("variant_loaded_at", None)
    stale_form.pop("weight_g")
    options.remove_option(option, actor=owner)
    response = owner_client.post(url("product_edit", product_id=product.pk), stale_form)
    assert response.status_code == 409
    variant = product.variants.get()
    assert (variant.price, variant.weight_g) == (Decimal("20.00"), 500)
    product.refresh_from_db()
    assert product.name_it == "Box"


@pytest.mark.django_db
def test_form_with_variant_fields_is_refused_after_an_option_was_added(
    owner_client, owner, make_product
):
    """M2 opposite case: typed price / SKU must not be dropped silently while the rest saves."""
    product = make_product("Box", price=Decimal("20.00"))
    data = form_data(product, name_it="Box 2", price="25,00")
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    response = owner_client.post(url("product_edit", product_id=product.pk), data)
    assert response.status_code == 409
    assert product.variants.get().price == Decimal("20.00")
    product.refresh_from_db()
    assert product.name_it == "Box"


@pytest.mark.django_db
def test_edit_page_posts_the_variant_identity(owner_client, make_product):
    product = make_product("Rosa")
    html = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    variant = product.variants.get()
    assert f'name="variant_id" value="{variant.pk}"' in html
    assert variant.updated_at.isoformat() in html


@pytest.mark.django_db
def test_duplicate_sku_is_a_field_error_not_the_stale_banner(owner_client, make_product):
    make_product("Uno", sku="DUP-1")
    other = make_product("Due", sku="DUP-2")
    response = edit(owner_client, other, sku="DUP-1")
    html = response.content.decode()
    assert response.status_code == 422
    assert escape(gt("This SKU is already used.")) in html
    assert gt("This product was changed by someone else after you opened it.") not in html


@pytest.mark.django_db
def test_other_409_does_not_show_the_stale_banner(owner_client, make_product, monkeypatch):
    from apps.catalogue.errors import ConflictError

    product = make_product("Rosa")

    def boom(*args, **kwargs):
        raise ConflictError("Collision.")

    monkeypatch.setattr(products, "update_product_and_variant", boom)
    response = edit(owner_client, product)
    html = response.content.decode()
    assert response.status_code == 409
    assert "Collision." in html
    assert gt("Nothing was saved.") not in html


@pytest.mark.django_db
def test_new_product_page_has_no_empty_reload_link(owner_client, category):
    response = owner_client.post(url("product_new"), {"name_it": "", "category": category.pk})
    assert response.status_code == 422
    assert 'href=""' not in response.content.decode()


@pytest.mark.django_db
def test_new_product_duplicate_sku_is_422_with_field_error(owner_client, category, make_product):
    make_product("Uno", sku="DUP-1")
    response = owner_client.post(
        url("product_new"),
        {"name_it": "Due", "category": category.pk, "returnable": "1", "sku": "DUP-1"},
    )
    assert response.status_code == 422
    assert escape(gt("This SKU is already used.")) in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("text", ["1.240", "0.500"])
def test_price_with_one_mark_and_three_digits_asks_for_a_point(owner_client, make_product, text):
    product = make_product("Rosa")
    response = edit(owner_client, product, price=text)
    assert response.status_code == 422
    assert escape(gt("Write decimals with a point, like 1240.00.")) in response.content.decode()
    assert product.variants.get().price == Decimal("10.00")


@pytest.mark.django_db
def test_price_amounts_that_stay_valid(owner_client, make_product):
    product = make_product("Rosa")
    for text, expected in (("49.90", "49.90"), ("1.240,50", "1240.50"), ("49,90", "49.90")):
        assert edit(owner_client, product, price=text).status_code == 302
        assert product.variants.get().price == Decimal(expected)
        product.refresh_from_db()


@pytest.mark.django_db
def test_huge_price_is_a_form_error_not_a_500(owner_client, staff_client, make_product):
    product = make_product("Rosa")
    assert edit(owner_client, product, price="1e30").status_code == 422
    # the live preview parses prices for every role; staff must not crash it either
    hit = staff_client.post(url("product_preview", product_id=product.pk), {"price": "1e30"})
    assert hit.status_code == 200


@pytest.mark.django_db
def test_unchanged_seeded_product_save_changes_nothing(owner_client, owner, category):
    """R7: browsers post CRLF in textareas; the seed stores LF. Nothing is a change."""
    product = products.create_product(
        actor=owner,
        category=category,
        name_it="Cesto",
        price=Decimal("10.00"),
        description_it="Riga uno\nRiga due",
        contents_it="Miele\nPane",
    )
    before = Product.objects.get(pk=product.pk)
    logs = ActivityLog.objects.count()
    response = edit(
        owner_client,
        before,
        description_it="Riga uno\r\nRiga due",
        contents_it="Miele\r\nPane",
        price="10,00",
    )
    assert response.status_code == 302
    after = Product.objects.get(pk=product.pk)
    assert after.updated_at == before.updated_at
    assert after.description_it == "Riga uno\nRiga due"
    assert ActivityLog.objects.count() == logs


@pytest.mark.django_db
def test_owner_edits_slugs_staff_has_no_slug_fields(owner_client, staff_client, make_product):
    """R14: the slug fields exist for the owner only."""
    product = make_product("Rosa")
    page = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert 'name="slug_it"' in page and gt("Advanced") in page
    staff_page = staff_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert 'name="slug_it"' not in staff_page
    old = product.slug_it
    assert edit(staff_client, product, slug_it="staff-slug").status_code == 302
    product.refresh_from_db()
    assert product.slug_it == old
    assert edit(owner_client, product, slug_it="nuova-rosa", price="10,00").status_code == 302
    product.refresh_from_db()
    assert product.slug_it == "nuova-rosa"
    bad = edit(owner_client, product, slug_it="Not A Slug!", price="10,00")
    assert bad.status_code == 422


@pytest.mark.django_db
def test_page_past_the_end_or_junk_shows_a_real_page(owner_client, fast_products):
    """An old link to a page that no longer exists shows the last page; junk shows the first."""
    fast_products(21)
    past = owner_client.get(url("product_list"), {"page": 9}).content.decode()
    assert past.count('name="ids"') == 1 and 'aria-current="page">2<' in past
    junk = owner_client.get(url("product_list"), {"page": "abc"}).content.decode()
    assert junk.count('name="ids"') == 20 and 'aria-current="page">1<' in junk


# --- option and photo audit, owner-only relabel -------------------------------------


@pytest.mark.django_db
def test_staff_cannot_relabel_a_value_with_a_priced_variant(
    staff_client, owner_client, owner, make_product
):
    product = make_product("Box", price=Decimal("20.00"))
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    used = option.values.get(value_it="S")  # the priced default variant uses S
    target = url("product_option_edit", product_id=product.pk, option_id=option.pk)
    forbidden = staff_client.post(
        target, {"op": "rename_value", "value_id": used.pk, "value_it": "XXL"}, **HX
    )
    assert forbidden.status_code == 403
    used.refresh_from_db()
    assert used.value_it == "S"
    added = staff_client.post(target, {"op": "add_value", "value_it": "M"}, **HX)
    assert added.status_code == 200
    unused = option.values.get(value_it="L")
    assert (
        staff_client.post(
            target, {"op": "rename_value", "value_id": unused.pk, "value_it": "Large"}, **HX
        ).status_code
        == 200
    )
    assert (
        owner_client.post(
            target, {"op": "rename_value", "value_id": used.pk, "value_it": "Small"}, **HX
        ).status_code
        == 200
    )


@pytest.mark.django_db
def test_option_and_photo_changes_show_on_the_history_page(
    owner_client, staff_client, owner, make_product, make_upload
):
    product = make_product("Box", price=Decimal("20.00"))
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    target = url("product_option_edit", product_id=product.pk, option_id=option.pk)
    unused = option.values.get(value_it="L")
    staff_client.post(
        target, {"op": "rename_value", "value_id": unused.pk, "value_it": "Big"}, **HX
    )
    staff_client.post(target, {"op": "move_value", "value_id": unused.pk, "dir": "up"}, **HX)
    staff_client.post(target, {"op": "add_value", "value_it": "M"}, **HX)
    staff_client.post(target, {"op": "rename", "name_it": "Misura"}, **HX)
    photo = images.add_product_image(product, make_upload(), actor=owner)
    staff_client.post(
        url("product_image_edit", product_id=product.pk, image_id=photo.pk),
        {"alt_it": "Una rosa"},
        **HX,
    )
    staff_client.post(
        url("product_image_edit", product_id=product.pk, image_id=photo.pk),
        {"move": "up"},
        **HX,
    )
    html = owner_client.get(url("product_history", product_id=product.pk)).content.decode()
    for label in (
        "Option value renamed",
        "Option value moved",
        "Option value added",
        "Option changed",
        "Photo text changed",
        "Photo moved",
    ):
        assert gt(label) in html
    row = ActivityLog.objects.get(action="catalogue.value_renamed")
    assert row.data == {
        "option_id": option.pk,
        "value_id": unused.pk,
        "fields": ["value_it"],
    }  # ids and field names only, never the text itself


@pytest.mark.django_db
def test_overlong_option_value_is_422_not_500(owner_client, make_product):
    product = make_product("Box")
    add = url("product_option_add", product_id=product.pk)
    response = owner_client.post(add, {"name_it": "Taglia", "values": "S, " + "x" * 61}, **HX)
    assert response.status_code == 422
    assert not product.options.exists()


@pytest.mark.django_db
def test_category_delete_link_uses_the_list_filter_name(
    owner_client, owner, category, make_product
):
    make_product("Rosa")
    html = owner_client.get(
        url("taxonomy_delete", kind="category", term_id=category.pk)
    ).content.decode()
    assert f"?cat={category.pk}" in html and "?category=" not in html


@pytest.mark.django_db
def test_bulk_preview_problem_is_english_in_the_portal(owner_client, make_product):
    from django.utils import translation

    product = make_product("Rosa", price=Decimal("10.00"))
    with translation.override("it"):  # the portal middleware still answers in English
        response = owner_client.post(
            url("product_bulk_price"),
            {"ids": str(product.pk), "mode": "amount", "value": "-10"},
        )
        html = response.content.decode()
        assert "The new price must be above zero." in html
        assert "sopra zero" not in html


@pytest.mark.django_db
def test_editor_has_one_layout_one_save_and_the_online_switch(owner_client, make_product):
    """Owner 2026-12-28: one layout (no Page / Form switch, no chips), the Online switch in the
    header and a single submit button bound to the form (the save bar's button only presses it)."""
    product = make_product("Rosa")
    html = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert "p-layoutseg" not in html and "edit-layout" not in html
    assert len(re.findall(r'<button[^>]*type="submit"[^>]*form="product-form"', html)) == 1
    for section in ("pe-photos", "pe-details", "pe-price", "pe-text", "pe-tags", "pe-preview"):
        assert f'id="{section}"' in html, section
    assert 'role="switch"' in html and 'aria-checked="false"' in html
    assert "data-pe-submit" in html and "data-pe-discard" in html
    new_html = owner_client.get(url("product_new")).content.decode()
    assert 'id="pe-photos"' not in new_html and "data-pe-discard" not in new_html


@pytest.mark.django_db
def test_photo_panel_answer_also_refreshes_the_online_switch(
    owner_client, make_product, make_upload
):
    """Adding the first photo clears a blocker: the header switch comes along out of band."""
    product = make_product("Rosa")
    response = owner_client.post(
        url("product_image_add", product_id=product.pk), {"image": make_upload()}, **HX
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert re.search(r'id="panel-status" hx-swap-oob="true"', html)
    assert html.count('id="id_loaded_at"') <= 1  # the switch does not repeat the page stamp


@pytest.mark.django_db
def test_panel_action_keeps_stale_loaded_at_so_save_is_refused(
    owner_client, make_product, make_upload, owner
):
    """If someone else saved after this page loaded, a panel action must not refresh the page's
    `loaded_at`: the next Save then gets a 409 instead of overwriting their changes."""
    product = make_product("Rosa")
    images.add_product_image(product, make_upload(), actor=owner)
    target = url("product_active", product_id=product.pk)
    page_loaded_at = Product.objects.get(pk=product.pk).updated_at.isoformat()
    # a current page: the refresh is sent
    ok = owner_client.post(target, {"active": "1"}, HTTP_X_LOADED_AT=page_loaded_at, **HX)
    assert 'hx-swap-oob="true"' in ok.content.decode()
    # now the page is stale (someone else changed the product after it was loaded)
    stale_value = page_loaded_at
    Product.objects.filter(pk=product.pk).update(name_it="Changed by B")
    Product.objects.get(pk=product.pk).save()  # bumps updated_at
    stale = owner_client.post(target, {"active": "0"}, HTTP_X_LOADED_AT=stale_value, **HX)
    assert stale.status_code == 200
    assert 'hx-swap-oob="true"' not in stale.content.decode()
    # without the header (plain posts, older pages) nothing changes
    plain = owner_client.post(target, {"active": "1"}, **HX)
    assert 'hx-swap-oob="true"' in plain.content.decode()


@pytest.mark.django_db
def test_old_variant_form_cannot_undo_a_newer_price(owner_client, owner, make_product):
    """Review finding H1: a variant form loaded before a price change (bulk or another tab) is
    refused with 409 and the newer price stays."""
    product = make_product("Rosa", price=Decimal("20.00"))
    variant = product.variants.get()
    target = url("product_variant_edit", product_id=product.pk, variant_id=variant.pk)
    html = owner_client.get(target).content.decode()
    old_loaded_at = variant.updated_at.isoformat()
    assert f'value="{old_loaded_at}"' in html
    prices.set_variant_price(variant, "22.00", None, actor=owner, source=FROM_PRODUCT)
    stale = owner_client.post(
        target,
        {
            "loaded_at": old_loaded_at,
            "weight_g": "5",
            "low_stock_threshold": "3",
            "price": "20.00",
            "active": "on",
        },
    )
    assert stale.status_code == 409
    variant.refresh_from_db()
    assert variant.price == Decimal("22.00")
    missing = owner_client.post(
        target, {"weight_g": "5", "low_stock_threshold": "3", "price": "20.00", "active": "on"}
    )
    assert missing.status_code == 422


@pytest.mark.django_db
def test_each_product_field_is_rendered_once_and_bound_to_the_form(
    owner_client, owner, make_product
):
    """Review test gap: fields sit outside the <form>, so each must carry form="product-form"
    (a dropped checkbox would quietly save False)."""
    product = make_product("Rosa")
    html = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    for name in (
        "name_it", "name_en", "short_it", "description_it", "contents_it", "origin_it",
        "category", "is_new", "is_bestseller_pin", "price", "sku", "weight_g", "loaded_at",
    ):  # fmt: skip
        tags = re.findall(rf'<(?:input|select|textarea)[^>]*\bname="{name}"[^>]*>', html)
        if name == "loaded_at":  # the hidden stamp sits inside the form itself
            assert len(tags) == 1, name
            continue
        # other panels have their own forms with fields of the same name (e.g. "no-it" option form)
        bound = [t for t in tags if 'form="product-form"' in t]
        assert len(bound) == 1, (name, len(bound))


@pytest.mark.django_db
def test_status_cards_count_what_each_status_lists(staff_client, owner, category, make_product):
    make_product("Rosa online", active=True)
    make_product("Rosa offline")
    make_product("Giglio", active=True)  # outside the search
    products.create_product(actor=owner, category=category, name_it="Rosa senza prezzo")
    demo = make_product("Rosa demo")
    Product.objects.filter(pk=demo.pk).update(is_demo=True)

    def read(**params):
        html = staff_client.get(url("product_list"), params).content.decode()
        nav = html[html.index('id="p-stats"') : html.index("</nav>", html.index('id="p-stats"'))]
        cards = re.findall(r'class="s-stat is-(\w+).*?class="s-stat-n">(\d+)<', nav, re.S)
        listed = sum(f"<strong>{p.name_it}</strong>" in html for p in Product.objects.all())
        assert "€" not in nav
        return {key: int(n) for key, n in cards}, listed

    counts, listed = read(q="rosa")
    assert counts == {"all": 4, "active": 1, "inactive": 3, "no_price": 1, "demo": 1}
    assert listed == counts["all"]
    for status in ("active", "inactive", "no_price", "demo"):
        # the chosen status does not change the cards, only the list
        assert read(q="rosa", status=status) == (counts, counts[status])


def test_new_option_takes_english_values_by_position(owner_client, make_product):
    """Owner 2026-12-28: the add-option dialog has an EN list next to the IT one.
    Names pair by position; `Rosso=Red` in the IT list still wins; an empty slot keeps its place;
    more English names than Italian values is refused (422) and adds nothing."""
    product = make_product("Mug")
    add = url("product_option_add", product_id=product.pk)
    too_many = owner_client.post(
        add, {"name_it": "Colore", "values": "Rosso", "values_en": "Red, Blue"}, **HX
    )
    assert too_many.status_code == 422 and not product.options.exists()

    owner_client.post(
        add,
        {
            "name_it": "Colore",
            "name_en": "Colour",
            "values": "Rosso, Blu=Navy, Verde, Giallo",
            "values_en": "Red, Blue, , Yellow",
        },
        **HX,
    )
    option = product.options.get()
    assert [(v.value_it, v.value_en) for v in option.values.all()] == [
        ("Rosso", "Red"),
        ("Blu", "Navy"),
        ("Verde", ""),
        ("Giallo", "Yellow"),
    ]


def test_new_variant_dialog_has_an_it_en_switch(owner_client, make_product):
    """Owner 2026-12-28: the new-variant dialog shows the option names in IT or EN (switch); the
    markup carries both (EN falls back to IT). The edit dialog keeps Italian only, no switch."""
    product = make_product("Mug")
    owner_client.post(
        url("product_option_add", product_id=product.pk),
        {"name_it": "Colore", "name_en": "Colour", "values": "Rosso=Red, Blu"},
        **HX,
    )
    html = owner_client.get(
        url("product_variant_new", product_id=product.pk) + "?modal=1", **HX
    ).content.decode()
    assert "data-lang-scope" in html and 'data-lang-set="en"' in html
    assert 'data-text-it="Colore"' in html and 'data-text-en="Colour"' in html
    assert 'data-text-it="Rosso"' in html and 'data-text-en="Red"' in html
    assert 'data-text-en="Blu"' in html  # no English name: the Italian one

    variant = product.variants.get(is_default=True)
    edit = owner_client.get(
        url("product_variant_edit", product_id=product.pk, variant_id=variant.pk) + "?modal=1", **HX
    ).content.decode()
    assert "data-lang-set" not in edit


def test_portal_shows_english_names_first(owner_client, make_product):
    """Owner 2026-12-28: the portal's default language is English. Names show in English (else
    Italian), the list sorts by that name, and the editor's IT/EN tabs open on EN."""
    make_product("Zucca", name_en="Apple")
    make_product("Mela")
    html = owner_client.get(url("product_list")).content.decode()
    assert html.index("Apple") < html.index("Mela")  # Apple < Mela, though Zucca > Mela
    product = make_product("Giglio", name_en="Lily")
    page = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert '<h1 class="p-h1 pe-h1">Lily</h1>' in page
    assert page.count('data-tab="en" aria-selected="true"') == 2


@pytest.mark.django_db
def test_a_new_product_and_new_variants_log_the_product_page_as_source(owner_client, category):
    """plan-029: the new-product form, generated variants and the new-variant form."""
    logs = ActivityLog.objects.filter(action="catalogue.price_changed").order_by("id")
    owner_client.post(
        url("product_new"),
        {"name_it": "Scatola", "category": category.pk, "returnable": "1", "price": "10,00"},
    )
    product = Product.objects.get()
    assert [r.data["source"]["kind"] for r in logs] == ["product"]
    owner_client.post(
        url("product_option_add", product_id=product.pk),
        {"name_it": "Taglia", "values": "S, L, XL"},
        **HX,
    )
    values = list(product.options.get().values.order_by("sort"))
    response = owner_client.post(
        url("product_variant_new", product_id=product.pk),
        {"value1": values[1].pk, "price": "11.00", "active": "on", "weight_g": "0"},
    )
    assert response.status_code == 302
    owner_client.post(url("product_variants_generate", product_id=product.pk), **HX)
    assert product.variants.count() == 3
    assert [r.data["new"] for r in logs.all()] == ["10.00", "11.00", "10.00"]
    assert {r.data["source"]["kind"] for r in logs.all()} == {"product"}


@pytest.mark.django_db
def test_option_dialog_saves_name_values_and_order_together(owner_client, owner, make_product):
    product = make_product("Box", price=Decimal("20.00"))
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    s, m = option.values.all()
    target = url("product_option_edit", product_id=product.pk, option_id=option.pk)
    html = owner_client.get(url("product_edit", product_id=product.pk)).content.decode()
    assert html.count('class="pv-lock"') == 1  # S is used by the variant
    data = {
        "op": "save",
        "name_it": "Misura",
        "name_en": "Size",
        "known": [s.pk, m.pk],
        "value_id": ["", s.pk],
        "value_it": ["XL", "S"],
        "value_en": ["", "Small"],
    }
    assert owner_client.post(target, data, **HX).status_code == 200
    assert list(option.values.values_list("value_it", "value_en")) == [("XL", ""), ("S", "Small")]
    refused = owner_client.post(target, {**data, "value_it": ["XL", ""]}, **HX)
    assert refused.status_code == 422
    assert "Every value needs its Italian name." in refused.content.decode()
