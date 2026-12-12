"""U13 / Q5: the catalogue re-exports the one SYSTEM marker from accounts."""

from apps.accounts import actors
from apps.catalogue.services import _common


def test_system_identity_is_shared():
    assert _common.SYSTEM is actors.SYSTEM
    assert _common.is_owner is actors.is_owner
    assert _common.is_portal_user is actors.is_portal_user


def test_is_owner_and_is_portal_user(make_user, db):
    owner, staff, customer = (
        make_user(f"{r}@example.test", r) for r in ("owner", "staff", "customer")
    )
    assert actors.is_owner(owner) and actors.is_owner(actors.SYSTEM)
    assert (
        not actors.is_owner(staff) and not actors.is_owner(None) and not actors.is_owner(customer)
    )
    assert actors.is_portal_user(staff) and actors.is_portal_user(owner)
    assert not actors.is_portal_user(customer) and not actors.is_portal_user(None)
