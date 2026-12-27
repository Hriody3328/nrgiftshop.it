"""The accounts privacy section (rank 90, last): the User row and everything that hangs off it.
Lock order: User row (step 6b, `no_key` so FK key-share locks from order inserts do not block),
then the profile (step 7)."""

from typing import Any

from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.socialaccount.models import SocialAccount
from django.utils import timezone

from apps.core.privacy import ERASED_DOMAIN

from .legal_hooks import current_privacy_code
from .models import Address, ConsentKind, ConsentRecord, CustomerProfile, User
from .privacy import Subject, iso
from .services import _locked_profile

RANK = 90


class AccountsSection:
    key = "accounts"
    rank = RANK

    def lock(self, s: Subject) -> None:
        user = User.objects.select_for_update(no_key=True).get(pk=s.user_id)
        _locked_profile(user)

    def blockers(self, s: Subject) -> list[str]:
        return []

    def export(self, s: Subject) -> dict[str, Any]:
        user = User.objects.get(pk=s.user_id)
        profile = CustomerProfile.objects.filter(user_id=user.pk).first()
        return {
            "email": user.email,
            "username": user.username,
            "full_name": user.full_name,
            "language": user.language,
            "date_joined": iso(user.date_joined),
            "profile": (
                {
                    "phone": profile.phone,
                    "verified": profile.verified,
                    "verified_at": iso(profile.verified_at),
                    "newsletter_opt_in": profile.newsletter_opt_in,
                    "newsletter_changed_at": iso(profile.newsletter_changed_at),
                }
                if profile
                else None
            ),
            "addresses": [
                {
                    "label": a.label,
                    "recipient_name": a.recipient_name,
                    "street": a.street,
                    "cap": a.cap,
                    "city": a.city,
                    "province": a.province,
                    "phone": a.phone,
                    "notes": a.notes,
                    "is_default": a.is_default,
                }
                for a in Address.objects.filter(user_id=user.pk).order_by("id")
            ],
            "consents": [
                {
                    "kind": c.kind,
                    "granted": c.granted,
                    "version": c.version,
                    "source": c.source,
                    "at": iso(c.created_at),
                }
                for c in ConsentRecord.objects.filter(user_id=user.pk).order_by("id")
            ],
            "login_methods": sorted(
                SocialAccount.objects.filter(user_id=user.pk).values_list("provider", flat=True)
            ),
        }

    def erase(self, s: Subject) -> dict[str, int]:
        user = User.objects.get(pk=s.user_id)  # locked by lock()
        now = timezone.now()
        user.email = f"erased-{user.pk}{ERASED_DOMAIN}"
        user.username = None
        user.full_name = ""
        user.last_login = None
        user.is_active = False
        user.set_unusable_password()
        user.session_epoch += 1
        user.erased_at = now
        user.save(
            update_fields=[
                "email",
                "username",
                "full_name",
                "last_login",
                "is_active",
                "password",
                "session_epoch",
                "erased_at",
            ]
        )
        profile = _locked_profile(user)
        was_on = profile.newsletter_opt_in
        profile.phone = ""
        profile.verified = False
        profile.verified_at = None
        profile.verified_source = ""
        profile.newsletter_opt_in = False
        fields = ["phone", "verified", "verified_at", "verified_source", "newsletter_opt_in"]
        if was_on:
            profile.newsletter_changed_at = now
            fields.append("newsletter_changed_at")
            ConsentRecord.objects.create(
                user=user,
                kind=ConsentKind.NEWSLETTER,
                granted=False,
                version=current_privacy_code(),
                source="erasure",
                created_at=now,
            )
        profile.save(update_fields=fields)
        return {
            "addresses": Address.objects.filter(user_id=user.pk).delete()[0],
            "email_addresses": EmailAddress.objects.filter(user_id=user.pk).delete()[0],
            "social_accounts": SocialAccount.objects.filter(user_id=user.pk).delete()[0],
            "authenticators": Authenticator.objects.filter(user_id=user.pk).delete()[0],
        }
