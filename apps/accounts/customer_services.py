"""Customer self-service writes (plan-007): profile, addresses, settings, sessions.

Every write takes the profile row lock (lock-order step 7) as the per-customer mutex and runs in
one transaction. Logs carry field names, codes and counts only, never PII (S10)."""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone, translation

from apps.audit.services import log_activity
from apps.core.validators import (
    clean_line,
    normalize_cap,
    normalize_mobile,
    normalize_province,
)

from .legal_hooks import current_privacy_code
from .models import (
    Address,
    ConsentKind,
    ConsentRecord,
    CustomerProfile,
    Language,
    Role,
    User,
)
from .selectors import AddressSnapshot
from .services import _locked_profile

logger = logging.getLogger(__name__)

ADDRESS_LIMIT = 10


class CustomerServiceError(Exception):
    """Base of the customer errors. `status` is the HTTP code a view should answer."""

    status = 400


class NotCustomerError(CustomerServiceError):
    """The user is not an active customer account."""

    status = 403


class AddressNotFound(CustomerServiceError):
    """No such address for this customer (another user's id looks the same, S06)."""

    status = 404


class AddressLimit(CustomerServiceError):
    """The customer already has ADDRESS_LIMIT addresses."""

    status = 409


class LastAddress(CustomerServiceError):
    """The last address cannot be deleted."""

    status = 409


class InvalidInput(CustomerServiceError):
    status = 422

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("Invalid input.")
        self.errors = errors


@dataclass(frozen=True)
class AddressData:
    recipient_name: str
    street: str
    cap: str
    city: str
    province: str
    label: str = ""
    phone: str = ""
    notes: str = ""


def _lock_account(user: User) -> tuple[User, CustomerProfile]:
    """Lock the user row (step 6b), re-check it is a live customer on the LOCKED row (the
    caller's object may be stale: an erasure can have run since), then lock the profile (step 7,
    the per-customer mutex). Returns both locked rows; write through them."""
    row = User.objects.select_for_update(no_key=True).filter(pk=user.pk).first()
    if row is None or row.role != Role.CUSTOMER or not row.is_active or row.erased_at is not None:
        raise NotCustomerError("Not an active customer account.")
    return row, _locked_profile(row)


def _lock(user: User) -> CustomerProfile:
    """Lock the account (user row, then profile) after checking it is a live customer."""
    return _lock_account(user)[1]


def _clean(field: str, errors: dict[str, str], fn: Callable[[], str]) -> str:
    try:
        return fn()
    except ValidationError as exc:
        errors[field] = exc.messages[0]
        return ""


def _clean_address(data: AddressData) -> dict[str, str]:
    errors: dict[str, str] = {}
    out = {
        "label": _clean("label", errors, lambda: clean_line(data.label, 40)),
        "recipient_name": _clean(
            "recipient_name", errors, lambda: clean_line(data.recipient_name, 150)
        ),
        "street": _clean("street", errors, lambda: clean_line(data.street, 150)),
        "cap": _clean("cap", errors, lambda: normalize_cap(data.cap)),
        "city": _clean("city", errors, lambda: clean_line(data.city, 80)),
        "province": _clean("province", errors, lambda: normalize_province(data.province)),
        "phone": _clean("phone", errors, lambda: clean_line(data.phone, 30)),
        "notes": _clean("notes", errors, lambda: clean_line(data.notes, 300)),
    }
    for field in ("recipient_name", "street", "city"):
        if field not in errors and not out[field]:
            errors[field] = "This field is required."
    if errors:
        raise InvalidInput(errors)
    return out


def _address_for_update(user: User, address_id: int) -> Address:
    address = Address.objects.select_for_update().filter(user_id=user.pk, pk=address_id).first()
    if address is None:
        raise AddressNotFound("No such address.")
    return address


def _make_only_default(user: User, address: Address) -> None:
    Address.objects.filter(user_id=user.pk, is_default=True).exclude(pk=address.pk).update(
        is_default=False
    )
    address.is_default = True
    address.save(update_fields=["is_default", "updated_at"])


def _create_address(user: User, data: AddressData, make_default: bool) -> Address:
    """Create under the caller's lock; the first address is always the default."""
    clean = _clean_address(data)
    existing = Address.objects.filter(user_id=user.pk).count()
    if existing >= ADDRESS_LIMIT:
        raise AddressLimit(f"At most {ADDRESS_LIMIT} addresses.")
    first = existing == 0
    if make_default and not first:
        Address.objects.filter(user_id=user.pk, is_default=True).update(is_default=False)
    address = Address.objects.create(user=user, is_default=first or make_default, **clean)
    log_activity(
        "customer.address_added",
        actor=user,
        obj=address,
        data={"default": address.is_default, "count": existing + 1},
    )
    return address


@transaction.atomic
def complete_profile(
    user: User, *, full_name: str, phone: str, first_address: AddressData | None = None
) -> bool:
    """Set name and mobile (and the first address when given). True when something changed."""
    row, profile = _lock_account(user)
    errors: dict[str, str] = {}
    name = _clean("full_name", errors, lambda: clean_line(full_name, 150))
    if "full_name" not in errors and not name:
        errors["full_name"] = "This field is required."
    mobile = _clean("phone", errors, lambda: normalize_mobile(phone))
    if errors:
        raise InvalidInput(errors)
    changed: list[str] = []
    if row.full_name != name:
        row.full_name = name
        row.save(update_fields=["full_name"])
        user.full_name = name
        changed.append("full_name")
    if profile.phone != mobile:
        profile.phone = mobile
        profile.save(update_fields=["phone"])
        changed.append("phone")
    if first_address is not None:
        _create_address(user, first_address, make_default=False)
        changed.append("address")
    if changed:
        log_activity("customer.profile_completed", actor=user, obj=user, data={"fields": changed})
    return bool(changed)


@transaction.atomic
def add_address(user: User, data: AddressData, *, make_default: bool = False) -> Address:
    """The first address is the default. The 11th raises AddressLimit."""
    _lock(user)
    return _create_address(user, data, make_default)


@transaction.atomic
def update_address(
    user: User, address_id: int, data: AddressData, *, make_default: bool = False
) -> Address:
    _lock(user)
    address = _address_for_update(user, address_id)
    clean = _clean_address(data)
    for name, value in clean.items():
        setattr(address, name, value)
    address.save()
    if make_default and not address.is_default:
        _make_only_default(user, address)
    log_activity(
        "customer.address_updated",
        actor=user,
        obj=address,
        data={"fields": sorted(clean), "default": address.is_default},
    )
    return address


@transaction.atomic
def delete_address(user: User, address_id: int) -> None:
    """The last address raises LastAddress; deleting the default promotes the newest."""
    _lock(user)
    address = _address_for_update(user, address_id)
    if Address.objects.filter(user_id=user.pk).count() <= 1:
        raise LastAddress("The last address cannot be deleted.")
    was_default = address.is_default
    address.delete()
    promoted = False
    if was_default:
        newest = (
            Address.objects.select_for_update()
            .filter(user_id=user.pk)
            .order_by("-created_at", "-pk")
            .first()
        )
        if newest is not None:
            _make_only_default(user, newest)
            promoted = True
    log_activity(
        "customer.address_deleted",
        actor=user,
        object_type="accounts.address",
        object_id=address_id,
        data={"was_default": was_default, "promoted": promoted},
    )


@transaction.atomic
def set_default_address(user: User, address_id: int) -> bool:
    """True when the default changed."""
    _lock(user)
    address = _address_for_update(user, address_id)
    if address.is_default:
        return False
    _make_only_default(user, address)
    log_activity("customer.address_default_set", actor=user, obj=address)
    return True


def save_checkout_address(user: User, snapshot: AddressSnapshot) -> bool:
    """Save a checkout address to the account. Never raises for the limit, bad data or a
    duplicate; returns False when nothing was saved. The order is already placed by now."""
    try:
        with transaction.atomic():
            _lock(user)
            clean = _clean_address(
                AddressData(
                    recipient_name=snapshot.recipient,
                    street=snapshot.street,
                    cap=snapshot.cap,
                    city=snapshot.city,
                    province=snapshot.province,
                    phone=snapshot.phone,
                    notes=snapshot.notes,
                )
            )
            same = Address.objects.filter(
                user_id=user.pk, **{k: v for k, v in clean.items() if k != "label"}
            ).exists()
            if same:
                return True
            _create_address(user, AddressData(**clean), make_default=False)
    except CustomerServiceError:
        return False
    return True


@transaction.atomic
def set_language(user: User, code: str) -> bool:
    """Language of emails and the default site language. True when it changed."""
    row, _ = _lock_account(user)
    if code not in Language.values:
        raise InvalidInput({"language": "Unknown language."})
    if row.language == code:
        user.language = code
        return False
    row.language = code
    row.save(update_fields=["language"])
    user.language = code
    log_activity("customer.language_changed", actor=user, obj=user, data={"language": code})
    return True


@transaction.atomic
def set_newsletter(user: User, on: bool) -> bool:
    """Opt in / out, with a ConsentRecord. True when the state changed."""
    profile = _lock(user)
    if profile.newsletter_opt_in == on:
        return False
    now = timezone.now()
    profile.newsletter_opt_in = on
    profile.newsletter_changed_at = now
    profile.save(update_fields=["newsletter_opt_in", "newsletter_changed_at"])
    ConsentRecord.objects.create(
        user=user,
        kind=ConsentKind.NEWSLETTER,
        granted=on,
        version=current_privacy_code(),
        source="settings",
        created_at=now,
    )
    log_activity("customer.newsletter_changed", actor=user, obj=user, data={"on": on})
    return True


@transaction.atomic
def sign_out_everywhere(user: User) -> int:
    """End every session of this customer (the epoch folds into the session hash). The view
    then logs out the current session too. Returns the new epoch."""
    row, _ = _lock_account(user)  # user row (step 6b), then the profile (step 7)
    row.session_epoch += 1
    row.save(update_fields=["session_epoch"])
    user.session_epoch = row.session_epoch
    log_activity("customer.signed_out_everywhere", actor=user, obj=user)
    return row.session_epoch


@transaction.atomic
def on_google_signup(user: User, *, privacy_version: str = "") -> None:
    """A new Google customer: profile row, privacy acknowledgement, log. `privacy_version` is
    the text the login page showed ("" = the live one)."""
    _lock(user)
    ConsentRecord.objects.create(
        user=user,
        kind=ConsentKind.PRIVACY_ACK,
        granted=True,
        version=privacy_version or current_privacy_code(),
        source="google_signup",
    )
    log_activity("customer.signed_up", actor=user, obj=user, data={"method": "google"})


def send_password_notice(user: User, kind: str) -> None:
    """Tell a customer that a password was added (`set`) or changed (`changed`) on their account,
    so a takeover does not go unnoticed. Customers only; no link, nothing to click. A mail
    failure is logged without any address and never fails the change."""
    if kind not in ("set", "changed") or user.role != Role.CUSTOMER or not user.email:
        return
    prefix = f"account/email/password_{kind}"
    try:
        with translation.override(user.language):
            context = {"user": user, "SITE_URL": settings.SITE_URL}
            subject = " ".join(render_to_string(f"{prefix}_subject.txt", context).split())
            body = render_to_string(f"{prefix}_message.txt", context)
        EmailMessage(subject, body, to=[user.email]).send()
    except Exception:
        logger.warning("password %s notice failed for user#%s", kind, user.pk)
