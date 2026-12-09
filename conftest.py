import pytest


@pytest.fixture
def make_user(db):
    from apps.accounts import services

    def _make(email: str, role: str = "staff", password: str = "pw-Str0ng!pass"):
        if role == "owner":
            return services.create_owner(email, password, force=True)
        if role == "staff":
            return services.create_staff(email, password)
        from apps.accounts.models import User

        return User.objects.create_user(email, password, role="customer")

    return _make
