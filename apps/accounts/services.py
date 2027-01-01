import logging
from urllib.parse import quote

from allauth.account.models import EmailAddress
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation

from apps.audit.services import log_activity
from apps.core.hosts import portal_url, shop_url

from . import hooks, selectors
from .actors import SYSTEM, Actor, is_owner
from .language import language_of
from .models import (
    CustomerProfile,
    Language,
    Role,
    User,
    VerifiedSource,
    username_validator,
)

logger = logging.getLogger(__name__)

TEAM_ROLES = (Role.OWNER, Role.STAFF)


class OwnerAlreadyExistsError(Exception):
    """An active owner exists and force was not given."""


class DuplicateEmailError(Exception):
    """A user with this email (any letter case) already exists."""


class DuplicateUsernameError(Exception):
    """A user with this username (any letter case) already exists."""


class TeamError(Exception):
    """Base of the owner-only team errors. `status` is the HTTP code a view should answer."""

    status = 400


class NotAllowedError(TeamError):
    """The actor is not an active owner, or the target is not an owner / staff user."""

    status = 403


class UserNotFoundError(TeamError):
    status = 404


class LastOwnerError(TeamError):
    """The change would leave the shop without an active owner."""

    status = 409


class SelfChangeError(TeamError):
    """Nobody can change their own role or deactivate themselves."""

    status = 409


class StaleUserError(TeamError):
    """The profile changed since the edit form was loaded."""

    status = 409


class TooSoonError(TeamError):
    """A reset link was sent less than 60 seconds ago."""

    status = 409


class InactiveUserError(TeamError):
    """No reset link for a deactivated user."""

    status = 409


class MailNotSentError(TeamError):
    """The change is saved but the mail could not be sent (a warning, not a failure)."""

    status = 200

    def __init__(self, user: User | None = None) -> None:
        super().__init__("The email could not be sent.")
        self.user = user


class InvalidUserInputError(TeamError):
    status = 422

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("Invalid input.")
        self.errors = errors


def _clean_username(username: str | None) -> str | None:
    """Empty -> None (no username). Raises django ValidationError when the format is wrong."""
    username = (username or "").strip()
    if not username:
        return None
    username_validator(username)
    return username


def _create(
    email: str,
    password: str | None,
    role: str,
    full_name: str,
    language: str,
    username: str | None = None,
) -> User:
    """Validate the password and username (raise django ValidationError) and create the user."""
    username = _clean_username(username)
    user = User(email=email.strip().lower(), full_name=full_name, role=role, username=username)
    if password:
        password_validation.validate_password(password, user)
    if username and User.objects.filter(username__iexact=username).exists():
        raise DuplicateUsernameError("A user with this username already exists.")
    try:
        with transaction.atomic():
            return User.objects.create_user(
                email,
                password,
                role=role,
                full_name=full_name,
                language=language,
                username=username,
                is_staff=role == Role.OWNER,  # Django admin flag: owner only
            )
    except IntegrityError as exc:
        if username and User.objects.filter(username__iexact=username).exists():
            raise DuplicateUsernameError("A user with this username already exists.") from exc
        raise DuplicateEmailError("A user with this email already exists.") from exc


@transaction.atomic
def create_owner(
    email: str,
    password: str | None = None,
    *,
    full_name: str = "",
    language: str = Language.IT,
    force: bool = False,
    username: str | None = None,
) -> User:
    """Create the owner. Refuses a second active owner unless `force=True`."""
    if not force and selectors.active_owner_exists():
        raise OwnerAlreadyExistsError("An active owner already exists; use force to add another.")
    user = _create(email, password, Role.OWNER, full_name, language, username)
    log_activity("user.owner_created", obj=user, data={"role": Role.OWNER})
    return user


@transaction.atomic
def create_staff(
    email: str,
    password: str | None = None,
    *,
    full_name: str = "",
    language: str = Language.IT,
    username: str | None = None,
) -> User:
    user = _create(email, password, Role.STAFF, full_name, language, username)
    log_activity("user.staff_created", obj=user, data={"role": Role.STAFF})
    return user


@transaction.atomic
def set_username(user: User, username: str | None) -> User:
    """Set or clear (empty / None) the login name.
    Raises ValidationError (format) or DuplicateUsernameError."""
    username = _clean_username(username)
    if username and User.objects.filter(username__iexact=username).exclude(pk=user.pk).exists():
        raise DuplicateUsernameError("A user with this username already exists.")
    user.username = username
    try:
        with transaction.atomic():
            user.save(update_fields=["username"])
    except IntegrityError as exc:  # a parallel request took it
        raise DuplicateUsernameError("A user with this username already exists.") from exc
    log_activity("user.username_set", obj=user, data={"has_username": bool(username)})
    return user


def _guard_last_owner(user: User) -> None:
    """Refuse to take the last active owner away (locks the owners; call in a transaction)."""
    if user.role != Role.OWNER or not user.is_active:
        return
    owner_pks = (
        User.objects.select_for_update(no_key=True)
        .filter(role=Role.OWNER, is_active=True)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    if not any(pk != user.pk for pk in owner_pks):
        raise LastOwnerError("The shop must keep at least one active owner.")


@transaction.atomic
def set_role(user: User, role: str, *, force: bool = False) -> User:
    """Change the role and keep `is_staff` (admin access) true only for the owner.
    Legacy entry point (no actor check); team screens use `change_role`."""
    if role not in Role.values:
        raise ValueError(f"Unknown role: {role}")
    if role != Role.OWNER:
        _guard_last_owner(user)
    if (
        role == Role.OWNER
        and user.role != Role.OWNER
        and not force
        and selectors.active_owner_exists()
    ):
        raise OwnerAlreadyExistsError("An active owner already exists; use force to add another.")
    user.role = role
    user.is_staff = role == Role.OWNER
    user.save(update_fields=["role", "is_staff"])
    log_activity("user.role_changed", obj=user, data={"role": role})
    return user


@transaction.atomic
def deactivate_user(user: User) -> User:
    """Users are never hard-deleted (log rows keep their actor); close the login instead.
    Legacy entry point (no actor check); team screens use `set_active`."""
    _guard_last_owner(user)
    user.is_active = False
    user.set_unusable_password()
    user.save(update_fields=["is_active", "password"])
    log_activity("user.deactivated", obj=user)
    hooks.fire_user_deactivated(user.pk)
    return user


def set_language(user: User, language: str) -> User:
    if language not in Language.values:
        raise ValueError(f"Unknown language: {language}")
    user.language = language
    user.save(update_fields=["language"])
    return user


# --- owner-only team services (plan-017) -----------------------------------
def _lock(actor: Actor, target_pk: int | None = None) -> tuple[User | None, User | None]:
    """Lock the actor, the target and every active owner in one ordered query (call inside
    `transaction.atomic`). Returns (actor row or None for SYSTEM, target row or None).

    Raises NotAllowedError unless the actor (re-read from the DB) is an active owner or SYSTEM,
    UserNotFoundError for an unknown target and NotAllowedError for a customer target.
    `no_key=True` because ActivityLog.actor is a foreign key to this table."""
    if actor is not SYSTEM and not isinstance(actor, User):
        raise NotAllowedError("Only the owner can manage users.")
    pks = [pk for pk in (actor.pk if isinstance(actor, User) else None, target_pk) if pk]
    rows = {
        u.pk: u
        for u in User.objects.select_for_update(no_key=True)
        .filter(Q(pk__in=pks) | Q(role=Role.OWNER, is_active=True))
        .order_by("pk")
    }
    actor_row: User | None = None
    if isinstance(actor, User):
        actor_row = rows.get(actor.pk)
        if actor_row is None or actor_row.role != Role.OWNER or not actor_row.is_active:
            raise NotAllowedError("Only the owner can manage users.")
    target = None
    if target_pk is not None:
        target = rows.get(target_pk)
        if target is None:
            raise UserNotFoundError("No such user.")
        if target.role not in TEAM_ROLES:
            raise NotAllowedError("Customers are not managed here.")
    return actor_row, target


def _lock_target(actor: Actor, target_pk: int) -> tuple[User | None, User]:
    actor_row, target = _lock(actor, target_pk)
    if target is None:  # unreachable: _lock raises for a missing target
        raise UserNotFoundError("No such user.")
    return actor_row, target


def _owners_other_than(target: User) -> bool:
    return User.objects.filter(role=Role.OWNER, is_active=True).exclude(pk=target.pk).exists()


def _check_language(language: str) -> None:
    if language not in Language.values:
        raise InvalidUserInputError({"language": "Unknown language."})


def _validate_profile(
    *,
    full_name: str,
    username: str | None,
    language: str,
    email: str | None = None,
    exclude_pk: int | None = None,
) -> dict[str, str | None]:
    """Clean and check the profile fields; raises InvalidUserInputError(errors)."""
    errors: dict[str, str] = {}
    cleaned: dict[str, str | None] = {}
    full_name = (full_name or "").strip()
    if not full_name or len(full_name) > 150:
        errors["full_name"] = "Enter a name (up to 150 characters)."
    cleaned["full_name"] = full_name
    if language not in Language.values:
        errors["language"] = "Unknown language."
    cleaned["language"] = language
    try:
        clean_username = _clean_username(username)
    except ValidationError as exc:
        errors["username"] = exc.messages[0]
        clean_username = None
    else:
        taken = User.objects.filter(username__iexact=clean_username) if clean_username else None
        if taken is not None and taken.exclude(pk=exclude_pk or 0).exists():
            errors["username"] = "A user with this username already exists."
    cleaned["username"] = clean_username
    if email is not None:
        email = email.strip().lower()
        try:
            validate_email(email)
        except ValidationError:
            errors["email"] = "Enter a valid email address."
        else:
            if User.objects.filter(email__iexact=email).exclude(pk=exclude_pk or 0).exists():
                errors["email"] = "A user with this email already exists."
        cleaned["email"] = email
    if errors:
        raise InvalidUserInputError(errors)
    return cleaned


def add_staff(
    *,
    actor: Actor,
    email: str,
    full_name: str,
    language: str,
    username: str | None = None,
) -> User:
    """Create a staff user with an unusable password and email an invite link (no password is
    ever typed here). Raises MailNotSentError (with `.user`) when the user exists but the mail
    failed."""
    with transaction.atomic():
        actor_row, _ = _lock(actor)
        cleaned = _validate_profile(
            full_name=full_name, username=username, language=language, email=email
        )
        try:
            user = _create(
                str(cleaned["email"]),
                None,
                Role.STAFF,
                str(cleaned["full_name"]),
                str(cleaned["language"]),
                cleaned["username"],
            )
        except (DuplicateEmailError, DuplicateUsernameError) as exc:
            key = "username" if isinstance(exc, DuplicateUsernameError) else "email"
            raise InvalidUserInputError({key: str(exc)}) from exc
        log_activity(
            "user.staff_created",
            actor=actor_row,
            obj=user,
            data={
                "role": Role.STAFF,
                "language": user.language,
                "has_username": bool(user.username),
            },
        )
    _send_link(user, actor=actor, kind="invite", enforce_limit=False)
    return user


def update_user(
    user: User,
    *,
    actor: Actor,
    expected_token: str,
    full_name: str,
    username: str | None,
    language: str,
    email: str | None = None,
) -> bool:
    """Edit name / login name / language (and the email of a staff user). True when something
    changed. Raises StaleUserError when the profile changed since the form was loaded."""
    with transaction.atomic():
        actor_row, target = _lock_target(actor, user.pk)
        if selectors.user_edit_token(target) != expected_token:
            raise StaleUserError("This user was changed by someone else.")
        if email is not None and target.role != Role.STAFF:  # the role changed under the form
            raise StaleUserError("This user was changed by someone else.")
        cleaned = _validate_profile(
            full_name=full_name,
            username=username,
            language=language,
            email=email,
            exclude_pk=target.pk,
        )
        changed = [name for name, value in cleaned.items() if getattr(target, name) != value]
        if not changed:
            return False
        old_email = target.email
        for name in changed:
            setattr(target, name, cleaned[name])
        try:
            with transaction.atomic():
                target.save(update_fields=changed)
        except IntegrityError as exc:  # a parallel request took the email / username
            key = "username" if "username" in changed else "email"
            raise InvalidUserInputError({key: "Already in use."}) from exc
        if "email" in changed:
            # allauth rows would still match the old address (public reset, login lookup).
            EmailAddress.objects.filter(user_id=target.pk).delete()
        log_activity(
            "user.profile_updated",
            actor=actor_row,
            obj=target,
            data={"fields": changed, "language": target.language},
        )
    user.__dict__.update(
        {n: getattr(target, n) for n in ("full_name", "username", "language", "email")}
    )
    if "email" in changed:
        _send_email_changed_notice(target, old_email)
    return True


def change_role(user: User, role: str, *, actor: Actor) -> bool:
    """Make a user owner or staff (owner also gets Django admin access via `is_staff`)."""
    if role not in TEAM_ROLES:
        raise InvalidUserInputError({"role": "Unknown role."})
    with transaction.atomic():
        actor_row, target = _lock_target(actor, user.pk)
        if target.role == role:
            return False
        if actor_row is not None and actor_row.pk == target.pk:
            raise SelfChangeError("You cannot change your own role.")
        if target.role == Role.OWNER and target.is_active and not _owners_other_than(target):
            raise LastOwnerError("The shop must keep at least one active owner.")
        previous = target.role
        target.role = role
        target.is_staff = role == Role.OWNER
        target.save(update_fields=["role", "is_staff"])
        log_activity(
            "user.role_changed",
            actor=actor_row,
            obj=target,
            data={"from": previous, "role": role},
        )
    user.role, user.is_staff = target.role, target.is_staff
    return True


def set_active(user: User, active: bool, *, actor: Actor) -> bool:
    """Deactivate (sessions end at once, Telegram link removed) or reactivate (the user gets a
    reset link and must set a new password). True when the state changed.
    Raises MailNotSentError on reactivation when the link mail failed (the change is saved)."""
    with transaction.atomic():
        actor_row, target = _lock_target(actor, user.pk)
        if target.is_active == active:
            return False
        if not active:
            if actor_row is not None and actor_row.pk == target.pk:
                raise SelfChangeError("You cannot deactivate yourself.")
            if target.role == Role.OWNER and not _owners_other_than(target):
                raise LastOwnerError("The shop must keep at least one active owner.")
        target.is_active = active
        # Either way the old password is dead (ends every session; reactivation needs a new one).
        target.set_unusable_password()
        update_fields = ["is_active", "password"]
        target.save(update_fields=update_fields)
        log_activity(
            "user.deactivated" if not active else "user.reactivated",
            actor=actor_row,
            obj=target,
            data={"role": target.role, "active": active},
        )
        if not active:
            hooks.fire_user_deactivated(target.pk)
    user.is_active = target.is_active
    user.password = target.password
    if active:
        _send_link(target, actor=actor, kind="reactivated", enforce_limit=False)
    return True


def send_password_reset_link(user: User, *, actor: Actor, request: object = None) -> None:
    """Email a single-use password link. At most one per user per 60 seconds.
    Raises TooSoonError, InactiveUserError or MailNotSentError. Links use SITE_URL, never the
    request's Host header (`request` is accepted for the view's convenience only)."""
    _send_link(user, actor=actor, kind="reset", enforce_limit=True)


_MAIL_TEMPLATES = {
    "reset": "account/email/password_reset_key",
    "reactivated": "account/email/staff_reactivated",
    "invite": "account/email/staff_invite",
}


def _reset_url(user: User) -> str:
    """Link with a fresh token for the user's CURRENT password hash (call on a locked row)."""
    from allauth.account.forms import default_token_generator
    from allauth.account.utils import user_pk_to_url_str

    key = f"{user_pk_to_url_str(user)}-{default_token_generator.make_token(user)}"
    path = reverse("account_reset_password_from_key", kwargs={"uidb36": "UID", "key": "KEY"})
    path = path.replace("UID-KEY", quote(key))
    return shop_url(path) if user.role == Role.CUSTOMER else portal_url(path)


def _home_of(user: User) -> str:
    """The address in the mail's footer: the site this account logs in to (plan-028)."""
    return shop_url("") if user.role == Role.CUSTOMER else portal_url("")


def _send_mail(user: User, kind: str, url: str) -> None:
    prefix = _MAIL_TEMPLATES[kind]
    with translation.override(language_of(user)):
        context = {
            "user": user,
            "username": user.username,
            "password_reset_url": url,
            "SITE_URL": _home_of(user),
        }
        subject = " ".join(render_to_string(f"{prefix}_subject.txt", context).split())
        body = render_to_string(f"{prefix}_message.txt", context)
    EmailMessage(subject, body, to=[user.email]).send()


def _send_email_changed_notice(user: User, old_email: str) -> None:
    """Tell the OLD address that the account moved (no link, nothing to click). A failure is
    logged without any address and never fails the edit."""
    try:
        with translation.override(language_of(user)):
            context = {"user": user, "SITE_URL": _home_of(user)}
            subject = " ".join(
                render_to_string("account/email/email_changed_subject.txt", context).split()
            )
            body = render_to_string("account/email/email_changed_message.txt", context)
        EmailMessage(subject, body, to=[old_email]).send()
    except Exception:
        logger.warning("email-changed notice failed for user#%s", user.pk)
        return
    logger.info("email-changed notice sent for user#%s", user.pk)


def _send_link(user: User, *, actor: Actor, kind: str, enforce_limit: bool) -> None:
    """Lock + 60-second check + token + log in a short transaction; send AFTER it, outside any
    lock. The token is built on the locked row, so a password change that lands before the
    commit cannot be missed."""
    with transaction.atomic():
        actor_row, target = _lock_target(actor, user.pk)
        if not target.is_active:
            raise InactiveUserError("The user is deactivated.")
        if enforce_limit and selectors.reset_link_sent_recently(target.pk):
            raise TooSoonError("A link was sent less than a minute ago.")
        url = _reset_url(target)
        log_activity(
            "user.password_reset_requested",
            actor=actor_row,
            obj=target,
            data={"kind": kind, "language": target.language},
        )
    try:
        _send_mail(target, kind, url)
    except Exception:  # any backend failure: the caller shows a warning
        logger.warning("password link mail failed for user#%s (kind=%s)", target.pk, kind)
        log_activity(
            "user.password_reset_failed",
            actor=actor_row,
            obj=target,
            data={"kind": kind},
        )
        raise MailNotSentError(target) from None


def _locked_profile(user: User) -> CustomerProfile:
    """The user's profile row, locked (created on first use). Lock-order step 7: last."""
    CustomerProfile.objects.get_or_create(user_id=user.pk)
    return CustomerProfile.objects.select_for_update().get(user_id=user.pk)


def grant_verified(
    user: User, source: str, *, actor: Actor | None = None, reason: str = ""
) -> bool:
    """Mark a customer Verified (`delivery`: real money was paid; `owner`: by hand).

    Idempotent: returns True only when the flag changed. Never raises for non-customers: only
    customer accounts can be Verified, so it returns False for anyone else. The `owner` source
    needs an owner `actor` (SYSTEM counts), re-read from the database."""
    if source not in VerifiedSource.values:
        raise ValueError(f"Unknown verified source: {source}")
    if source == VerifiedSource.OWNER:
        fresh = User.objects.filter(pk=actor.pk).first() if isinstance(actor, User) else actor
        if not is_owner(fresh):
            raise NotAllowedError("Only the owner can make a customer Verified by hand.")
    if user.role != Role.CUSTOMER or not user.is_active:
        return False
    with transaction.atomic():
        profile = _locked_profile(user)
        if profile.verified:
            return False
        profile.verified = True
        profile.verified_at = timezone.now()
        profile.verified_source = source
        profile.save(update_fields=["verified", "verified_at", "verified_source"])
        log_activity(
            "customer.verified_granted",
            actor=actor if source == VerifiedSource.OWNER and isinstance(actor, User) else None,
            obj=user,
            data={"source": source, **({"reason": reason[:200]} if reason else {})},
        )
    return True


def revoke_verified(user: User, reason: str, *, actor: Actor | None = None) -> bool:
    """Clear Verified (delivery refused, reversal, or by hand). Idempotent: True only when it
    changed. A user `actor` is logged; None / SYSTEM log as the system."""
    with transaction.atomic():
        profile = _locked_profile(user)
        if not profile.verified:
            return False
        profile.verified = False
        profile.verified_at = None
        profile.verified_source = ""
        profile.save(update_fields=["verified", "verified_at", "verified_source"])
        log_activity(
            "customer.verified_revoked",
            actor=actor if isinstance(actor, User) else None,
            obj=user,
            data={"reason": reason[:200]},
        )
    return True
