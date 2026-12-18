"""plan-007 T43-T45, T47: erasure end to end (field by field), sessions, rollback, registry and
the confirmation mail."""

from decimal import Decimal

import pytest
from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.db.models import Sum

from apps.accounts import privacy
from apps.accounts import privacy_services as ps
from apps.accounts.models import Address, ConsentRecord, CustomerProfile, User
from apps.audit.models import ActivityLog
from apps.catalogue.models import WishlistItem
from apps.content.models import ContactMessage
from apps.notify.models import NotificationOutbox, TelegramLink
from apps.orders.models import Cart, Order, OrderCredit, OrderLine, Payment
from apps.payments.tests.privacy_helpers import (
    credit,
    event,
    pay_cash,
    personal_order,
    verified_customer,
)

pytestmark = pytest.mark.django_db


def money_sums() -> tuple:
    return (
        Order.objects.aggregate(s=Sum("total"))["s"],
        Payment.objects.aggregate(s=Sum("amount"))["s"],
        OrderCredit.objects.aggregate(s=Sum("amount"))["s"],
        OrderLine.objects.count(),
    )


def build_world(variant):
    user = verified_customer()
    profile = CustomerProfile.objects.get(user=user)
    CustomerProfile.objects.filter(pk=profile.pk).update(
        verified=True, verified_at="2026-01-01T00:00:00Z", verified_source="owner",
        newsletter_opt_in=True,
    )  # fmt: skip
    order = personal_order(user, variant)
    pay_cash(order, order.total - 5)
    credit(order, 5)
    event(order, "delivered")
    SocialAccount.objects.create(user=user, provider="google", uid="sub-1")
    Cart.objects.create(user=user)
    WishlistItem.objects.create(user=user, product=order.lines.get().variant.product)
    ContactMessage.objects.create(
        name="Maria", email=user.email, message="Hello shop, a question", language="it",
        privacy_version="1",
    )  # fmt: skip
    NotificationOutbox.objects.create(
        channel="email", to_user=user, to_address=user.email, template="x",
        next_try_at="2026-01-01T00:00:00Z",
    )  # fmt: skip
    TelegramLink.objects.create(user=user)
    return user, order


def test_happy_path_field_by_field(variant):  # T43
    user, order = build_world(variant)
    sums = money_sums()
    old_email, old_hash = user.email, user.password
    result = ps.erase_customer(user)
    assert result.done and result.blockers == ()
    assert all(isinstance(v, int) for v in result.counts.values())
    assert old_email not in str(result.counts)

    user.refresh_from_db()
    assert user.email == f"erased-{user.pk}@erased.invalid"
    assert user.username is None and user.full_name == "" and user.last_login is None
    assert not user.is_active and not user.has_usable_password() and user.password != old_hash
    assert user.session_epoch == 1 and user.erased_at is not None
    assert user.role == "customer" and user.date_joined

    profile = CustomerProfile.objects.get(user=user)
    assert profile.phone == "" and not profile.verified and profile.verified_at is None
    assert profile.verified_source == "" and not profile.newsletter_opt_in
    consents = ConsentRecord.objects.filter(user=user, kind="newsletter")
    assert consents.filter(granted=False, source="erasure").count() == 1

    assert not Address.objects.filter(user=user).exists()
    assert not EmailAddress.objects.filter(user=user).exists()
    assert not SocialAccount.objects.filter(user=user).exists()
    assert not WishlistItem.objects.filter(user=user).exists()
    assert not Cart.objects.filter(user=user).exists()
    assert not ContactMessage.objects.exists()
    assert not NotificationOutbox.objects.exists()
    assert not TelegramLink.objects.exists()

    order.refresh_from_db()
    for name in (
        "name", "phone", "addr_recipient", "addr_street", "addr_city", "addr_phone",
        "addr_notes", "access_token_hash", "pay_token_hash", "cancel_request_reason",
        "placed_ip_key", "placed_session_hash",
    ):  # fmt: skip
        assert getattr(order, name) == "", name
    assert order.email == f"erased-{order.pk}@erased.invalid"
    assert order.token_expires_at is None
    assert order.addr_cap == "50100" and order.addr_province == "FI"  # kept (Q2)
    assert order.user_id == user.pk and order.number and order.delivered_at
    assert order.total == Decimal("55.90")
    line = order.lines.get()
    assert line.gift_note == "" and line.product_name_it == "Rosa" and line.qty == 2
    assert order.events.filter(type="delivered").exists()
    assert money_sums() == sums

    log = ActivityLog.objects.filter(action="customer.erased").get()
    assert "counts" in log.data and old_email not in str(log.data)


def test_a_blocked_erasure_writes_nothing(variant):
    user = verified_customer()
    personal_order(user, variant, status="confirmed")
    result = ps.erase_customer(user)
    assert not result.done and result.blockers == ("open_order",)
    assert ConsentRecord.objects.filter(source="erasure").count() == 0
    assert not ActivityLog.objects.filter(action="customer.erased").exists()


def test_other_roles_and_a_second_erasure_raise_typed_errors(owner, variant):
    with pytest.raises(ps.NotCustomerError) as exc:
        ps.erase_customer(owner)
    assert exc.value.status == 403
    user = verified_customer()
    pay_cash(personal_order(user, variant))
    assert ps.erase_customer(user).done
    with pytest.raises(ps.AlreadyErasedError) as again:
        ps.erase_customer(user)
    assert again.value.status == 409


def test_sessions_end_and_google_login_starts_fresh(variant):  # T44
    user, _ = build_world(variant)
    before = user._get_session_auth_hash()
    assert ps.erase_customer(user).done
    user.refresh_from_db()
    assert user._get_session_auth_hash() != before  # every old session fails the check
    # the old Google link is gone, so the same `sub` signs up as a new, empty account
    assert not SocialAccount.objects.filter(provider="google", uid="sub-1").exists()
    assert User.objects.filter(role="customer").count() == 1


def test_a_failure_in_the_notify_section_rolls_everything_back(variant, monkeypatch):  # T45
    from apps.notify.privacy import NotifySection

    user, order = build_world(variant)
    sums = money_sums()

    def boom(self, s):
        raise RuntimeError("injected")

    monkeypatch.setattr(NotifySection, "erase", boom)
    with pytest.raises(RuntimeError):
        ps.erase_customer(user)
    user.refresh_from_db()
    order.refresh_from_db()
    assert user.erased_at is None and user.is_active and user.session_epoch == 0
    assert order.name == "Maria Rossi" and order.email == user.email
    assert order.lines.get().gift_note == "Auguri Maria"
    assert Address.objects.filter(user=user).exists()
    assert WishlistItem.objects.filter(user=user).exists()
    assert EmailAddress.objects.filter(user=user).exists()
    assert money_sums() == sums


def test_every_app_registers_its_section_with_unique_keys_and_ranks():  # T47
    found = privacy.sections()
    keys = [s.key for s in found]
    assert keys == [
        "orders",
        "fulfilment",
        "payments",
        "marketing",
        "catalogue",
        "content",
        "notify",
        "accounts",
    ]
    assert len({s.rank for s in found}) == len(found)
    assert found[-1].key == "accounts" and found[-1].rank == 90
    assert [s.rank for s in found] == sorted(s.rank for s in found)


def test_registration_rejects_a_duplicate_key_or_rank():  # T47
    saved = privacy.registered_sections()
    try:

        class Fake:
            def __init__(self, key, rank):
                self.key, self.rank = key, rank

        with pytest.raises(ValueError):
            privacy.register_section(Fake("orders", 5))  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            privacy.register_section(Fake("extra", 10))  # type: ignore[arg-type]
        privacy.register_section(Fake("extra", 11))  # type: ignore[arg-type]
    finally:
        privacy.restore_sections(saved)


def test_confirmation_mail_goes_to_the_old_address_after_commit(
    variant, mailoutbox, django_capture_on_commit_callbacks
):  # T47
    user = verified_customer()
    old_email = user.email
    pay_cash(personal_order(user, variant))
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        assert ps.erase_customer(user).done
    assert mailoutbox == []  # nothing before the commit
    for callback in callbacks:
        callback()
    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert mail.to == [old_email]
    assert "eliminato" in mail.subject  # the user's language is Italian by default
    assert "erased.invalid" not in mail.body


def test_notify_skips_erased_addresses():  # R15
    from apps.notify.services import notify

    assert notify(template="x", to_address="erased-7@erased.invalid") is None
    assert not NotificationOutbox.objects.exists()
    assert notify(template="x", to_address="real@example.test") is not None


def test_erase_takes_the_placement_locks_for_the_account_and_its_emails(variant, monkeypatch):
    """S05 (R11): erasure serialises with a placement through the same advisory locks."""
    from apps.orders import privacy as orders_privacy

    user = verified_customer()
    pay_cash(personal_order(user, variant))
    old_email = user.email
    seen: list[tuple] = []
    real = orders_privacy.lock_placement_keys

    def spy(*, user_id=None, emails=()):
        emails = tuple(emails)
        seen.append((user_id, emails))
        real(user_id=user_id, emails=emails)

    monkeypatch.setattr(orders_privacy, "lock_placement_keys", spy)
    assert ps.erase_customer(user).done
    assert seen and seen[0][0] == user.pk
    assert old_email in {e.lower() for e in seen[0][1]}
