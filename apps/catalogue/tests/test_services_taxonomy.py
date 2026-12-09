"""T12 (category / occasion / recipient delete rules) and T26 (service side)."""

import pytest

from apps.catalogue.errors import InUseError, PermissionDeniedError, ValidationFailed
from apps.catalogue.models import Category, Occasion, Recipient
from apps.catalogue.selectors import term_list
from apps.catalogue.services import products, taxonomy

pytestmark = pytest.mark.django_db


def test_owner_only(staff):
    with pytest.raises(PermissionDeniedError):
        taxonomy.save_term("category", actor=staff, name_it="Casa")


def test_create_slug_sort_and_edit(owner):
    a = taxonomy.save_term("category", actor=owner, name_it="Box Regalo", name_en="Gift boxes")
    b = taxonomy.save_term("category", actor=owner, name_it="Box Regalo")
    assert (a.slug, b.slug) == ("box-regalo", "box-regalo-2") and (a.sort, b.sort) == (0, 1)
    edited = taxonomy.save_term("category", actor=owner, instance=a, name_it="Box", active=False)
    assert edited.slug == "box-regalo" and edited.active is False
    with pytest.raises(ValidationFailed):
        taxonomy.save_term("occasion", actor=owner, name_it=" ")


def test_move_swaps_and_renumbers(owner):
    a, _b, c = (taxonomy.save_term("recipient", actor=owner, name_it=n) for n in "ABC")
    taxonomy.move_term("recipient", c, "up", actor=owner)
    assert [r.name_it for r in Recipient.objects.all()] == ["A", "C", "B"]
    taxonomy.move_term("recipient", a, "up", actor=owner)  # first stays first
    assert list(Recipient.objects.values_list("sort", flat=True)) == [0, 1, 2]


def test_category_with_products_cannot_be_deleted(owner, make_product, category):
    make_product()
    with pytest.raises(InUseError):
        taxonomy.delete_term("category", category, actor=owner)
    assert Category.objects.filter(pk=category.pk).exists()


def test_occasion_delete_only_removes_links(owner, make_product, category):
    occasion = taxonomy.save_term("occasion", actor=owner, name_it="Natale")
    product = make_product()
    products.update_product(
        product, actor=owner, loaded_at=product.updated_at, occasions=[occasion]
    )
    taxonomy.delete_term("occasion", occasion, actor=owner)
    assert not Occasion.objects.exists() and product.occasions.count() == 0
    assert product.__class__.objects.filter(pk=product.pk).exists()


def test_image_is_reencoded_and_replaced(owner, make_upload, django_capture_on_commit_callbacks):
    term = taxonomy.save_term("category", actor=owner, name_it="Fiori", image=make_upload())
    first = term.image.name
    storage = term.image.storage
    assert first.startswith("catalogue/terms/") and storage.exists(first)
    with django_capture_on_commit_callbacks(execute=True):
        term = taxonomy.save_term(
            "category", actor=owner, instance=term, name_it="Fiori", image=make_upload()
        )
    assert term.image.name != first and not storage.exists(first)


def test_term_list_counts(owner, make_product, category):
    make_product("A")
    make_product("B")
    taxonomy.save_term("category", actor=owner, name_it="Vuota")
    counts = {t.name_it: t.product_count for t in term_list("category")}
    assert counts == {"Fiori": 2, "Vuota": 0}
