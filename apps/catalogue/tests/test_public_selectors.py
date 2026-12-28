"""plan-003 P1/P2: the public visibility rule, slug lookup, terms and nav (S5)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.catalogue import public_selectors as pub
from apps.catalogue.models import Category, Occasion, Product, Recipient, Variant
from apps.catalogue.services import options, prices
from apps.catalogue.services.prices import FROM_PRODUCT

pytestmark = pytest.mark.django_db


@pytest.fixture
def live(make_product):
    """A public product: active product, active priced variant (set straight through the ORM)."""

    def _live(name="Rosa", **kw) -> Product:
        product = make_product(name, **kw)
        Product.objects.filter(pk=product.pk).update(active=True)
        Variant.objects.filter(product=product).update(active=True)
        product.refresh_from_db()
        return product

    return _live


def _names(qs) -> set[str]:
    return {p.name_it for p in qs}


def test_visibility_rule(owner, category, make_product, live):
    live("Public")
    off = make_product("Inactive product")
    Variant.objects.filter(product=off).update(active=True)  # variant live, product not
    dead_cat = Category.objects.create(slug="old", name_it="Old", active=False)
    other = live("In dead category")
    Product.objects.filter(pk=other.pk).update(category=dead_cat)
    only_off_variant = make_product("Only inactive variant")
    Product.objects.filter(pk=only_off_variant.pk).update(active=True)
    Variant.objects.filter(product=only_off_variant).update(active=False)
    unpriced = make_product("Unpriced", price=None)  # the DB forbids an active unpriced variant
    Product.objects.filter(pk=unpriced.pk).update(active=True)
    assert _names(pub.public_products()) == {"Public"}


def test_inactive_variants_are_not_loaded_on_cards(owner, live):
    product = live("Rosa")
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    extra = Variant.objects.filter(product=product).exclude(is_default=True).first()
    if extra is None:
        from apps.catalogue.services import variants

        extra = variants.generate_variants(product, actor=owner)[0]
    prices.set_variant_price(extra, "5", None, actor=owner, source=FROM_PRODUCT)
    Variant.objects.filter(pk=extra.pk).update(active=False)  # priced but inactive
    loaded = pub.with_card_related(pub.public_products()).get(pk=product.pk)
    assert [v.active for v in loaded.variants.all()] == [True]


def test_price_from_is_lowest_active_price(owner, live):
    product = live("Rosa", price="30.00")
    from apps.catalogue.services import variants

    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    extra = variants.generate_variants(product, actor=owner)[0]
    prices.set_variant_price(extra, "8", None, actor=owner, source=FROM_PRODUCT)
    Variant.objects.filter(pk=extra.pk).update(active=False)
    row = pub.public_products().annotate(pf=pub.price_from_subquery()).get(pk=product.pk)
    assert row.pf == Decimal("30.00")  # the cheaper variant is inactive
    Variant.objects.filter(pk=extra.pk).update(active=True)
    row = pub.public_products().annotate(pf=pub.price_from_subquery()).get(pk=product.pk)
    assert row.pf == Decimal("8.00")


def test_new_q_flag_or_recent(live):
    now = timezone.now()
    flag = live("Flag", is_new=True)
    Product.objects.filter(pk=flag.pk).update(created_at=now - timedelta(days=200))
    recent = live("Recent")
    old = live("Old")
    Product.objects.filter(pk=old.pk).update(created_at=now - timedelta(days=31))
    assert _names(pub.public_products().filter(pub.new_q(now))) == {"Flag", "Recent"}
    assert recent.pk


def test_find_public_product_slugs(owner, live):
    from apps.catalogue.services import products

    product = live("Rosa rossa")
    products.update_product(product, actor=owner, loaded_at=product.updated_at, name_en="Red rose")
    product.refresh_from_db()
    assert product.slug_it != product.slug_en
    found, canon = pub.find_public_product(product.slug_it, "it")
    assert found.pk == product.pk and canon is None
    found, canon = pub.find_public_product(product.slug_en, "en")
    assert found.pk == product.pk and canon is None
    found, canon = pub.find_public_product(product.slug_en, "it")
    assert found.pk == product.pk and canon == product.slug_it
    found, canon = pub.find_public_product(product.slug_it, "en")
    assert found.pk == product.pk and canon == product.slug_en
    assert pub.find_public_product("nope", "it") == (None, None)


def test_find_public_product_hides_non_public(make_product):
    hidden = make_product("Hidden")
    assert pub.find_public_product(hidden.slug_it, "it") == (None, None)


def test_find_public_product_fixed_queries(live, django_assert_max_num_queries):
    product = live("Rosa")
    with django_assert_max_num_queries(6):
        found, _ = pub.find_public_product(product.slug_it, "it")
        assert found is not None
        list(found.images.all())
        for opt in found.options.all():
            list(opt.values.all())
        for v in found.variants.all():
            _ = (v.value1, v.value2, v.image)


def test_public_terms_counts_and_activity(live, category):
    first = live("A")
    second = live("B")
    live("C")
    gift = Occasion.objects.create(slug="natale", name_it="Natale")
    Occasion.objects.create(slug="vuota", name_it="Vuota")
    mum = Recipient.objects.create(slug="mamma", name_it="Mamma")
    for p in (first, second):
        p.occasions.add(gift)
        p.recipients.add(mum)
    hidden = Product.objects.create(
        slug_it="h", slug_en="h", name_it="H", category=category, active=False
    )
    hidden.occasions.add(gift)
    Category.objects.create(slug="off", name_it="Off", active=False)
    cats = pub.public_terms("category")
    assert [(t.slug, t.count) for t in cats] == [("fiori", 3)]
    occ = {t.slug: t.count for t in pub.public_terms("occasion")}
    assert occ == {"natale": 2, "vuota": 0}
    assert {t.slug: t.count for t in pub.public_terms("recipient")} == {"mamma": 2}
    with pytest.raises(ValueError):
        pub.public_terms("nope")


def test_category_image_falls_back_to_first_public_thumb(live, photo):
    product = live("A")
    assert pub.public_terms("category")[0].image_url == ""
    photo(product)
    url = pub.public_terms("category")[0].image_url
    assert url.startswith("/media/catalogue/products/")


def test_nav_terms_two_queries(live, django_assert_num_queries):
    live("A")
    with django_assert_num_queries(2):
        nav = pub.nav_terms()
    assert [t.slug for t in nav.categories] == ["fiori"]
