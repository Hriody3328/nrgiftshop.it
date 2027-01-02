from typing import Any

from allauth.account.models import EmailAddress
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from apps.accounts import customer_services
from apps.accounts.customer_services import AddressData
from apps.accounts.models import Address, CustomerProfile, Role, User
from apps.accounts.selectors import CustomerLevel, customer_level


def _running_tests() -> bool:
    import sys

    return "pytest" in sys.modules


class Command(BaseCommand):
    help = "DEBUG / demo site / tests: create or update a demo customer (password, address)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--email", required=True)
        parser.add_argument("--password", required=True)

    def handle(self, *args: Any, **options: Any) -> None:
        if not (settings.DEBUG or settings.DEMO_SITE or _running_tests()):
            raise CommandError("create_demo_customer needs DEBUG, the demo site or a test run.")
        email = options["email"].strip().lower()
        existing = User.objects.filter(email__iexact=email).first()
        if existing is not None and existing.role != Role.CUSTOMER:
            raise CommandError("That email belongs to a staff account.")
        try:
            with transaction.atomic():
                user = existing or User(email=email, role=Role.CUSTOMER)
                user.set_password(options["password"])
                user.full_name = "Demo Customer"
                user.is_active = True
                user.erased_at = None
                user.save()
                EmailAddress.objects.filter(user=user).exclude(email__iexact=email).delete()
                EmailAddress.objects.update_or_create(
                    user=user, email=email, defaults={"verified": True, "primary": True}
                )
                CustomerProfile.objects.get_or_create(user=user)
                has_address = Address.objects.filter(user=user).exists()
                customer_services.complete_profile(
                    user,
                    full_name="Demo Customer",
                    phone="333 1234567",
                    first_address=None
                    if has_address
                    else AddressData(
                        recipient_name="Demo Customer",
                        street="Via Roma 1",
                        cap="50100",
                        city="Firenze",
                        province="FI",
                        label="Home",
                    ),
                )
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc
        level = customer_level(user)
        if level == CustomerLevel.GUEST:
            raise CommandError("The demo customer is not Registered.")
        self.stdout.write(f"Demo customer ready (user#{user.pk}, level {level}).")
