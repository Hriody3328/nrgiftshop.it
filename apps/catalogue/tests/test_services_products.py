"""T03, T04 (part), T06, T07, T08, T12, T13, T20, T29 at service level."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.catalogue import hooks, selectors
from apps.catalogue.errors import (
    ActivationError,
    InUseError,
    PermissionDeniedError,
    StaleEditError,
    ValidationFailed,
)
from apps.catalogue.models import Category, Product, ProductImage, Variant
from apps.catalogue.services import options, products, variants
from apps.catalogue.services._common import SYSTEM
from apps.catalogue.services.prices import FROM_PRODUCT

pytestmark = pytest.mark.django_db


def _actions(product: Product) -> list[str]:
    return list(selectors.product_history(product.pk).values_list("action", flat=True))


# --- T03 ----------------------------------------------------------------


def test_create_makes_product_and_default_variant(make_product):
    product = make_product()
    variant = product.variants.get()
    assert variant.is_default and variant.sku == f"NR-{product.pk:05d}"
    assert variant.price == Decimal("10.00") and variant.active
    assert product.active is False  # needs a photo first (F11)


def test_create_failure_leaves_nothing(owner, category, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("variant step failed")

    monkeypatch.setattr(variants, "add_variant", boom)
    with pytest.raises(RuntimeError):
        products.create_product(actor=owner, category=category, name_it="Rosa")
    assert not Product.objects.exists() and not Variant.objects.exists()


def test_create_requires_italian_name_and_known_fields(owner, category):
    with pytest.raises(ValidationFailed):
        products.create_product(actor=owner, category=category, name_it="  ")
    with pytest.raises(ValueError):
        products.create_product(actor=owner, category=category, name_it="X", bogus=1)


def test_actor_none_is_refused(category, make_product, customer):
    for actor in (None, customer):
        with pytest.raises(PermissionDeniedError):
            products.create_product(actor=actor, category=category, name_it="Rosa")


# --- T06 ----------------------------------------------------------------


def test_staff_create_has_no_price_and_inactive_variant(staff, category):
    product = products.create_product(actor=staff, category=category, name_it="Tulipano")
    variant = product.variants.get()
    assert variant.price is None and variant.active is False


def test_staff_cannot_give_a_price_on_create(staff, category):
    with pytest.raises(PermissionDeniedError):
        products.create_product(actor=staff, category=category, name_it="T", price="5")
    assert not Product.objects.exists()


def test_staff_duplicate_has_no_prices_owner_duplicate_keeps_them(owner, staff, make_product):
    original = make_product()
    original_variant = original.variants.get()
    from apps.catalogue.services import prices

    prices.set_variant_price(original_variant, "10.00", "12.00", actor=owner, source=FROM_PRODUCT)
    by_staff = products.duplicate_product(original, actor=staff)
    by_owner = products.duplicate_product(original, actor=owner)
    assert (
        by_staff.variants.get().price is None and by_staff.variants.get().compare_at_price is None
    )
    assert by_owner.variants.get().price == Decimal("10.00")
    assert by_owner.variants.get().compare_at_price == Decimal("12.00")
    log = ActivityLog.objects.get(action="catalogue.price_changed", object_id=str(by_owner.pk))
    assert log.data["source"]["kind"] == "copy"
    for copy in (by_staff, by_owner):
        assert copy.active is False and copy.variants.get().active is False
        assert copy.variants.filter(is_default=True).count() == 1
    assert by_staff.slug_it != original.slug_it


def test_update_product_cannot_touch_price(owner, make_product):
    product = make_product()
    with pytest.raises(ValueError):
        products.update_product(product, actor=owner, loaded_at=product.updated_at, price="1")


# --- T07 ----------------------------------------------------------------


def test_activation_needs_photo_category_and_priced_variant(owner, staff, category, photo):
    product = products.create_product(actor=staff, category=category, name_it="Tulipano")
    with pytest.raises(ActivationError) as exc:
        products.set_product_active(product, True, actor=staff)
    assert len(exc.value.reasons) == 2  # no photo, no active priced variant
    photo(product)
    with pytest.raises(ActivationError):
        products.set_product_active(product, True, actor=staff)  # still no price
    from apps.catalogue.services import prices

    prices.set_variant_price(product.variants.get(), "9", None, actor=owner, source=FROM_PRODUCT)
    variants.update_variant(
        product.variants.get(), actor=staff, source=FROM_PRODUCT, active=True
    )  # priced now: ok
    products.set_product_active(product, True, actor=staff)
    assert Product.objects.get(pk=product.pk).active


def test_last_active_variant_and_last_image_are_protected(owner, make_product, photo):
    from apps.catalogue.services import images

    product = make_product()
    image = photo(product)
    products.set_product_active(product, True, actor=owner)
    with pytest.raises(ActivationError):
        variants.update_variant(
            product.variants.get(), actor=owner, source=FROM_PRODUCT, active=False
        )
    with pytest.raises(ActivationError):
        images.delete_image(image, actor=owner)
    products.set_product_active(product, False, actor=owner)
    variants.update_variant(
        product.variants.get(), actor=owner, source=FROM_PRODUCT, active=False
    )  # now allowed


# --- T08 ----------------------------------------------------------------


def test_log_rows_for_create_activate_update(owner, make_product, photo):
    product = make_product()
    photo(product)
    products.set_product_active(product, True, actor=owner)
    products.set_product_active(product, False, actor=owner)
    products.update_product(
        Product.objects.get(pk=product.pk),
        actor=owner,
        loaded_at=Product.objects.get(pk=product.pk).updated_at,
        short_it="Bella",
    )
    actions = _actions(product)
    for expected in (
        "catalogue.product_created",
        "catalogue.variant_created",
        "catalogue.price_changed",
        "catalogue.image_added",
        "catalogue.product_activated",
        "catalogue.product_deactivated",
        "catalogue.product_updated",
    ):
        assert expected in actions
    row = ActivityLog.objects.get(action="catalogue.product_updated")
    assert row.data == {"fields": ["short_it"]}
    assert row.actor_id == owner.pk


def test_system_actor_logs_without_actor(category):
    product = products.create_product(actor=SYSTEM, category=category, name_it="Seed", price="3")
    assert ActivityLog.objects.get(action="catalogue.product_created").actor_id is None
    assert product.variants.get().active


# --- T12 ----------------------------------------------------------------


def test_delete_removes_product_and_files_after_commit(
    owner, make_product, photo, django_capture_on_commit_callbacks
):
    product = make_product()
    image = photo(product)
    storage = image.image.storage
    names = [image.image.name, image.thumb.name]
    assert all(storage.exists(n) for n in names)
    with django_capture_on_commit_callbacks(execute=True):
        products.delete_product(product, actor=owner)
    assert not Product.objects.exists() and not ProductImage.objects.exists()
    assert not any(storage.exists(n) for n in names)
    assert "catalogue.product_deleted" in ActivityLog.objects.values_list("action", flat=True)


def test_delete_blocked_by_hook_deletes_nothing(owner, make_product, photo):
    product = make_product()
    photo(product)
    seen: list = []

    def blocker(ids):
        seen.extend(ids)
        return ["Used by order 7."]

    hooks.register_delete_blocker(blocker)
    with pytest.raises(InUseError) as exc:
        products.delete_product(product, actor=owner)
    assert exc.value.reasons == ["Used by order 7."]
    assert seen == [product.variants.get().pk]
    assert Product.objects.filter(pk=product.pk).exists() and ProductImage.objects.exists()


def test_delete_is_owner_only(staff, make_product):
    product = make_product()
    with pytest.raises(PermissionDeniedError):
        products.delete_product(product, actor=staff)


def test_delete_product_with_used_option_values_cascades(owner, make_product):
    product = make_product()
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    variants.generate_variants(product, actor=owner)
    products.delete_product(product, actor=owner)
    assert not Variant.objects.exists()


# --- T13 ----------------------------------------------------------------


def test_stale_edit_is_refused_and_saves_nothing(owner, make_product):
    product = make_product()
    loaded = product.updated_at
    products.update_product(product, actor=owner, loaded_at=loaded, short_it="first")
    with pytest.raises(StaleEditError):
        products.update_product(product, actor=owner, loaded_at=loaded, short_it="second")
    assert Product.objects.get(pk=product.pk).short_it == "first"


def test_update_changes_relations_and_blocks_blank_name(owner, make_product, category):
    from apps.catalogue.models import Occasion

    product = make_product()
    occasion = Occasion.objects.create(slug="natale", name_it="Natale")
    other = Category.objects.create(slug="casa", name_it="Casa")
    updated = products.update_product(
        product,
        actor=owner,
        loaded_at=product.updated_at,
        occasions=[occasion],
        category=other,
        is_new=True,
    )
    assert list(updated.occasions.all()) == [occasion] and updated.category == other
    with pytest.raises(ValidationFailed):
        products.update_product(updated, actor=owner, loaded_at=updated.updated_at, name_it=" ")


# --- T20 ----------------------------------------------------------------


def test_slugs_strip_accents_and_resolve_collisions(owner, category):
    a = products.create_product(actor=owner, category=category, name_it="Cioccolatò Perché")
    b = products.create_product(actor=owner, category=category, name_it="Cioccolatò Perché")
    c = products.create_product(actor=owner, category=category, name_it="Cioccolatò Perché")
    assert a.slug_it == "cioccolato-perche"
    assert (b.slug_it, c.slug_it) == ("cioccolato-perche-2", "cioccolato-perche-3")
    assert a.slug_en == a.slug_it and b.slug_en == b.slug_it


def test_slug_en_follows_slug_it_until_english_name_first_set(owner, make_product):
    product = make_product("Rosa rossa")
    assert product.slug_en == product.slug_it == "rosa-rossa"
    product = products.update_product(
        product, actor=owner, loaded_at=product.updated_at, name_en="Red rose"
    )
    assert product.slug_en == "red-rose" and product.slug_it == "rosa-rossa"
    product = products.update_product(
        product, actor=owner, loaded_at=product.updated_at, name_en="Crimson rose"
    )
    assert product.slug_en == "red-rose"  # set once
    product = products.update_product(
        product, actor=owner, loaded_at=product.updated_at, name_it="Rosa scarlatta"
    )
    assert product.slug_it == "rosa-rossa"  # never changes on rename


def test_only_owner_edits_slugs(owner, staff, make_product):
    product = make_product()
    with pytest.raises(PermissionDeniedError):
        products.update_product(product, actor=staff, loaded_at=product.updated_at, slug_it="mine")
    done = products.update_product(
        product, actor=owner, loaded_at=product.updated_at, slug_it="mine"
    )
    assert done.slug_it == "mine"
    other = make_product("Altro")
    with pytest.raises(ValidationFailed):
        products.update_product(other, actor=owner, loaded_at=other.updated_at, slug_it="mine")


# --- T29 ----------------------------------------------------------------


def test_variant_created_hook_fires_once_per_new_variant(owner, make_product):
    fired: list[int] = []
    hooks.register_variant_created(lambda v: fired.append(v.pk))
    product = make_product()  # create
    assert fired == [product.variants.get().pk]
    opt = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M", "L"])
    n = len(fired)
    variants.add_variant(
        product, actor=owner, source=FROM_PRODUCT, value1=opt.values.get(value_it="M")
    )  # add
    assert len(fired) == n + 1
    new = variants.generate_variants(product, actor=owner)  # generate: only L is missing
    assert len(new) == 1 and len(fired) == n + 2
    count_before = len(fired)
    copy = products.duplicate_product(product, actor=owner)  # duplicate
    assert len(fired) == count_before + copy.variants.count()
    assert len(set(fired)) == len(fired)


def test_hook_runs_inside_the_transaction(owner, category):
    def explode(variant):
        raise RuntimeError("hook failed")

    hooks.register_variant_created(explode)
    with pytest.raises(RuntimeError):
        products.create_product(actor=owner, category=category, name_it="Rosa")
    assert not Product.objects.exists()


def test_created_recently_flag_for_old_products(owner, category):
    old = products.create_product(
        actor=owner,
        category=category,
        name_it="Vecchio",
        created_at=timezone.now() - timedelta(days=60),
    )
    assert old.created_at < timezone.now() - timedelta(days=59)


# --- review fixes -------------------------------------------------------


def test_slug_taken_between_check_and_insert_is_a_conflict(
    owner, category, make_product, monkeypatch
):
    from apps.catalogue.errors import ConflictError

    existing = make_product("Rosa")
    monkeypatch.setattr(products, "unique_slug", lambda *a, **k: existing.slug_it)
    with pytest.raises(ConflictError):
        products.create_product(actor=owner, category=category, name_it="Rosa", price="5")
    assert Product.objects.count() == 1


def test_unique_slug_gives_up_counting_after_a_cap(category, monkeypatch):
    monkeypatch.setattr(products, "_SLUG_ATTEMPTS", 3)
    for slug in ("rosa", "rosa-2", "rosa-3"):
        Product.objects.create(category=category, name_it="Rosa", slug_it=slug, slug_en=slug)
    slug = products.unique_slug("Rosa", ("slug_it", "slug_en"))
    assert slug.startswith("rosa-") and slug not in ("rosa-2", "rosa-3") and len(slug) == 13


def test_crlf_text_equals_lf_text_so_an_unchanged_save_changes_nothing(owner, category):
    product = products.create_product(
        actor=owner, category=category, name_it="Cesto", price="5", contents_it="Miele\nPane"
    )
    loaded = Product.objects.get(pk=product.pk)
    logs = ActivityLog.objects.count()
    saved = products.update_product(
        loaded, actor=owner, loaded_at=loaded.updated_at, contents_it="Miele\r\nPane"
    )
    assert saved.updated_at == loaded.updated_at and ActivityLog.objects.count() == logs
    products.update_product(
        loaded, actor=owner, loaded_at=loaded.updated_at, contents_it="Miele\r\nPane\r\nTe"
    )
    assert Product.objects.get(pk=product.pk).contents_it == "Miele\nPane\nTe"


def _variant_form(variant):
    return {"variant_id": variant.pk, "variant_loaded_at": variant.updated_at}


def test_product_and_variant_save_is_all_or_nothing_and_checks_the_variant(owner, make_product):
    product = make_product("Rosa")
    variant = product.variants.get()
    shown = _variant_form(variant)
    products.update_product_and_variant(
        product,
        actor=owner,
        loaded_at=product.updated_at,
        product_changes={"name_it": "Rosa 2"},
        variant_changes={"weight_g": 70},
        **shown,
    )
    assert Product.objects.get(pk=product.pk).name_it == "Rosa 2"
    assert Variant.objects.get(pk=variant.pk).weight_g == 70
    fresh = Product.objects.get(pk=product.pk)
    with pytest.raises(StaleEditError):  # the variant moved on since `shown`
        products.update_product_and_variant(
            fresh,
            actor=owner,
            loaded_at=fresh.updated_at,
            product_changes={"name_it": "Rosa 3"},
            variant_changes={"weight_g": 1},
            **shown,
        )
    assert Product.objects.get(pk=product.pk).name_it == "Rosa 2"  # rolled back together
    with pytest.raises(StaleEditError):  # the form had no variant fields, the product has one
        products.update_product_and_variant(
            fresh,
            actor=owner,
            loaded_at=fresh.updated_at,
            product_changes={},
            variant_changes={},
            variant_id=None,
            variant_loaded_at=None,
        )


def test_single_variant_selectors(owner, make_product):
    product = make_product("Rosa")
    detail = selectors.product_detail(product.pk)
    assert selectors.single_variant(detail) == product.variants.get()
    assert selectors.current_single_variant(product.pk) == product.variants.get()
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    assert selectors.single_variant(selectors.product_detail(product.pk)) is None
    assert selectors.current_single_variant(product.pk) is None


def _stored_files(settings) -> list:
    from pathlib import Path

    root = Path(settings.STORAGES["default"]["OPTIONS"]["location"])
    return [p for p in root.rglob("*") if p.is_file()]


def test_duplicate_that_fails_late_removes_the_copied_files(owner, make_product, photo, settings):
    product = make_product("Rosa")
    photo(product)
    original_files = len(_stored_files(settings))
    assert original_files == 2

    def boom(variant):
        raise RuntimeError("hook failed")

    hooks.register_variant_created(boom)
    with pytest.raises(RuntimeError):
        products.duplicate_product(product, actor=owner)
    assert len(_stored_files(settings)) == original_files  # no orphans
    assert Product.objects.count() == 1


def test_image_saved_then_log_fails_removes_the_files(
    owner, make_product, make_upload, settings, monkeypatch
):
    from apps.catalogue.services import images

    product = make_product("Rosa")

    def boom(*args, **kwargs):
        raise RuntimeError("log failed")

    monkeypatch.setattr(images, "log", boom)
    with pytest.raises(RuntimeError):
        images.add_product_image(product, make_upload(), actor=owner)
    assert _stored_files(settings) == []
    assert not ProductImage.objects.exists()
