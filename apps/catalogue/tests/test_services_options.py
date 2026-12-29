"""T04 (variant side), T05, T06 (variant side), T29: options, variants, defaults."""

from decimal import Decimal

import pytest

from apps.catalogue import hooks
from apps.catalogue.errors import (
    ActivationError,
    ConflictError,
    InUseError,
    LimitError,
    PermissionDeniedError,
    ValidationFailed,
)
from apps.catalogue.models import OptionValue, Variant
from apps.catalogue.selectors import products_with_bad_default
from apps.catalogue.services import options, prices, products, variants
from apps.catalogue.services.prices import FROM_PRODUCT

pytestmark = pytest.mark.django_db


def _one_default(product) -> None:
    assert Variant.objects.filter(product=product, is_default=True).count() == 1
    assert not products_with_bad_default().filter(pk=product.pk).exists()


def test_add_option_gives_existing_variant_its_first_value(owner, make_product):
    product = make_product()
    option = options.add_option(
        product, actor=owner, name_it="Taglia", values=["S", ("L", "Large")]
    )
    variant = product.variants.get()
    assert variant.value1.value_it == "S" and option.position == 1
    assert [v.value_en for v in option.values.all()] == ["", "Large"]
    _one_default(product)


def test_max_two_options(owner, make_product):
    product = make_product()
    options.add_option(product, actor=owner, name_it="Taglia", values=["S"])
    options.add_option(product, actor=owner, name_it="Colore", values=["Rosso"])
    with pytest.raises(LimitError):
        options.add_option(product, actor=owner, name_it="Terzo", values=["x"])
    variant = product.variants.get()
    assert variant.value1 and variant.value2


def test_generate_creates_only_missing_combinations(owner, make_product):
    product = make_product()
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    options.add_option(product, actor=owner, name_it="Colore", values=["Rosso", "Blu"])
    created = variants.generate_variants(product, actor=owner)
    assert len(created) == 3 and product.variants.count() == 4
    assert variants.generate_variants(product, actor=owner) == []
    assert {v.price for v in created} == {Decimal("10.00")}  # copied from the default
    assert all(v.active for v in created)
    assert len({v.sku for v in product.variants.all()}) == 4
    _one_default(product)


def test_staff_generate_has_no_price_and_inactive(owner, staff, make_product):
    product = make_product()
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    created = variants.generate_variants(product, actor=staff)
    assert len(created) == 1
    assert created[0].price is None and created[0].active is False


def test_generate_without_options_does_nothing(owner, make_product):
    assert variants.generate_variants(make_product(), actor=owner) == []


def test_remove_option_refused_when_variants_would_collide(owner, make_product):
    product = make_product()
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    variants.generate_variants(product, actor=owner)
    with pytest.raises(ConflictError):
        options.remove_option(option, actor=owner)
    assert product.variants.count() == 2


def test_remove_option_with_single_variant_and_only_highest(owner, make_product):
    product = make_product()
    first = options.add_option(product, actor=owner, name_it="Taglia", values=["S"])
    second = options.add_option(product, actor=owner, name_it="Colore", values=["Rosso"])
    with pytest.raises(ConflictError):
        options.remove_option(first, actor=owner)  # not the highest position
    options.remove_option(second, actor=owner)
    assert product.variants.get().value2 is None
    options.remove_option(first, actor=owner)
    assert product.variants.get().value1 is None and not product.options.exists()
    _one_default(product)


def test_remove_option_2_collapsing_to_distinct_variants_works(owner, make_product):
    product = make_product()
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    colour = options.add_option(product, actor=owner, name_it="Colore", values=["Rosso"])
    variants.generate_variants(product, actor=owner)
    options.remove_option(colour, actor=owner)
    assert product.variants.count() == 2
    assert {v.value2_id for v in product.variants.all()} == {None}


def test_value_of_another_product_is_refused(owner, make_product):
    a, b = make_product("A"), make_product("B")
    options.add_option(a, actor=owner, name_it="Taglia", values=["S"])
    foreign = options.add_option(b, actor=owner, name_it="Taglia", values=["S", "L"])
    foreign_value = foreign.values.get(value_it="L")
    with pytest.raises(ValidationFailed):
        variants.add_variant(a, actor=owner, source=FROM_PRODUCT, value1=foreign_value)
    own = OptionValue.objects.get(option__product=a)
    with pytest.raises(ValidationFailed):
        variants.add_variant(
            a, actor=owner, source=FROM_PRODUCT, value1=own, value2=foreign_value
        )  # no option 2
    with pytest.raises(ValidationFailed):
        variants.add_variant(
            a, actor=owner, source=FROM_PRODUCT
        )  # option 1 exists: a value is required


def test_used_value_cannot_be_deleted_but_product_delete_works(owner, make_product):
    product = make_product()
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    variants.generate_variants(product, actor=owner)
    used = option.values.get(value_it="M")
    with pytest.raises(InUseError):
        options.remove_value(used, actor=owner)
    unused = options.add_value(option, actor=owner, value_it="XL")
    options.remove_value(unused, actor=owner)
    products.delete_product(product, actor=owner)
    assert not OptionValue.objects.exists()


def test_value_move_and_rename(owner, make_product):
    product = make_product()
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M", "L"])
    m = option.values.get(value_it="M")
    options.move_value(m, "up", actor=owner)
    assert [v.value_it for v in option.values.all()] == ["M", "S", "L"]
    options.move_value(m, "up", actor=owner)  # already first: no change
    options.update_value(m, actor=owner, value_it="Medio")
    with pytest.raises(ValidationFailed):
        options.add_value(option, actor=owner, value_it="S")


# --- variants: sku, default, rights ------------------------------------


def _sizes(owner, product):
    option = options.add_option(
        product, actor=owner, name_it="Taglia", values=["S", "M", "L", "XL"]
    )
    return {v.value_it: v for v in option.values.all()}


def test_sku_auto_and_manual(owner, make_product):
    product = make_product()
    size = _sizes(owner, product)
    second = variants.add_variant(product, actor=owner, source=FROM_PRODUCT, value1=size["M"])
    assert second.sku == f"NR-{product.pk:05d}-2"
    manual = variants.add_variant(
        product, actor=owner, source=FROM_PRODUCT, value1=size["L"], sku=" abc-1 "
    )
    assert manual.sku == "ABC-1"
    with pytest.raises(ValidationFailed) as dup:
        variants.add_variant(
            product, actor=owner, source=FROM_PRODUCT, value1=size["XL"], sku="ABC-1"
        )
    assert "sku" in dup.value.errors
    with pytest.raises(ValidationFailed):
        variants.add_variant(product, actor=owner, source=FROM_PRODUCT, value1=size["XL"], sku="x")
    with pytest.raises(ConflictError):  # same combination twice
        variants.add_variant(product, actor=owner, source=FROM_PRODUCT, value1=size["M"])


def test_second_valueless_variant_is_refused(owner, make_product):
    with pytest.raises(ConflictError):
        variants.add_variant(make_product(), actor=owner, source=FROM_PRODUCT)


def test_default_is_kept_on_add_set_delete(owner, make_product):
    product = make_product()
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M", "L"])
    first = product.variants.get()
    generated = variants.generate_variants(product, actor=owner)
    _one_default(product)
    variants.set_default_variant(generated[1], actor=owner)
    _one_default(product)
    assert Variant.objects.get(pk=generated[1].pk).is_default
    variants.delete_variant(Variant.objects.get(pk=generated[1].pk), actor=owner)
    _one_default(product)
    assert Variant.objects.get(pk=first.pk).is_default  # lowest id takes over


def test_delete_variant_rules(owner, staff, make_product, photo):
    product = make_product()
    photo(product)
    only = product.variants.get()
    with pytest.raises(ConflictError):
        variants.delete_variant(only, actor=owner)  # last variant
    extra = variants.add_variant(
        product, actor=owner, source=FROM_PRODUCT, value1=_sizes(owner, product)["M"]
    )
    with pytest.raises(PermissionDeniedError):
        variants.delete_variant(extra, actor=staff)
    hooks.register_delete_blocker(lambda ids: ["In an order."] if extra.pk in ids else [])
    with pytest.raises(InUseError):
        variants.delete_variant(extra, actor=owner)
    hooks.clear_hooks()
    products.set_product_active(product, True, actor=owner)
    variants.delete_variant(extra, actor=owner)
    with pytest.raises(ConflictError):
        variants.delete_variant(only, actor=owner)


def test_deleting_last_active_variant_of_active_product_is_refused(owner, make_product, photo):
    product = make_product()
    photo(product)
    spare = variants.add_variant(
        product, actor=owner, source=FROM_PRODUCT, value1=_sizes(owner, product)["M"]
    )
    products.set_product_active(product, True, actor=owner)
    with pytest.raises(ActivationError):
        variants.delete_variant(product.variants.get(is_default=True), actor=owner)
    variants.delete_variant(spare, actor=owner)


def test_staff_variants_have_no_price_and_cannot_set_one(owner, staff, make_product):
    product = make_product()
    size = _sizes(owner, product)
    mine = variants.add_variant(product, actor=staff, source=FROM_PRODUCT, value1=size["M"])
    assert mine.price is None and mine.active is False
    with pytest.raises(PermissionDeniedError):
        variants.add_variant(product, actor=staff, source=FROM_PRODUCT, value1=size["L"], price="5")
    with pytest.raises(PermissionDeniedError):
        variants.update_variant(mine, actor=staff, source=FROM_PRODUCT, price="5")
    with pytest.raises(PermissionDeniedError):
        variants.update_variant(
            product.variants.get(is_default=True), actor=staff, source=FROM_PRODUCT, price="99"
        )
    assert Variant.objects.get(pk=mine.pk).price is None
    with pytest.raises(ActivationError):
        variants.update_variant(mine, actor=staff, source=FROM_PRODUCT, active=True)  # no price yet
    # an unchanged price in a staff form is ignored, other fields still save
    default = product.variants.get(is_default=True)
    done = variants.update_variant(
        default, actor=staff, source=FROM_PRODUCT, price=default.price, weight_g=250
    )
    assert done.weight_g == 250 and done.price == Decimal("10.00")


def test_update_variant_checks_image_and_values(owner, make_product, photo):
    a, b = make_product("A"), make_product("B")
    foreign = photo(b)
    with pytest.raises(ValidationFailed):
        variants.update_variant(a.variants.get(), actor=owner, source=FROM_PRODUCT, image=foreign)
    mine = photo(a)
    done = variants.update_variant(
        a.variants.get(), actor=owner, source=FROM_PRODUCT, image=mine, low_stock_threshold=5
    )
    assert done.image_id == mine.pk and done.low_stock_threshold == 5
    with pytest.raises(ValidationFailed):
        variants.update_variant(a.variants.get(), actor=owner, source=FROM_PRODUCT, weight_g=-1)
    with pytest.raises(ValueError):
        variants.update_variant(a.variants.get(), actor=owner, source=FROM_PRODUCT, product=b)


def test_owner_price_changes_go_through_set_variant_price(owner, make_product):
    product = make_product()
    variant = product.variants.get()
    variants.update_variant(
        variant, actor=owner, source=FROM_PRODUCT, price="12,50".replace(",", ".")
    )
    assert Variant.objects.get(pk=variant.pk).price == Decimal("12.50")
    with pytest.raises(ValidationFailed):
        prices.set_variant_price(variant, "0", None, actor=owner, source=FROM_PRODUCT)
    with pytest.raises(ValidationFailed):
        prices.set_variant_price(variant, "10", "9", actor=owner, source=FROM_PRODUCT)
    with pytest.raises(ValidationFailed):
        prices.set_variant_price(
            variant, None, None, actor=owner, source=FROM_PRODUCT
        )  # active needs a price


# --- review fixes: audit, owner-only relabel, limits, races -------------------------


def _actions(product):
    from apps.catalogue import selectors

    return list(selectors.product_history(product.pk).values_list("action", flat=True))


def test_option_and_value_changes_are_logged_with_ids_only(staff, owner, make_product):
    product = make_product()
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    options.update_option(option, actor=staff, name_it="Misura")
    options.update_option(option, actor=staff, name_it="Misura")  # unchanged: no row
    new = options.add_value(option, actor=staff, value_it="M")
    unused = option.values.get(value_it="L")
    options.update_value(unused, actor=staff, value_it="Large")
    options.move_value(new, "up", actor=staff)
    options.remove_value(new, actor=staff)
    actions = _actions(product)
    for action in (
        "option_updated",
        "value_added",
        "value_renamed",
        "value_moved",
        "value_removed",
    ):
        assert actions.count(f"catalogue.{action}") == 1, action
    from apps.audit.models import ActivityLog

    for row in ActivityLog.objects.filter(action__startswith="catalogue.value_"):
        assert "Large" not in str(row.data) and "M" not in row.data.values()
        assert row.actor_id == staff.pk and row.object_id == str(product.pk)


def test_staff_cannot_relabel_a_value_used_by_a_priced_variant(staff, owner, make_product):
    product = make_product()  # priced default variant
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    used = option.values.get(value_it="S")
    with pytest.raises(PermissionDeniedError):
        options.update_value(used, actor=staff, value_it="XXL")
    with pytest.raises(PermissionDeniedError):
        options.update_value(used, actor=staff, value_it="S", value_en="Small")  # EN is read too
    used.refresh_from_db()
    assert (used.value_it, used.value_en) == ("S", "")
    options.update_value(used, actor=owner, value_it="Small")
    assert OptionValue.objects.get(pk=used.pk).value_it == "Small"


def test_staff_may_relabel_a_value_whose_variants_have_no_price(staff, owner, make_product):
    product = make_product()
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    large = option.values.get(value_it="L")
    variants.add_variant(
        product, actor=staff, source=FROM_PRODUCT, value1=large
    )  # staff variant: no price
    options.update_value(large, actor=staff, value_it="Large")
    assert OptionValue.objects.get(pk=large.pk).value_it == "Large"


def test_values_per_option_are_capped_at_50(owner, make_product):
    product = make_product()
    with pytest.raises(LimitError):
        options.add_option(
            product, actor=owner, name_it="Taglia", values=[f"v{i}" for i in range(51)]
        )
    option = options.add_option(
        product, actor=owner, name_it="Taglia", values=[f"v{i}" for i in range(50)]
    )
    with pytest.raises(LimitError):
        options.add_value(option, actor=owner, value_it="one too many")


def test_overlong_value_is_a_validation_error(owner, make_product):
    product = make_product()
    with pytest.raises(ValidationFailed):
        options.add_option(product, actor=owner, name_it="Taglia", values=["x" * 61])
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S"])
    with pytest.raises(ValidationFailed):
        options.add_value(option, actor=owner, value_it="ok", value_en="y" * 61)


def test_variants_per_product_are_capped_at_100(owner, make_product):
    product = make_product()
    options.add_option(product, actor=owner, name_it="A", values=[f"a{i}" for i in range(11)])
    options.add_option(product, actor=owner, name_it="B", values=[f"b{i}" for i in range(10)])
    with pytest.raises(LimitError):  # 110 combinations
        variants.generate_variants(product, actor=owner)
    assert product.variants.count() == 1
    other = make_product("Other")
    option = options.add_option(
        other, actor=owner, name_it="T", values=[f"t{i}" for i in range(50)]
    )
    second = options.add_option(other, actor=owner, name_it="U", values=["u0", "u1"])
    assert second.position == 2
    assert len(variants.generate_variants(other, actor=owner)) == 99  # exactly 100 in all
    extra = option.values.first()
    with pytest.raises(LimitError):
        variants.add_variant(
            other,
            actor=owner,
            source=FROM_PRODUCT,
            value1=extra,
            value2=second.values.last(),
            sku="ONE-TOO-MANY",
        )


def test_set_default_and_delete_survive_a_variant_deleted_after_loading(owner, make_product):
    product = make_product()
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    variants.generate_variants(product, actor=owner)
    default = product.variants.get(is_default=True)
    victim = product.variants.get(is_default=False)
    stale = Variant.objects.get(pk=victim.pk)  # loaded before the lock
    Variant.objects.filter(pk=victim.pk).delete()  # another request wins the race
    with pytest.raises(ConflictError):
        variants.set_default_variant(stale, actor=owner)
    with pytest.raises(ConflictError):
        variants.delete_variant(stale, actor=owner)
    _one_default(product)
    assert Variant.objects.get(pk=default.pk).is_default


def test_set_default_uses_the_state_read_after_the_lock(owner, make_product):
    product = make_product()
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "L"])
    variants.generate_variants(product, actor=owner)
    other = product.variants.get(is_default=False)
    stale = Variant.objects.get(pk=other.pk)  # says is_default=False
    variants.set_default_variant(other, actor=owner)  # another request made it the default
    before = len(_actions(product))
    variants.set_default_variant(stale, actor=owner)  # already default: nothing to do
    assert len(_actions(product)) == before
    _one_default(product)


def test_owner_can_clear_the_price_and_deactivate_in_one_save(owner, make_product):
    product = make_product()  # active priced variant; the product itself is offline
    variant = product.variants.get()
    assert variant.active
    updated = variants.update_variant(
        variant, actor=owner, source=FROM_PRODUCT, price=None, active=False
    )
    assert updated.price is None and updated.active is False


def test_stale_variant_save_is_refused(owner, make_product):
    from apps.catalogue.errors import StaleEditError

    product = make_product()
    variant = product.variants.get()
    loaded = variant.updated_at
    variants.update_variant(variant, actor=owner, source=FROM_PRODUCT, weight_g=50)
    with pytest.raises(StaleEditError):
        variants.update_variant(
            variant, actor=owner, source=FROM_PRODUCT, expected_updated_at=loaded, weight_g=1
        )
    assert Variant.objects.get(pk=variant.pk).weight_g == 50
    fresh = Variant.objects.get(pk=variant.pk)
    variants.update_variant(
        fresh, actor=owner, source=FROM_PRODUCT, expected_updated_at=fresh.updated_at, weight_g=2
    )
    assert Variant.objects.get(pk=variant.pk).weight_g == 2


def test_sku_taken_between_check_and_insert_is_a_field_error(owner, make_product, monkeypatch):
    make_product("Uno", sku="TAKEN-1")
    other = make_product("Due")
    options.add_option(other, actor=owner, name_it="T", values=["S", "L"])
    monkeypatch.setattr(variants, "next_sku", lambda product: "TAKEN-1")  # the race
    with pytest.raises(ValidationFailed) as caught:
        variants.add_variant(
            other, actor=owner, source=FROM_PRODUCT, value1=other.options.get().values.last()
        )
    assert "sku" in caught.value.errors
    assert other.variants.count() == 1  # the failed insert left the transaction usable


# --- the edit dialog's one Save ------------------------------------------------------


def _shown(option) -> list[tuple[str, str]]:
    return list(OptionValue.objects.filter(option=option).values_list("value_it", "value_en"))


@pytest.fixture
def sizes(owner, make_product):
    """Option Taglia with S, M, L; the product's only variant uses S and has a price."""
    product = make_product(price=Decimal("10.00"))
    option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M", "L"])
    return option, {v.value_it: v.pk for v in option.values.all()}


def _save(option, actor, rows, known, name="Taglia"):
    options.save_option(option, actor=actor, name_it=name, rows=rows, known=known)


def test_save_option_renames_adds_removes_and_orders_at_once(owner, sizes):
    option, ids = sizes
    rows = [(None, "XL", ""), (ids["S"], "S", "Small"), (ids["L"], "Grande", "")]
    _save(option, owner, rows, ids.values(), name="Misura")
    assert _shown(option) == [("XL", ""), ("S", "Small"), ("Grande", "")]
    option.refresh_from_db()
    assert option.name_it == "Misura"
    assert option.product.variants.get().value1_id == ids["S"]


def test_save_option_can_swap_names(owner, staff, sizes):
    option, ids = sizes
    _save(
        option, owner, [(ids["S"], "M", ""), (ids["M"], "S", ""), (ids["L"], "L", "")], ids.values()
    )
    assert list(option.values.values_list("pk", "value_it")) == [
        (ids["S"], "M"),
        (ids["M"], "S"),
        (ids["L"], "L"),
    ]
    with pytest.raises(PermissionDeniedError):  # still the owner's: ids["S"] is on a priced variant
        _save(option, staff, [(ids["S"], "S", ""), (ids["M"], "M", "")], ids.values())
    assert _shown(option) == [("M", ""), ("S", ""), ("L", "")]


def test_save_option_is_all_or_nothing(owner, sizes):
    option, ids = sizes
    with pytest.raises(InUseError):  # S is on a variant
        _save(
            option, owner, [(ids["M"], "Medio", ""), (None, "XL", "")], ids.values(), name="Nuovo"
        )
    assert _shown(option) == [("S", ""), ("M", ""), ("L", "")]
    option.refresh_from_db()
    assert option.name_it == "Taglia"


def test_save_option_keeps_a_value_removed_and_typed_again(owner, sizes):
    option, ids = sizes
    _save(option, owner, [(None, "S", "Small")], ids.values())
    assert list(option.values.values_list("pk", "value_en")) == [(ids["S"], "Small")]


def test_save_option_can_replace_every_unused_value(owner, sizes):
    option, ids = sizes
    Variant.objects.filter(value1=ids["S"]).update(value1=None)
    _save(option, owner, [(None, "Uno", ""), (None, "Due", "")], ids.values())
    assert _shown(option) == [("Uno", ""), ("Due", "")]


def test_save_option_leaves_a_value_someone_else_added(owner, sizes):
    option, ids = sizes
    options.add_value(option, actor=owner, value_it="XXL")
    _save(option, owner, [(ids["L"], "L", ""), (ids["S"], "S", "")], ids.values())
    assert [it for it, _en in _shown(option)] == ["L", "S", "XXL"]


def test_save_option_refuses_a_value_that_is_gone_or_foreign(owner, sizes, make_product):
    option, ids = sizes
    other = options.add_option(make_product(), actor=owner, name_it="Colore", values=["Rosso"])
    foreign = other.values.get()
    with pytest.raises(ConflictError):
        _save(option, owner, [(ids["S"], "S", ""), (foreign.pk, "Preso", "")], ids.values())
    foreign.refresh_from_db()
    assert foreign.value_it == "Rosso"
    # a foreign id in `known` removes nothing over there
    _save(option, owner, [(ids["S"], "S", "")], [*ids.values(), foreign.pk])
    assert OptionValue.objects.filter(pk=foreign.pk).exists()


def test_save_option_staff_cannot_relabel_a_priced_value(staff, sizes):
    option, ids = sizes
    with pytest.raises(PermissionDeniedError):
        _save(option, staff, [(ids["S"], "XXL", ""), (ids["M"], "M", "")], ids.values())
    _save(option, staff, [(ids["S"], "S", ""), (ids["M"], "Medio", "")], ids.values())
    assert _shown(option) == [("S", ""), ("Medio", "")]
