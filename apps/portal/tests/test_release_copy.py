"""plan-015 C5: the catalogue copy into the fresh production database."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, default_storage
from django.core.management import CommandError, call_command
from django.db import connection
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.catalogue.models import (
    Category,
    Occasion,
    OptionValue,
    Product,
    ProductImage,
    ProductOption,
    Variant,
)
from apps.content.banner_models import Banner
from apps.content.page_models import Page, PageImage
from apps.portal.release import load
from apps.portal.release.export import export_copy
from apps.portal.release.load import import_copy
from apps.portal.release.spec import DATA_FILE, KEPT_KEYS, CopyError
from apps.shop.models import CapZone, ShippingMethod, ShopSettings
from apps.stock.models import Supplier, VariantStock

pytestmark = pytest.mark.django_db


def picture(name: str) -> str:
    return default_storage.save(name, ContentFile(f"bytes of {name}".encode()))


@pytest.fixture(autouse=True)
def _media(tmp_path, settings):
    """Every test has its own public media folder."""
    root = tmp_path / "server-media"
    storages = {**settings.STORAGES}
    storages["default"] = {
        **storages["default"], "OPTIONS": {"location": str(root), "base_url": settings.MEDIA_URL},
    }  # fmt: skip
    settings.STORAGES = storages
    return root


@pytest.fixture
def source(db):
    """A small shop as on the owner's PC."""
    owner = User.objects.create(email="boss@example.it", role=Role.OWNER)
    cat = Category.objects.create(slug="casa", name_it="Casa", image=picture("catalogue/c.webp"))
    occ = Occasion.objects.create(slug="natale", name_it="Natale")
    real = Product.objects.create(
        slug_it="tazza", slug_en="mug", name_it="Tazza", category=cat, active=True
    )
    real.occasions.add(occ)
    image = ProductImage.objects.create(
        product=real, image=picture("catalogue/p.webp"), thumb=picture("catalogue/p_card.webp")
    )
    option = ProductOption.objects.create(product=real, position=1, name_it="Colore")
    value = OptionValue.objects.create(option=option, value_it="Rosso")
    Variant.objects.create(
        product=real, sku="MUG-1", value1=value, image=image, price="12.00", active=True,
        is_default=True,
    )  # fmt: skip
    demo = Product.objects.create(
        slug_it="demo", slug_en="demo-en", name_it="Demo", category=cat, is_demo=True
    )
    ProductImage.objects.create(product=demo, image=picture("catalogue/demo.webp"))
    Variant.objects.create(product=demo, sku="DEMO-1")
    Banner.objects.create(
        slot="hero", name="Natale", status="published", starts_at=timezone.now(),
        published_at=timezone.now(), headline_it="Ciao", cta_text_it="Vai", cta_kind="shop",
        image=picture("banners/b.webp"), image_small=picture("banners/bs.webp"), created_by=owner,
    )  # fmt: skip
    page_image = PageImage.objects.create(
        file=picture("pages/a.webp"), width=10, height=10, created_by=owner
    )
    PageImage.objects.create(file=picture("pages/unused.webp"), width=1, height=1)
    Page.objects.filter(key="about").update(
        title_it="Chi siamo", body_it="<p>Noi</p>", lead_image=page_image,
        draft_image_ids=[page_image.pk], draft_digest="d", published_digest="d",
        first_published_at=timezone.now(), created_by=owner,
    )  # fmt: skip
    Page.objects.create(kind="custom", slug="lavora", title_it="Lavora", body_it="<p>x</p>")
    ShopSettings.objects.filter(pk=1).update(shop_name="NR", phone="+39 055 1")
    ShippingMethod.objects.filter(code="standard").update(fee="7.77")
    CapZone.objects.create(kind="express", cap="50123")
    Supplier.objects.create(name="Fornitore", created_by=owner)
    return real


def rewind_sequences() -> None:
    with connection.cursor() as cursor:
        for model in KEPT_KEYS:
            cursor.execute(
                "SELECT setval(pg_get_serial_sequence(%s, 'id'), 1, false)", [model._meta.db_table]
            )


def make_fresh(media: Path) -> None:
    """Back to what `migrate` leaves on the server (the test has one database)."""
    Product.objects.all().delete()
    Banner.objects.all().delete()
    Page.objects.filter(kind="custom").delete()
    Page.objects.update(
        title_it="", body_it="", lead_image=None, draft_image_ids=[], draft_digest="",
        published_digest="", first_published_at=None, created_by=None,
    )  # fmt: skip
    for model in (PageImage, Category, Occasion, Supplier, CapZone):
        model.objects.all().delete()
    ShopSettings.objects.filter(pk=1).update(shop_name="NR Gift Shop", phone="")
    ShippingMethod.objects.filter(code="standard").update(fee="5.90")
    User.objects.all().delete()
    rewind_sequences()
    for path in media.rglob("*.webp"):
        path.unlink()


@pytest.fixture
def copy(source, tmp_path, _media):
    folder = tmp_path / "copy"
    export_copy(folder, with_suppliers=True)
    make_fresh(_media)
    return folder


def stored(media: Path) -> list[str]:
    return sorted(p.relative_to(media).as_posix() for p in media.rglob("*.webp"))


# --- the whole way ----------------------------------------------------------------------------
def test_round_trip_keeps_keys_links_and_settings(copy, source, _media):
    import_copy(copy)
    product = Product.objects.get()
    assert (product.pk, product.slug_it) == (source.pk, "tazza")
    assert abs(product.updated_at - source.updated_at) < timedelta(milliseconds=1)
    assert [o.slug for o in product.occasions.all()] == ["natale"]
    variant = product.variants.get()
    assert variant.value1.value_it == "Rosso" and variant.image == product.images.get()
    assert VariantStock.objects.get(variant=variant).on_hand == 0
    shop = ShopSettings.objects.get()
    assert (shop.shop_name, shop.phone) == ("NR", "+39 055 1")
    assert str(ShippingMethod.objects.get(code="standard").fee) == "7.77"
    assert ShippingMethod.objects.count() == 3
    assert CapZone.objects.get().cap == "50123"
    assert Supplier.objects.get().created_by is None


def test_nothing_is_live_and_no_user_comes_over(copy):
    import_copy(copy)
    banner = Banner.objects.get()
    assert (banner.status, banner.published_at, banner.created_by) == ("draft", None, None)
    about = Page.objects.get(key="about")
    assert about.body_it == "<p>Noi</p>" and about.lead_image_id in about.draft_image_ids
    assert (about.published_digest, about.first_published_at) == ("", None)
    assert Page.objects.filter(kind="system").count() == 8
    assert Page.objects.get(kind="custom").slug == "lavora"
    assert not User.objects.exists()


def test_demo_products_and_unused_pictures_stay_behind(copy, _media):
    import_copy(copy)
    assert not Product.objects.filter(is_demo=True).exists()
    assert stored(_media) == [
        "banners/b.webp", "banners/bs.webp", "catalogue/c.webp", "catalogue/p.webp",
        "catalogue/p_card.webp", "pages/a.webp",
    ]  # fmt: skip


def test_new_rows_get_free_keys_after_the_import(copy):
    import_copy(copy)
    product = Product.objects.get()
    new = Product.objects.create(
        slug_it="n", slug_en="n-en", name_it="Nuovo", category=product.category
    )
    assert new.pk > product.pk


# --- what the owner chooses -------------------------------------------------------------------
def test_export_choices(source, tmp_path):
    with_demo = export_copy(tmp_path / "a", with_demo=True)
    assert [name for _pk, name in with_demo.products] == ["Tazza", "Demo"]
    assert "stock.supplier" not in with_demo.counts
    skipped = export_copy(tmp_path / "b", skip=[source.pk])
    assert skipped.products == []
    assert [name for _pk, name in skipped.left_out] == ["Tazza", "Demo"]
    with pytest.raises(CopyError, match="No product"):
        export_copy(tmp_path / "c", skip=[987654])
    assert not (tmp_path / "c").exists()


def test_the_file_holds_no_person(source, tmp_path):
    export_copy(tmp_path / "a", with_suppliers=True)
    text = (tmp_path / "a" / DATA_FILE).read_text(encoding="utf-8")
    assert "boss@example.it" not in text and "accounts.user" not in text


def test_export_refuses_a_missing_picture_and_a_used_folder(source, tmp_path):
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "x").write_text("x")
    with pytest.raises(CopyError, match="not empty"):
        export_copy(tmp_path / "used")
    default_storage.delete("catalogue/p.webp")
    with pytest.raises(CopyError, match="missing"):
        export_copy(tmp_path / "a")
    assert not (tmp_path / "a").exists() and (tmp_path / "used" / "x").exists()


# --- refusals ---------------------------------------------------------------------------------
def test_a_filled_database_is_refused(source, tmp_path):
    export_copy(tmp_path / "a")
    with pytest.raises(CopyError, match=r"not fresh.*catalogue\.product"):
        import_copy(tmp_path / "a")


def test_a_customer_makes_the_database_not_fresh(copy):
    User.objects.create(email="c@example.it", role=Role.CUSTOMER)
    with pytest.raises(CopyError, match="customers"):
        import_copy(copy)


def test_the_owner_account_may_exist_already(copy):
    User.objects.create(email="new@example.it", role=Role.OWNER)
    import_copy(copy)
    assert Product.objects.exists()


def change(folder: Path, edit) -> None:
    path = folder / DATA_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda d: d.update(format="x"), "not a release copy"),
        (lambda d: d["schema"].append("catalogue.9999_later"), "same migrations"),
        (lambda d: d["rows"].pop(), "row counts differ"),
        (lambda d: d["rows"].append({"model": "accounts.user", "pk": 1}), "other tables"),
        (lambda d: d["files"].update({"../../x.webp": "0"}), "not in the copy"),
        (lambda d: d["files"].update({"catalogue/p.webp": "0"}), "damaged"),
        (lambda d: d["files"].update({"pages/x.html": "0"}), "not a picture"),
        (lambda d: d["rows"][0]["fields"].update(image=""), "no row uses"),
    ],
)
def test_a_wrong_copy_is_refused_and_leaves_nothing(copy, _media, edit, message):
    change(copy, edit)
    with pytest.raises(CopyError, match=message):
        import_copy(copy)
    assert not Product.objects.exists() and stored(_media) == []


def test_a_failed_check_undoes_everything(copy, _media, monkeypatch):
    monkeypatch.setattr(load, "run_checks", lambda: ["stock drift"])
    with pytest.raises(CopyError, match="stock drift"):
        import_copy(copy)
    assert not Product.objects.exists() and stored(_media) == []
    assert ShopSettings.objects.get().shop_name == "NR Gift Shop"


def test_dry_run_leaves_nothing_and_the_real_run_still_works(copy, _media):
    assert import_copy(copy, dry_run=True).dry_run
    assert not Product.objects.exists() and stored(_media) == []
    import_copy(copy)
    assert Product.objects.exists()


def test_commands(source, tmp_path, _media, capsys):
    folder = tmp_path / "copy"
    call_command("export_release_copy", str(folder))
    out = capsys.readouterr().out
    assert "Tazza" in out and "Left out (1)" in out
    with pytest.raises(CommandError, match="not fresh"):
        call_command("import_release_copy", str(folder))
    make_fresh(_media)
    call_command("import_release_copy", str(folder), "--dry-run")
    assert "nothing was kept" in capsys.readouterr().out


# --- what was typed on the server first -------------------------------------------------------
def test_settings_typed_on_the_server_are_not_replaced_silently(copy):
    ShopSettings.objects.filter(pk=1).update(legal_name="NR Srl")
    ShippingMethod.objects.filter(code="express").update(fee="11.00")
    CapZone.objects.create(kind="express", cap="50100")
    Page.objects.filter(key="privacy").update(draft_digest="x", body_it="<p>y</p>")
    with pytest.raises(CopyError) as refused:
        import_copy(copy)
    for part in ("legal_name", "shipping: express", "postcode lists", "page draft: privacy"):
        assert part in str(refused.value)
    assert ShopSettings.objects.get().legal_name == "NR Srl"
    import_copy(copy, replace=True)
    assert ShopSettings.objects.get().legal_name == ""


def test_an_edited_copy_cannot_publish(copy):
    def edit(data):
        for row in data["rows"]:
            if row["model"] == "content.banner":
                row["fields"].update(status="published", published_at="2026-12-31T10:00:00Z")

    change(copy, edit)
    import_copy(copy)
    assert Banner.objects.get().status == "draft"


def test_a_picture_write_that_stops_halfway_is_cleaned(copy, _media, monkeypatch):
    real = FileSystemStorage.save

    def save(self, name, content, **kwargs):
        real(self, name, content, **kwargs)
        raise OSError("disk full")

    monkeypatch.setattr(FileSystemStorage, "save", save)
    with pytest.raises(OSError, match="disk full"):
        import_copy(copy)
    assert stored(_media) == []


def test_the_export_names_categories_without_a_product(source, tmp_path):
    Category.objects.create(slug="vuota", name_it="Vuota")
    result = export_copy(tmp_path / "a")
    assert result.empty_categories == ["Vuota"]
