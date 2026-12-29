import hashlib
from dataclasses import dataclass
from datetime import timedelta

from allauth.account.models import EmailAddress
from django.db.models import (
    Case,
    Count,
    Exists,
    IntegerField,
    OuterRef,
    Q,
    QuerySet,
    Value,
    When,
)
from django.db.models.functions import Replace
from django.utils import timezone

from apps.audit.models import ActivityLog

from .models import Address, CustomerProfile, Role, User

RESET_LINK_INTERVAL_SECONDS = 60


def get_user_by_email(email: str) -> User | None:
    return User.objects.filter(email__iexact=email.strip()).first()


def active_owner_exists() -> bool:
    return User.objects.filter(role=Role.OWNER, is_active=True).exists()


def active_owner_count() -> int:
    return User.objects.filter(role=Role.OWNER, is_active=True).count()


def list_portal_users() -> QuerySet[User]:
    return User.objects.filter(role__in=[Role.OWNER, Role.STAFF]).order_by("date_joined")


TEAM_SHOWS = ("owner", "staff", "inactive")


def _team(q: str = "") -> QuerySet[User]:
    """Owners and staff (never customers), optionally searched by name, email or username."""
    qs = User.objects.filter(role__in=[Role.OWNER, Role.STAFF])
    if q:
        qs = qs.filter(Q(full_name__icontains=q) | Q(email__icontains=q) | Q(username__icontains=q))
    return qs


def _team_show(show: str) -> Q:
    """The users list's filter cards: owners, staff (active or not), or the inactive ones."""
    return {
        "owner": Q(role=Role.OWNER),
        "staff": Q(role=Role.STAFF),
        "inactive": Q(is_active=False),
    }.get(show, Q())


def team_list(q: str = "", show: str = "") -> QuerySet[User]:
    """Owners and staff (never customers): active first, owners first, then name, then email."""
    return (
        _team(q)
        .filter(_team_show(show))
        .annotate(
            role_rank=Case(
                When(role=Role.OWNER, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        .order_by("-is_active", "role_rank", "full_name", "email")
    )


def team_counts(q: str = "") -> dict[str, int]:
    """How many users each filter card of the users list shows for the search `q` (one query)."""
    counts = _team(q).aggregate(
        all=Count("pk"), **{key: Count("pk", filter=_team_show(key)) for key in TEAM_SHOWS}
    )
    return {key: value or 0 for key, value in counts.items()}


def team_member(user_id: int) -> User | None:
    """One owner or staff user; customers and unknown ids give None."""
    return User.objects.filter(pk=user_id, role__in=[Role.OWNER, Role.STAFF]).first()


def user_edit_token(user: User) -> str:
    """Fingerprint of the editable profile fields, to detect a parallel edit (no updated_at)."""
    raw = "\x1f".join([user.full_name, user.username or "", user.email, user.language, user.role])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def reset_link_sent_recently(user_id: int) -> bool:
    """A link was requested in the last 60 seconds and its mail did not fail afterwards
    (a failed send never blocks the retry)."""
    since = timezone.now() - timedelta(seconds=RESET_LINK_INTERVAL_SECONDS)
    base = ActivityLog.objects.filter(object_type="accounts.user", object_id=str(user_id))
    latest = (
        base.filter(action="user.password_reset_requested", at__gte=since).order_by("-id").first()
    )
    if latest is None:
        return False
    return not base.filter(action="user.password_reset_failed", id__gt=latest.id).exists()


def user_history(user_id: int, limit: int = 10, *, changes_only: bool = False) -> list[ActivityLog]:
    """The latest changes made to this user (newest first). `changes_only`: leave out sign-ins and
    sign-outs (`auth.*`), as the user page shows the last sign-in on its own."""
    rows = ActivityLog.objects.filter(object_type="accounts.user", object_id=str(user_id))
    if changes_only:
        rows = rows.exclude(action__startswith="auth.")
    return list(rows.select_related("actor").order_by("-at", "-id")[:limit])


class CustomerLevel:
    GUEST = "guest"
    REGISTERED = "registered"
    VERIFIED = "verified"


def _active_customer(user: User | None) -> bool:
    return (
        user is not None
        and user.is_authenticated
        and user.is_active
        and user.role == Role.CUSTOMER
        and user.erased_at is None
    )


def _profile_row(user: User) -> tuple[CustomerProfile | None, bool]:
    """(profile or None, has at least one address): two queries at most."""
    profile = (
        CustomerProfile.objects.filter(user_id=user.pk)
        .annotate(has_address=Exists(Address.objects.filter(user_id=OuterRef("user_id"))))
        .first()
    )
    if profile is None:
        return None, False
    return profile, bool(getattr(profile, "has_address", False))


def level_of(*, complete: bool, verified: bool) -> str:
    """The level from two facts: a name, a mobile and an address are all there (`complete`), and
    the Verified flag. An incomplete profile is a guest even when the flag is set (plan-007)."""
    if not complete:
        return CustomerLevel.GUEST
    return CustomerLevel.VERIFIED if verified else CustomerLevel.REGISTERED


def profile_status(user: User | None) -> tuple[str, tuple[str, ...], bool]:
    """(level, missing items in order name/phone/address, verified).

    A customer who is not Registered yet is a guest here; staff and anonymous have nothing
    missing to show (they get `("guest", (), False)`)."""
    if user is None or not _active_customer(user):
        return CustomerLevel.GUEST, (), False
    profile, has_address = _profile_row(user)
    missing: list[str] = []
    if not user.full_name.strip():
        missing.append("name")
    if profile is None or not profile.phone.strip():
        missing.append("phone")
    if not has_address:
        missing.append("address")
    verified = bool(profile and profile.verified)
    return level_of(complete=not missing, verified=verified), tuple(missing), verified


def customer_level(user: User | None) -> str:
    """guest / registered / verified. Anyone who is not a customer account is a guest here
    (staff and owners buy as guests, V30). Registered = a name, a mobile and at least one
    saved address (plan-007). At most two queries."""
    return profile_status(user)[0]


@dataclass(frozen=True)
class CustomerOverview:
    level: str
    missing: tuple[str, ...]
    verified: bool
    address_count: int
    verified_revoked: bool = False


def customer_overview(user: User) -> CustomerOverview:
    """What the account home needs. `verified_revoked`: Verified was taken away (F20), so the
    card tells the customer pay on delivery is closed; one extra query, only when not verified."""
    level, missing, verified = profile_status(user)
    count = Address.objects.filter(user_id=user.pk).count()
    revoked = (
        not verified
        and ActivityLog.objects.filter(
            action="customer.verified_revoked", object_type="accounts.user", object_id=str(user.pk)
        ).exists()
    )
    return CustomerOverview(level, missing, verified, count, revoked)


def addresses_of(user_id: int) -> list[Address]:
    """The customer's addresses, default first."""
    return list(Address.objects.filter(user_id=user_id))


def address_of(user_id: int, pk: int) -> Address | None:
    """One address of this user; another user's id is the same as a missing one."""
    return Address.objects.filter(user_id=user_id, pk=pk).first()


@dataclass(frozen=True)
class AddressSnapshot:
    """The `Order.addr_*` values of one saved address."""

    recipient: str
    street: str
    cap: str
    city: str
    province: str
    phone: str
    notes: str


def address_snapshot(user_id: int, address_id: int) -> AddressSnapshot | None:
    row = (
        Address.objects.filter(user_id=user_id, pk=address_id)
        .values("recipient_name", "street", "cap", "city", "province", "phone", "notes")
        .first()
    )
    if row is None:
        return None
    return AddressSnapshot(
        recipient=row["recipient_name"],
        street=row["street"],
        cap=row["cap"],
        city=row["city"],
        province=row["province"],
        phone=row["phone"],
        notes=row["notes"],
    )


def verified_login_email(user: User) -> str | None:
    """The lower-case account email, only for an active, non-erased customer whose email is
    a verified allauth address (S07)."""
    if not _active_customer(user) or not user.email:
        return None
    ok = EmailAddress.objects.filter(
        user_id=user.pk, email__iexact=user.email, verified=True
    ).exists()
    return user.email.lower() if ok else None


def search_customers(q: str, limit: int = 10) -> list[User]:
    """Active, non-erased customer accounts matching `q` by email, phone (profile) or name, for the
    owner's counter-sale link. At most `limit` rows; an empty `q` gives none."""
    text = (q or "").strip()
    if not text:
        return []
    compact = text.replace(" ", "")
    return list(
        User.objects.filter(role=Role.CUSTOMER, is_active=True, erased_at__isnull=True)
        .annotate(
            _phone=Replace("customer_profile__phone", Value(" "), Value("")),
        )
        .filter(
            Q(email__icontains=text)
            | Q(full_name__icontains=text)
            | Q(customer_profile__phone__icontains=text)
            | Q(_phone__icontains=compact)
        )
        .select_related("customer_profile")
        .order_by("full_name", "email", "pk")[:limit]
    )
