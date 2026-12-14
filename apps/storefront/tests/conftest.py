import pytest

from apps.catalogue.models import Category, Occasion
from apps.shop.selectors import get_settings


@pytest.fixture
def shop_settings(db):
    return get_settings()


@pytest.fixture
def make_category(db):
    def _make(slug: str, name_it: str, *, name_en: str = "", sort: int = 0, active: bool = True):
        return Category.objects.create(
            slug=slug, name_it=name_it, name_en=name_en, sort=sort, active=active
        )

    return _make


@pytest.fixture
def make_occasion(db):
    def _make(slug: str, name_it: str, *, name_en: str = "", sort: int = 0):
        return Occasion.objects.create(slug=slug, name_it=name_it, name_en=name_en, sort=sort)

    return _make
