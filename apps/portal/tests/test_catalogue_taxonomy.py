"""Portal categories, occasions, recipients: permissions, forms, move, delete (T09 T12 T24 T26)."""

import io
import re
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from apps.catalogue.models import Category, Occasion, Product, Recipient
from apps.catalogue.services import products


def gt(text: str) -> str:
    """The portal is English only (2026-12-21): a portal string is its msgid."""
    return text


pytestmark = pytest.mark.django_db

LIST = "/portal/categories/"


@pytest.fixture(autouse=True)
def public_media(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "public"), "base_url": "/media/"},
        },
    }


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.it", "owner")


@pytest.fixture
def owner_client(client, owner):
    client.force_login(owner)
    return client


def url(name, kind="category", term_id=1):
    kwargs = {} if name in ("taxonomy_list",) else {"kind": kind}
    if name not in ("taxonomy_list", "taxonomy_new"):
        kwargs["term_id"] = term_id
    return reverse(f"portal:{name}", kwargs=kwargs)


def upload():
    buf = io.BytesIO()
    Image.new("RGB", (60, 80), (200, 30, 30)).save(buf, format="PNG")
    return SimpleUploadedFile("photo.png", buf.getvalue())


def three(model, prefix="T"):
    return [
        model.objects.create(slug=f"{prefix}{i}", name_it=f"{prefix}{i}", sort=i) for i in range(3)
    ]


# --- T09: permission matrix ---------------------------------------------------------------

ROUTES = [
    ("get", "taxonomy_list"),
    ("get", "taxonomy_new"),
    ("get", "taxonomy_edit"),
    ("post", "taxonomy_move"),
    ("get", "taxonomy_delete"),
]


@pytest.mark.parametrize(("method", "name"), ROUTES)
def test_permission_matrix(client, make_user, method, name):
    cat = Category.objects.create(slug="c", name_it="C")
    target = url(name, term_id=cat.pk)
    call = getattr(client, method)
    assert call(target).status_code == 302
    client.force_login(make_user("customer@example.it", "customer"))
    assert call(target).status_code == 403
    client.force_login(make_user("staff@example.it", "staff"))
    assert call(target).status_code == 403
    client.force_login(make_user("owner@example.it", "owner"))
    expected = 400 if name == "taxonomy_move" else 200  # move without `dir` is a bad request
    assert call(target).status_code == expected


@pytest.mark.parametrize(
    "name", ["taxonomy_new", "taxonomy_edit", "taxonomy_move", "taxonomy_delete"]
)
def test_unknown_kind_is_404(owner_client, name):
    cat = Category.objects.create(slug="c", name_it="C")
    target = url(name, kind="banana", term_id=cat.pk)
    response = owner_client.post(target) if name == "taxonomy_move" else owner_client.get(target)
    assert response.status_code == 404


def test_unknown_term_is_404(owner_client):
    assert owner_client.get(url("taxonomy_edit", term_id=999)).status_code == 404


def test_move_needs_post(owner_client):
    cat = Category.objects.create(slug="c", name_it="C")
    assert owner_client.get(url("taxonomy_move", term_id=cat.pk)).status_code == 405


# --- list, tabs, pills ------------------------------------------------------------------------


def test_tabs_show_each_kind(owner_client):
    Category.objects.create(slug="a", name_it="Alpha", name_en="A")
    Occasion.objects.create(slug="o", name_it="Natale", name_en="Xmas")
    Recipient.objects.create(slug="r", name_it="Lui", name_en="Him")
    html = owner_client.get(LIST).content.decode()  # names in English (D0012)
    assert 's-name">A<' in html and "Xmas" not in html
    assert "Xmas" in owner_client.get(LIST + "?tab=occasions").content.decode()
    assert "Him" in owner_client.get(LIST + "?tab=recipients").content.decode()
    assert 's-name">A<' in owner_client.get(LIST + "?tab=nonsense").content.decode()


# T26
def test_en_missing_pill_and_counts(owner_client, owner):
    cat = Category.objects.create(slug="a", name_it="Alpha")
    Category.objects.create(slug="b", name_it="Beta", name_en="Beta EN")
    products.create_product(actor=owner, category=cat, name_it="Rosa", price=Decimal("5.00"))
    html = owner_client.get(LIST).content.decode()
    assert html.count(gt("EN missing")) == 1
    assert re.search(r"<span[^>]*>\s*1 product\s*</span>", html)
    assert re.search(r"<span[^>]*>\s*0 products\s*</span>", html)


# T26
def test_move_swaps_sort_via_htmx_and_plain(owner_client):
    a, b, _c = three(Category)
    response = owner_client.post(
        url("taxonomy_move", term_id=b.pk), {"dir": "up"}, HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 200
    assert (
        'id="term-list"' in response.content.decode() and "<html" not in response.content.decode()
    )
    assert list(Category.objects.order_by("sort").values_list("slug", flat=True)) == [
        "T1",
        "T0",
        "T2",
    ]
    response = owner_client.post(url("taxonomy_move", term_id=b.pk), {"dir": "down"})
    assert response.status_code == 302
    assert list(Category.objects.order_by("sort").values_list("slug", flat=True)) == [
        "T0",
        "T1",
        "T2",
    ]
    assert (
        owner_client.post(url("taxonomy_move", term_id=a.pk), {"dir": "sideways"}).status_code
        == 400
    )


# --- create / edit --------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["category", "occasion", "recipient"])
def test_create_every_kind_with_slug_from_it_name(owner_client, kind):
    response = owner_client.post(
        url("taxonomy_new", kind), {"name_it": "Festa della Mamma", "active": "on"}
    )
    assert response.status_code == 302
    assert response["Location"].endswith("?tab=" + {"category": "categories"}.get(kind, kind + "s"))
    term = {"category": Category, "occasion": Occasion, "recipient": Recipient}[kind].objects.get()
    assert term.slug == "festa-della-mamma" and term.name_en == ""


def test_create_with_image_and_edit_slug(owner_client):
    owner_client.post(url("taxonomy_new"), {"name_it": "Fiori", "image": upload()})
    cat = Category.objects.get()
    assert cat.image and cat.active is False  # unchecked box means inactive
    owner_client.post(
        url("taxonomy_edit", term_id=cat.pk),
        {"name_it": "Fiori", "name_en": "Flowers", "slug": "flowers", "active": "on"},
    )
    cat.refresh_from_db()
    assert (cat.slug, cat.name_en, cat.active) == ("flowers", "Flowers", True)
    assert cat.image  # kept when no new file


def test_form_fields_per_kind(owner_client):
    category = owner_client.get(url("taxonomy_new")).content.decode()
    assert (
        'name="image"' in category
        and 'name="active"' in category
        and 'accept="image/*"' in category
    )
    recipient = owner_client.get(url("taxonomy_new", "recipient")).content.decode()
    assert 'name="image"' not in recipient and 'name="active"' not in recipient


def test_422_shows_errors_next_to_fields(owner_client):
    response = owner_client.post(url("taxonomy_new"), {"name_it": "   "})
    assert response.status_code == 422
    assert "has-error" in response.content.decode()
    assert Category.objects.count() == 0
    bad = SimpleUploadedFile("x.png", b"not an image")
    response = owner_client.post(url("taxonomy_new"), {"name_it": "Ok", "image": bad})
    assert response.status_code == 422
    html = response.content.decode()
    assert re.search(r'name="image".*?class="err"', html, re.S)
    assert Category.objects.count() == 0


# --- T12: delete ---


def test_delete_category_with_products_is_409_and_nothing_deleted(owner_client, owner):
    cat = Category.objects.create(slug="a", name_it="Alpha")
    products.create_product(actor=owner, category=cat, name_it="Rosa", price=Decimal("5.00"))
    response = owner_client.get(url("taxonomy_delete", term_id=cat.pk))
    assert response.status_code == 409 and "1 product" in response.content.decode()
    assert "Move or deactivate it first" in response.content.decode()
    assert owner_client.post(url("taxonomy_delete", term_id=cat.pk)).status_code == 409
    assert Category.objects.filter(pk=cat.pk).exists()


def test_delete_empty_category(owner_client):
    cat = Category.objects.create(slug="a", name_it="Alpha")
    assert owner_client.get(url("taxonomy_delete", term_id=cat.pk)).status_code == 200
    response = owner_client.post(url("taxonomy_delete", term_id=cat.pk))
    assert response.status_code == 302
    assert not Category.objects.exists()


def test_delete_occasion_removes_links_only(owner_client, owner):
    cat = Category.objects.create(slug="a", name_it="Alpha")
    occ = Occasion.objects.create(slug="o", name_it="Natale")
    product = products.create_product(
        actor=owner, category=cat, name_it="Rosa", price=Decimal("5.00")
    )
    product.occasions.add(occ)
    page = owner_client.get(url("taxonomy_delete", "occasion", occ.pk))
    assert page.status_code == 200 and "Only the link is removed" in page.content.decode()
    assert owner_client.post(url("taxonomy_delete", "occasion", occ.pk)).status_code == 302
    assert not Occasion.objects.exists()
    assert Product.objects.filter(pk=product.pk).exists()


def test_staff_cannot_post_changes(client, make_user):
    cat = Category.objects.create(slug="a", name_it="Alpha")
    client.force_login(make_user("staff@example.it", "staff"))
    assert client.post(url("taxonomy_delete", term_id=cat.pk)).status_code == 403
    assert client.post(url("taxonomy_new"), {"name_it": "X"}).status_code == 403
    assert Category.objects.count() == 1


# --- T24: escaping, no inline script ---


def test_names_are_escaped_and_no_inline_script(owner_client):
    evil = "<script>alert(1)</script>"
    cat = Category.objects.create(slug="e", name_it=evil, name_en=evil)
    pages = [
        owner_client.get(LIST),
        owner_client.get(url("taxonomy_edit", term_id=cat.pk)),
        owner_client.get(url("taxonomy_delete", term_id=cat.pk)),
        owner_client.post(
            url("taxonomy_move", term_id=cat.pk), {"dir": "up"}, HTTP_HX_REQUEST="true"
        ),
    ]
    for response in pages:
        html = response.content.decode()
        assert evil not in html
        assert "&lt;script&gt;" in html
        assert not re.search(r"<script(?![^>]*\bsrc=)", html)
        assert "style=" not in html and "hx-on" not in html
