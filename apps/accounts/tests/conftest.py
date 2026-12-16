import pytest

from apps.accounts import hooks


@pytest.fixture(autouse=True)
def isolated_account_hooks():
    """Snapshot / restore the hook registry (notify registers its unlink in ready())."""
    saved = hooks.registered_hooks()
    yield
    hooks.restore_hooks(saved)


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def owner2(make_user):
    return make_user("owner2@example.test", "owner")


@pytest.fixture
def staff(make_user):
    return make_user("staff@example.test", "staff")


@pytest.fixture
def customer(make_user):
    return make_user("customer@example.test", "customer")


@pytest.fixture(autouse=True)
def no_reset_padding(monkeypatch):
    """The reset form pads every request to a minimum time; tests need not wait for it."""
    from apps.accounts import forms

    monkeypatch.setattr(forms, "RESET_MIN_SECONDS", 0)
