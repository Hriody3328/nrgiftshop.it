from django.contrib.auth import password_validation
from django.db import IntegrityError, transaction

from apps.audit.services import log_activity

from . import selectors
from .models import Language, Role, User


class OwnerAlreadyExistsError(Exception):
    """An active owner exists and force was not given."""


class DuplicateEmailError(Exception):
    """A user with this email (any letter case) already exists."""


def _create(email: str, password: str | None, role: str, full_name: str, language: str) -> User:
    """Validate the password (raises django ValidationError) and create the user."""
    user = User(email=email.strip().lower(), full_name=full_name, role=role)
    if password:
        password_validation.validate_password(password, user)
    try:
        with transaction.atomic():
            return User.objects.create_user(
                email,
                password,
                role=role,
                full_name=full_name,
                language=language,
                is_staff=role == Role.OWNER,  # Django admin flag: owner only
            )
    except IntegrityError as exc:
        raise DuplicateEmailError("A user with this email already exists.") from exc


@transaction.atomic
def create_owner(
    email: str,
    password: str | None = None,
    *,
    full_name: str = "",
    language: str = Language.IT,
    force: bool = False,
) -> User:
    """Create the owner. Refuses a second active owner unless `force=True`."""
    if not force and selectors.active_owner_exists():
        raise OwnerAlreadyExistsError("An active owner already exists; use force to add another.")
    user = _create(email, password, Role.OWNER, full_name, language)
    log_activity("user.owner_created", obj=user, data={"role": Role.OWNER})
    return user


@transaction.atomic
def create_staff(
    email: str,
    password: str | None = None,
    *,
    full_name: str = "",
    language: str = Language.IT,
) -> User:
    user = _create(email, password, Role.STAFF, full_name, language)
    log_activity("user.staff_created", obj=user, data={"role": Role.STAFF})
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
