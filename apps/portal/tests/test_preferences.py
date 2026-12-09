import pytest

from apps.portal import services
from apps.portal.models import PortalPreference


@pytest.mark.django_db
def test_default_when_unset(make_user):
    user = make_user("owner@example.it", "owner")
    assert services.get_preference(user, "products.view") == "table"


@pytest.mark.django_db
def test_set_then_get_and_overwrite_keeps_one_row(make_user):
    user = make_user("owner@example.it", "owner")
    services.set_preference(user, "products.view", "site")
    assert services.get_preference(user, "products.view") == "site"
    services.set_preference(user, "products.view", "table")
    assert services.get_preference(user, "products.view") == "table"
    assert PortalPreference.objects.filter(user=user).count() == 1


@pytest.mark.django_db
def test_preference_is_per_user(make_user):
    a = make_user("a@example.it", "owner")
    b = make_user("b@example.it", "staff")
    services.set_preference(a, "products.view", "site")
    assert services.get_preference(b, "products.view") == "table"


@pytest.mark.django_db
@pytest.mark.parametrize(("key", "value"), [("products.view", "grid"), ("nope", "table")])
def test_invalid_key_or_value_rejected(make_user, key, value):
    user = make_user("owner@example.it", "owner")
    with pytest.raises(services.InvalidPreferenceError):
        services.set_preference(user, key, value)
    assert not PortalPreference.objects.exists()


@pytest.mark.django_db
def test_stale_stored_value_falls_back_to_default(make_user):
    user = make_user("owner@example.it", "owner")
    PortalPreference.objects.create(user=user, key="products.view", value="old")
    assert services.get_preference(user, "products.view") == "table"
