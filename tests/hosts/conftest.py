"""The portal and the shop on two addresses (plan-028). The rest of the suite runs on one."""

import pytest
from django.test import Client

from apps.accounts import services
from apps.accounts.models import User

SHOP = "shop.test"
PORTAL = "portal.shop.test"
PW = "pw-Str0ng!pass"


@pytest.fixture(autouse=True)
def two_hosts(settings, db):
    settings.SITE_URL = f"http://{SHOP}"
    settings.PORTAL_URL = f"http://{PORTAL}"
    settings.ALLOWED_HOSTS = [SHOP, PORTAL, "other.test"]


@pytest.fixture
def shop():
    return Client(HTTP_HOST=SHOP)


@pytest.fixture
def portal():
    return Client(HTTP_HOST=PORTAL)


@pytest.fixture
def owner():
    return services.create_owner("owner@example.test", PW, force=True)


@pytest.fixture
def staff():
    return services.create_staff("staff@example.test", PW)


@pytest.fixture
def customer():
    return User.objects.create_user("customer@example.test", PW, role="customer")
