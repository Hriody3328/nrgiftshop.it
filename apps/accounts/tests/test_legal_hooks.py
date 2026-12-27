import time
from datetime import timedelta

import pytest
from django.apps import apps
from django.utils import timezone

from apps.accounts import legal_hooks


@pytest.fixture(autouse=True)
def isolated_provider():
    saved = legal_hooks.registered()
    yield
    legal_hooks.restore(saved)


def test_without_a_provider_the_setting_is_used(settings):
    settings.LEGAL_VERSION = "legal-x"
    legal_hooks.restore([])
    assert legal_hooks.current_privacy_code() == "legal-x"


def test_the_last_provider_wins_and_registering_is_idempotent():
    def one() -> str:
        return "privacy-v1"

    legal_hooks.register_privacy_code(lambda: "old")
    legal_hooks.register_privacy_code(one)
    legal_hooks.register_privacy_code(one)
    assert legal_hooks.registered() == [one]
    assert legal_hooks.current_privacy_code() == "privacy-v1"


@pytest.mark.parametrize(
    "code,age,expected",
    [
        ("privacy-v1", 0, "privacy-v1"),
        ("contact-2026-12-v0", 29 * 60, "contact-2026-12-v0"),
        ("privacy-v1", 31 * 60, "live"),
        ("privacy-v1", -60, "live"),
        (None, 0, "live"),
        ("", 0, "live"),
        ("Bad Code", 0, "live"),
        ("x" * 21, 0, "live"),
        ("privacy-v1\n", 0, "live"),
        (7, 0, "live"),
    ],
)
def test_shown_privacy_code(code, age, expected):
    legal_hooks.register_privacy_code(lambda: "live")
    session = {legal_hooks.PRIVACY_SHOWN_KEY: [code, int(time.time()) - age]}
    assert legal_hooks.shown_privacy_code(session) == expected


@pytest.mark.parametrize("stored", [None, "privacy-v1", ["privacy-v1"], ["privacy-v1", "now"]])
def test_a_missing_or_malformed_value_means_the_live_code(stored):
    legal_hooks.register_privacy_code(lambda: "live")
    assert legal_hooks.shown_privacy_code({legal_hooks.PRIVACY_SHOWN_KEY: stored}) == "live"
    assert legal_hooks.shown_privacy_code({}) == "live"
    assert legal_hooks.shown_privacy_code(None) == "live"


def test_a_remembered_code_is_shown_back():
    legal_hooks.register_privacy_code(lambda: "live")
    session: dict[str, object] = {}
    legal_hooks.remember_privacy_code(session, "privacy-v1")
    assert legal_hooks.shown_privacy_code(session) == "privacy-v1"


@pytest.mark.django_db
def test_content_registers_the_live_privacy_code(settings):
    assert legal_hooks.current_privacy_code() == settings.LEGAL_VERSION
    # a version built through the app registry: only the `content` provider can know it
    page, _ = apps.get_model("content", "Page").objects.get_or_create(kind="system", key="privacy")
    apps.get_model("content", "PageVersion").objects.create(
        page=page,
        number=1,
        code="privacy-v1",
        title_it="Privacy",
        body_it="<p>Testo</p>",
        digest="d1",
        effective_from=timezone.now() - timedelta(minutes=1),
    )
    assert legal_hooks.current_privacy_code() == "privacy-v1"
