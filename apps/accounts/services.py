from django.contrib.auth import password_validation
from django.db import IntegrityError, transaction

from apps.audit.services import log_activity

from . import selectors
from .models import Language, Role, User, username_validator


class OwnerAlreadyExistsError(Exception):
    """An active owner exists and force was not given."""


class DuplicateEmailError(Exception):
    """A user with this email (any letter case) already exists."""


class DuplicateUsernameError(Exception):
    """A user with this username (any letter case) already exists."""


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


@transaction.atomic
def set_role(user: User, role: str, *, force: bool = False) -> User:
    """Change the role and keep `is_staff` (admin access) true only for the owner."""
    if role not in Role.values:
        raise ValueError(f"Unknown role: {role}")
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
    """Users are never hard-deleted (log rows keep their actor); close the login instead."""
    user.is_active = False
    user.save(update_fields=["is_active"])
    log_activity("user.deactivated", obj=user)
    return user


def set_language(user: User, language: str) -> User:
    if language not in Language.values:
        raise ValueError(f"Unknown language: {language}")
    user.language = language
    user.save(update_fields=["language"])
    return user
