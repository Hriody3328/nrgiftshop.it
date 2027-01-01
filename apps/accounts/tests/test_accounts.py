import os
import re
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts import services
from apps.accounts.models import User
from apps.accounts.permissions import require_role

BASE = Path(settings.BASE_DIR)


# T04
@pytest.mark.django_db
def test_email_unique_case_insensitive_and_lowercased(make_user):
    user = make_user("Mixed@Example.IT", "staff")
    assert user.email == "mixed@example.it"
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create(email="MIXED@example.it", role="customer")


@pytest.mark.django_db
def test_auth_user_model_is_custom():
    assert settings.AUTH_USER_MODEL == "accounts.User"


@pytest.mark.django_db
def test_is_staff_db_constraint_owner_only():
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create(email="x@example.it", role="staff", is_staff=True)


@pytest.mark.django_db
def test_require_role_customer_403_staff_ok(make_user):
    @require_role("owner", "staff")
    def view(request):
        return "ok"

    rf = RequestFactory()
    request = rf.get("/portal/")
    request.user = make_user("c@example.it", "customer")
    with pytest.raises(PermissionDenied):
        view(request)
    request.user = make_user("s@example.it", "staff")
    assert view(request) == "ok"


@pytest.mark.django_db
def test_require_role_anonymous_redirects_to_login(client):
    from django.contrib.auth.models import AnonymousUser

    @require_role("staff")
    def view(request):
        return "ok"

    request = RequestFactory().get("/portal/")
    request.user = AnonymousUser()
    assert view(request).status_code == 302


# T18
def _run_prod(env_extra: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "SECRET_KEY",
            "DATABASE_URL",
            "ALLOWED_HOSTS",
            "IP_HASH_SALT",
            "OWNER_ALERT_EMAIL",
            "SITE_URL",
        }
    }
    env.update({"DJANGO_READ_DOTENV": "0", "DJANGO_SETTINGS_MODULE": "config.settings.prod"})
    env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"],
        cwd=BASE,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


PROD_ENV = {
    "SECRET_KEY": "k" * 60,
    "DATABASE_URL": "postgres://u:p@localhost/db",
    "ALLOWED_HOSTS": "example.com",
    "IP_HASH_SALT": "prod-salt-0123456789",
    "OWNER_ALERT_EMAIL": "owner@example.it",
    "SITE_URL": "https://shop.example.it",
    "PICKUP_PIN_KEY": "pin-key-0123456789-abcdef",
}


@pytest.mark.parametrize("missing", list(PROD_ENV))
def test_prod_refuses_without_required_keys(missing):
    full = dict(PROD_ENV)
    full.pop(missing)
    result = _run_prod(full)
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert missing in result.stderr


def test_prod_refuses_dev_salt():
    result = _run_prod({**PROD_ENV, "IP_HASH_SALT": "dev-only-salt"})
    assert result.returncode != 0
    assert "IP_HASH_SALT" in result.stderr


def test_prod_refuses_a_missing_trusted_proxy_count():
    result = _run_prod({**PROD_ENV, "ALLAUTH_TRUSTED_PROXY_COUNT": "0"})
    assert result.returncode != 0
    assert "ALLAUTH_TRUSTED_PROXY_COUNT" in result.stderr


def test_prod_refuses_a_non_https_site_url():
    result = _run_prod({**PROD_ENV, "SITE_URL": "http://shop.example.it"})
    assert result.returncode != 0
    assert "SITE_URL" in result.stderr and "https" in result.stderr


def test_prod_starts_with_all_keys():
    result = _run_prod(PROD_ENV)
    assert result.returncode == 0, result.stderr


PAYPAL_LIVE = {
    "PAYPAL_MODE": "live",
    "PAYPAL_CLIENT_ID": "live-client-id",
    "PAYPAL_CLIENT_SECRET": "live-secret",
    "PAYPAL_MERCHANT_ID": "LIVEMERCHANT1",
    "PAYPAL_WEBHOOK_ID": "LIVEWEBHOOK1",
}


def test_prod_starts_with_live_paypal_keys():
    result = _run_prod({**PROD_ENV, **PAYPAL_LIVE})
    assert result.returncode == 0, result.stderr


def test_prod_refuses_sandbox_mode_even_with_checkout_closed():
    """`ORDERS_CHECKOUT_OPEN` is False here, but a closed checkout still serves the pay page, the
    QR collect screen and the attempt endpoints for existing orders: sandbox keys there would let
    a sandbox buyer "pay" a real balance."""
    result = _run_prod({**PROD_ENV, **PAYPAL_LIVE, "PAYPAL_MODE": "sandbox"})
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr and "PAYPAL_MODE" in result.stderr


def test_prod_starts_with_sentry_on():
    """sentry-sdk 3.x refuses unknown options (it once crashed on `send_default_pii`). The DSN
    points at a closed local port, so nothing leaves the machine."""
    result = _run_prod({**PROD_ENV, "SENTRY_DSN": "http://public@127.0.0.1:9/0"})
    assert result.returncode == 0, result.stderr


# T20 (partial)
@pytest.mark.django_db
def test_admin_not_at_default_path(client):
    assert settings.ADMIN_URL != "admin/"
    assert client.get("/admin/").status_code == 404


@pytest.mark.django_db
def test_admin_login_redirects_to_allauth(client):
    response = client.get(f"/{settings.ADMIN_URL}login/?next=/{settings.ADMIN_URL}")
    assert response.status_code == 302
    assert response["Location"].startswith(reverse("account_login"))


@pytest.mark.django_db
def test_staff_cannot_use_admin_owner_can(client, make_user):
    staff = make_user("s@example.it", "staff")
    assert staff.is_staff is False
    client.force_login(staff)
    assert client.get(f"/{settings.ADMIN_URL}", follow=True).status_code == 403  # no loop
    owner = make_user("o@example.it", "owner")
    assert owner.is_staff is True
    client.force_login(owner)
    assert client.get(f"/{settings.ADMIN_URL}").status_code == 200
    assert client.get(f"/{settings.ADMIN_URL}accounts/user/add/").status_code == 403


# T24
@pytest.mark.django_db
def test_create_owner_second_refused_without_force():
    call_command("create_owner", email="a@example.it", password="pw-Str0ng!pass", stdout=StringIO())
    with pytest.raises(CommandError):
        call_command("create_owner", email="b@example.it", password="pw-Str0ng!pass")
    call_command(
        "create_owner",
        email="b@example.it",
        password="pw-Str0ng!pass",
        force=True,
        stdout=StringIO(),
    )
    assert User.objects.filter(role="owner").count() == 2
    from apps.audit.models import ActivityLog

    assert ActivityLog.objects.filter(action="user.owner_created").count() == 2


@pytest.mark.django_db
def test_create_owner_validates_password_and_rejects_duplicate_email():
    with pytest.raises(CommandError):
        call_command("create_owner", email="a@example.it", password="123", stdout=StringIO())
    assert User.objects.count() == 0
    call_command("create_owner", email="a@example.it", password="pw-Str0ng!pass", stdout=StringIO())
    with pytest.raises(CommandError, match="already exists"):
        call_command(
            "create_owner",
            email="A@Example.IT",
            password="pw-Str0ng!pass",
            force=True,
            stdout=StringIO(),
        )
    assert User.objects.count() == 1


@pytest.mark.django_db
def test_create_superuser_delegates_to_create_owner():
    user = User.objects.create_superuser("Boss@Example.it", "pw-Str0ng!pass")
    assert user.role == "owner" and user.is_staff is True and user.email == "boss@example.it"


@pytest.mark.django_db
def test_set_role_keeps_is_staff_owner_only(make_user):
    make_user("boss@example.it", "owner")  # the shop keeps one owner while `user` is demoted
    user = make_user("s@example.it", "staff")
    services.set_role(user, "owner", force=True)
    assert user.is_staff is True
    services.set_role(user, "staff")
    assert user.is_staff is False


# T26
def test_env_example_lists_every_settings_key():
    pattern = re.compile(r"""\benv(?:\.\w+)?\(\s*["']([A-Z][A-Z0-9_]*)["']""")
    keys: set[str] = set()
    for path in (BASE / "config").rglob("*.py"):
        keys |= set(pattern.findall(path.read_text(encoding="utf-8")))
    assert keys, "scanner found no env keys"
    example = (BASE / ".env.example").read_text(encoding="utf-8")
    listed = {m.group(1) for m in re.finditer(r"^([A-Z][A-Z0-9_]*)=", example, re.MULTILINE)}
    assert keys <= listed, f"missing from .env.example: {sorted(keys - listed)}"


# T27
def test_staff_session_expires_after_12h_idle():
    assert settings.SESSION_COOKIE_AGE == 12 * 3600
    assert settings.SESSION_SAVE_EVERY_REQUEST is True


# T30
@pytest.mark.django_db
def test_signup_closed(client):
    assert client.get("/accounts/signup/").status_code == 404
    assert client.post("/accounts/signup/", {"email": "n@example.it"}).status_code == 404


# plan-028: the portal on its own address
SPLIT = {
    **PROD_ENV,
    "PORTAL_URL": "https://portal.example.it",
    "ALLOWED_HOSTS": "shop.example.it,portal.example.it",
}


def test_prod_starts_with_a_portal_address():
    result = _run_prod(SPLIT)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"PORTAL_URL": "http://portal.example.it"}, "PORTAL_URL"),
        ({"PORTAL_URL": "https://portal.example.it/portal"}, "PORTAL_URL"),
        ({"PORTAL_URL": "https://u:p@portal.example.it"}, "PORTAL_URL"),
        ({"PORTAL_URL": "https://portal.example.it?x=1"}, "PORTAL_URL"),
        ({"PORTAL_URL": "https://shop.example.it"}, "different hosts"),
        ({"ALLOWED_HOSTS": "shop.example.it"}, "ALLOWED_HOSTS"),
        ({"ALLOWED_HOSTS": "shop.example.it,portal.example.it,.example.it"}, "ALLOWED_HOSTS"),
        ({"CSRF_TRUSTED_ORIGINS": "https://shop.example.it"}, "CSRF_TRUSTED_ORIGINS"),
    ],
)
def test_prod_refuses_a_wrong_pair_of_addresses(change, named):
    result = _run_prod({**SPLIT, **change})
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr and named in result.stderr
